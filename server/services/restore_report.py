"""What a restore did to people: a snapshot taken just before it, a comparison just after, a report for the admin
and one small note per person for the "after a restore" email.

People are matched by **email**, films by **identifier** and places by **id** (the main contest is party 1, and a watch
party keeps its id through a backup), never by a person's or film's id: a restore replaces the users and films tables,
so the same id can belong to someone else afterwards. Everything here reads with plain SQL on the
connection it is given and changes nothing."""
from datetime import datetime
from typing import Optional

from ..repositories.party_repo import MAIN_PARTY_ID

ROUND_LABEL = {"reviewers": "Reviewing", "judges": "Judges' round"}
BACKUP_OFF_REASON = "A restore switched your emailed backups off. Set the password again and turn them on."


def friendly(iso: Optional[str]) -> str:
    """"2026-12-09T01:24:09Z" as "9 December 2026, 01:24 UTC" (anything unreadable is returned as it came)."""
    if not iso:
        return "an earlier time"
    try:
        return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").strftime("%d %B %Y, %H:%M UTC").lstrip("0")
    except ValueError:
        return str(iso)


def read_state(conn) -> dict:
    """Who exists, which places exist, who holds which films where, every rating, each place's finalists, the
    automatic emails already sent and who had emailed backups on. People by email, films by identifier, places by id.

    `users[email]` has `roles` (the **main contest's**: admin, reviewer, judge, as before) and `places` ({party id:
    roles there: host, reviewer, judge})."""
    parties = {int(r["id"]): r["name"] for r in conn.execute("SELECT id, name FROM parties")}
    users = {}
    for r in conn.execute("SELECT id, email, is_admin FROM users"):
        users[r["email"]] = {"id": int(r["id"]), "roles": {"admin"} if r["is_admin"] else set(), "places": {}}
    by_id = {u["id"]: e for e, u in users.items()}
    for r in conn.execute("SELECT party_id, user_id, role FROM memberships"):
        email = by_id.get(int(r["user_id"]))
        if email is None:
            continue
        users[email]["places"].setdefault(int(r["party_id"]), set()).add(r["role"])
        if int(r["party_id"]) == MAIN_PARTY_ID and r["role"] in ("reviewer", "judge"):
            users[email]["roles"].add(r["role"])
    films = {r["ia_identifier"]: {"title": r["title"] or r["ia_identifier"]}
             for r in conn.execute("SELECT ia_identifier, title FROM films")}
    pool: dict[int, set] = {}
    for r in conn.execute("SELECT fi.party_id, f.ia_identifier FROM finalists fi JOIN films f ON f.id = fi.film_id"):
        pool.setdefault(int(r["party_id"]), set()).add(r["ia_identifier"])
    holds = {(int(r["party_id"]), r["email"], r["ia_identifier"], r["round"]) for r in conn.execute(
        "SELECT a.party_id, u.email, f.ia_identifier, a.round FROM assignments a "
        "JOIN users u ON u.id = a.user_id JOIN films f ON f.id = a.film_id")}
    ratings: dict = {}
    for r in conn.execute(
            "SELECT r.party_id, u.email, f.ia_identifier, r.round, r.comment, s.category, s.score FROM ratings r "
            "JOIN users u ON u.id = r.user_id JOIN films f ON f.id = r.film_id "
            "LEFT JOIN rating_scores s ON s.rating_id = r.id"):
        entry = ratings.setdefault((int(r["party_id"]), r["email"], r["ia_identifier"], r["round"]),
                                   {"comment": r["comment"] or "", "scores": {}})
        if r["category"] is not None:
            entry["scores"][r["category"]] = int(r["score"])
    for entry in ratings.values():
        entry["total"] = sum(entry["scores"].values())
    sent = [(int(r["party_id"]), r["kind"], r["email"], r["sent_at"]) for r in conn.execute(
        "SELECT n.party_id, n.kind, u.email, n.sent_at FROM notifications n JOIN users u ON u.id = n.user_id WHERE n.status = 'sent'")]
    backups_on = {r["email"] for r in conn.execute(
        "SELECT u.email FROM admin_backup_settings b JOIN users u ON u.id = b.user_id WHERE b.enabled = 1")}
    return {"users": users, "parties": parties, "films": films, "holds": holds, "ratings": ratings, "sent": sent,
            "backups_on": backups_on, "pool": pool}


def _counts(state: dict) -> dict:
    return {"people": len(state["users"]), "films": len(state["films"]), "assignments": len(state["holds"]),
            "ratings": len(state["ratings"]), "pool": len(state["pool"].get(MAIN_PARTY_ID, ())),
            "parties": max(0, len(state["parties"]) - 1)}


