"""Separate ratings per round (schema version 3): a person who is both a reviewer and a judge rates a
pool film twice, once in each round, and the two are never added together."""
import csv
import io
import json
import sqlite3

import pytest

from server.db import _MIGRATION_2, _SCHEMA, Database, _split_statements
from server.tests.helpers import all_scores, login_as, make_user, seed_film


# ---- the migration (version 2 -> 3) --------------------------------------------------------

def make_v2_database(path):
    """A database exactly as version 2 of the app left it, with data in every table that changes."""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    for stmt in _split_statements(_SCHEMA):
        conn.execute(stmt)
    conn.execute("INSERT INTO schema_migrations (version) VALUES (1)")
    for stmt in _split_statements(_MIGRATION_2):
        conn.execute(stmt)
    conn.execute("INSERT INTO schema_migrations (version) VALUES (2)")
    conn.execute("INSERT INTO users (id, email, is_reviewer) VALUES (1, 'rev@example.com', 1)")
    conn.execute("INSERT INTO users (id, email, is_reviewer, is_judge) VALUES (2, 'both@example.com', 1, 1)")
    conn.execute("INSERT INTO users (id, email, is_judge) VALUES (3, 'judge@example.com', 1)")
    conn.execute("INSERT INTO films (id, ia_identifier, title, in_judges_pool) VALUES (1, 'f1', 'Film 1', 0)")
    conn.execute("INSERT INTO films (id, ia_identifier, title, in_judges_pool) VALUES (2, 'f2', 'Film 2', 1)")
    for uid, fid, rnd, status in [(1, 1, "reviewers", "rated"), (1, 2, "reviewers", "rated"),
                                  (2, 2, "reviewers", "rated"),      # a judge who reviewed a pool film (the old rule)
                                  (3, 2, "judges", "rated"), (2, 1, "reviewers", "seen")]:
        conn.execute("INSERT INTO assignments (user_id, film_id, round, status, assigned_at, seen_at, rated_at) "
                     "VALUES (?, ?, ?, ?, '2026-12-01 10:00:00', '2026-12-01 10:05:00', ?)",
                     (uid, fid, rnd, status, "2026-12-01 10:10:00" if status == "rated" else None))
    # Rating ids with gaps; the last one has no assignment at all.
    for rid, uid, fid, comment in [(1, 1, 1, "first"), (2, 1, 2, ""), (5, 2, 2, "kept as is"), (7, 3, 2, "judging"),
                                   (9, 3, 1, "orphan")]:
        conn.execute("INSERT INTO ratings (id, user_id, film_id, comment, created_at) VALUES (?, ?, ?, ?, '2026-12-01 10:10:00')",
                     (rid, uid, fid, comment))
        for cat, score in (("aesthetic", rid), ("sound", 5), ("appeal", 10)):
            conn.execute("INSERT INTO rating_scores (rating_id, category, score) VALUES (?, ?, ?)", (rid, cat, min(score, 10)))
    conn.commit()
    conn.close()


