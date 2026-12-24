import csv
import io
import json

from server.tests.helpers import all_scores, assign, make_user, seed_film


def test_admin_routes_require_an_admin(app, client):
    paths = [("get", "/api/admin/jobs/status"), ("post", "/api/admin/db/empty"), ("post", "/api/admin/db/reset-all"), ("get", "/api/admin/ratings.csv"),
             ("get", "/api/admin/db/tables"), ("get", "/api/admin/db/backup")]
    for method, path in paths:
        assert getattr(client, method)(path).status_code == 401, path
    rev, _ = make_user(app, "r@example.com", ["reviewer", "judge"])
    for method, path in paths:
        assert getattr(rev, method)(path).status_code == 403, path


def test_removed_routes_are_gone(app):
    rules = {r.rule for r in app.url_map.iter_rules()}
    for path in ["/api/admin/sync", "/api/admin/sync/status", "/api/admin/settings/collection",
                 "/api/admin/criteria", "/api/admin/criteria/<int:cid>", "/api/admin/notes.csv", "/api/criteria",
                 "/api/config", "/api/auth/login", "/api/auth/register", "/api/auth/github/login",
                 "/api/auth/github/callback", "/api/films/<identifier>/notes"]:
        assert path not in rules, path


def test_job_status_is_idle_with_a_film_count(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    s = admin.get("/api/admin/jobs/status").get_json()
    assert s["state"] == "idle" and s["film_count"] == 0 and s["kind"] is None
    seed_film(app, "f1")
    assert admin.get("/api/admin/jobs/status").get_json()["film_count"] == 1


def test_startup_does_not_import_or_fetch_anything(app):
    assert app.repos["films"].count() == 0


def test_empty_requires_confirmation(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    assert admin.post("/api/admin/db/empty", json={}).status_code == 400
    assert admin.post("/api/admin/db/empty", json={"confirm": "yes"}).status_code == 400


def test_reset_all_needs_the_exact_word_and_is_for_site_admins_only(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    rev, _ = make_user(app, "r@example.com", ["reviewer"])
    assert admin.post("/api/admin/db/reset-all", json={}).status_code == 400
    assert admin.post("/api/admin/db/reset-all", json={"confirm": "RESET"}).status_code == 400
    assert rev.post("/api/admin/db/reset-all", json={"confirm": "RESET ALL"}).status_code == 403
    assert make_user(app, "n@example.com")[0].post("/api/admin/db/reset-all", json={"confirm": "RESET ALL"}).status_code == 403


def test_reset_all_clears_every_place_and_keeps_films_people_and_settings(app):
    from server.tests.helpers import add_member, make_party, set_pool
    admin, _ = make_user(app, "a@example.com", ["admin"])
    rev, rid = make_user(app, "r@example.com", ["reviewer"])
    f1, f2 = seed_film(app, "f1"), seed_film(app, "f2")
    assign(app, rid, f1)
    assign(app, rid, f2)
    rev.post("/api/films/f1/ratings", json={"scores": all_scores(), "comment": "main"})
    rev.put("/api/me/honorable-mention", json={"identifier": "f2"})
    pid, host, hid = make_party(app)
    prev, prid = add_member(app, pid, "pr@example.com", ["reviewer"])
    app.registry.get(pid).assignments.add(prid, f1)
    prev.post(f"/api/parties/{pid}/films/f1/ratings", json={"scores": all_scores(4), "comment": "party"})
    admin.post(f"/api/parties/{pid}/close")                                                                 # a closed party is cleared too
    set_pool(app, ["f1"])
    r = admin.post("/api/admin/db/reset-all", json={"confirm": "RESET ALL"})
    assert r.status_code == 200
    body = r.get_json()
    assert body["deleted"]["assignments"] == 3 and body["deleted"]["ratings"] == 2 and body["deleted"]["honorable_mentions"] == 1
    assert [p["party_id"] for p in body["places"]] == [1, pid]
    for t in ("assignments", "ratings", "rating_scores", "finalists", "honorable_mentions"):
        assert app.db.fetchone(f"SELECT COUNT(*) AS n FROM {t}")["n"] == 0, t
    assert app.repos["films"].count() == 2                                                                      # films stay
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM users")["n"] == 4                                         # people stay
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM memberships WHERE role = 'reviewer'")["n"] == 2          # and their roles


def test_empty_is_refused_while_anything_is_handed_out_then_deletes_only_the_films(app):
    admin, aid = make_user(app, "a@example.com", ["admin"])
    rev, rid = make_user(app, "r@example.com", ["reviewer"])
    fid = seed_film(app, "f1")
    assign(app, rid, fid)
    rev.post("/api/films/f1/ratings", json={"scores": all_scores(), "comment": "hi"})
    r = admin.post("/api/admin/db/empty", json={"confirm": "EMPTY"})
    assert r.status_code == 409 and r.get_json()["code"] == "still_handed_out"
    assert r.get_json()["assignments"] == 1 and r.get_json()["ratings"] == 1
    assert app.repos["films"].count() == 1 and app.db.fetchone("SELECT COUNT(*) AS n FROM ratings")["n"] == 1     # nothing was deleted
    assert admin.post("/api/admin/db/reset-all", json={"confirm": "RESET ALL"}).status_code == 200            # step 1: the hand-out
    assert app.repos["films"].count() == 1                                                                     # the films stay
    r = admin.post("/api/admin/db/empty", json={"confirm": "EMPTY"})                                           # step 2: the films
    assert r.status_code == 200
    assert r.get_json()["deleted"] == {"rating_scores": 0, "ratings": 0, "assignments": 0, "finalists": 0, "honorable_mentions": 0, "films": 1}
    for t in ("films", "assignments", "ratings", "rating_scores"):
        assert app.db.fetchone(f"SELECT COUNT(*) AS n FROM {t}")["n"] == 0
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM users")["n"] == 2
    assert seed_film(app, "again") == 1                        # ids restart


def test_empty_refused_while_a_job_runs(app, monkeypatch):
    import threading
    admin, _ = make_user(app, "a@example.com", ["admin"])
    release, started = threading.Event(), threading.Event()

    def job(progress):
        started.set()
        release.wait(10)
        return 0

    assert app.services["jobs"].start_job("titles", job)
    assert started.wait(10)
    assert admin.post("/api/admin/db/empty", json={"confirm": "EMPTY"}).status_code == 409
    release.set()
    app.services["jobs"].wait(10)


def test_db_browser_lists_tables_but_hides_internal_ones(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    tables = admin.get("/api/admin/db/tables").get_json()
    assert set(tables) == {"schema_migrations", "users", "films", "assignments", "ratings", "rating_scores", "settings",
                           "parties", "memberships", "finalists", "honorable_mentions"}
    assert admin.get("/api/admin/db/login_links").status_code == 404
    assert admin.get("/api/admin/db/user_sessions").status_code == 404
    films = admin.get("/api/admin/db/films").get_json()
    assert films == []
    seed_film(app, "f1")
    assert admin.get("/api/admin/db/films").get_json()[0]["rating_count"] == 0


def test_ratings_csv_has_scores_totals_and_comments(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    rev, rid = make_user(app, "r@example.com", ["reviewer"])
    fid = seed_film(app, "f1", "Film One")
    assign(app, rid, fid)
    rev.post("/api/films/f1/ratings", json={"scores": {"aesthetic": 10, "sound": 5, "appeal": 1}, "comment": "Nice, \"quoted\"\nline"})
    r = admin.get("/api/admin/ratings.csv")
    assert r.mimetype == "text/csv"
    rows = list(csv.reader(io.StringIO(r.get_data(as_text=True))))
    assert rows[0] == ["created_at", "user_email", "round", "identifier", "title", "aesthetic", "sound", "appeal", "total", "comment"]
    assert rows[1][1:] == ["r@example.com", "reviewers", "f1", "Film One", "10", "5", "1", "16", "Nice, \"quoted\"\nline"]
    assert len(rows) == 2


def test_backup_and_restore_round_trip(app):
    admin, aid = make_user(app, "a@example.com", ["admin"])
    rev, rid = make_user(app, "r@example.com", ["reviewer"])
    fid = seed_film(app, "f1", creator="Sam", public_domain_works="Nosferatu")
    assign(app, rid, fid)
    rev.post("/api/films/f1/ratings", json={"scores": all_scores(), "comment": "hi"})
    backup = json.loads(admin.get("/api/admin/db/backup").data)
    assert backup["format_version"] == 2 and backup["schema_version"] == 12
    assert set(backup["tables"]) == {"schema_migrations", "users", "films", "assignments", "ratings", "rating_scores", "settings",
                                     "parties", "memberships", "finalists", "honorable_mentions"}
    assert "password_hash" in backup["tables"]["users"][0]       # (existing behaviour: column exists, always empty now)

    admin.post("/api/admin/db/empty", json={"confirm": "EMPTY"})
    r = admin.post("/api/admin/db/restore", json=backup)
    assert r.status_code == 200 and r.get_json()["restored"]["films"] == 1
    assert app.repos["films"].get_by_identifier("f1")["creator"] == "Sam"
    assert app.repos["ratings"].get_for_user_film(rid, fid)["comment"] == "hi"
    assert app.repos["assignments"].get(rid, fid)["status"] == "rated"


def test_a_schema_version_1_backup_still_restores(app):
    """Backups taken before the email-token table existed (schema 1) must keep working."""
    admin, _ = make_user(app, "a@example.com", ["admin"])
    seed_film(app, "f1", creator="Sam")
    backup = json.loads(admin.get("/api/admin/db/backup").data)
    backup["schema_version"] = 1
    r = admin.post("/api/admin/db/restore", json=backup)
    assert r.status_code == 200 and r.get_json()["restored"]["films"] == 1
    assert "email_login_tokens" not in backup["tables"]          # internal: never in a backup


def test_restore_rejects_old_or_foreign_backups(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    good = json.loads(admin.get("/api/admin/db/backup").data)
    old = admin.post("/api/admin/db/restore", json={**good, "format_version": 1})                      # the old app's format
    assert old.status_code == 400 and "old version of the app" in old.get_json()["error"]
    assert admin.post("/api/admin/db/restore", json={**good, "format_version": 7}).get_json()["error"].startswith("Unsupported format_version")
    assert admin.post("/api/admin/db/restore", json={**good, "schema_version": 13}).status_code == 400
    assert admin.post("/api/admin/db/restore", json={**good, "app": "other"}).status_code == 400
    assert admin.post("/api/admin/db/restore", json={**good, "tables": []}).status_code == 400
    assert admin.post("/api/admin/db/restore", json={**good, "tables": {"users": [{"id": 1, "nope": 1}]}}).status_code == 400
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM users")["n"] == 1


def test_restore_answers_400_not_500_for_malformed_backups(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    other, _ = make_user(app, "o@example.com")
    good = json.loads(admin.get("/api/admin/db/backup").data)
    head = {"app": "ia_ratings", "format_version": 2, "schema_version": good["schema_version"]}
    bad_bodies = [
        [1, 2],                                                    # JSON, but not an object
        {**head, "tables": {"users": "oops"}},                     # a table that is a string
        {**head, "tables": {"films": {"id": 1}}},                  # ... or an object
        {**head, "tables": {"films": ["x"]}},                      # rows that are not objects
        {**head, "tables": {"users": [[1, "a@b.c"]]}},
        {**head, "tables": {"films": [{"id": 1, "ia_identifier": None}]}},        # NOT NULL fails
        {**head, "tables": {"users": [{"id": [1], "email": "x@y.z"}]}},           # wrong type
        {**head, "tables": {"ratings": [{"id": 1, "user_id": 1, "film_id": 1, "comment": "x" * 2000}]}},  # CHECK fails
    ]
    for body in bad_bodies:
        r = admin.post("/api/admin/db/restore", json=body)
        assert r.status_code == 400, body
        assert "error" in r.get_json()
    assert other.get("/api/me").status_code == 200                # nothing changed, sessions kept
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM users")["n"] == 2


def test_restoring_a_backup_without_dependent_tables_clears_stale_rows(app):
    admin, aid = make_user(app, "a@example.com", ["admin"])
    rev, rid = make_user(app, "r@example.com", ["reviewer"])
    assign(app, rid, seed_film(app, "f1"))
    backup = json.loads(admin.get("/api/admin/db/backup").data)
    del backup["tables"]["assignments"]                            # e.g. a hand-trimmed file
    assert admin.post("/api/admin/db/restore", json=backup).status_code == 200
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM assignments")["n"] == 0
