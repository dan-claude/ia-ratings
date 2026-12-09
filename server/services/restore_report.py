"""What a restore did to people: a snapshot taken just before it, a comparison just after, a report for the admin
and one small note per person for the "after a restore" email.

People are matched by **email** and films by **identifier**, never by id: a restore replaces the users and films
tables, so the same id can belong to someone else afterwards. Everything here reads with plain SQL on the
connection it is given and changes nothing."""
from datetime import datetime
from typing import Optional

from ..repositories.user_repo import ROLE_COLUMNS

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
    """Who exists, who holds which films, every rating, the judges' pool, the automatic emails already sent
    and who had emailed backups on. All keyed by email and film identifier."""
    users = {}
    for r in conn.execute("SELECT id, email, is_admin, is_reviewer, is_judge FROM users"):
        users[r["email"]] = {"id": int(r["id"]), "roles": {name for name, col in ROLE_COLUMNS.items() if r[col]}}
    films = {r["ia_identifier"]: {"title": r["title"] or r["ia_identifier"], "in_pool": bool(r["in_judges_pool"])}
             for r in conn.execute("SELECT ia_identifier, title, in_judges_pool FROM films")}
    holds = {(r["email"], r["ia_identifier"], r["round"]) for r in conn.execute(
        "SELECT u.email, f.ia_identifier, a.round FROM assignments a "
        "JOIN users u ON u.id = a.user_id JOIN films f ON f.id = a.film_id")}
    ratings: dict = {}
    for r in conn.execute(
            "SELECT u.email, f.ia_identifier, r.round, r.comment, s.category, s.score FROM ratings r "
            "JOIN users u ON u.id = r.user_id JOIN films f ON f.id = r.film_id "
            "LEFT JOIN rating_scores s ON s.rating_id = r.id"):
        entry = ratings.setdefault((r["email"], r["ia_identifier"], r["round"]), {"comment": r["comment"] or "", "scores": {}})
        if r["category"] is not None:
            entry["scores"][r["category"]] = int(r["score"])
    for entry in ratings.values():
        entry["total"] = sum(entry["scores"].values())
    sent = [(r["kind"], r["email"], r["sent_at"]) for r in conn.execute(
        "SELECT n.kind, u.email, n.sent_at FROM notifications n JOIN users u ON u.id = n.user_id WHERE n.status = 'sent'")]
    backups_on = {r["email"] for r in conn.execute(
        "SELECT u.email FROM admin_backup_settings b JOIN users u ON u.id = b.user_id WHERE b.enabled = 1")}
    return {"users": users, "films": films, "holds": holds, "ratings": ratings, "sent": sent, "backups_on": backups_on,
            "pool": {i for i, f in films.items() if f["in_pool"]}}


def _counts(state: dict) -> dict:
    return {"people": len(state["users"]), "films": len(state["films"]), "assignments": len(state["holds"]),
            "ratings": len(state["ratings"]), "pool": len(state["pool"])}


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


def compare(before: dict, after: dict, exported_at: Optional[str], kept_email: Optional[str]) -> tuple[dict, dict]:
    """Returns (report for the admin, notes by email for the people who should be emailed).

    `kept_email`: the admin who ran the restore, if their login survived (they are not told to sign in again).
    A rating that is gone is only something to redo for a person who still holds the film and can still rate it
    (a reviewing copy can't be redone once the judges' pool exists)."""
    users_after = after["users"]
    locked_after = bool(after["pool"])
    pool = pool_change(before["pool"], after["pool"])
    notes = {e: {"exported_at": exported_at, "signed_out": e != kept_email, "lost": [], "changed": [], "pool": [], "backup_off": False}
             for e, u in users_after.items() if u["roles"]}
    lost_people: dict[str, list] = {}
    changed_people: dict[str, list] = {}
    missing: dict[str, int] = {}
    locked_lost = films_gone = 0
    for key, was in sorted(before["ratings"].items()):
        email, ident, rnd = key
        if email not in users_after:
            missing[email] = missing.get(email, 0) + 1
            continue
        if ident not in after["films"]:
            films_gone += 1
            continue
        title = after["films"][ident]["title"]
        now = after["ratings"].get(key)
        if now is None:
            if key not in after["holds"]:
                continue                                     # not theirs to rate any more: nothing for them to redo
            if rnd == "reviewers" and locked_after:
                locked_lost += 1                             # can't be redone: reviewing is closed
                continue
            item = {"identifier": ident, "title": title, "round": rnd}
            lost_people.setdefault(email, []).append(item)
            if email in notes:
                notes[email]["lost"].append(item)
        elif not _same_rating(was, now):
            item = {"identifier": ident, "title": title, "round": rnd, "before": was["total"], "after": now["total"],
                    "comment_changed": was["comment"] != now["comment"]}
            changed_people.setdefault(email, []).append(item)
            if email in notes:
                notes[email]["changed"].append(item)
    ratings_back = sum(1 for k in after["ratings"] if k not in before["ratings"])

    for email, n in notes.items():
        roles = users_after[email]["roles"]
        if "judge" in roles and pool in ("gone", "changed", "new"):
            n["pool"].append(f"judges_{pool}")
        if "reviewer" in roles and pool == "gone":
            n["pool"].append("reviewing_reopened")
        if "reviewer" in roles and pool == "new":
            n["pool"].append("reviewing_closed")
        if "admin" in roles and email in before["backups_on"]:
            n["backup_off"] = True
    backup_off = sorted(e for e, n in notes.items() if n["backup_off"])

    def has_news(n: dict) -> bool:
        return bool(n["lost"] or n["changed"] or n["pool"] or n["backup_off"])

    # the admin who ran it knows it happened and is still signed in: only write to them if there is news
    notify = {e: n for e, n in notes.items() if n["signed_out"] or has_news(n)}
    report = {
        "exported_at": exported_at,
        "counts": {"before": _counts(before), "after": _counts(after)},
        "need_new_link": sum(1 for n in notes.values() if n["signed_out"]),
        "lost": [{"email": e, "films": f} for e, f in sorted(lost_people.items())],
        "changed": [{"email": e, "films": f} for e, f in sorted(changed_people.items())],
        "locked_lost": locked_lost,
        "films_gone": films_gone,
        "ratings_back": ratings_back,
        "missing_people": [{"email": e, "ratings": n} for e, n in sorted(missing.items())],
        "pool": pool,
        "backup_off": backup_off,
    }
    report["message"] = admin_message(report)
    return report, notify


_POOL_LINE = {
    "gone": "The judges' pool is no longer in place, so reviewing is open again until the pool is chosen once more.",
    "new": "The judges' pool is now in place, so reviewing is closed.",
    "changed": "The judges' pool is different from before.",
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

def sent_to_keep(before: dict, after: dict, still_true) -> list[tuple[str, str, Optional[str]]]:
    """The automatic emails that were sent before the restore and still describe the restored data, as
    (kind, email, sent_at). `still_true(kind, user_id)` says whether the restored data still has what the email
    announced for that person (films held, pool held, everything reviewed, ...). Anything else is left out so it can
    be sent again."""
    keep = []
    for kind, email, sent_at in before["sent"]:
        u = after["users"].get(email)
        if u and still_true(kind, u["id"]):
            keep.append((kind, email, sent_at))
    return keep

