"""Bring a backup made by an older schema up to the current layout as it is read, so any backup from schema 1 on can
be restored. Only the shape of the rows changes; nothing is lost.

Schema 10 (watch parties) moved the main contest's roles and finalists out of columns and into tables:
  users.is_reviewer / is_judge        -> memberships (party 1, role reviewer / judge)
  films.in_judges_pool / added_by_hand -> finalists   (party 1)
and gave assignments, ratings and settings a party (1: everything that existed was the main contest). The main contest
itself becomes the row of `parties` with id 1."""
from typing import Optional

MAIN_PARTY_ID = 1
FIRST_PARTY_SCHEMA = 10


def upgrade_tables(tables: dict, schema_version: int) -> dict:
    """The backup's `tables` in the current layout (a new dict; the argument is left alone). A backup already at the
    current schema is returned as it is."""
    if schema_version >= FIRST_PARTY_SCHEMA:
        return tables
    out = {name: ([dict(r) for r in rows] if isinstance(rows, list) else rows) for name, rows in tables.items()}

    users: Optional[list] = out.get("users")
    if users is not None:
        members = []
        for u in users:
            for role, column in (("reviewer", "is_reviewer"), ("judge", "is_judge")):
                if u.pop(column, 0):
                    members.append({"party_id": MAIN_PARTY_ID, "user_id": u["id"], "role": role})
        out["memberships"] = members

    films: Optional[list] = out.get("films")
    if films is not None:
        pool = []
        for f in films:
            in_pool = f.pop("in_judges_pool", 0)
            by_hand = f.pop("added_by_hand", 0)
            if in_pool:
                pool.append({"party_id": MAIN_PARTY_ID, "film_id": f["id"], "added_by_hand": 1 if by_hand else 0})
        out["finalists"] = pool

    for name in ("assignments", "ratings", "settings"):
        for row in out.get(name) or []:
            row.setdefault("party_id", MAIN_PARTY_ID)

    out["parties"] = [{"id": MAIN_PARTY_ID, "name": "Main contest", "status": "open", "member_cap": None}]
    return out
