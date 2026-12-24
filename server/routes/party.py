"""Everything that belongs to one place: the main contest (party 1) or a watch party.

These routes are registered **twice** (see `create_app`): under `/api/...` they mean the main contest, exactly as they
always did, and under `/api/parties/<id>/...` they mean that watch party. `url_value_preprocessor` turns the party in the
address into `g.party_id` (1 when there is none), and the access decorators (`server/access.py`) decide who may call
each one. The handlers only ever use `ctx()`: the services built for that one place.
"""
from flask import Blueprint, Response, current_app, g, jsonify, request, session

from ..access import ctx, host, member, place_id
from ..repositories.party_repo import MAIN_PARTY_ID
from ..services.distribution_service import DistributionError
from ..services.email_link_service import EmailNotConfigured
from ..services.audit_service import audited, who
from ..services.honorable_mention_service import MentionLocked
from ..services.rating_service import NothingToRate, RatingLocked
from ..services.ranking_service import PoolError
from .auth import dev_url

party_bp = Blueprint("party", __name__)


@party_bp.url_value_preprocessor
def _pull_party_from_address(endpoint, values):
    """`/api/parties/<id>/...` names the place; the old `/api/...` addresses are the main contest."""
    g.party_id = int(values.pop("party_id")) if values and "party_id" in values else MAIN_PARTY_ID


# ---------------------------------------------------------------------------
# What a reviewer or judge sees and does
# ---------------------------------------------------------------------------

def _with_mention(film_payload: dict) -> dict:
    """Add what the rating screen needs for the honorable-mention button: is this film the caller's pick in this copy's
    round, what is their pick there, and is it locked."""
    film_payload["honorable_mention"] = ctx().mentions.for_film(g.user_id, film_payload["round"], film_payload["identifier"])
    # A participant (a watch party's guest who scores what is shown on the big screen) gets a rating-first screen with a
    # "Show the film" switch for the reviewing round; `showFilm` is the switch's starting state, which the host chooses.
    film_payload["screen"] = ({"kind": "participant", "showFilm": bool(ctx().settings.get()["participants_start_with_film"])}
                              if "participant" in g.roles and film_payload["round"] == "reviewers" else {"kind": "standard"})
    return film_payload


@party_bp.get("/films/next")
@member
def next_film():
    try:
        # ?skip=<identifier>&round=<round>: the film they just moved past without rating (see RatingService.get_next_film)
        return jsonify(_with_mention(ctx().rating.get_next_film(g.user_id, request.args.get("skip"), request.args.get("round"))))
    except NothingToRate as e:
        # Not an error as such: the person has no films, or has finished them all.
        return jsonify({"error": str(e), "code": e.code}), 404


