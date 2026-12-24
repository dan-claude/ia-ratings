"""Schema 10 (watch parties): a populated schema-9 database is upgraded in place and nothing visible changes.

Production holds real data and every push to `main` upgrades it at startup, so this test builds a database the way
schema 9 left it (the baseline plus migrations 2 to 9, filled with every kind of row the app makes) and checks what
the migration did to each of them."""
import sqlite3

import pytest

from server.db import Database, _MIGRATIONS, _SCHEMA, _split_statements


def make_v9_database(path):
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = OFF")
    for stmt in _split_statements(_SCHEMA):
        conn.execute(stmt)
    conn.execute("INSERT INTO schema_migrations (version) VALUES (1)")
    for version in range(2, 10):
        for stmt in _split_statements(_MIGRATIONS[version]):
            conn.execute(stmt)
        conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (version,))
    conn.executescript("""
      INSERT INTO users (id, email, is_admin, is_reviewer, is_judge, created_at) VALUES
        (1, 'admin@x.org', 1, 0, 0, '2026-11-01 10:00:00'), (2, 'rev@x.org', 0, 1, 0, '2026-11-02 10:00:00'),
        (3, 'both@x.org', 0, 1, 1, '2026-11-03 10:00:00'), (4, 'judge@x.org', 0, 0, 1, '2026-11-04 10:00:00'),
        (5, 'nobody@x.org', 0, 0, 0, '2026-11-05 10:00:00'), (6, 'adminrev@x.org', 1, 1, 0, '2026-11-06 10:00:00');
      INSERT INTO films (id, ia_identifier, title, creator, in_judges_pool, added_by_hand, duration_seconds, updated_at) VALUES
        (1, 'f1', 'Film 1', 'A', 1, 0, 100, '2026-11-10 10:00:00'), (2, 'f2', 'Film 2', 'B', 1, 1, NULL, '2026-11-10 10:00:00'),
        (3, 'f3', 'Film 3', 'C', 0, 0, 3600, '2026-11-10 10:00:00');
      INSERT INTO assignments (user_id, film_id, round, status, assigned_at, seen_at, rated_at) VALUES
        (2, 1, 'reviewers', 'rated', '2026-12-01 10:00:00', '2026-12-01 10:05:00', '2026-12-01 10:10:00'),
        (3, 1, 'reviewers', 'rated', '2026-12-01 10:00:00', '2026-12-01 10:05:00', '2026-12-01 10:11:00'),
        (3, 2, 'reviewers', 'assigned', '2026-12-01 10:00:00', NULL, NULL),
        (3, 1, 'judges', 'assigned', '2026-12-02 10:00:00', NULL, NULL),
        (4, 1, 'judges', 'seen', '2026-12-02 10:00:00', '2026-12-02 11:00:00', NULL),
        (4, 2, 'judges', 'rated', '2026-12-02 10:00:00', '2026-12-02 11:00:00', '2026-12-02 11:30:00');
      INSERT INTO ratings (id, user_id, film_id, round, comment, created_at, updated_at) VALUES
        (1, 2, 1, 'reviewers', 'nice', '2026-12-01 10:10:00', '2026-12-01 10:10:00'),
        (4, 3, 1, 'reviewers', 'ok', '2026-12-01 10:11:00', '2026-12-03 09:00:00'),
        (9, 4, 2, 'judges', '', '2026-12-02 11:30:00', '2026-12-02 11:30:00'),
        (10, 3, 3, 'reviewers', 'to delete', '2026-12-01 10:12:00', '2026-12-01 10:12:00');
      INSERT INTO rating_scores (rating_id, category, score) VALUES
        (1, 'aesthetic', 5), (1, 'sound', 6), (1, 'appeal', 7), (4, 'aesthetic', 1), (4, 'sound', 2), (4, 'appeal', 3),
        (9, 'aesthetic', 9), (9, 'sound', 9), (9, 'appeal', 9), (10, 'aesthetic', 4), (10, 'sound', 4), (10, 'appeal', 4);
      DELETE FROM rating_scores WHERE rating_id = 10;
      DELETE FROM ratings WHERE id = 10;                                           -- (so the counter is above the highest id)
      INSERT INTO settings (key, value) VALUES ('finalist_count', '7'), ('watch_time_enabled', 'false');
      INSERT INTO notifications (id, kind, user_id, status, error, created_at, sent_at, payload) VALUES
        (1, 'reviewers_ready', 2, 'sent', NULL, '2026-12-01 12:00:00', '2026-12-01 12:00:05', NULL),
        (2, 'reviewers_ready', 3, 'failed', 'Resend refused', '2026-12-01 12:00:00', NULL, NULL),
        (5, 'restored', 4, 'waiting', NULL, '2026-12-05 12:00:00', NULL, '{"lost": []}');
    """)
    conn.commit()
    conn.close()


