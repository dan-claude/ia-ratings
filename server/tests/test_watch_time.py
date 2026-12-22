"""Film running times (looked up from archive.org) and the "watch time remaining" figure."""
import threading

import pytest

from server.services import ia_service
from server.services.ia_service import longest_video_length, parse_length
from server.tests.helpers import all_scores, assign, make_user, seed_film


# ---- reading archive.org's lengths ------------------------------------------------------------------------

@pytest.mark.parametrize("value, seconds", [
    ("123.4", 123), (95, 95), (95.6, 96), ("2:03", 123), ("1:02:03", 3723), (" 0:30 ", 30),
    ("", None), (None, None), ("abc", None), ("0", None), ("-5", None), (True, None), ("1:xx", None),
])
def test_a_length_is_read_in_whole_seconds(value, seconds):
    assert parse_length(value) == seconds


def test_the_longest_video_file_is_the_films_length():
    meta = {"files": [
        {"name": "film.mp4", "length": "5400.5"},
        {"name": "film.ogv", "length": "5399"},
        {"name": "trailer.mp4", "length": "60"},
        {"name": "poster.jpg", "length": "99999"},            # not a video: ignored
        {"name": "film.mp3", "length": "7000"},               # audio: ignored
        "junk", {"name": "nolength.mp4"},
    ]}
    assert longest_video_length(meta) == 5400


def test_without_video_files_the_items_runtime_is_used_else_nothing():
    assert longest_video_length({"files": [{"name": "a.jpg"}], "metadata": {"runtime": "1:30:00"}}) == 5400
    assert longest_video_length({"metadata": {"runtime": ["12:00"]}}) == 720
    assert longest_video_length({"files": [], "metadata": {}}) is None
    assert longest_video_length({}) is None


def test_fetch_length_asks_archive_org_and_survives_any_failure(monkeypatch):
    class Reply:
        def __init__(self, body, fail=False): self.body, self.fail = body, fail
        def raise_for_status(self):
            if self.fail: raise RuntimeError("503")
        def json(self): return self.body

    calls = []
    monkeypatch.undo()                                       # (the autouse fake of fetch_length would hide the real one)
    service = ia_service.InternetArchiveService()
    replies = {"good": Reply({"files": [{"name": "a.mp4", "length": "100"}]}), "bad": Reply({}, fail=True), "list": Reply([1])}
    monkeypatch.setattr(ia_service.requests, "get", lambda url, timeout: calls.append(url) or replies[url.rsplit("/", 1)[1]])
    assert service.fetch_length("good") == 100
    assert service.fetch_length("bad") is None and service.fetch_length("list") is None
    assert calls[0] == "https://archive.org/metadata/good"
    monkeypatch.setattr(ia_service.requests, "get", lambda url, timeout: replies["good"])
    assert service.fetch_lengths(["x", "y"]) == {"x": 100, "y": 100}


# ---- looking the lengths up --------------------------------------------------------------------------------

@pytest.fixture()
def admin(app):
    return make_user(app, "admin@example.org", ["admin"])[0]


def lengths(app):
    return {r["ia_identifier"]: r["duration_seconds"] for r in app.db.fetchall("SELECT ia_identifier, duration_seconds FROM films")}


def test_the_lookup_fills_in_films_that_have_no_length(app, admin, monkeypatch):
    seed_film(app, "a"); seed_film(app, "b"); seed_film(app, "c", duration_seconds=900)
    asked = []
    monkeypatch.setattr(type(app.services["ia"]), "fetch_lengths",
                        lambda self, ids, workers=10, progress=None: asked.append(list(ids)) or {"a": 3600})   # b: none found
    r = admin.post("/api/admin/films/lengths")
    assert r.status_code == 200 and r.get_json() == {"ok": True, "started": True, "films": 2}
    app.services["jobs"].wait(5)
    assert asked == [["a", "b"]]                                                  # the film that has one isn't asked again
    assert lengths(app) == {"a": 3600, "b": None, "c": 900}
    status = admin.get("/api/admin/jobs/status").get_json()
    assert status["kind"] == "lengths" and status["state"] == "done" and status["processed"] == 1
    assert status["lengths_known"] == 2 and status["film_count"] == 3


def test_nothing_to_look_up_starts_nothing(app, admin):
    seed_film(app, "a", duration_seconds=60)
    assert admin.post("/api/admin/films/lengths").get_json() == {"ok": True, "started": False, "films": 0}
    assert admin.get("/api/admin/jobs/status").get_json()["state"] == "idle"


def test_the_lookup_is_refused_while_another_job_runs(app, admin, monkeypatch):
    seed_film(app, "a")
    release = threading.Event()
    monkeypatch.setattr(type(app.services["ia"]), "fetch_lengths", lambda self, ids, workers=10, progress=None: release.wait(10) or {})
    assert admin.post("/api/admin/films/lengths").get_json()["started"] is True
    r = admin.post("/api/admin/films/lengths")
    assert r.status_code == 409 and "background job" in r.get_json()["error"]
    release.set()
    app.services["jobs"].wait(5)