@party_bp.get("/films/<identifier>")
@member
def film(identifier: str):
    try:
        found = ctx().rating.get_film(g.user_id, identifier, request.args.get("round"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if not found:
        return jsonify({"error": "Film not found"}), 404
    return jsonify(_with_mention(found))


@party_bp.post("/films/<identifier>/ratings")
@member
def rate(identifier: str):
    data = request.get_json(silent=True) or {}
    try:
        result = ctx().rating.submit_rating(
            g.user_id, identifier, data.get("scores"), data.get("comment"), data.get("round"))
        if result["saved"] == "created":
            current_app.services["notifications"].for_party(place_id()).after_rating(result["round"], dev_url())    # may email the admins
        return jsonify({"ok": True, **result})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except LookupError as e:
        return jsonify({"error": str(e)}), 404
    except RatingLocked as e:
        return jsonify({"error": str(e), "code": e.code}), 409


@party_bp.get("/me/films")
@member
def my_films():
    """The films assigned to the caller here with their status, alphabetical by title. Reviewers and
    judges only (403 otherwise). Listing does not mark anything as seen."""
    films = ctx().rating.my_films(g.user_id)
    if films is None:
        return jsonify({"error": "Forbidden"}), 403
    return jsonify({"films": films, "watch_time": ctx().rating.watch_time(g.user_id), "honorable_mention": ctx().mentions.mine(g.user_id)})


@party_bp.get("/me/results")
@member
def my_results():
    """The caller's own ranked films here, one block per round (reviewing, judges' pool), with their scores and
    comments. Reviewers and judges only (403 otherwise)."""
    data = ctx().rating.my_results(g.user_id)
    if data is None:
        return jsonify({"error": "Forbidden"}), 403
    return jsonify(data)


@party_bp.get("/me/results.csv")
@member
def my_results_csv():
    """The same lists as a CSV download (`?round=reviewers|judges` for just one round). Reviewers and judges only."""
    try:
        text = ctx().rating.my_results_csv(g.user_id, request.args.get("round"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if text is None:
        return jsonify({"error": "Forbidden"}), 403
    return Response(
        text,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="my_ratings.csv"'},
    )


@party_bp.get("/me/honorable-mention")
@member
def my_honorable_mention():
    """The caller's honorable-mention picks here, one per round: `{reviewers, judges, locked}`. Reviewers and judges only."""
    if not ctx().members.can_rate(g.user_id):
        return jsonify({"error": "Forbidden"}), 403
    return jsonify(ctx().mentions.mine(g.user_id))


@party_bp.put("/me/honorable-mention")
@member
def choose_honorable_mention():
    """Make a film the caller's honorable mention: `{"identifier": "film-a", "round"?: "reviewers"|"judges"}` (round: the
    copy they mean; default their reviewing copy, else their judging copy). It replaces their earlier pick in that round.
    404 if they don't hold the film, 409 `reviewing_closed` for a reviewing pick once the finalists are chosen."""
    data = request.get_json(silent=True) or {}
    identifier = data.get("identifier")
    if not isinstance(identifier, str) or not identifier:
        return jsonify({"error": "identifier (text) is required"}), 400
    try:
        result = ctx().mentions.choose(g.user_id, identifier, data.get("round"))
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except LookupError as e:
        return jsonify({"error": str(e)}), 404
    except MentionLocked as e:
        return jsonify({"error": str(e), "code": e.code}), 409
    return jsonify({"ok": True, **result, "honorable_mention": ctx().mentions.for_film(g.user_id, result["round"], identifier)})


@party_bp.delete("/me/honorable-mention")
@member
def remove_honorable_mention():
    """Take the caller's honorable mention in a round away (`?round=reviewers|judges`, required)."""
    try:
        result = ctx().mentions.remove(g.user_id, request.args.get("round"))
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except MentionLocked as e:
        return jsonify({"error": str(e), "code": e.code}), 409
    return jsonify({"ok": True, **result})


# ---------------------------------------------------------------------------
# The host's pages: emails, settings, handing films out, rankings, finalists, results
# ---------------------------------------------------------------------------

@party_bp.get("/admin/notifications")
@host
def notifications_status():
    """The automatic emails and how each went: per kind, how many are waiting / sent / failed and, per
    person, the status with Resend's reason for a failure. `configured` says whether sending can work."""
    return jsonify({"configured": current_app.services["email_links"].status(dev_url())["configured"],
                    "kinds": current_app.services["notifications"].for_party(place_id()).status()})


@party_bp.post("/admin/notifications/<kind>/send")
@host
@audited("emails_sent", party=True, target=lambda kw, b, o: kw.get("kind"), detail=lambda kw, b, o: {"which": (b or {}).get("only"), "queued": (o or {}).get("queued")})
def notifications_send(kind: str):
    """Send, or send again, the automatic emails of one kind: `{"only": "unsent" | "failed" | "all",
    "user_ids"?: [..]}` (default "unsent": everyone who has none yet). They are queued and sent in the
    background; the status route shows progress. 409 if email isn't set up."""
    data = request.get_json(silent=True) or {}
    try:
        queued = current_app.services["notifications"].for_party(place_id()).queue(
            kind, data.get("only", "unsent"), data.get("user_ids"), dev_url())
    except EmailNotConfigured as exc:
        return jsonify({"error": str(exc), "code": "email_not_configured"}), 409
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    current_app.logger.info("admin.notifications.send user_id=%s party_id=%s kind=%s only=%s queued=%s",
                            session.get("user_id"), place_id(), kind, data.get("only", "unsent"), queued)
    return jsonify({"ok": True, "kind": kind, "queued": queued})

@party_bp.get("/admin/settings")
@host
def settings_get():
    """This place's settings (`finalist_count`, `watch_time_enabled`, `reviews_per_film`, `judging_enabled`) with their
    current values."""
    return jsonify(ctx().settings.get())


@party_bp.put("/admin/settings")
@host
@audited("settings_changed", party=True, detail=lambda kw, b, o: {"settings": sorted((b or {}).keys()) if isinstance(b, dict) else None})
def settings_put():
    """Change settings: `{"finalist_count": 20}`, each optional. 400 for an unknown setting or a bad value (the main
    contest's reviews per film and judging round can't be changed). A watch party's judging round can't be switched off
    once it has finalists (409 `finalists_exist`: clear them first) or while films are being judged."""
    data = request.get_json(silent=True)
    if (isinstance(data, dict) and ctx().assignments.count() > 0 and any(
            k in data and data[k] != ctx().settings.get()[k] for k in ("reviews_per_film", "film_scope"))):
        return jsonify({"error": "The films are handed out already, so this can't be changed. To raise the reviewers per film use \"Hand out to more "
                                 "reviewers\"; for anything else reset the hand-out first.", "code": "handed_out"}), 409
    confirmed = isinstance(data, dict) and data.pop("confirm_remove_judges", False) is True          # (not a setting: the host's "yes")
    switching_off = (isinstance(data, dict) and data.get("judging_enabled") is False and place_id() != MAIN_PARTY_ID
                     and ctx().settings.get()["judging_enabled"])
    if isinstance(data, dict) and data.get("judging_enabled") is False and ctx().films.count_in_judges_pool() > 0:
        return jsonify({"error": "There are finalists already. Clear them before switching the judging round off.",
                        "code": "finalists_exist"}), 409
    parties = current_app.services["parties"]
    if switching_off:
        who = parties.judges_who_would_go(place_id())
        if (who["leaving"] or who["keeping"]) and not confirmed:
            return jsonify({"error": "Switching judging off removes the judge role from everyone who holds it here.",
                            "code": "judges_would_leave", **who}), 409
    try:
        result = ctx().settings.update(data)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if switching_off:
        parties.drop_judge_role(place_id())
    current_app.logger.info("admin.settings.saved user_id=%s party_id=%s settings=%s", session.get("user_id"), place_id(), result)
    return jsonify(result)

# ---------------------------------------------------------------------------
# Handing films out to reviewers, and progress
# ---------------------------------------------------------------------------

@party_bp.get("/admin/progress")
@host
def progress():
    """How far reviewing has got: overall counter, one row per person, one row per film."""
    return jsonify(ctx().distribution.progress())


# Everything that announces something the distribution made: forgotten when the distribution is reset.
_ALL_NOTIFICATIONS = ("reviewers_ready", "all_reviewed", "judges_ready", "judges_done")


@party_bp.post("/admin/distribute")
@host
@audited("films_handed_out", party=True)
def distribute():
    """Give every film to two different reviewers, chosen at random. Runs once (409 if films
    have already been handed out; reset first). It sends nothing: the reviewers' "films are ready" emails are
    sent separately (`POST /api/admin/notifications/reviewers_ready/send`)."""
    try:
        result = ctx().distribution.distribute()
    except DistributionError as exc:
        return jsonify({"error": str(exc), "code": exc.code}), 409
    current_app.logger.warning("admin.distribute user_id=%s result=%s", session.get("user_id"), result)
    return jsonify({"ok": True, **result})


@party_bp.post("/admin/distribute/more")
@host
@audited("films_handed_out_to_more", party=True, detail=lambda kw, b, o: {"reviews_per_film": (o or {}).get("reviews_per_film"), "added": (o or {}).get("added")})
def distribute_more():
    """Give every film to more reviewers: `{"reviews_per_film": 3}` (a number higher than now) or `"everyone"`. Only until the
    finalists are chosen. Adds assignments (nobody loses a film, nobody is emailed) and makes that number what every film
    needs. 400 bad number; 409 `not_distributed` / `finalists_exist` / `not_more` / `too_few_reviewers`."""
    data = request.get_json(silent=True) or {}
    try:
        result = ctx().distribution.top_up(data.get("reviews_per_film"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except DistributionError as exc:
        return jsonify({"error": str(exc), "code": exc.code}), 409
    # films need more reviews now, so "every film is reviewed" is news again once they are in
    current_app.services["notifications"].for_party(place_id()).reset(("all_reviewed",))
    current_app.logger.warning("admin.distribute.more user_id=%s result=%s", session.get("user_id"), result)
    return jsonify({"ok": True, **result})


@party_bp.post("/admin/distribute/reset")
@host
@audited("hand_out_reset", party=True, detail=lambda kw, b, o: (o or {}).get("deleted"))
def distribute_reset():
    """**Destructive.** Delete every assignment and every rating, and clear the judges' pool, so
    the films can be handed out again. Body `{"confirm": "RESET"}`."""
    data = request.get_json(silent=True) or {}
    if data.get("confirm") != "RESET":
        return jsonify({"error": 'Send {"confirm": "RESET"} to reset the distribution'}), 400
    deleted = ctx().distribution.reset()
    current_app.services["notifications"].for_party(place_id()).reset(_ALL_NOTIFICATIONS)
    current_app.logger.warning("admin.distribute.reset user_id=%s deleted=%s", session.get("user_id"), deleted)
    return jsonify({"ok": True, "deleted": deleted})


@party_bp.post("/admin/assignments")
@host
@audited("film_assigned", party=True, target=lambda kw, b, o: who((b or {}).get("user_id")), detail=lambda kw, b, o: {"film": (b or {}).get("identifier")})
def assign_film():
    """Hand one film to one reviewer or judge by hand: `{"user_id": 3, "identifier": "film-a"}`."""
    data = request.get_json(silent=True) or {}
    user_id, identifier = data.get("user_id"), data.get("identifier")
    if isinstance(user_id, bool) or not isinstance(user_id, int) or not isinstance(identifier, str):
        return jsonify({"error": "user_id (number) and identifier (text) are required"}), 400
    try:
        added = ctx().distribution.assign(user_id, identifier)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    return jsonify({"ok": True, "added": added}), 201 if added else 200


@party_bp.delete("/admin/assignments/<int:user_id>/<identifier>")
@host
@audited("film_unassigned", party=True, target=lambda kw, b, o: who(kw["user_id"]), detail=lambda kw, b, o: {"film": kw.get("identifier")})
def unassign_film(user_id: int, identifier: str):
    """Take a film off a person's list (not once they have rated it: ratings are final). A person who
    holds the film in both rounds needs `?round=reviewers|judges` to say which."""
    try:
        outcome = ctx().distribution.unassign(user_id, identifier, request.args.get("round"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    if outcome == "ambiguous":
        return jsonify({"error": "That person holds this film in both rounds: add ?round=reviewers or ?round=judges"}), 400
    if outcome == "missing":
        return jsonify({"error": "That film is not assigned to that person"}), 404
    if outcome == "rated":
        return jsonify({"error": "They have already rated this film, so it can't be taken away"}), 409
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Rankings and the judges' pool
# ---------------------------------------------------------------------------

def _pool_error(exc: PoolError):
    return jsonify({"error": str(exc), "code": exc.code, **exc.extra}), 409


@party_bp.get("/admin/rankings")
@host
def rankings():
    """Every film with its reviewers' average score (highest first) and all its details."""
    films = [{k: v for k, v in r.items() if k != "id"} for r in ctx().ranking.rankings()]
    return jsonify({"films": films, "overall": ctx().distribution.progress()["overall"]})


@party_bp.get("/admin/rankings.csv")
@host
def rankings_csv():
    return Response(
        ctx().ranking.rankings_csv(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="rankings.csv"'},
    )


@party_bp.get("/admin/judges-pool")
@host
def judges_pool():
    """The current judges' pool (ranked, with averages) and each judge's progress on it."""
    try:
        status = ctx().ranking.pool_status()
    except PoolError as exc:                     # 409 judging_off: this place has no judging round
        return _pool_error(exc)
    status["films"] = [{k: v for k, v in r.items() if k != "id"} for r in status["films"]]
    return jsonify(status)


@party_bp.get("/admin/judges-pool/results")
@host
def judges_pool_results():
    """The pool films ranked by the judges' own average score (ratings submitted so far), with the
    reviewers' average beside it. Admin only; judges never see this. 409 `no_pool` before the pool is set."""
    try:
        data = ctx().ranking.judge_rankings()
    except PoolError as exc:
        return _pool_error(exc)
    data["films"] = [{k: v for k, v in r.items() if k != "id"} for r in data["films"]]
    return jsonify(data)


@party_bp.get("/admin/judges-pool/results.csv")
@host
def judges_pool_results_csv():
    try:
        text = ctx().ranking.judge_rankings_csv()
    except PoolError as exc:
        return _pool_error(exc)
    return Response(text, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="judges_results.csv"'})


@party_bp.get("/admin/judges-pool/preview")
@host
def judges_pool_preview():
    """The ranked list a pool of `count` films (default 20) would be, with the tie check.
    Changes nothing. 409 `reviews_missing` until every film has both of its reviews."""
    raw = request.args.get("count")
    try:
        count = None if raw is None else int(raw)
        preview = ctx().ranking.preview(count)
    except PoolError as exc:
        return _pool_error(exc)
    except ValueError:
        return jsonify({"error": "count must be a whole number between 1 and the number of films"}), 400
    preview["films"] = [{k: v for k, v in r.items() if k != "id"} for r in preview["films"]]
    return jsonify(preview)


@party_bp.post("/admin/judges-pool")
@host
@audited("finalists_confirmed", party=True, detail=lambda kw, b, o: {"count": (b or {}).get("count"), "added_by_hand": len((b or {}).get("add") or []), "removed": len((b or {}).get("remove") or [])})
def confirm_judges_pool():
    """Confirm the finalists: the top `count` films, less any in `remove` and plus any in `add` (identifiers).
    Same checks as the preview, plus: no tie at the cut-off, and no finalists yet. It closes the reviewing round
    but gives the films to no judge and sends no email (`.../assign` and the notifications routes do those)."""
    data = request.get_json(silent=True) or {}
    try:
        result = ctx().ranking.confirm(data.get("count"), data.get("add"), data.get("remove"))
    except PoolError as exc:
        return _pool_error(exc)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    current_app.logger.warning("admin.judges_pool.confirmed user_id=%s result=%s", session.get("user_id"), result)
    return jsonify({"ok": True, **result}), 201


@party_bp.patch("/admin/judges-pool")
@host
@audited("finalists_edited", party=True, detail=lambda kw, b, o: {"added": len((b or {}).get("add") or []), "removed": len((b or {}).get("remove") or [])})
def edit_judges_pool():
    """Add films to the confirmed finalists by hand and/or take films out: `{"add": [identifiers], "remove": [identifiers]}`,
    each optional. Only until the finalists are given to the judges (409 `finalists_given`); 409 `no_pool` when there
    are none. 400 for a bad list, an unknown film, removing a film that isn't a finalist or removing them all."""
    data = request.get_json(silent=True) or {}
    try:
        result = ctx().ranking.edit_finalists(data.get("add"), data.get("remove"))
    except PoolError as exc:
        return _pool_error(exc)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    current_app.logger.warning("admin.judges_pool.edited user_id=%s result=%s", session.get("user_id"), result)
    return jsonify({"ok": True, **result})


@party_bp.post("/admin/judges-pool/assign")
@host
@audited("finalists_given_to_judges", party=True)
def assign_judges_pool():
    """Give every finalist to every judge (idempotent: run it again for judges added later). Sends nothing:
    the judges' email is sent separately (`POST /api/admin/notifications/judges_ready/send`)."""
    try:
        result = ctx().ranking.assign_pool()
    except PoolError as exc:
        return _pool_error(exc)
    return jsonify({"ok": True, **result})


@party_bp.delete("/admin/judges-pool")
@host
@audited("finalists_cleared", party=True)
def clear_judges_pool():
    """Clear the pool and the judges' unrated pool assignments so it can be chosen again.
    409 `judges_have_rated` once a judge has rated a pool film."""
    try:
        result = ctx().ranking.clear_pool()
    except PoolError as exc:
        return _pool_error(exc)
    current_app.services["notifications"].for_party(place_id()).reset(("judges_ready", "judges_done"))
    current_app.logger.warning("admin.judges_pool.cleared user_id=%s", session.get("user_id"))
    return jsonify({"ok": True, **result})

# ---------------------------------------------------------------------------
# Results: the films and every rating as tables, each with a CSV of what is shown
# ---------------------------------------------------------------------------

def _csv_response(text: str, filename: str):
    return Response(text, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _int_arg(name: str, default=None):
    raw = request.args.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number")


def _ratings_args(paged: bool) -> dict:
    """The filters of the ratings table from the query string (ValueError if one is bad)."""
    args = {
        "person": _int_arg("person"),
        "round": request.args.get("round") or None,
        "q": request.args.get("q", ""),
        "has_comment": request.args.get("has_comment", "").lower() in ("1", "true", "yes"),
        "sort": request.args.get("sort", "updated"),
        "direction": request.args.get("dir", "desc"),
    }
    if paged:
        args["limit"] = _int_arg("limit", 50)
        args["offset"] = _int_arg("offset", 0)
    return args


@party_bp.get("/admin/results/films")
@host
def results_films():
    """Every film with its reviewers' averages (per category and in total): `?q=` (title, creator or identifier),
    `?sort=rank|title|creator|reviews|aesthetic|sound|appeal|total`, `?dir=asc|desc`."""
    try:
        return jsonify(ctx().ranking.results_films(
            request.args.get("q", ""), request.args.get("sort", "rank"), request.args.get("dir")))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@party_bp.get("/admin/results/films.csv")
@host
def results_films_csv():
    """The films table as a CSV, with the same filter and order."""
    try:
        text = ctx().ranking.results_films_csv(
            request.args.get("q", ""), request.args.get("sort", "rank"), request.args.get("dir"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return _csv_response(text, "results_films.csv")


@party_bp.get("/admin/results/ratings")
@host
def results_ratings():
    """Every rating, one page at a time: `?person=<user id>`, `?round=reviewers|judges`, `?q=` (film, person or
    comment), `?has_comment=1`, `?sort=updated|created|person|round|film|total|aesthetic|sound|appeal`,
    `?dir=asc|desc`, `?limit=` (1-200, default 50), `?offset=`."""
    try:
        return jsonify(ctx().summary.ratings_table(**_ratings_args(paged=True)))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@party_bp.get("/admin/results/ratings.csv")
@host
def results_ratings_csv():
    """The ratings table as a CSV: every rating that matches the filters (not just one page), in the order shown."""
    try:
        text = ctx().summary.ratings_table_csv(**_ratings_args(paged=False))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return _csv_response(text, "results_ratings.csv")


def _activity_args() -> dict:
    """The place's view of the audit trail: the main contest's (a site admin) sees everything, a watch party's host sees that
    party's own rows."""
    pid = place_id()
    return {"party_id": None if pid == MAIN_PARTY_ID else pid, "include_site_wide": False,
            "q": request.args.get("q", ""), "action": request.args.get("action", "")}


@party_bp.get("/admin/activity")
@host
def activity():
    """Who did what, newest first: sign-ins and every privileged action (`?q=`, `?action=`, `?limit=` 1 to 200, `?offset=`). The
    main contest's page (site admins) shows the whole site; a watch party's host sees what happened in that party."""
    limit = min(200, max(1, request.args.get("limit", 50, type=int) or 50))
    offset = max(0, request.args.get("offset", 0, type=int) or 0)
    return jsonify(current_app.services["audit"].page(limit=limit, offset=offset, **_activity_args()))


@party_bp.get("/admin/activity.csv")
@host
def activity_csv():
    """The same list as a CSV (every matching row, same filters)."""
    return _csv_response(current_app.services["audit"].csv(**_activity_args()), "activity.csv")


@party_bp.get("/admin/honorable-mentions")
@host
def honorable_mentions():
    """Everyone's honorable-mention picks in one round (`?round=reviewers|judges`, required), ranked by how many people picked
    each film, with the people who haven't picked. Only people holding the role for that round are counted."""
    try:
        return jsonify(ctx().mentions.report(request.args.get("round")))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@party_bp.get("/admin/honorable-mentions.csv")
@host
def honorable_mentions_csv():
    """The same picks as a CSV: one row per pick (film, creator, identifier, person, round)."""
    try:
        text = ctx().mentions.report_csv(request.args.get("round"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return _csv_response(text, f"honorable_mentions_{request.args.get('round')}.csv")


@party_bp.get("/admin/ratings.csv")
@host
def ratings_csv():
    ss = ctx().summary
    csv_text = ss.admin_ratings_csv()
    return Response(
        csv_text,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="ratings.csv"'},
    )