def rows(db, sql):
    return [tuple(r) for r in db.fetchall(sql)]


@pytest.fixture()
def upgraded(tmp_path):
    path = str(tmp_path / "v9.db")
    make_v9_database(path)
    return Database(path), path


def test_the_database_is_upgraded_to_schema_10(upgraded):
    db, _ = upgraded
    assert [r["version"] for r in db.fetchall("SELECT version FROM schema_migrations ORDER BY version")] == list(range(1, 13))
    assert rows(db, "PRAGMA foreign_key_check") == []


def test_the_main_contest_is_party_1(upgraded):
    db, _ = upgraded
    assert rows(db, "SELECT id, name, status, member_cap FROM parties") == [(1, "Main contest", "open", None)]


def test_role_flags_became_memberships_of_the_main_contest(upgraded):
    db, _ = upgraded
    assert rows(db, "SELECT party_id, user_id, role FROM memberships ORDER BY user_id, role") == [
        (1, 2, "reviewer"), (1, 3, "judge"), (1, 3, "reviewer"), (1, 4, "judge"), (1, 6, "reviewer")]
    users = rows(db, "SELECT id, email, is_admin, last_party_id, created_at FROM users ORDER BY id")
    assert users == [(1, "admin@x.org", 1, None, "2026-11-01 10:00:00"), (2, "rev@x.org", 0, None, "2026-11-02 10:00:00"),
                     (3, "both@x.org", 0, None, "2026-11-03 10:00:00"), (4, "judge@x.org", 0, None, "2026-11-04 10:00:00"),
                     (5, "nobody@x.org", 0, None, "2026-11-05 10:00:00"), (6, "adminrev@x.org", 1, None, "2026-11-06 10:00:00")]


def test_the_pool_flags_became_the_main_contests_finalists(upgraded):
    db, _ = upgraded
    assert rows(db, "SELECT party_id, film_id, added_by_hand FROM finalists ORDER BY film_id") == [(1, 1, 0), (1, 2, 1)]
    assert rows(db, "SELECT id, ia_identifier, title, creator, duration_seconds, updated_at FROM films ORDER BY id") == [
        (1, "f1", "Film 1", "A", 100, "2026-11-10 10:00:00"), (2, "f2", "Film 2", "B", None, "2026-11-10 10:00:00"),
        (3, "f3", "Film 3", "C", 3600, "2026-11-10 10:00:00")]


def test_every_assignment_is_kept_in_party_1_with_its_dates(upgraded):
    db, _ = upgraded
    assert rows(db, "SELECT party_id, user_id, film_id, round, status, assigned_at, seen_at, rated_at FROM assignments "
                    "ORDER BY user_id, film_id, round") == [
        (1, 2, 1, "reviewers", "rated", "2026-12-01 10:00:00", "2026-12-01 10:05:00", "2026-12-01 10:10:00"),
        (1, 3, 1, "judges", "assigned", "2026-12-02 10:00:00", None, None),
        (1, 3, 1, "reviewers", "rated", "2026-12-01 10:00:00", "2026-12-01 10:05:00", "2026-12-01 10:11:00"),
        (1, 3, 2, "reviewers", "assigned", "2026-12-01 10:00:00", None, None),
        (1, 4, 1, "judges", "seen", "2026-12-02 10:00:00", "2026-12-02 11:00:00", None),
        (1, 4, 2, "judges", "rated", "2026-12-02 10:00:00", "2026-12-02 11:00:00", "2026-12-02 11:30:00")]


