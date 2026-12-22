"""Test helpers. Keep fixtures in conftest.py and reusable setup here.

Import style (IMPORTANT):
    from server.tests.helpers import make_user, seed_film, assign

There is no password login any more (people sign in with a magic link), so tests
create users directly and give their test client a server-side session.
"""
from server.categories import CATEGORY_KEYS


def make_user(app, email="u@example.com", roles=()):
    """Create a user holding `roles` and return (logged-in test client, user id)."""
    uid = app.repos["users"].create_user(email, list(roles))
    return login_as(app, uid), uid


def login_as(app, uid):
    """A new test client logged in as user `uid`."""
    c = app.test_client()
    with c.session_transaction() as s:
        s["user_id"] = uid
        s["sid"] = app.repos["sessions"].create(uid)
        s.permanent = True
    return c


def seed_film(app, ident="film1", title=None, **fields):
    """Insert a film and return its id."""
    cols = {"title": title or ident.title(), **fields}
    names = ", ".join(["ia_identifier", *cols])
    marks = ", ".join("?" * (len(cols) + 1))
    conn = app.db.connect()
    try:
        with conn:
            cur = conn.execute(f"INSERT INTO films ({names}) VALUES ({marks})", [ident, *cols.values()])
        return int(cur.lastrowid)
    finally:
        conn.close()


def assign(app, uid, film_id):
    app.repos["assignments"].add(uid, film_id)


def set_pool(app, identifiers, party_id=1, by_hand=()):
    """Make these films the finalists of a place (replacing any there)."""
    conn = app.db.connect()
    try:
        with conn:
            conn.execute("DELETE FROM finalists WHERE party_id = ?", (party_id,))
            for ident in identifiers:
                conn.execute("INSERT INTO finalists (party_id, film_id, added_by_hand) "
                             "SELECT ?, id, ? FROM films WHERE ia_identifier = ?", (party_id, 1 if ident in by_hand else 0, ident))
    finally:
        conn.close()


def pool_idents(app, party_id=1):
    """The identifiers of a place's finalists, sorted."""
    return sorted(r["ia_identifier"] for r in app.db.fetchall(
        "SELECT f.ia_identifier FROM finalists x JOIN films f ON f.id = x.film_id WHERE x.party_id = ?", (party_id,)))


def by_hand_idents(app, party_id=1):
    return sorted(r["ia_identifier"] for r in app.db.fetchall(
        "SELECT f.ia_identifier FROM finalists x JOIN films f ON f.id = x.film_id WHERE x.party_id = ? AND x.added_by_hand = 1",
        (party_id,)))


def make_party(app, name="Friday watch party", host_email="host@example.com", member_cap=100, host_roles=("host",)):
    """Create a watch party with one host; returns (party id, host's logged-in client, host's user id)."""
    pid = app.repos["parties"].create(name, None, member_cap)
    uid = app.repos["users"].get_by_email(host_email)
    uid = int(uid["id"]) if uid else app.repos["users"].create_user(host_email, [])
    app.repos["memberships"].add_roles(pid, uid, host_roles)
    return pid, login_as(app, uid), uid


def add_member(app, party_id, email, roles=("reviewer",)):
    """Give a person (created if needed) roles in a place; returns (logged-in client, user id)."""
    row = app.repos["users"].get_by_email(email)
    uid = int(row["id"]) if row else app.repos["users"].create_user(email, [])
    app.repos["memberships"].add_roles(party_id, uid, roles)
    return login_as(app, uid), uid


def old_backup(backup, schema_version=9):
    """A copy of a current backup in the layout an older schema (before watch parties, 9 or lower) made: roles and
    finalists in columns, no party tables, no party_id."""
    import copy
    b = copy.deepcopy(backup)
    t = b["tables"]
    members = t.pop("memberships", [])
    finalists = t.pop("finalists", [])
    t.pop("parties", None)
    for u in t.get("users", []):
        u.pop("last_party_id", None)
        u["is_reviewer"] = int(any(m["user_id"] == u["id"] and m["role"] == "reviewer" and m["party_id"] == 1 for m in members))
        u["is_judge"] = int(any(m["user_id"] == u["id"] and m["role"] == "judge" and m["party_id"] == 1 for m in members))
    pool = {f["film_id"]: f["added_by_hand"] for f in finalists if f["party_id"] == 1}
    for f in t.get("films", []):
        f["in_judges_pool"] = 1 if f["id"] in pool else 0
        if schema_version >= 8:
            f["added_by_hand"] = pool.get(f["id"], 0)
    for name in ("assignments", "ratings", "settings"):
        t[name] = [{k: v for k, v in r.items() if k != "party_id"} for r in t.get(name, []) if r.get("party_id", 1) == 1]
    b["schema_version"] = schema_version
    return b


def all_scores(n=7):
    return {k: n for k in CATEGORY_KEYS}