def test_only_an_admin_can_start_the_lookup(app):
    assert app.test_client().post("/api/admin/films/lengths").status_code == 401
    assert make_user(app, "r@example.org", ["reviewer"])[0].post("/api/admin/films/lengths").status_code == 403


def test_an_import_with_lookups_also_fetches_the_lengths_of_the_films_it_brought_in(app, admin, monkeypatch):
    monkeypatch.setattr(type(app.services["ia"]), "fetch_lengths", lambda self, ids, workers=10, progress=None: {i: 4200 for i in ids})
    csv = "T,L\nX,https://archive.org/details/a1\nY,https://archive.org/details/a2\n"
    r = admin.post("/api/admin/import", json={"csv_text": csv, "mapping": {"link": 1, "title": 0}, "on_existing": "skip", "lookup_titles": True})
    assert r.get_json()["result"]["title_lookup_started"] is True
    app.services["jobs"].wait(5)
    assert lengths(app) == {"a1": 4200, "a2": 4200}


# ---- the setting and the figure ----------------------------------------------------------------------------

def test_the_switch_defaults_to_on_and_only_takes_true_or_false(app, admin):
    assert admin.get("/api/admin/settings").get_json()["watch_time_enabled"] is True
    assert admin.put("/api/admin/settings", json={"watch_time_enabled": False}).get_json()["watch_time_enabled"] is False
    assert admin.get("/api/admin/settings").get_json()["watch_time_enabled"] is False
    assert admin.put("/api/admin/settings", json={"watch_time_enabled": "no"}).status_code == 400
    assert admin.put("/api/admin/settings", json={"watch_time_enabled": 0}).status_code == 400
    assert admin.get("/api/admin/settings").get_json()["watch_time_enabled"] is False        # unchanged by the bad requests
    assert admin.put("/api/admin/settings", json={"finalist_count": 5}).get_json()["watch_time_enabled"] is False   # a partial update keeps it


def watch(client):
    return client.get("/api/me/films").get_json()["watch_time"]


def test_the_time_left_is_the_known_length_of_the_films_not_yet_rated(app):
    rev, rid = make_user(app, "r@example.org", ["reviewer"])
    for ident, secs in (("a", 600), ("b", 1800), ("c", None), ("d", 120), ("e", None)):
        assign(app, rid, seed_film(app, ident, duration_seconds=secs))
    assert watch(rev) == {"enabled": True, "seconds_left": 2520, "unknown_films": 2}
    assert rev.post("/api/films/b/ratings", json={"scores": all_scores()}).status_code == 200      # rating one takes it off
    assert rev.post("/api/films/e/ratings", json={"scores": all_scores()}).status_code == 200
    assert watch(rev) == {"enabled": True, "seconds_left": 720, "unknown_films": 1}
    for ident in ("a", "c", "d"):
        rev.post(f"/api/films/{ident}/ratings", json={"scores": all_scores()})
    assert watch(rev) == {"enabled": True, "seconds_left": 0, "unknown_films": 0}


def test_each_person_sees_only_their_own_time(app):
    a, aid = make_user(app, "a@example.org", ["reviewer"])
    b, bid = make_user(app, "b@example.org", ["reviewer"])
    assign(app, aid, seed_film(app, "x", duration_seconds=100))
    assign(app, bid, seed_film(app, "y", duration_seconds=7000))
    assert watch(a)["seconds_left"] == 100 and watch(b)["seconds_left"] == 7000


def test_switching_it_off_hides_the_figure_for_everyone(app, admin):
    rev, rid = make_user(app, "r@example.org", ["reviewer"])
    assign(app, rid, seed_film(app, "a", duration_seconds=600))
    admin.put("/api/admin/settings", json={"watch_time_enabled": False})
    assert watch(rev) == {"enabled": False}
    admin.put("/api/admin/settings", json={"watch_time_enabled": True})
    assert watch(rev)["seconds_left"] == 600


def test_closed_reviewing_films_no_longer_count_but_the_judging_copy_does(app, admin):
    both, uid = make_user(app, "both@example.org", ["reviewer", "judge"])
    f1 = seed_film(app, "a", duration_seconds=600)
    f2 = seed_film(app, "b", duration_seconds=1200)
    app.repos["assignments"].add(uid, f1, "reviewers")
    app.repos["assignments"].add(uid, f2, "reviewers")
    assert watch(both)["seconds_left"] == 1800
    app.repos["films"].for_party(1).set_judges_pool([f1])                                       # the finalists exist: reviewing is closed
    app.repos["assignments"].add(uid, f1, "judges")
    assert watch(both)["seconds_left"] == 600                                       # only the judging copy of "a" is left to rate


def test_a_backup_made_before_film_lengths_still_restores(app, admin):
    seed_film(app, "a", duration_seconds=300)
    backup = admin.get("/api/admin/db/backup").get_json()
    assert backup["tables"]["films"][0]["duration_seconds"] == 300
    for film in backup["tables"]["films"]:
        film.pop("duration_seconds")
    backup["schema_version"] = 8
    assert admin.post("/api/admin/db/restore?email=false", json=backup).status_code == 200
    assert lengths(app) == {"a": None}