def test_ratings_keep_their_ids_scores_comments_and_dates(upgraded):
    db, path = upgraded
    assert rows(db, "SELECT id, party_id, user_id, film_id, round, comment, created_at, updated_at FROM ratings ORDER BY id") == [
        (1, 1, 2, 1, "reviewers", "nice", "2026-12-01 10:10:00", "2026-12-01 10:10:00"),
        (4, 1, 3, 1, "reviewers", "ok", "2026-12-01 10:11:00", "2026-12-03 09:00:00"),
        (9, 1, 4, 2, "judges", "", "2026-12-02 11:30:00", "2026-12-02 11:30:00")]
    assert rows(db, "SELECT rating_id, category, score FROM rating_scores ORDER BY rating_id, category") == [
        (1, "aesthetic", 5), (1, "appeal", 7), (1, "sound", 6), (4, "aesthetic", 1), (4, "appeal", 3), (4, "sound", 2),
        (9, "aesthetic", 9), (9, "appeal", 9), (9, "sound", 9)]
    conn = db.connect()                                  # the counter is where it was: an id that was used is not reused
    new = conn.execute("INSERT INTO ratings (party_id, user_id, film_id, round) VALUES (1, 2, 2, 'reviewers')").lastrowid
    conn.commit(); conn.close()
    assert new == 11


def test_settings_and_the_record_of_emails_are_kept_in_party_1(upgraded):
    db, _ = upgraded
    assert rows(db, "SELECT party_id, key, value FROM settings ORDER BY key") == [
        (1, "finalist_count", "7"), (1, "watch_time_enabled", "false")]
    assert rows(db, "SELECT id, party_id, kind, user_id, status, error, sent_at, payload FROM notifications ORDER BY id") == [
        (1, 1, "reviewers_ready", 2, "sent", None, "2026-12-01 12:00:05", None),
        (2, 1, "reviewers_ready", 3, "failed", "Resend refused", None, None),
        (5, 1, "restored", 4, "waiting", None, None, '{"lost": []}')]


def test_a_second_start_changes_nothing(upgraded):
    db, path = upgraded
    before = {t: rows(db, f"SELECT * FROM {t}") for t in ("parties", "memberships", "finalists", "assignments", "ratings",
                                                          "rating_scores", "settings", "notifications", "users", "films")}
    db2 = Database(path)
    assert {t: rows(db2, f"SELECT * FROM {t}") for t in before} == before
    assert db2.fetchone("SELECT COUNT(*) AS n FROM schema_migrations")["n"] == 12


def test_the_app_runs_on_the_upgraded_database(upgraded, monkeypatch):
    """The ratings, finalists and roles the migration moved are read back by the real services."""
    import importlib
    _, path = upgraded
    monkeypatch.setenv("DB_PATH", path)
    monkeypatch.setenv("SESSION_SECRET", "s")
    import server.app as m
    importlib.reload(m)
    app = m.create_app()
    from server.tests.helpers import login_as
    main = app.registry.main
    assert main.members.user_ids_with_role("reviewer") == [2, 3, 6] and main.members.user_ids_with_role("judge") == [3, 4]
    ranked = {r["identifier"]: r for r in main.ranking.rankings()}
    assert ranked["f1"]["reviews"] == 2 and ranked["f1"]["total"] == 24 and ranked["f1"]["in_judges_pool"]
    assert ranked["f2"]["added_by_hand"] and not ranked["f3"]["in_judges_pool"]
    judge = login_as(app, 4)
    assert [(f["identifier"], f["round"], f["status"]) for f in judge.get("/api/me/films").get_json()["films"]] == [
        ("f1", "judges", "seen"), ("f2", "judges", "rated")]
    assert judge.get("/api/films/f2?round=judges").get_json()["rating"]["scores"] == {"aesthetic": 9, "sound": 9, "appeal": 9}
    me = login_as(app, 3).get("/api/me").get_json()
    assert me["roles"] == ["reviewer", "judge"] and [p["party_id"] for p in me["places"]] == [1]