def pool_change(before: set, after: set) -> str:
    """none (no pool either time) / same / gone / new / changed."""
    if before == after:
        return "same" if after else "none"
    if before and not after:
        return "gone"
    if after and not before:
        return "new"
    return "changed"


def _same_rating(a: dict, b: dict) -> bool:
    return a["scores"] == b["scores"] and a["comment"] == b["comment"]


def _roles_in(user: dict, party_id: int) -> set:
    """What the person holds in one place (for the main contest that includes the site admin role, as it always did)."""
    return set(user["places"].get(party_id, ())) | (user["roles"] if party_id == MAIN_PARTY_ID else set())


def compare(before: dict, after: dict, exported_at: Optional[str], kept_email: Optional[str]) -> tuple[dict, dict]:
    """Returns (report for the admin, notes by email for the people who should be emailed).

    `kept_email`: the admin who ran the restore, if their login survived (they are not told to sign in again).
    A rating that is gone is only something to redo for a person who still holds the film and can still rate it
    (a reviewing copy can't be redone once the place has finalists). Everything is worked out **per place**: the report
    has the main contest's numbers at the top (as it always did) and one entry per place in `places`; each person's
    note groups what concerns them by place (every item names its party)."""
    users_after = after["users"]
    names = {**before["parties"], **after["parties"]}
    gone = {pid for pid in before["parties"] if pid not in after["parties"]}
    # people who belonged to a party the restored data doesn't have are told it is gone (even if they hold no role now)
    was_in_gone = {e for e, u in before["users"].items() if any(u["places"].get(pid) for pid in gone)}
    notes = {e: {"exported_at": exported_at, "signed_out": e != kept_email, "lost": [], "changed": [], "pool": [],
                 "backup_off": False, "parties_gone": []}
             for e, u in users_after.items() if u["roles"] or any(u["places"].values()) or e in was_in_gone}
    per_place: dict[int, dict] = {pid: {"party_id": pid, "name": names[pid], "gone": pid not in after["parties"],
                                        "lost": [], "changed": [], "locked_lost": 0, "films_gone": 0, "ratings_back": 0,
                                        "pool": pool_change(before["pool"].get(pid, set()), after["pool"].get(pid, set()))}
                                  for pid in sorted(names)}
    lost_people: dict[str, list] = {}
    changed_people: dict[str, list] = {}
    missing: dict[str, int] = {}

    def item(pid, ident, rnd, **more):
        base = {"identifier": ident, "title": after["films"][ident]["title"], "round": rnd}
        return {**base, **more} if pid == MAIN_PARTY_ID else {**base, "party_id": pid, "party": names[pid], **more}

    for key, was in sorted(before["ratings"].items()):
        pid, email, ident, rnd = key
        place = per_place[pid]
        if email not in users_after:
            missing[email] = missing.get(email, 0) + 1
            continue
        if place["gone"]:
            continue                                        # the whole party is gone: it is reported once, below
        if ident not in after["films"]:
            place["films_gone"] += 1
            continue
        now = after["ratings"].get(key)
        if now is None:
            if key not in after["holds"]:
                continue                                     # not theirs to rate any more: nothing for them to redo
            if rnd == "reviewers" and after["pool"].get(pid):
                place["locked_lost"] += 1                    # can't be redone: reviewing is closed
                continue
            entry = item(pid, ident, rnd)
            lost_people.setdefault(email, []).append(entry)
            place["lost"].append({"email": email, **entry})
            if email in notes:
                notes[email]["lost"].append(entry)
        elif not _same_rating(was, now):
            entry = item(pid, ident, rnd, before=was["total"], after=now["total"], comment_changed=was["comment"] != now["comment"])
            changed_people.setdefault(email, []).append(entry)
            place["changed"].append({"email": email, **entry})
            if email in notes:
                notes[email]["changed"].append(entry)
    for key in after["ratings"]:
        if key not in before["ratings"]:
            per_place[key[0]]["ratings_back"] += 1

    # Each person hears about the finalists of every place where they hold the role that cares.
    for email, n in notes.items():
        user = users_after[email]
        for pid, place in per_place.items():
            if place["gone"]:
                continue
            roles, change = _roles_in(user, pid), place["pool"]
            if (after["parties"].get(pid) is None) or (pid != MAIN_PARTY_ID and not user["places"].get(pid)):
                continue
            tag = (lambda key: key) if pid == MAIN_PARTY_ID else (lambda key: {"party": names[pid], "key": key})
            if "judge" in roles and change in ("gone", "changed", "new"):
                n["pool"].append(tag(f"judges_{change}"))
            if roles & {"reviewer", "participant"} and change == "gone":
                n["pool"].append(tag("reviewing_reopened"))
            if roles & {"reviewer", "participant"} and change == "new":
                n["pool"].append(tag("reviewing_closed"))
        if "admin" in user["roles"] and email in before["backups_on"]:
            n["backup_off"] = True
        # Someone whose party isn't in the restored data any more is told it is gone.
        for pid in sorted(gone):
            if before["users"].get(email, {"places": {}})["places"].get(pid):
                n["parties_gone"].append(names[pid])
    backup_off = sorted(e for e, n in notes.items() if n["backup_off"])

    def has_news(n: dict) -> bool:
        return bool(n["lost"] or n["changed"] or n["pool"] or n["backup_off"] or n["parties_gone"])

    # the admin who ran it knows it happened and is still signed in: only write to them if there is news
    notify = {e: n for e, n in notes.items() if n["signed_out"] or has_news(n)}
    main = per_place[MAIN_PARTY_ID]
    report = {
        "exported_at": exported_at,
        "counts": {"before": _counts(before), "after": _counts(after)},
        "need_new_link": sum(1 for n in notes.values() if n["signed_out"]),
        "lost": [{"email": e, "films": [i for i in f if i.get("party_id", MAIN_PARTY_ID) == MAIN_PARTY_ID]} for e, f in sorted(lost_people.items())
                 if any(i.get("party_id", MAIN_PARTY_ID) == MAIN_PARTY_ID for i in f)],
        "changed": [{"email": e, "films": [i for i in f if i.get("party_id", MAIN_PARTY_ID) == MAIN_PARTY_ID]} for e, f in sorted(changed_people.items())
                    if any(i.get("party_id", MAIN_PARTY_ID) == MAIN_PARTY_ID for i in f)],
        "locked_lost": main["locked_lost"],
        "films_gone": main["films_gone"],
        "ratings_back": main["ratings_back"],
        "missing_people": [{"email": e, "ratings": n} for e, n in sorted(missing.items())],
        "pool": main["pool"],
        "backup_off": backup_off,
        # one entry per watch party (the numbers above are the main contest's)
        "places": [{**p, "lost": _by_person(p["lost"]), "changed": _by_person(p["changed"])}
                   for pid, p in per_place.items() if pid != MAIN_PARTY_ID],
    }
    report["message"] = admin_message(report)
    return report, notify


