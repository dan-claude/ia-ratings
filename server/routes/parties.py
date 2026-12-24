"""Watch parties and their people.

The site admin creates, renames, closes, reopens and deletes parties (`@site`). A party's host (or a site admin acting
as host) manages its people under `/api/parties/<id>/members` (`@host`). A host can only ever email a one-time link to a
member: reusable sign-in links and ending sessions stay site-admin routes in routes/admin.py.
"""
from flask import Blueprint, current_app, g, jsonify, request

from ..access import fresh_login, host, member, site
from ..repositories.party_repo import MAIN_PARTY_ID
from ..services.email_link_service import EmailNotConfigured, EmailThrottled
from ..services.login_link_service import to_iso
from ..services.mailer import MailError
from ..services.audit_service import audited, who
from ..services.party_service import PartyError
from .auth import dev_url

parties_bp = Blueprint("parties", __name__)


@parties_bp.url_value_preprocessor
def _pull_party_from_address(endpoint, values):
    g.party_id = int(values["party_id"]) if values and "party_id" in values else MAIN_PARTY_ID    # (the handlers take it too)


def _svc():
    return current_app.services["parties"]


def _error(exc: PartyError):
    return jsonify({"error": str(exc), "code": exc.code}), exc.status


def _body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------------------
# The site admin's side
# ---------------------------------------------------------------------------

@parties_bp.get("/api/parties")
@site
def list_parties():
    """Every place (the main contest first) with its people, films handed out and ratings."""
    return jsonify({"parties": _svc().list_all(), "defaults": _svc().new_party_defaults()})


