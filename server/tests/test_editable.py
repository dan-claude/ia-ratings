"""Scores can be changed after submitting, until the judges' pool is chosen (reviewing round) or at any
time (judging round)."""
import threading

import pytest

from server.tests.helpers import all_scores, assign, login_as, make_user, seed_film
from server.tests.test_rankings import build


def setup(app, roles=("reviewer",)):
    c, uid = make_user(app, "r@example.com", list(roles))
    fid = seed_film(app, "f1", "Film 1")
    assign(app, uid, fid)
    return c, uid, fid


def stored(app, uid, fid, round="reviewers"):
    return app.repos["ratings"].get_for_user_film(uid, fid, round)


def post(c, scores, comment="", ident="f1", **extra):
    return c.post(f"/api/films/{ident}/ratings", json={"scores": scores, "comment": comment, **extra})


# ---- create, replace, unchanged ----------------------------------------------------------------

def test_the_first_save_creates_and_later_saves_replace_everything(app):
    c, uid, fid = setup(app)
    r = post(c, {"aesthetic": 10, "sound": 5, "appeal": 1}, "first")
    assert (r.status_code, r.get_json()["saved"], r.get_json()["total"]) == (200, "created", 16)
    r = post(c, {"aesthetic": 2, "sound": 3, "appeal": 4}, "second")
    assert (r.status_code, r.get_json()["saved"], r.get_json()["total"]) == (200, "updated", 9)
    assert stored(app, uid, fid) == {"scores": {"aesthetic": 2, "sound": 3, "appeal": 4}, "comment": "second"}
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM ratings")["n"] == 1
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM rating_scores")["n"] == 3        # no leftovers from the first save
    r = post(c, {"aesthetic": 2, "sound": 3, "appeal": 4}, "")                          # clearing the comment is a change too
    assert r.get_json()["saved"] == "updated" and stored(app, uid, fid)["comment"] == ""


def test_saving_the_same_thing_again_changes_nothing_and_is_not_an_edit(app):
    c, uid, fid = setup(app)
    post(c, all_scores(5), "same")
    app.db.connect().execute("UPDATE ratings SET created_at = '2026-01-01 00:00:00', updated_at = '2026-01-01 00:00:00'").connection.commit()
    assert post(c, all_scores(5), "same").get_json()["saved"] == "unchanged"
    row = app.db.fetchone("SELECT created_at, updated_at FROM ratings")
    assert row["updated_at"] == row["created_at"] == "2026-01-01 00:00:00"
    assert post(c, all_scores(6), "same").get_json()["saved"] == "updated"
    row = app.db.fetchone("SELECT created_at, updated_at FROM ratings")
    assert row["created_at"] == "2026-01-01 00:00:00" and row["updated_at"] > row["created_at"]


def test_an_edit_keeps_the_status_and_the_first_rated_time(app):
    c, uid, fid = setup(app)
    post(c, all_scores(5))
    app.db.connect().execute("UPDATE assignments SET rated_at = '2026-01-01 00:00:00'").connection.commit()
    post(c, all_scores(9))
    a = app.repos["assignments"].get(uid, fid)
    assert a["status"] == "rated" and a["rated_at"] == "2026-01-01 00:00:00"
    assert c.get("/api/films/f1").get_json()["rating"]["scores"] == all_scores(9)       # reopening shows the latest


def test_a_bad_edit_is_refused_and_leaves_the_rating_alone(app):
    c, uid, fid = setup(app)
    post(c, all_scores(7), "keep")
    for bad in ({"aesthetic": 11, "sound": 5, "appeal": 5}, {"aesthetic": 5, "sound": 5}, {"aesthetic": "5", "sound": 5, "appeal": 5}):
        assert post(c, bad, "lost").status_code == 400
    assert post(c, all_scores(7), "x" * 1001).status_code == 400
    assert stored(app, uid, fid) == {"scores": all_scores(7), "comment": "keep"}


def test_an_edit_changes_the_reviewers_average(app):
    admin, revs = build(app, [[5, 5]])                                                  # f0: both reviewers give 3 x 5
    assert admin.get("/api/admin/rankings").get_json()["films"][0]["average"] == 15.0
    assert post(revs[0], all_scores(9), ident="f0").get_json()["saved"] == "updated"
    f = admin.get("/api/admin/rankings").get_json()["films"][0]
    assert (f["reviews"], f["total"], f["average"]) == (2, 42, 21.0)                    # (27 + 15) / 2


def test_two_saves_at_once_leave_one_complete_rating(app):
    c, uid, fid = setup(app)
    post(c, all_scores(1))
    sets = [all_scores(n) for n in range(2, 10)]
    start, codes = threading.Barrier(len(sets)), []

    def go(scores):
        mine = login_as(app, uid)
        start.wait()
        codes.append(post(mine, scores, f"c{scores['aesthetic']}").status_code)

    threads = [threading.Thread(target=go, args=(s,)) for s in sets]
    [t.start() for t in threads]
    [t.join(15) for t in threads]
    assert codes == [200] * len(sets)
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM ratings")["n"] == 1
    final = stored(app, uid, fid)
    assert len(final["scores"]) == 3 and final["scores"] in sets                         # one whole save won, not a mix
    assert final["comment"] == f"c{final['scores']['aesthetic']}"