def test_a_dangling_row_that_was_there_before_does_not_stop_the_upgrade(tmp_path):
    path = str(tmp_path / "v9.db")
    make_v9_database(path)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("INSERT INTO rating_scores (rating_id, category, score) VALUES (999, 'appeal', 5)")      # points nowhere
    conn.commit(); conn.close()
    db = Database(path)
    assert db.fetchone("SELECT MAX(version) AS v FROM schema_migrations")["v"] == 12
    assert db.fetchone("SELECT COUNT(*) AS n FROM rating_scores WHERE rating_id = 999")["n"] == 1


def test_a_database_that_would_be_left_with_broken_references_is_not_changed(tmp_path):
    """The whole migration is one transaction: if it would leave rows pointing at nothing it is rolled back."""
    path = str(tmp_path / "v9.db")
    make_v9_database(path)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = OFF")
    # a rating by a person who doesn't exist cannot be made to point anywhere by the migration, but it was dangling
    # before too, so it is allowed; an assignment whose film is deleted *during* the migration would not be.
    conn.commit(); conn.close()
    import server.db as dbmod
    original = dbmod._MIGRATION_10_REBUILDS
    broken = [(t, c, copy.replace("SELECT 1,", "SELECT 99,") if t == "assignments" else copy, i) for t, c, copy, i in original]
    dbmod._MIGRATION_10_REBUILDS = broken
    try:
        with pytest.raises(RuntimeError, match="aborted"):
            Database(path)
    finally:
        dbmod._MIGRATION_10_REBUILDS = original
    check = sqlite3.connect(path)
    assert check.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 9      # untouched
    assert check.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == 6
    check.close()


# ---- the rehearsal tool: the same check, on a backup of real data -------------------------------------------------

def _load_rehearsal_tool():
    import importlib.util
    path = __import__("pathlib").Path(__file__).resolve().parents[2] / "tools" / "rehearse_migration.py"
    spec = importlib.util.spec_from_file_location("rehearse_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _v9_backup_file(tmp_path):
    import json
    path = str(tmp_path / "v9.db")
    make_v9_database(path)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    tables = {t: [dict(r) for r in conn.execute(f"SELECT * FROM {t}")]
              for t in ("users", "films", "assignments", "ratings", "rating_scores", "settings")}
    conn.close()
    out = tmp_path / "backup.json"
    out.write_text(json.dumps({"app": "ia_ratings", "format_version": 2, "schema_version": 9,
                               "exported_at": "2026-12-20T10:00:00Z", "tables": tables}))
    return str(out)


def test_the_rehearsal_tool_passes_on_a_good_backup_and_says_so(tmp_path, capsys, monkeypatch):
    for name in ("DB_PATH", "SESSION_SECRET"):
        monkeypatch.delenv(name, raising=False)
    tool = _load_rehearsal_tool()
    assert tool.main(["rehearse", _v9_backup_file(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "OK: the migration changed nothing visible" in out and "ratings 3" in out


def test_the_rehearsal_tool_fails_loudly_when_the_migration_changes_something(tmp_path, capsys, monkeypatch):
    import server.db as dbmod
    for name in ("DB_PATH", "SESSION_SECRET"):
        monkeypatch.delenv(name, raising=False)
    tool = _load_rehearsal_tool()
    original = dbmod._MIGRATION_10_REBUILDS
    # a migration that drops each rating's comment must be caught
    changed = [(t, c, copy.replace("comment, created_at, updated_at FROM ratings", "'', created_at, updated_at FROM ratings") if t == "ratings" else copy, i)
               for t, c, copy, i in original]
    monkeypatch.setattr(dbmod, "_MIGRATION_10_REBUILDS", changed)
    assert tool.main(["rehearse", _v9_backup_file(tmp_path)]) == 1
    assert "THE MIGRATION CHANGED SOMETHING" in capsys.readouterr().out
    assert dbmod._MIGRATION_10_REBUILDS is changed


def test_the_rehearsal_tool_refuses_a_backup_that_isnt_schema_9(tmp_path):
    import json
    tool = _load_rehearsal_tool()
    bad = tmp_path / "b.json"
    bad.write_text(json.dumps({"app": "ia_ratings", "format_version": 2, "schema_version": 10, "tables": {}}))
    with pytest.raises(SystemExit, match="schema 10"):
        tool.main(["rehearse", str(bad)])
