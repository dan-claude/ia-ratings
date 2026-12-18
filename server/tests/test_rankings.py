"""Rankings by the reviewers' average score, and the judges' pool (preview, tie rule, confirm)."""
import csv
import io
from fractions import Fraction

import pytest

from server.services.ranking_service import _ranked
from server.tests.helpers import all_scores, assign, login_as, make_user, seed_film


def build(app, totals, reviewers=2):
    """Films f0.. with the given per-reviewer score for each film, distributed to `reviewers` reviewers.

    totals: list (one per film) of lists (one per reviewer) of a single score used in every category,
    so a person's total is 3x that score. None = that reviewer has not rated the film.
    Returns (admin client, [reviewer clients])."""
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    revs = [make_user(app, f"r{i}@example.com", ["reviewer"]) for i in range(reviewers)]
    for i in range(len(totals)):
        seed_film(app, f"f{i}", f"Film {i}")
    assert admin.post("/api/admin/distribute").status_code == 200
    for fi, per_reviewer in enumerate(totals):
        for (c, _), score in zip(revs, per_reviewer):
            if score is not None:
                assert c.post(f"/api/films/f{fi}/ratings", json={"scores": all_scores(score)}).status_code == 200
    return admin, [c for c, _ in revs]


def idents(films):
    return [f["identifier"] for f in films]


# ---- ranking --------------------------------------------------------------------------

def test_films_are_ranked_by_average_highest_first_with_exact_numbers(app):
    admin, _ = build(app, [[5, 5], [9, 7], [2, 4], [8, 8]])
    d = admin.get("/api/admin/rankings").get_json()
    assert idents(d["films"]) == ["f1", "f3", "f0", "f2"]          # f1 and f3 tie: alphabetical
    top = d["films"][0]
    assert (top["rank"], top["average"], top["reviews"], top["total"]) == (1, 24.0, 2, 48)   # 3 categories x 8 x 2 reviewers
    assert [f["average"] for f in d["films"]] == [24.0, 24.0, 15.0, 9.0]
    assert d["overall"]["fully_reviewed"] == 4


def test_equal_averages_share_a_rank_and_are_listed_alphabetically(app):
    admin, _ = build(app, [[5, 5], [8, 8], [5, 5], [8, 8], [1, 1]])
    films = admin.get("/api/admin/rankings").get_json()["films"]
    assert [(f["identifier"], f["rank"]) for f in films] == [("f1", 1), ("f3", 1), ("f0", 3), ("f2", 3), ("f4", 5)]


def test_unrated_films_come_last_and_are_unranked(app):
    admin, _ = build(app, [[6, 6], [None, None]])
    films = admin.get("/api/admin/rankings").get_json()["films"]
    assert [(f["identifier"], f["rank"], f["average"]) for f in films] == [("f0", 1, 18.0), ("f1", None, None)]


def test_averages_are_compared_exactly_not_as_rounded_decimals():
    rows = [
        {"identifier": "b", "title": "B", "reviews": 3000, "total": 40009},   # 13.3363...
        {"identifier": "a", "title": "A", "reviews": 100, "total": 1334},     # 13.34 exactly
        {"identifier": "c", "title": "C", "reviews": 100, "total": 1334},
    ]
    ranked = _ranked([dict(r) for r in rows])
    assert [(r["identifier"], r["rank"]) for r in ranked] == [("a", 1), ("c", 1), ("b", 3)]
    assert round(40009 / 3000, 2) == round(1334 / 100, 2) == 13.34                # decimals alone would call it a tie
    assert Fraction(1334, 100) > Fraction(40009, 3000)


def test_judges_ratings_do_not_change_the_reviewers_average(app):
    admin, revs = build(app, [[5, 5], [9, 9]])
    assert admin.post("/api/admin/judges-pool", json={"count": 1}).status_code == 201
    admin.post("/api/admin/judges-pool/assign")
    _, jid = make_user(app, "j@example.com", ["judge"])
    admin.post("/api/admin/judges-pool/assign")
    j = login_as(app, jid)
    assert j.post("/api/films/f1/ratings", json={"scores": all_scores(1)}).status_code == 200
    f1 = next(f for f in admin.get("/api/admin/rankings").get_json()["films"] if f["identifier"] == "f1")
    assert (f1["reviews"], f1["average"]) == (2, 27.0)


