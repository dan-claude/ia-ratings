"""The baseline schema (one clean version, no migration history) and the refusal to
start on a database made by the old app."""
import sqlite3

import pytest

from server.db import Database, LegacyDatabaseError, SCHEMA_VERSION
from server.tests.helpers import seed_film, make_user

EXPECTED_TABLES = {
    "schema_migrations", "users", "login_links", "user_sessions",
    "films", "assignments", "ratings", "rating_scores",
    "email_login_tokens", "notifications", "admin_backup_settings", "settings",
    "parties", "memberships", "finalists", "honorable_mentions", "audit_log",
}


def tables(db):
    return {r["name"] for r in db.fetchall("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def test_fresh_database_has_exactly_the_baseline_tables(tmp_path):
    db = Database(str(tmp_path / "n.db"))
    assert tables(db) == EXPECTED_TABLES
    assert db.fetchone("SELECT MAX(version) AS v FROM schema_migrations")["v"] == SCHEMA_VERSION == 13
    assert [r["version"] for r in db.fetchall("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]


def test_no_seed_data(tmp_path):
    db = Database(str(tmp_path / "n.db"))
    for t in EXPECTED_TABLES - {"schema_migrations", "parties"}:
        assert db.fetchone(f"SELECT COUNT(*) AS n FROM {t}")["n"] == 0
    # (the one row there is: the main contest, party 1)
    assert [tuple(r) for r in db.fetchall("SELECT id, name, status, member_cap FROM parties")] == [(1, "Main contest", "open", None)]


def test_reopening_is_a_no_op(tmp_path):
    path = str(tmp_path / "n.db")
    Database(path)
    db = Database(path)
    assert tables(db) == EXPECTED_TABLES
    assert db.fetchone("SELECT COUNT(*) AS n FROM schema_migrations")["n"] == 13


def test_users_have_the_three_independent_role_flags(tmp_path):
    db = Database(str(tmp_path / "n.db"))
    cols = {r["name"] for r in db.fetchall("PRAGMA table_info(users)")}
    assert {"email", "password_hash", "is_admin", "last_party_id", "created_at"} <= cols
    assert not cols & {"ia_username", "github_id", "github_username", "is_reviewer", "is_judge"}   # (roles are memberships now)
    m = {r["name"] for r in db.fetchall("PRAGMA table_info(memberships)")}
    assert m == {"party_id", "user_id", "role", "created_at"}


def test_films_have_the_spreadsheet_fields_and_no_collection(tmp_path):
    db = Database(str(tmp_path / "n.db"))
    cols = {r["name"] for r in db.fetchall("PRAGMA table_info(films)")}
    assert {"ia_identifier", "title", "creator", "description", "public_domain_works", "ai_disclosure"} <= cols
    assert not cols & {"collection", "mediatype", "metadata_json", "in_judges_pool", "added_by_hand"}   # (finalists are a table now)


# ---- the old app's databases are refused ---------------------------------------------------

def make_old_database(path, version=9, with_criteria=True):
    conn = sqlite3.connect(path)
    conn.executescript("""
      CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT (datetime('now')));
      CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0, is_judge INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT (datetime('now')));
      CREATE TABLE films (id INTEGER PRIMARY KEY AUTOINCREMENT, ia_identifier TEXT NOT NULL, collection TEXT NOT NULL);
    """)
    if with_criteria:
        conn.execute("CREATE TABLE criteria (id INTEGER PRIMARY KEY, key TEXT)")
    for v in range(1, version + 1):
        conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (v,))
    conn.commit()
    conn.close()


@pytest.mark.parametrize("kwargs", [
    {"version": 9, "with_criteria": True},    # a production database
    {"version": 9, "with_criteria": False},   # old users layout, old version number
    {"version": 1, "with_criteria": True},    # very old
    {"version": 1, "with_criteria": False},   # looks like version 1 but users has no is_reviewer
])
def test_old_database_is_refused_with_a_clear_message(tmp_path, kwargs):
    path = str(tmp_path / "old.db")
    make_old_database(path, **kwargs)
    with pytest.raises(LegacyDatabaseError) as exc:
        Database(path)
    msg = str(exc.value)
    assert "delete the file" in msg and path in msg
    # and it was left untouched
    conn = sqlite3.connect(path)
    assert "login_links" not in {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    conn.close()


def test_a_database_with_unrelated_tables_is_refused(tmp_path):
    path = str(tmp_path / "other.db")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE something_else (x)")
    conn.commit(); conn.close()
    with pytest.raises(LegacyDatabaseError):
        Database(path)


def test_a_newer_schema_version_is_refused(tmp_path):
    path = str(tmp_path / "n.db")
    db = Database(path)
    conn = db.connect()
    conn.execute("INSERT INTO schema_migrations (version) VALUES (14)")      # written by newer code
    conn.commit(); conn.close()
    with pytest.raises(LegacyDatabaseError):
        Database(path)


def test_a_version_1_database_is_upgraded_in_place_keeping_its_data(tmp_path):
    """Production databases were created at version 1; the new table is added without touching data."""
    from server.db import _SCHEMA, _split_statements
    path = str(tmp_path / "v1.db")
    conn = sqlite3.connect(path)
    for stmt in _split_statements(_SCHEMA):
        conn.execute(stmt)
    conn.execute("INSERT INTO schema_migrations (version) VALUES (1)")
    conn.execute("INSERT INTO users (email, is_admin) VALUES ('keep@example.com', 1)")
    conn.commit(); conn.close()
    db = Database(path)
    assert tables(db) == EXPECTED_TABLES
    assert db.fetchone("SELECT email FROM users")["email"] == "keep@example.com"
    assert db.fetchone("SELECT MAX(version) AS v FROM schema_migrations")["v"] == 13
    Database(path)                                         # and a second start changes nothing
    assert db.fetchone("SELECT COUNT(*) AS n FROM schema_migrations")["n"] == 13


def test_the_app_refuses_to_start_on_an_old_database(monkeypatch, tmp_path):
    import importlib
    path = str(tmp_path / "old.db")
    make_old_database(path)
    monkeypatch.setenv("DB_PATH", path)
    monkeypatch.setenv("SESSION_SECRET", "s")
    import server.app as m
    importlib.reload(m)
    with pytest.raises(LegacyDatabaseError):
        m.create_app()
    # the dev entrypoint turns it into a plain exit message
    monkeypatch.setattr(m, "_pick_available_port", lambda h, p: p)
    with pytest.raises(SystemExit, match="delete the file"):
        m.main([])


# ---- constraints ---------------------------------------------------------------------------

def test_constraints_reject_bad_rows(app):
    _, uid = make_user(app, "a@example.com")
    fid = seed_film(app, "f1")
    conn = app.db.connect()
    conn.execute("INSERT INTO ratings (party_id, user_id, film_id) VALUES (1, ?, ?)", (uid, fid))
    bad = [
        "INSERT INTO rating_scores (rating_id, category, score) VALUES (1, 'appeal', 0)",
        "INSERT INTO rating_scores (rating_id, category, score) VALUES (1, 'appeal', 11)",
        f"INSERT INTO ratings (party_id, user_id, film_id) VALUES (1, {uid}, {fid})",                    # one per person per film per place
        f"INSERT INTO ratings (party_id, user_id, film_id, comment) VALUES (1, {uid}, {fid + 1}, '{'x' * 1001}')",   # too long (and no such film)
        f"INSERT INTO assignments (party_id, user_id, film_id, status) VALUES (1, {uid}, {fid}, 'done')",
        "INSERT INTO films (ia_identifier) VALUES ('f1')",                                                 # unique identifier
        f"INSERT INTO assignments (party_id, user_id, film_id, round) VALUES (1, {uid}, {fid}, 'finals')",
        "INSERT INTO users (email, is_admin) VALUES ('z@example.com', 2)",
        "INSERT INTO assignments (party_id, user_id, film_id) VALUES (1, 999, 1)",                          # foreign key
        f"INSERT INTO assignments (party_id, user_id, film_id) VALUES (99, {uid}, {fid})",                  # no such place
        f"INSERT INTO memberships (party_id, user_id, role) VALUES (1, {uid}, 'owner')",                    # not a role
    ]
    for sql in bad:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql)
    conn.close()


def test_one_active_login_link_per_user(app):
    _, uid = make_user(app, "a@example.com")
    conn = app.db.connect()
    conn.execute("INSERT INTO login_links (token_hash, user_id, expires_at) VALUES ('a', ?, '2999-01-01')", (uid,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO login_links (token_hash, user_id, expires_at) VALUES ('b', ?, '2999-01-01')", (uid,))
    conn.execute("UPDATE login_links SET revoked_at = datetime('now')")
    conn.execute("INSERT INTO login_links (token_hash, user_id, expires_at) VALUES ('b', ?, '2999-01-01')", (uid,))
    conn.close()


# ---- LEGACY_DB=move-aside --------------------------------------------------------------

def app_with(tmp_path, monkeypatch, legacy_db=None):
    import importlib
    monkeypatch.setenv("DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("SESSION_SECRET", "s")
    if legacy_db is None:
        monkeypatch.delenv("LEGACY_DB", raising=False)
    else:
        monkeypatch.setenv("LEGACY_DB", legacy_db)
    import server.app as m
    importlib.reload(m)
    return m


def moved_files(tmp_path):
    return sorted(p.name for p in tmp_path.iterdir() if ".legacy-" in p.name)


def test_move_aside_keeps_the_old_data_and_starts_fresh(tmp_path, monkeypatch):
    path = str(tmp_path / "app.db")
    make_old_database(path)
    conn = sqlite3.connect(path); conn.execute("INSERT INTO criteria (key) VALUES ('keepme')"); conn.commit(); conn.close()
    m = app_with(tmp_path, monkeypatch, "move-aside")
    app = m.create_app()
    assert Database(path).fetchone("SELECT COUNT(*) AS n FROM users")["n"] == 0        # fresh, new-style
    assert tables(app.db) == EXPECTED_TABLES
    (old,) = moved_files(tmp_path)
    kept = sqlite3.connect(str(tmp_path / old))
    assert kept.execute("SELECT key FROM criteria").fetchone()[0] == "keepme"            # nothing was deleted
    kept.close()


def test_move_legacy_aside_moves_the_wal_and_shm_files_too(tmp_path):
    from server.db import move_legacy_aside
    path = tmp_path / "app.db"
    make_old_database(str(path))
    (tmp_path / "app.db-wal").write_bytes(b"wal"); (tmp_path / "app.db-shm").write_bytes(b"shm")
    target = move_legacy_aside(str(path))
    assert not path.exists() and not (tmp_path / "app.db-wal").exists() and not (tmp_path / "app.db-shm").exists()
    assert (tmp_path / "app.db-wal").name not in moved_files(tmp_path)
    assert open(target + "-wal", "rb").read() == b"wal" and open(target + "-shm", "rb").read() == b"shm"


def test_a_leftover_setting_does_nothing_once_the_database_is_new(tmp_path, monkeypatch):
    path = str(tmp_path / "app.db")
    make_old_database(path)
    m = app_with(tmp_path, monkeypatch, "move-aside")
    app = m.create_app()
    uid = app.repos["users"].create_user("a@example.com", ["admin"])
    for _ in range(3):                                    # every later deploy or restart
        app = m.create_app()
    assert app.repos["users"].get_by_id(uid)["email"] == "a@example.com"                 # data intact
    assert len(moved_files(tmp_path)) == 1                                              # nothing moved again


def test_without_the_setting_or_with_another_value_the_old_file_is_refused_and_left_alone(tmp_path, monkeypatch):
    path = str(tmp_path / "app.db")
    make_old_database(path)
    for value in (None, "", "delete", "yes", "1"):
        m = app_with(tmp_path, monkeypatch, value)
        with pytest.raises(LegacyDatabaseError):
            m.create_app()
    assert moved_files(tmp_path) == [] and (tmp_path / "app.db").exists()


def test_move_aside_on_a_missing_or_new_database_changes_nothing(tmp_path, monkeypatch):
    m = app_with(tmp_path, monkeypatch, "move-aside")
    m.create_app()                                        # no file yet: created fresh
    m.create_app()
    assert moved_files(tmp_path) == []


def test_two_moves_in_the_same_second_do_not_collide(tmp_path):
    from server.db import move_legacy_aside
    a = str(tmp_path / "a.db")
    for _ in range(2):
        make_old_database(a)
        move_legacy_aside(a)
    assert len(moved_files(tmp_path)) == 2


def test_schema_13_is_added_to_a_schema_12_database_and_keeps_every_row(tmp_path):
    """Schema 13 rebuilds `memberships` (to allow the participant role) and adds columns; nothing existing changes."""
    from server.db import _MIGRATIONS, _SCHEMA, _split_statements
    path = str(tmp_path / "v12.db")
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = OFF")
    for stmt in _split_statements(_SCHEMA):
        conn.execute(stmt)
    conn.execute("INSERT INTO schema_migrations (version) VALUES (1)")
    for version in range(2, 13):
        step = _MIGRATIONS[version]
        if callable(step):
            step(conn)
        else:
            for stmt in _split_statements(step):
                conn.execute(stmt)
        conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (version,))
    conn.executescript("""
      INSERT INTO users (id, email, is_admin) VALUES (1, 'a@x.org', 1), (2, 'r@x.org', 0), (3, 'h@x.org', 0);
      INSERT INTO parties (id, name) VALUES (2, 'Friday');
      INSERT INTO memberships (party_id, user_id, role) VALUES (1, 2, 'reviewer'), (2, 2, 'judge'), (2, 3, 'host');
      INSERT INTO films (id, ia_identifier, title, updated_at) VALUES (1, 'f1', 'Film 1', '2026-11-10 10:00:00');
      INSERT INTO email_login_tokens (token_hash, user_id, expires_at) VALUES ('h', 2, '2999-01-01 00:00:00');
    """)
    before = [tuple(r) for r in conn.execute("SELECT party_id, user_id, role, created_at FROM memberships ORDER BY 1, 2, 3")]
    conn.commit(); conn.close()
    db = Database(path)
    assert db.fetchone("SELECT MAX(version) AS v FROM schema_migrations")["v"] == 13
    assert [tuple(r) for r in db.fetchall("SELECT party_id, user_id, role, created_at FROM memberships ORDER BY 1, 2, 3")] == before
    assert db.fetchall("PRAGMA foreign_key_check") == []
    film = db.fetchone("SELECT archive_status, archive_checked_at FROM films")
    assert (film["archive_status"], film["archive_checked_at"]) == (None, None)
    token = db.fetchone("SELECT reusable, use_count, last_used_at FROM email_login_tokens")
    assert (token["reusable"], token["use_count"], token["last_used_at"]) == (0, 0, None)
    assert db.fetchone("SELECT archived_at FROM users WHERE id = 2")["archived_at"] is None
    with db.connect() as c:                                                        # the new role is allowed, an unknown one is not
        c.execute("INSERT INTO memberships (party_id, user_id, role) VALUES (2, 1, 'participant')")
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("INSERT INTO memberships (party_id, user_id, role) VALUES (2, 1, 'wizard')")
    assert "idx_memberships_user" in {r["name"] for r in db.fetchall("SELECT name FROM sqlite_master WHERE type = 'index'")}