def _by_person(rows: list) -> list:
    """[{email, ...item}] -> [{email, films: [item, ...]}] (people in order, as the main contest's lists are)."""
    out: dict[str, list] = {}
    for r in rows:
        out.setdefault(r["email"], []).append({k: v for k, v in r.items() if k != "email"})
    return [{"email": e, "films": f} for e, f in sorted(out.items())]


_POOL_LINE = {
    "gone": "The finalists are no longer in place, so reviewing is open again until the finalists are chosen once more.",
    "new": "The finalists are now in place, so reviewing is closed.",
    "changed": "The finalists are different from before.",
}


def admin_message(report: dict) -> str:
    """Plain words an admin can paste into a message to the team."""
    when = friendly(report["exported_at"])
    lines = [f"The Film Rater was restored from a backup made on {when}. Anything saved after that time is gone, "
             "and everyone was signed out. To sign in again, open the site and use \"Email me a link\" on the "
             "sign-in page."]
    if report["lost"]:
        lines.append("If you rated films after that time, please open My films and rate them again.")
    if report["changed"]:
        lines.append("A few saved scores went back to an earlier version; look through My ranked films and change any "
                     "that are not what you chose.")
    if report["pool"] in _POOL_LINE:
        lines.append(_POOL_LINE[report["pool"]])
    return "\n\n".join(lines)


# -- keeping the record of automatic emails ------------------------------------------------------------------

def sent_to_keep(before: dict, after: dict, still_true) -> list[tuple[int, str, str, Optional[str]]]:
    """The automatic emails that were sent before the restore and still describe the restored data, as
    (party id, kind, email, sent_at). `still_true(party_id, kind, user_id)` says whether the restored data still has
    what the email announced for that person in that place (films held, pool held, everything reviewed, ...). Anything
    else is left out so it can be sent again."""
    keep = []
    for party_id, kind, email, sent_at in before["sent"]:
        u = after["users"].get(email)
        if u and party_id in after["parties"] and still_true(party_id, kind, u["id"]):
            keep.append((party_id, kind, email, sent_at))
    return keep