def test_rankings_csv_has_every_film_detail(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    make_user(app, "r1@example.com", ["reviewer"]); c2, _ = make_user(app, "r2@example.com", ["reviewer"])
    seed_film(app, "f0", "=Evil", creator="Sam", description="Desc", public_domain_works="Nosferatu", ai_disclosure="Suno")
    admin.post("/api/admin/distribute")
    r = admin.get("/api/admin/rankings.csv")
    assert r.mimetype == "text/csv" and "rankings.csv" in r.headers["Content-Disposition"]
    rows = list(csv.reader(io.StringIO(r.get_data(as_text=True))))
    assert rows[0] == ["rank", "title", "creator", "average", "aesthetic_average", "sound_average", "appeal_average", "reviews",
                       "total", "identifier", "description", "public_domain_works", "ai_disclosure", "finalist"]
    assert rows[1] == ["", "'=Evil", "Sam", "", "", "", "", "0", "0", "f0", "Desc", "Nosferatu", "Suno", "no"]


def test_fully_reviewed_counts_only_the_reviewers_round(app):
    admin, revs = build(app, [[5, 5], [6, 6]])
    admin.post("/api/admin/judges-pool", json={"count": 2})
    admin.post("/api/admin/judges-pool/assign")
    _, jid = make_user(app, "j@example.com", ["judge"])
    admin.post("/api/admin/judges-pool/assign")
    login_as(app, jid).post("/api/films/f0/ratings", json={"scores": all_scores()})
    o = admin.get("/api/admin/progress").get_json()
    assert o["overall"]["fully_reviewed"] == 2
    f0 = next(f for f in o["films"] if f["identifier"] == "f0")
    assert f0["rated"] == 2 and len(f0["assignees"]) == 3 and {a["round"] for a in f0["assignees"]} == {"reviewers", "judges"}


# ---- preview --------------------------------------------------------------------------

def test_preview_is_blocked_until_every_film_has_both_reviews(app):
    admin, revs = build(app, [[5, 5], [6, None], [None, None]])
    r = admin.get("/api/admin/judges-pool/preview?count=1")
    assert r.status_code == 409
    d = r.get_json()
    assert d["code"] == "reviews_missing"
    assert "1 of 3 films fully reviewed; 2 still need at least one review" in d["error"]
    assert d["overall"]["needing_reviews"] == 2
    assert d["missing"] == [{"identifier": "f1", "title": "Film 1", "rated": 1, "needed": 2},
                            {"identifier": "f2", "title": "Film 2", "rated": 0, "needed": 2}]
    # confirming is blocked the same way, and nothing changes
    assert admin.post("/api/admin/judges-pool", json={"count": 1}).status_code == 409
    admin.post("/api/admin/judges-pool/assign")
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM films WHERE in_judges_pool = 1")["n"] == 0


def test_preview_blocked_with_no_films_or_no_distribution(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    assert admin.get("/api/admin/judges-pool/preview").get_json()["code"] == "no_films"
    seed_film(app, "f0")
    assert admin.get("/api/admin/judges-pool/preview").get_json()["code"] == "reviews_missing"


def test_preview_lists_the_top_films_with_their_averages_and_changes_nothing(app):
    admin, _ = build(app, [[5, 5], [9, 7], [2, 4], [8, 8], [1, 1]])
    d = admin.get("/api/admin/judges-pool/preview?count=2").get_json()
    assert d["count"] == 2 and d["valid"] is True and d["tie"] is None and d["total_films"] == 5
    assert [(f["identifier"], f["average"], f["rank"]) for f in d["films"]] == [("f1", 24.0, 1), ("f3", 24.0, 1)]
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM films WHERE in_judges_pool = 1")["n"] == 0
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM assignments WHERE round = 'judges'")["n"] == 0


def test_a_tie_at_the_cutoff_is_not_valid_and_nearby_valid_numbers_are_offered(app):
    # averages (x3 per rating): f0 30, f1 30, f2 24, f3 24, f4 24, f5 12
    admin, _ = build(app, [[10, 10], [10, 10], [8, 8], [8, 8], [8, 8], [4, 4]])
    d = admin.get("/api/admin/judges-pool/preview?count=3").get_json()      # f2 vs f3 tie at 24
    assert d["valid"] is False
    assert d["tie"]["nearest_valid_counts"] == {"lower": 2, "higher": 5}
    assert "same average" in d["tie"]["message"]
    assert admin.get("/api/admin/judges-pool/preview?count=2").get_json()["valid"] is True
    assert admin.get("/api/admin/judges-pool/preview?count=5").get_json()["valid"] is True
    assert admin.get("/api/admin/judges-pool/preview?count=6").get_json()["valid"] is True     # everything: no film after the cut
    r = admin.post("/api/admin/judges-pool", json={"count": 3})
    admin.post("/api/admin/judges-pool/assign")
    assert r.status_code == 409 and r.get_json()["code"] == "tie_at_cutoff"
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM films WHERE in_judges_pool = 1")["n"] == 0


def test_count_validation_and_default(app):
    admin, _ = build(app, [[5, 5], [6, 6], [7, 7]])
    assert admin.get("/api/admin/judges-pool/preview").get_json()["count"] == 3        # default 20, capped at the number of films
    for bad in ("0", "4", "-1", "abc", "1.5", ""):
        assert admin.get(f"/api/admin/judges-pool/preview?count={bad}").status_code == 400, bad
    for bad in (0, 4, "2", True, 2.5):
        assert admin.post("/api/admin/judges-pool", json={"count": bad}).status_code == 400, bad
        admin.post("/api/admin/judges-pool/assign")


# ---- confirm --------------------------------------------------------------------------

def test_confirm_sets_the_pool_and_gives_every_judge_every_pool_film(app):
    admin, _ = build(app, [[5, 5], [9, 9], [2, 2], [8, 7]])
    judges = [make_user(app, f"j{i}@example.com", ["judge"]) for i in range(3)]
    r = admin.post("/api/admin/judges-pool", json={"count": 2})
    assert r.status_code == 201
    assert r.get_json() == {"ok": True, "count": 2, "automatic": 2, "added": [], "removed": []}
    for _, uid in judges:                                                       # confirming gives the films to nobody ...
        assert app.db.fetchall("SELECT 1 FROM assignments WHERE user_id = ? AND round = 'judges'", (uid,)) == []
    r = admin.post("/api/admin/judges-pool/assign")                             # ... giving them is its own step
    assert r.status_code == 200 and r.get_json() == {"ok": True, "judges": 3, "films": 2, "assigned": 6}
    pool = {row["ia_identifier"] for row in app.db.fetchall("SELECT ia_identifier FROM films WHERE in_judges_pool = 1")}
    assert pool == {"f1", "f3"}
    for c, uid in judges:
        mine = app.db.fetchall("SELECT f.ia_identifier AS i, a.round FROM assignments a JOIN films f ON f.id=a.film_id WHERE a.user_id=?", (uid,))
        assert {(m["i"], m["round"]) for m in mine} == {("f1", "judges"), ("f3", "judges")}
        assert c.get("/api/films/next").status_code == 200
    # judges are not shown anything about ratings
    nxt = judges[0][0].get("/api/films/next").get_json()
    assert not {"average", "reviews", "total", "rank", "rating"} & set(nxt)
    status = admin.get("/api/admin/judges-pool").get_json()
    assert status["exists"] and idents(status["films"]) == ["f1", "f3"]
    assert [j["films"] for j in status["judges"]] == [2, 2, 2]


def test_confirm_only_once(app):
    admin, _ = build(app, [[5, 5], [9, 9]])
    assert admin.post("/api/admin/judges-pool", json={"count": 1}).status_code == 201
    admin.post("/api/admin/judges-pool/assign")
    r = admin.post("/api/admin/judges-pool", json={"count": 2})
    admin.post("/api/admin/judges-pool/assign")
    assert r.status_code == 409 and r.get_json()["code"] == "pool_already_set"


def test_a_judge_who_also_reviewed_a_pool_film_gets_a_separate_judging_copy(app):
    admin, revs = build(app, [[5, 5], [9, 9]])
    rev_uid = app.repos["users"].get_by_email("r0@example.com")["id"]
    app.repos["users"].set_roles(rev_uid, ["reviewer", "judge"])      # r0 is a reviewer and a judge
    admin.post("/api/admin/judges-pool", json={"count": 1})           # pool: f1
    admin.post("/api/admin/judges-pool/assign")
    assert app.repos["assignments"].get(rev_uid, 2, "reviewers")["status"] == "rated"      # reviewing copy, untouched
    assert app.repos["assignments"].get(rev_uid, 2, "judges")["status"] == "assigned"      # a separate judging copy
    assert app.repos["ratings"].get_for_user_film(rev_uid, 2)["scores"]["appeal"] == 9
    c = login_as(app, rev_uid)
    nxt = c.get("/api/films/next").get_json()
    assert (nxt["identifier"], nxt["round"]) == ("f1", "judges")
    assert c.post("/api/films/f1/ratings", json={"scores": all_scores(1), "round": "judges"}).status_code == 200
    again = c.post("/api/films/f1/ratings", json={"scores": all_scores(1), "round": "judges"})
    assert again.status_code == 200 and again.get_json()["saved"] == "unchanged"        # judging scores can still be changed
    assert app.repos["ratings"].get_for_user_film(rev_uid, 2)["scores"]["appeal"] == 9                   # reviewing rating unchanged
    assert app.repos["ratings"].get_for_user_film(rev_uid, 2, "judges")["scores"]["appeal"] == 1         # judging rating is its own


def test_assigning_the_pool_again_reaches_judges_added_later_and_is_idempotent(app):
    admin, _ = build(app, [[5, 5], [9, 9]])
    admin.post("/api/admin/judges-pool", json={"count": 2})
    admin.post("/api/admin/judges-pool/assign")
    _, jid = make_user(app, "late@example.com", ["judge"])
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM assignments WHERE user_id=?", (jid,))["n"] == 0
    r = admin.post("/api/admin/judges-pool/assign").get_json()
    assert r["assigned"] == 2 and r["judges"] == 1 and r["films"] == 2
    assert admin.post("/api/admin/judges-pool/assign").get_json()["assigned"] == 0


def test_assign_without_a_pool(app):
    admin, _ = build(app, [[5, 5]])
    r = admin.post("/api/admin/judges-pool/assign")
    assert r.status_code == 409 and r.get_json()["code"] == "no_pool"


def test_clearing_the_pool(app):
    admin, _ = build(app, [[5, 5], [9, 9]])
    _, jid = make_user(app, "j@example.com", ["judge"])
    admin.post("/api/admin/judges-pool", json={"count": 1})
    admin.post("/api/admin/judges-pool/assign")
    assert admin.delete("/api/admin/judges-pool").get_json() == {"ok": True, "removed_assignments": 1}
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM films WHERE in_judges_pool = 1")["n"] == 0
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM assignments WHERE user_id=?", (jid,))["n"] == 0
    assert admin.post("/api/admin/judges-pool", json={"count": 2}).status_code == 201     # can choose again
    admin.post("/api/admin/judges-pool/assign")


def test_the_pool_cannot_be_cleared_once_a_judge_has_rated(app):
    admin, _ = build(app, [[5, 5], [9, 9]])
    _, jid = make_user(app, "j@example.com", ["judge"])
    admin.post("/api/admin/judges-pool", json={"count": 1})
    admin.post("/api/admin/judges-pool/assign")
    login_as(app, jid).post("/api/films/f1/ratings", json={"scores": all_scores()})
    r = admin.delete("/api/admin/judges-pool")
    assert r.status_code == 409 and r.get_json()["code"] == "judges_have_rated"
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM films WHERE in_judges_pool = 1")["n"] == 1


def test_hand_assigning_a_pool_film_to_a_judge_uses_the_judges_round(app):
    admin, _ = build(app, [[5, 5], [9, 9]])
    admin.post("/api/admin/judges-pool", json={"count": 1})
    admin.post("/api/admin/judges-pool/assign")
    _, jid = make_user(app, "late@example.com", ["judge"])
    _, rid = make_user(app, "late-r@example.com", ["reviewer"])
    admin.post("/api/admin/assignments", json={"user_id": jid, "identifier": "f1"})
    admin.post("/api/admin/assignments", json={"user_id": rid, "identifier": "f0"})
    rounds = {(r["user_id"], r["round"]) for r in app.db.fetchall("SELECT user_id, round FROM assignments WHERE user_id IN (?, ?)", (jid, rid))}
    assert rounds == {(jid, "judges"), (rid, "reviewers")}


def test_reset_clears_the_pool_too(app):
    admin, _ = build(app, [[5, 5], [9, 9]])
    admin.post("/api/admin/judges-pool", json={"count": 1})
    admin.post("/api/admin/judges-pool/assign")
    admin.post("/api/admin/distribute/reset", json={"confirm": "RESET"})
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM films WHERE in_judges_pool = 1")["n"] == 0


def test_every_route_is_admin_only(app, client):
    other, uid = make_user(app, "o@example.com", ["reviewer", "judge"])
    calls = [("get", "/api/admin/rankings"), ("get", "/api/admin/rankings.csv"), ("get", "/api/admin/judges-pool"),
             ("get", "/api/admin/judges-pool/preview"), ("post", "/api/admin/judges-pool"),
             ("post", "/api/admin/judges-pool/assign"), ("delete", "/api/admin/judges-pool")]
    for method, path in calls:
        assert getattr(client, method)(path).status_code == 401, path
        assert getattr(other, method)(path).status_code == 403, path


# ---- the judges' own ranking of the pool ---------------------------------------------------

def judged_pool(app, n_pool=3, judges=2):
    """Pool of n_pool films (f0.. in reviewer order f(n-1) best), `judges` judges. Returns (admin, [(client, uid)])."""
    admin, _ = build(app, [[3 * 0 + 1 + i, 1 + i] for i in range(n_pool)])      # reviewers' scores rise with i
    js = [make_user(app, f"j{i}@example.com", ["judge"]) for i in range(judges)]
    assert admin.post("/api/admin/judges-pool", json={"count": n_pool}).status_code == 201
    admin.post("/api/admin/judges-pool/assign")
    return admin, js


def jrate(c, ident, a, s, p):
    assert c.post(f"/api/films/{ident}/ratings", json={"scores": {"aesthetic": a, "sound": s, "appeal": p}}).status_code == 200


def test_judges_results_rank_the_pool_by_the_judges_average_with_the_reviewers_average_beside(app):
    admin, [(j0, _), (j1, _)] = judged_pool(app)
    jrate(j0, "f0", 10, 10, 10); jrate(j1, "f0", 8, 8, 8)       # judges: 30 and 24 -> 27.0
    jrate(j0, "f1", 5, 5, 5);    jrate(j1, "f1", 9, 9, 9)       # 15 and 27 -> 21.0
    jrate(j0, "f2", 1, 1, 1);    jrate(j1, "f2", 2, 2, 2)       # 3 and 6 -> 4.5
    d = admin.get("/api/admin/judges-pool/results").get_json()
    assert [(f["identifier"], f["rank"], f["average"], f["reviews"]) for f in d["films"]] == [
        ("f0", 1, 27.0, 2), ("f1", 2, 21.0, 2), ("f2", 3, 4.5, 2)]
    assert [f["reviewers_average"] for f in d["films"]] == [3.0, 6.0, 9.0]      # reviewers' averages (f0 lowest)
    assert (d["judges"], d["pool_size"], d["ratings"], d["complete"]) == (2, 3, 6, True)
    assert "id" not in d["films"][0] and d["films"][0]["creator"] is None


def test_partial_results_count_only_submitted_ratings_and_unrated_films_come_last(app):
    admin, [(j0, _), (j1, _)] = judged_pool(app)
    jrate(j0, "f1", 9, 9, 9)
    jrate(j0, "f0", 3, 3, 3); jrate(j1, "f0", 6, 6, 6)
    d = admin.get("/api/admin/judges-pool/results").get_json()
    assert [(f["identifier"], f["rank"], f["average"], f["reviews"]) for f in d["films"]] == [
        ("f1", 1, 27.0, 1), ("f0", 2, 13.5, 2), ("f2", None, None, 0)]
    assert d["complete"] is False and d["ratings"] == 3


def test_only_people_with_the_judge_role_count_and_a_reviewers_rating_of_a_pool_film_does_not(app):
    admin, [(j0, jid0)] = judged_pool(app, judges=1)
    jrate(j0, "f0", 6, 6, 6)
    d = admin.get("/api/admin/judges-pool/results").get_json()
    assert next(f for f in d["films"] if f["identifier"] == "f0")["reviews"] == 1      # not the 2 reviewers' ratings
    app.repos["users"].set_roles(jid0, ["admin"])                                       # no longer a judge
    d = admin.get("/api/admin/judges-pool/results").get_json()
    assert d["judges"] == 0 and d["ratings"] == 0 and d["complete"] is False


def test_a_judges_reviewing_rating_is_never_counted_as_a_judging_rating(app):
    admin, revs = build(app, [[2, 2], [9, 9]])
    rev_uid = app.repos["users"].get_by_email("r0@example.com")["id"]
    app.repos["users"].set_roles(rev_uid, ["reviewer", "judge"])
    admin.post("/api/admin/judges-pool", json={"count": 1})                                # pool: f1
    admin.post("/api/admin/judges-pool/assign")
    d = admin.get("/api/admin/judges-pool/results").get_json()
    f1 = d["films"][0]
    assert (f1["identifier"], f1["reviews"], f1["average"]) == ("f1", 0, None)             # nothing judged yet
    assert f1["reviewers_average"] == 27.0                                                 # the reviewers' average is untouched
    assert (d["judges"], d["ratings"], d["complete"]) == (1, 0, False)
    login_as(app, rev_uid).post("/api/films/f1/ratings", json={"scores": all_scores(4), "round": "judges"})
    d = admin.get("/api/admin/judges-pool/results").get_json()
    f1 = d["films"][0]
    assert (f1["reviews"], f1["average"], f1["reviewers_average"]) == (1, 12.0, 27.0)      # two separate numbers
    assert (d["ratings"], d["complete"]) == (1, True)


def test_judges_results_need_a_pool_and_an_admin(app, client):
    admin, _ = build(app, [[5, 5], [6, 6]])
    r = admin.get("/api/admin/judges-pool/results")
    assert r.status_code == 409 and r.get_json()["code"] == "no_pool"
    assert admin.get("/api/admin/judges-pool/results.csv").status_code == 409
    other, _ = make_user(app, "o@example.com", ["reviewer", "judge"])
    for path in ("/api/admin/judges-pool/results", "/api/admin/judges-pool/results.csv"):
        assert client.get(path).status_code == 401
        assert other.get(path).status_code == 403


def test_judges_results_csv(app):
    admin, [(j0, _), (j1, _)] = judged_pool(app)
    jrate(j0, "f0", 10, 10, 10); jrate(j1, "f0", 8, 8, 8)
    r = admin.get("/api/admin/judges-pool/results.csv")
    assert r.mimetype == "text/csv" and "judges_results.csv" in r.headers["Content-Disposition"]
    rows = list(csv.reader(io.StringIO(r.get_data(as_text=True))))
    assert rows[0] == ["rank", "title", "creator", "judges_average", "judges_aesthetic_average", "judges_sound_average",
                       "judges_appeal_average", "judges_rated", "reviewers_average", "identifier", "description",
                       "public_domain_works", "ai_disclosure"]
    assert rows[1][:9] == ["1", "Film 0", "", "27.0", "9.0", "9.0", "9.0", "2", "3.0"]
    assert rows[2][0] == "" and rows[2][3] == ""                 # unrated films have no rank or average
    assert len(rows) == 4


# ---- adding and removing finalists by hand -----------------------------------------------------------------

def pool_of(app):
    return sorted(r["ia_identifier"] for r in app.db.fetchall("SELECT ia_identifier FROM films WHERE in_judges_pool = 1"))


def by_hand(app):
    return sorted(r["ia_identifier"] for r in app.db.fetchall("SELECT ia_identifier FROM films WHERE added_by_hand = 1"))


def test_a_film_can_be_added_by_hand_and_is_marked(app):
    admin, _ = build(app, [[10, 10], [9, 9], [8, 8], [4, 4]])                     # f0 > f1 > f2 > f3
    r = admin.post("/api/admin/judges-pool", json={"count": 2, "add": ["f3"]})
    assert r.status_code == 201
    assert r.get_json() == {"ok": True, "count": 3, "automatic": 2, "added": ["f3"], "removed": []}
    assert pool_of(app) == ["f0", "f1", "f3"] and by_hand(app) == ["f3"]
    films = {f["identifier"]: f for f in admin.get("/api/admin/rankings").get_json()["films"]}
    assert films["f3"]["added_by_hand"] is True and films["f0"]["added_by_hand"] is False
    rows = {r["identifier"]: r for r in admin.get("/api/admin/results/films").get_json()["rows"]}
    assert rows["f3"]["in_judges_pool"] and rows["f3"]["added_by_hand"] and not rows["f1"]["added_by_hand"]
    pool = admin.get("/api/admin/judges-pool").get_json()
    assert sorted(f["identifier"] for f in pool["films"]) == ["f0", "f1", "f3"]
    assert next(f for f in pool["films"] if f["identifier"] == "f3")["added_by_hand"] is True


def test_a_finalist_can_be_removed_before_confirming(app):
    admin, _ = build(app, [[10, 10], [9, 9], [8, 8], [4, 4]])
    r = admin.post("/api/admin/judges-pool", json={"count": 3, "remove": ["f1"]})
    assert r.status_code == 201 and r.get_json()["count"] == 2 and r.get_json()["removed"] == ["f1"]
    assert pool_of(app) == ["f0", "f2"] and by_hand(app) == []


def test_hand_adding_is_the_way_out_of_a_tie(app):
    admin, _ = build(app, [[10, 10], [10, 10], [8, 8], [8, 8], [8, 8], [4, 4]])      # f2, f3, f4 tie after the top two
    assert admin.post("/api/admin/judges-pool", json={"count": 3}).status_code == 409   # the tie rule still holds ...
    r = admin.post("/api/admin/judges-pool", json={"count": 2, "add": ["f2", "f3", "f4"]})   # ... so take the tied films by hand
    assert r.status_code == 201 and r.get_json()["count"] == 5
    assert pool_of(app) == ["f0", "f1", "f2", "f3", "f4"] and by_hand(app) == ["f2", "f3", "f4"]


def test_adding_a_film_that_is_already_in_the_top_films_changes_nothing(app):
    admin, _ = build(app, [[10, 10], [9, 9], [8, 8]])
    r = admin.post("/api/admin/judges-pool", json={"count": 2, "add": ["f0", "f2", "f2"]})
    assert r.get_json()["added"] == ["f2"] and r.get_json()["count"] == 3
    assert by_hand(app) == ["f2"]


@pytest.mark.parametrize("body", [{"count": 2, "add": ["nope"]}, {"count": 2, "remove": ["f3"]}, {"count": 2, "add": "f3"},
                                  {"count": 2, "remove": [1]}, {"count": 2, "add": ["f3"], "remove": ["f3"]},
                                  {"count": 2, "remove": ["f0", "f1"]}])
def test_bad_adds_and_removes_are_refused_and_change_nothing(app, body):
    admin, _ = build(app, [[10, 10], [9, 9], [8, 8], [4, 4]])
    assert admin.post("/api/admin/judges-pool", json=body).status_code == 400
    assert pool_of(app) == [] and by_hand(app) == []


def test_hand_adding_waits_for_every_film_to_be_reviewed(app):
    admin, _ = build(app, [[10, 10], [9, 9], [None, None]])
    r = admin.post("/api/admin/judges-pool", json={"count": 1, "add": ["f2"]})
    assert r.status_code == 409 and r.get_json()["code"] == "reviews_missing"
    assert pool_of(app) == []


def test_clearing_the_finalists_forgets_which_were_added_by_hand(app):
    admin, _ = build(app, [[10, 10], [9, 9], [4, 4]])
    admin.post("/api/admin/judges-pool", json={"count": 1, "add": ["f2"]})
    assert by_hand(app) == ["f2"]
    assert admin.delete("/api/admin/judges-pool").status_code == 200
    assert pool_of(app) == [] and by_hand(app) == []
    assert admin.post("/api/admin/judges-pool", json={"count": 2}).status_code == 201     # can choose again
    assert by_hand(app) == []


def test_reviewing_closes_when_the_finalists_are_confirmed_even_before_the_judges_get_them(app):
    admin, reviewers = build(app, [[10, 10], [9, 9]])
    assert admin.post("/api/admin/judges-pool", json={"count": 1}).status_code == 201
    r = reviewers[0].post("/api/films/f0/ratings", json={"scores": all_scores(3)})
    assert r.status_code == 409 and r.get_json()["code"] == "reviewing_closed"


def test_a_backup_made_before_the_hand_added_mark_still_restores(app):
    admin, _ = build(app, [[10, 10], [9, 9], [4, 4]])
    admin.post("/api/admin/judges-pool", json={"count": 1, "add": ["f2"]})
    backup = admin.get("/api/admin/db/backup").get_json()
    for film in backup["tables"]["films"]:
        film.pop("added_by_hand")                                  # (older backups have no such column)
    backup["schema_version"] = 7
    assert admin.post("/api/admin/db/restore?email=false", json=backup).status_code == 200
    assert pool_of(app) == ["f0", "f2"] and by_hand(app) == []


# ---- editing the finalists after confirming, until the judges have them ------------------------------------

def edit(admin, **body):
    return admin.patch("/api/admin/judges-pool", json=body)


def test_finalists_can_be_added_and_removed_after_confirming_until_the_judges_have_them(app):
    admin, _ = build(app, [[10, 10], [9, 9], [8, 8], [4, 4]])
    make_user(app, "j@example.com", ["judge"])
    assert admin.post("/api/admin/judges-pool", json={"count": 2}).status_code == 201       # f0, f1
    r = edit(admin, add=["f3"], remove=["f1"])
    assert r.status_code == 200 and r.get_json() == {"ok": True, "count": 2, "added": ["f3"], "removed": ["f1"]}
    assert pool_of(app) == ["f0", "f3"] and by_hand(app) == ["f3"]
    assert edit(admin, add=["f1", "f0"]).get_json()["added"] == ["f1"]                      # f0 is a finalist already: ignored
    assert pool_of(app) == ["f0", "f1", "f3"] and by_hand(app) == ["f1", "f3"]
    assert edit(admin, remove=["f3"]).status_code == 200 and by_hand(app) == ["f1"]         # (the mark goes with the film)
    assert admin.post("/api/admin/judges-pool/assign").status_code == 200                   # now the judges have them ...
    r = edit(admin, add=["f2"])
    assert r.status_code == 409 and r.get_json()["code"] == "finalists_given"               # ... and the list is fixed
    assert pool_of(app) == ["f0", "f1"]


def test_editing_the_finalists_needs_finalists_and_sensible_changes(app):
    admin, _ = build(app, [[10, 10], [9, 9], [8, 8]])
    r = edit(admin, add=["f2"])
    assert r.status_code == 409 and r.get_json()["code"] == "no_pool"
    admin.post("/api/admin/judges-pool", json={"count": 2})
    for body in ({"add": ["nope"]}, {"remove": ["f2"]}, {"add": "f2"}, {"add": ["f2"], "remove": ["f2"]}, {"remove": ["f0", "f1"]}):
        assert edit(admin, **body).status_code == 400, body
    assert pool_of(app) == ["f0", "f1"]
    assert edit(admin).status_code == 200                                                    # nothing to change is fine


def test_editing_the_finalists_is_admin_only(app, client):
    admin, reviewers = build(app, [[10, 10], [9, 9]])
    admin.post("/api/admin/judges-pool", json={"count": 1})
    assert client.patch("/api/admin/judges-pool", json={}).status_code == 401
    assert reviewers[0].patch("/api/admin/judges-pool", json={"add": ["f1"]}).status_code == 403