def test_a_populated_version_2_database_is_upgraded_in_place_and_nothing_is_lost(tmp_path):
    path = str(tmp_path / "v2.db")
    make_v2_database(path)
    db = Database(path)
    assert [r["version"] for r in db.fetchall("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]

    # assignments: every row, every date and status
    rows = db.fetchall("SELECT user_id, film_id, round, status, assigned_at, seen_at, rated_at FROM assignments ORDER BY user_id, film_id")
    assert [(r["user_id"], r["film_id"], r["round"], r["status"]) for r in rows] == [
        (1, 1, "reviewers", "rated"), (1, 2, "reviewers", "rated"), (2, 1, "reviewers", "seen"),
        (2, 2, "reviewers", "rated"), (3, 2, "judges", "rated")]
    assert (rows[0]["assigned_at"], rows[0]["seen_at"], rows[0]["rated_at"]) == ("2026-12-01 10:00:00", "2026-12-01 10:05:00", "2026-12-01 10:10:00")
    assert rows[2]["rated_at"] is None

    # ratings: same ids, comments and scores; the round comes from the person's assignment
    ratings = {r["id"]: r for r in db.fetchall("SELECT * FROM ratings")}
    assert {i: (r["user_id"], r["film_id"], r["round"], r["comment"]) for i, r in ratings.items()} == {
        1: (1, 1, "reviewers", "first"), 2: (1, 2, "reviewers", ""), 5: (2, 2, "reviewers", "kept as is"),
        7: (3, 2, "judges", "judging"), 9: (3, 1, "reviewers", "orphan")}      # no assignment -> reviewers
    assert all(r["updated_at"] == r["created_at"] == "2026-12-01 10:10:00" for r in ratings.values())
    scores = db.fetchall("SELECT rating_id, category, score FROM rating_scores ORDER BY rating_id, category")
    assert len(scores) == 15 and {(s["rating_id"], s["category"]): s["score"] for s in scores}[(5, "aesthetic")] == 5
    assert db.fetchall("PRAGMA foreign_key_check") == []                       # every score still points at its rating

    # the new keys: one per person per film per round
    conn = db.connect()
    conn.execute("INSERT INTO assignments (party_id, user_id, film_id, round) VALUES (1, 2, 2, 'judges')")      # a second copy: allowed
    conn.execute("INSERT INTO ratings (party_id, user_id, film_id, round) VALUES (1, 2, 2, 'judges')")           # and its own rating
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO assignments (party_id, user_id, film_id, round) VALUES (1, 2, 2, 'judges')")  # but not twice
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO ratings (party_id, user_id, film_id, round) VALUES (1, 2, 2, 'reviewers')")   # (rating 5 is that one)
    new_id = conn.execute("SELECT MAX(id) AS m FROM ratings").fetchone()["m"]
    conn.commit()
    conn.close()
    assert new_id > 9                                                            # ids keep counting up

    Database(path)                                                               # a second start changes nothing
    assert db.fetchone("SELECT COUNT(*) AS n FROM schema_migrations")["n"] == 13
    assert db.fetchone("SELECT COUNT(*) AS n FROM assignments")["n"] == 6


def test_a_row_that_was_already_dangling_does_not_stop_the_upgrade(tmp_path):
    path = str(tmp_path / "v2.db")
    make_v2_database(path)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("INSERT INTO rating_scores (rating_id, category, score) VALUES (999, 'appeal', 5)")   # points nowhere
    conn.commit(); conn.close()
    db = Database(path)                                                          # still boots and upgrades
    assert db.fetchone("SELECT MAX(version) AS v FROM schema_migrations")["v"] == 13
    assert db.fetchone("SELECT COUNT(*) AS n FROM rating_scores WHERE rating_id = 999")["n"] == 1   # left as found


def test_the_migration_aborts_if_it_would_break_a_foreign_key():
    conn = sqlite3.connect(":memory:")
    conn.executescript("CREATE TABLE p (id INTEGER PRIMARY KEY); CREATE TABLE c (pid INTEGER REFERENCES p(id));"
                       "INSERT INTO c VALUES (7);")
    with pytest.raises(RuntimeError, match="aborted"):
        Database._check_foreign_keys(conn, already_broken=0)
    Database._check_foreign_keys(conn, already_broken=1)                         # that one was already there


# ---- one person, two rounds ----------------------------------------------------------------

def dual(app):
    """A reviewer-and-judge who has reviewed f1 (in the pool) and been given its judging copy, plus an admin."""
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    c, uid = make_user(app, "both@example.com", ["reviewer", "judge"])
    fid = seed_film(app, "f1", "Film 1")
    app.repos["assignments"].add(uid, fid, "reviewers")
    app.repos["assignments"].add(uid, fid, "judges")
    return admin, c, uid, fid


def test_the_two_copies_are_listed_and_opened_separately(app):
    _, c, uid, fid = dual(app)
    rows = c.get("/api/me/films").get_json()["films"]
    assert [(f["identifier"], f["round"], f["status"]) for f in rows] == [("f1", "reviewers", "assigned"), ("f1", "judges", "assigned")]
    plain = c.get("/api/films/f1").get_json()
    assert (plain["round"], plain["status"]) == ("reviewers", "seen")            # no round = the reviewing copy
    judging = c.get("/api/films/f1?round=judges").get_json()
    assert (judging["round"], judging["status"]) == ("judges", "seen")
    assert app.repos["assignments"].get(uid, fid, "reviewers")["status"] == "seen"
    assert app.repos["assignments"].get(uid, fid, "judges")["status"] == "seen"
    assert c.get("/api/films/f1?round=finals").status_code == 400


def test_a_round_you_do_not_hold_is_not_found_and_a_bad_round_is_refused(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    c, uid = make_user(app, "r@example.com", ["reviewer"])
    fid = seed_film(app, "f1")
    app.repos["assignments"].add(uid, fid, "reviewers")
    assert c.get("/api/films/f1?round=judges").status_code == 404
    assert c.post("/api/films/f1/ratings", json={"scores": all_scores(5), "round": "judges"}).status_code == 404
    assert c.post("/api/films/f1/ratings", json={"scores": all_scores(5), "round": "finals"}).status_code == 400
    assert c.post("/api/films/f1/ratings", json={"scores": all_scores(5), "round": 3}).status_code == 400
    assert c.post("/api/films/f1/ratings", json={"scores": all_scores(5), "round": "reviewers"}).status_code == 200


def test_the_judging_copy_alone_can_be_opened_without_naming_the_round(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    c, uid = make_user(app, "j@example.com", ["judge"])
    fid = seed_film(app, "f1")
    app.repos["assignments"].add(uid, fid, "judges")
    assert c.get("/api/films/f1").get_json()["round"] == "judges"                # old links keep working
    assert c.post("/api/films/f1/ratings", json={"scores": all_scores(5)}).status_code == 200


def test_the_two_ratings_are_stored_and_read_separately(app):
    _, c, uid, fid = dual(app)
    assert c.post("/api/films/f1/ratings", json={"scores": all_scores(8), "comment": "as reviewer", "round": "reviewers"}).status_code == 200
    assert c.post("/api/films/f1/ratings", json={"scores": all_scores(3), "comment": "as judge", "round": "judges"}).status_code == 200
    assert app.repos["ratings"].get_for_user_film(uid, fid, "reviewers") == {"scores": all_scores(8), "comment": "as reviewer"}
    assert app.repos["ratings"].get_for_user_film(uid, fid, "judges") == {"scores": all_scores(3), "comment": "as judge"}
    assert c.get("/api/films/f1?round=reviewers").get_json()["rating"]["comment"] == "as reviewer"
    assert c.get("/api/films/f1?round=judges").get_json()["rating"]["comment"] == "as judge"
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM ratings")["n"] == 2
    # each can be changed on its own, without touching the other
    assert c.post("/api/films/f1/ratings", json={"scores": all_scores(1), "round": "judges"}).get_json()["saved"] == "updated"
    assert app.repos["ratings"].get_for_user_film(uid, fid, "reviewers")["scores"] == all_scores(8)
    assert c.post("/api/films/f1/ratings", json={"scores": all_scores(2)}).get_json()["saved"] == "updated"    # no round = reviewing
    assert app.repos["ratings"].get_for_user_film(uid, fid, "judges")["scores"] == all_scores(1)


def test_next_gives_reviewing_films_before_judging_films(app):
    _, c, uid, fid = dual(app)
    g = seed_film(app, "g1", "Film G")
    app.repos["assignments"].add(uid, g, "judges")
    app.repos["assignments"].mark_seen(uid, g, "judges")                         # the judging film was opened first
    nxt = c.get("/api/films/next").get_json()
    assert (nxt["identifier"], nxt["round"]) == ("f1", "reviewers")               # still the reviewing film
    c.post("/api/films/f1/ratings", json={"scores": all_scores(5), "round": "reviewers"})
    nxt = c.get("/api/films/next").get_json()
    assert (nxt["identifier"], nxt["round"]) == ("g1", "judges")                  # opened-but-unfinished first, within the round
    c.post("/api/films/g1/ratings", json={"scores": all_scores(5), "round": "judges"})
    nxt = c.get("/api/films/next").get_json()
    assert (nxt["identifier"], nxt["round"]) == ("f1", "judges")


def test_reviewers_and_judges_totals_are_kept_apart(app):
    _, c, uid, fid = dual(app)
    c.post("/api/films/f1/ratings", json={"scores": all_scores(8), "round": "reviewers"})
    c.post("/api/films/f1/ratings", json={"scores": all_scores(3), "round": "judges"})
    ratings = app.repos["ratings"]
    assert ratings.review_totals() == {fid: (1, 24)}                             # 3 x 8: the judging 9 is not in it
    assert ratings.judge_totals() == {}                                          # (the film isn't in the pool yet)
    app.db.connect().execute("INSERT INTO finalists (party_id, film_id) SELECT 1, id FROM films").connection.commit()
    assert ratings.judge_totals() == {fid: (1, 9)}                               # 3 x 3: the reviewing 24 is not in it


def test_the_pool_status_counts_only_judging_copies(app):
    admin, c, uid, fid = dual(app)
    app.db.connect().execute("INSERT INTO finalists (party_id, film_id) SELECT 1, id FROM films").connection.commit()
    c.post("/api/films/f1/ratings", json={"scores": all_scores(8), "round": "reviewers"})
    status = admin.get("/api/admin/judges-pool").get_json()
    j = next(x for x in status["judges"] if x["email"] == "both@example.com")
    assert (j["films"], j["rated"], j["assigned"]) == (1, 0, 1)                  # the rated reviewing copy is not judging progress
    c.post("/api/films/f1/ratings", json={"scores": all_scores(3), "round": "judges"})
    j = next(x for x in admin.get("/api/admin/judges-pool").get_json()["judges"] if x["email"] == "both@example.com")
    assert (j["films"], j["rated"]) == (1, 1)


def test_admin_progress_lists_both_copies(app):
    admin, c, uid, fid = dual(app)
    film = admin.get("/api/admin/progress").get_json()["films"][0]
    assert sorted((a["email"], a["round"]) for a in film["assignees"]) == [("both@example.com", "judges"), ("both@example.com", "reviewers")]


def test_taking_a_film_away_needs_the_round_when_both_exist(app):
    admin, c, uid, fid = dual(app)
    url = f"/api/admin/assignments/{uid}/f1"
    assert admin.delete(url).status_code == 400                                   # which one?
    assert admin.delete(url + "?round=finals").status_code == 400
    assert admin.delete(url + "?round=judges").status_code == 200
    assert [r["round"] for r in app.repos["assignments"].rounds_for(uid, fid)] == ["reviewers"]
    assert admin.delete(url).status_code == 200                                   # one left: no round needed
    assert admin.delete(url).status_code == 404
    app.repos["assignments"].add(uid, fid, "judges")
    c.post("/api/films/f1/ratings", json={"scores": all_scores(3), "round": "judges"})
    assert admin.delete(url + "?round=judges").status_code == 409                 # rated copies stay


def test_the_ratings_csv_has_a_row_and_a_round_for_each_copy(app):
    admin, c, uid, fid = dual(app)
    c.post("/api/films/f1/ratings", json={"scores": all_scores(8), "round": "reviewers"})
    c.post("/api/films/f1/ratings", json={"scores": all_scores(3), "round": "judges"})
    rows = list(csv.DictReader(io.StringIO(admin.get("/api/admin/ratings.csv").get_data(as_text=True))))
    assert sorted((r["round"], r["total"]) for r in rows) == [("judges", "9"), ("reviewers", "24")]


# ---- backup and restore ----------------------------------------------------------------------

def test_a_backup_with_two_rounds_round_trips(app):
    admin, c, uid, fid = dual(app)
    c.post("/api/films/f1/ratings", json={"scores": all_scores(8), "comment": "r", "round": "reviewers"})
    c.post("/api/films/f1/ratings", json={"scores": all_scores(3), "comment": "j", "round": "judges"})
    backup = json.loads(admin.get("/api/admin/db/backup").data)
    assert backup["schema_version"] == 13
    assert sorted(r["round"] for r in backup["tables"]["ratings"]) == ["judges", "reviewers"]
    assert "updated_at" in backup["tables"]["ratings"][0]
    admin.post("/api/admin/db/empty", json={"confirm": "EMPTY"})
    r = admin.post("/api/admin/db/restore", json=backup)
    assert r.status_code == 200 and r.get_json()["restored"]["ratings"] == 2
    assert app.repos["ratings"].get_for_user_film(uid, fid, "judges")["comment"] == "j"
    assert app.repos["ratings"].get_for_user_film(uid, fid, "reviewers")["comment"] == "r"


def test_a_version_2_backup_gets_its_rounds_filled_in_from_the_assignments(app):
    """Before version 3 ratings had no round; each takes the round of its assignment."""
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    c, uid = make_user(app, "j@example.com", ["judge"])
    f1, f2 = seed_film(app, "f1"), seed_film(app, "f2")
    app.repos["assignments"].add(uid, f1, "reviewers")
    app.repos["assignments"].add(uid, f2, "judges")
    c.post("/api/films/f1/ratings", json={"scores": all_scores(8), "round": "reviewers"})
    c.post("/api/films/f2/ratings", json={"scores": all_scores(3), "round": "judges"})
    backup = json.loads(admin.get("/api/admin/db/backup").data)
    backup["schema_version"] = 2
    for r in backup["tables"]["ratings"]:
        del r["round"], r["updated_at"]                                           # as version 2 wrote them
    admin.post("/api/admin/db/empty", json={"confirm": "EMPTY"})
    assert admin.post("/api/admin/db/restore", json=backup).status_code == 200
    rows = app.db.fetchall("SELECT f.ia_identifier AS i, r.round, r.updated_at = r.created_at AS same FROM ratings r JOIN films f ON f.id = r.film_id ORDER BY i")
    assert [(r["i"], r["round"], r["same"]) for r in rows] == [("f1", "reviewers", 1), ("f2", "judges", 1)]