def test_a_judges_edit_shows_in_their_ranked_list(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    c, uid = make_user(app, "j@example.com", ["judge"])
    fid = seed_film(app, "f1", "Film 1")
    app.repos["assignments"].add(uid, fid, "judges")
    post(c, all_scores(4), "meh")
    post(c, all_scores(9), "better")
    app.repos["films"].for_party(1).set_judges_pool([fid])
    films = c.get("/api/me/results").get_json()["rounds"][0]["films"]
    assert (films[0]["total"], films[0]["comment"]) == (27, "better")


# ---- the reviewing round closes when the judges' pool is chosen ----------------------------------

def pooled(app):
    """Reviewers r0, r1 rated f0, f1; pool = f1 confirmed. Afterwards r0 is hand-assigned an unrated film
    `extra` (reviewing round). Returns (admin, r0 client, r0 id, r1 client)."""
    admin, revs = build(app, [[5, 5], [9, 9]])
    rid = app.repos["users"].get_by_email("r0@example.com")["id"]
    assert admin.post("/api/admin/judges-pool", json={"count": 1}).status_code == 201
    admin.post("/api/admin/judges-pool/assign")
    extra = seed_film(app, "extra", "Extra")                                 # added and handed out after the pool was chosen
    app.repos["assignments"].add(rid, extra, "reviewers")
    return admin, revs[0], rid, revs[1]


def test_reviewing_scores_cannot_be_changed_once_the_pool_exists(app):
    admin, r0, rid, r1 = pooled(app)
    before = stored(app, rid, 2)
    r = post(r0, all_scores(1), "late", ident="f1")
    assert r.status_code == 409 and r.get_json()["code"] == "reviewing_closed" and "finalists" in r.get_json()["error"]
    assert stored(app, rid, 2) == before                                                  # nothing changed
    r = post(r0, all_scores(1), ident="extra")                                            # a new reviewing rating is closed too
    assert r.status_code == 409 and r.get_json()["code"] == "reviewing_closed"
    assert app.repos["ratings"].get_for_user_film(rid, 3) is None


def test_bad_input_is_still_a_400_not_a_409_when_closed(app):
    admin, r0, rid, r1 = pooled(app)
    assert post(r0, {"aesthetic": 99, "sound": 1, "appeal": 1}, ident="f1").status_code == 400
    assert post(r0, all_scores(5), ident="nosuchfilm").status_code == 404


def test_films_and_lists_say_which_copies_are_locked(app):
    admin, r0, rid, r1 = pooled(app)
    assert r0.get("/api/films/f1").get_json()["locked"] is True                          # rated, closed
    extra = r0.get("/api/films/extra").get_json()
    assert extra["locked"] is True and extra["status"] == "assigned"                      # looking at it doesn't "open" it
    assert app.repos["assignments"].get(rid, 3)["status"] == "assigned"
    rows = {(f["identifier"], f["round"]): f["locked"] for f in r0.get("/api/me/films").get_json()["films"]}
    assert rows == {("extra", "reviewers"): True, ("f0", "reviewers"): True, ("f1", "reviewers"): True}


def test_next_skips_closed_reviewing_films_and_says_why(app):
    admin, r0, rid, r1 = pooled(app)
    d = r0.get("/api/films/next")
    assert d.status_code == 404 and d.get_json()["code"] == "reviewing_closed"           # only the closed `extra` is left
    assert r1.get("/api/films/next").get_json()["code"] == "all_rated"                   # r1 rated everything


def test_judging_scores_stay_editable_and_are_not_locked(app):
    admin, r0, rid, r1 = pooled(app)
    app.repos["users"].set_roles(rid, ["reviewer", "judge"])
    assert admin.post("/api/admin/judges-pool/assign").status_code == 200                 # r0 gets the judging copy of f1
    f = r0.get("/api/films/f1?round=judges").get_json()
    assert (f["round"], f["locked"]) == ("judges", False)
    assert post(r0, all_scores(6), "first", ident="f1", round="judges").get_json()["saved"] == "created"
    assert post(r0, all_scores(8), "again", ident="f1", round="judges").get_json()["saved"] == "updated"
    # nothing open is left (the judging copy is rated, the unrated reviewing film is closed), and it says so
    assert r0.get("/api/films/next").get_json()["code"] == "reviewing_closed"


def test_clearing_the_pool_opens_reviewing_again(app):
    admin, r0, rid, r1 = pooled(app)
    assert post(r0, all_scores(1), ident="f1").status_code == 409
    assert admin.delete("/api/admin/judges-pool").status_code == 200
    assert r0.get("/api/films/f1").get_json()["locked"] is False
    r = post(r0, all_scores(1), "now allowed", ident="f1")
    assert r.status_code == 200 and r.get_json()["saved"] == "updated"
    assert r0.get("/api/films/next").get_json()["identifier"] == "extra"                  # and the unrated film is served again


def test_resetting_the_distribution_opens_everything_again(app):
    admin, r0, rid, r1 = pooled(app)
    assert admin.post("/api/admin/distribute/reset", json={"confirm": "RESET"}).status_code == 200
    assert app.repos["films"].for_party(1).count_in_judges_pool() == 0
    assert admin.post("/api/admin/distribute").status_code == 200                        # start again
    nxt = r0.get("/api/films/next").get_json()
    assert nxt["locked"] is False
    assert post(r0, all_scores(5), ident=nxt["identifier"]).status_code == 200