@parties_bp.post("/api/parties")
@site
@audited("party_created", target=lambda kw, b, o: ((o or {}).get("party") or {}).get("name"), detail=lambda kw, b, o: {"host": (b or {}).get("host_email"), "cap": (b or {}).get("member_cap"), "judging": (b or {}).get("judging_enabled"), "films": (b or {}).get("film_scope")})
def create_party():
    """Add a watch party: `{"name", "event_date"?, "host_email"?, "member_cap"?, "judging_enabled"?, "film_scope"?}`
    (`film_scope` "all" or "finalists": a party made after the main contest chose its finalists rates only those by default, with no
    judging round of its own; the starting values come from the Defaults in the site settings). The host's account
    is created if there is none; **nothing is emailed** (use the people routes' email-link to send them a link).
    400 bad input, 409 `name_taken`."""
    data = _body()
    try:
        result = _svc().create(data.get("name"), data.get("event_date"), data.get("host_email"),
                               data.get("member_cap"), data.get("judging_enabled"), data.get("film_scope"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except PartyError as exc:
        return _error(exc)
    current_app.logger.info("admin.party.created user_id=%s party_id=%s", g.user_id, result["party"]["id"])
    return jsonify({"ok": True, **result}), 201


@parties_bp.get("/api/parties/<int:party_id>")
@member
def get_party(party_id: int):
    """One place the caller belongs to (or any, for a site admin): its name, status and the caller's own roles."""
    row = g.party
    return jsonify({"party": _svc().describe(row) if g.is_site_admin or "host" in g.roles else
                    {"id": int(row["id"]), "name": row["name"], "event_date": row["event_date"], "status": row["status"],
                     "is_main": int(row["id"]) == MAIN_PARTY_ID},
                    "roles": g.roles})


@parties_bp.patch("/api/parties/<int:party_id>")
@site
@audited("party_updated", party=True, target=lambda kw, b, o: ((o or {}).get("party") or {}).get("name"), detail=lambda kw, b, o: {"changed": sorted((b or {}).keys())})
def update_party(party_id: int):
    """Rename, change the date label or the member cap: `{"name"?, "event_date"?, "member_cap"?}`."""
    try:
        return jsonify({"ok": True, "party": _svc().update(party_id, _body())})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except PartyError as exc:
        return _error(exc)


@parties_bp.post("/api/parties/<int:party_id>/close")
@site
@audited("party_closed", party=True, target=lambda kw, b, o: ((o or {}).get("party") or {}).get("name"))
def close_party(party_id: int):
    """Make a party read-only (it can still be looked at and downloaded from). Reversible."""
    try:
        party = _svc().close(party_id)
    except PartyError as exc:
        return _error(exc)
    current_app.logger.warning("admin.party.closed user_id=%s party_id=%s", g.user_id, party_id)
    return jsonify({"ok": True, "party": party})


@parties_bp.post("/api/parties/<int:party_id>/reopen")
@site
@audited("party_reopened", party=True, target=lambda kw, b, o: ((o or {}).get("party") or {}).get("name"))
def reopen_party(party_id: int):
    try:
        party = _svc().reopen(party_id)
    except PartyError as exc:
        return _error(exc)
    current_app.logger.warning("admin.party.reopened user_id=%s party_id=%s", g.user_id, party_id)
    return jsonify({"ok": True, "party": party})


@parties_bp.delete("/api/parties/<int:party_id>")
@site
@fresh_login(15)
@audited("party_deleted", target=lambda kw, b, o: (b or {}).get("confirm"), detail=lambda kw, b, o: {"party_id": kw.get("party_id"), "deleted": (o or {}).get("deleted")})
def delete_party(party_id: int):
    """**Destructive.** Delete a watch party with its people's roles, handed-out films, ratings, finalists, settings and
    email records (accounts stay). Body `{"confirm": "<the party's name>"}`."""
    try:
        deleted = _svc().delete(party_id, _body().get("confirm"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except PartyError as exc:
        return _error(exc)
    current_app.logger.warning("admin.party.deleted user_id=%s party_id=%s deleted=%s", g.user_id, party_id, deleted)
    return jsonify({"ok": True, "deleted": deleted})


# ---------------------------------------------------------------------------
# A party's people (its host, or a site admin acting as host)
# ---------------------------------------------------------------------------

@parties_bp.get("/api/parties/<int:party_id>/members")
@host
def list_members(party_id: int):
    """Everyone with a role in this party, with their roles here, how the one-time link they were emailed stands, and
    the party's automatic emails to them. Only this party's people: nothing about any other place."""
    try:
        data = _svc().members(party_id)
    except PartyError as exc:
        return _error(exc)
    emailed = current_app.repos["email_tokens"].latest_states()
    sent = current_app.services["notifications"].for_party(party_id).by_user()
    for m in data["members"]:
        e = emailed.get(m["id"])
        m["email_link"] = None if not e else {"state": e["state"], "sent_at": to_iso(e["sent_at"]), "reusable": e["reusable"],
                                              "use_count": e["use_count"], "expires_at": to_iso(e["expires_at"])}
        m["emails"] = sent.get(m["id"], [])
    data["defaults"] = {"first_role": current_app.services["site_settings"].get()["site_first_role_party"]}     # what the Add person form ticks first
    return jsonify(data)


@parties_bp.post("/api/parties/<int:party_id>/members")
@host
@audited("member_added", party=True, target=lambda kw, b, o: ((o or {}).get("member") or {}).get("email"), detail=lambda kw, b, o: {"roles": ((o or {}).get("member") or {}).get("roles"), "email_sent": bool((b or {}).get("send_email"))})
def add_member(party_id: int):
    """Add a person by email with roles in this party: `{"email", "roles": ["reviewer"|"judge"|"host", ...],
    "send_email"?: true}`. An account is made if there is none; the answer is the same whether or not there was one.
    **Nothing is emailed unless `send_email` is true** (then a one-time link, 7 days). 400 bad input, 409 `party_full`."""
    data = _body()
    send = data.get("send_email", False)
    if not isinstance(send, bool):
        return jsonify({"error": "send_email must be true or false"}), 400
    if send:
        try:
            current_app.services["email_links"].ensure_ready(dev_url())     # refuse before changing anything
        except EmailNotConfigured as exc:
            return jsonify({"error": str(exc), "code": "email_not_configured"}), 409
    try:
        added = _svc().add_member(party_id, data.get("email"), data.get("roles"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except PartyError as exc:
        return _error(exc)
    current_app.logger.info("admin.party.member_added user_id=%s party_id=%s member=%s", g.user_id, party_id, added["user_id"])
    body = {"ok": True, "member": {"id": added["user_id"], "email": added["email"], "roles": added["roles"]}}
    if send:
        body["email"] = {k: v for k, v in _send_link(party_id, added["user_id"], "invite").items() if k != "status"}
    return jsonify(body), 201 if added["added"] else 200


@parties_bp.put("/api/parties/<int:party_id>/members/<int:user_id>")
@host
@audited("member_roles_set", party=True, target=lambda kw, b, o: who(kw["user_id"]), detail=lambda kw, b, o: {"roles": (b or {}).get("roles")})
def set_member_roles(party_id: int, user_id: int):
    """Set a member's roles in this party exactly: `{"roles": [...]}` (at least one; use DELETE to remove them)."""
    try:
        done = _svc().set_member_roles(party_id, user_id, _body().get("roles"), g.is_site_admin)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except PartyError as exc:
        return _error(exc)
    return jsonify({"ok": True, **done})


@parties_bp.delete("/api/parties/<int:party_id>/members/<int:user_id>")
@host
@audited("member_removed", party=True, target=lambda kw, b, o: who(kw["user_id"]))
def remove_member(party_id: int, user_id: int):
    """Take a person out of this party. Their ratings stay."""
    try:
        _svc().remove_member(party_id, user_id, g.is_site_admin)
    except PartyError as exc:
        return _error(exc)
    return jsonify({"ok": True, "user_id": user_id})


def _send_link(party_id: int, user_id: int, kind: str) -> dict:
    party = current_app.repos["parties"].get(party_id)
    roles = current_app.repos["memberships"].roles(party_id, user_id)
    by = g.user["email"] if not g.is_site_admin or "host" in g.roles else None
    try:
        res = current_app.services["email_links"].send_link(
            user_id, kind, dev_url(), party={"name": party["name"], "roles": roles, "by": by})
    except (EmailNotConfigured, EmailThrottled, MailError) as exc:
        status = 409 if isinstance(exc, EmailNotConfigured) else 429 if isinstance(exc, EmailThrottled) else 502
        return {"sent": False, "error": str(exc), "status": status}
    return {"sent": True, **res}


@parties_bp.post("/api/parties/<int:party_id>/members/<int:user_id>/email-link")
@host
@audited("link_emailed", party=True, target=lambda kw, b, o: who(kw["user_id"]))
def email_member_link(party_id: int, user_id: int):
    """Email a member a fresh one-time link (valid 7 days, works once; their earlier unused ones stop working). It goes
    to the person's own inbox: a host never sees a link. 404 if they aren't in this party, 409 email not set up,
    429 too soon (1 a minute, 5 an hour per person), 502 not sent."""
    try:
        _svc().require_member(party_id, user_id)
    except PartyError as exc:
        return _error(exc)
    res = _send_link(party_id, user_id, "link")
    if res["sent"]:
        return jsonify({"ok": True, "user_id": user_id, **{k: v for k, v in res.items() if k != "status"}})
    return jsonify({"error": res["error"]}), res["status"]
