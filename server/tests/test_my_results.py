"""My ranked films: every reviewer's and judge's own ranked list, one block per round, and its CSV export."""
import csv
import io

from server.tests.helpers import all_scores, assign, login_as, make_user, seed_film


def pool_setup(app, n_pool=4, judges=1):
    """n_pool pool films (f0..), two reviewers who rated everything the same, and `judges` judges
    who have been given the pool. Returns (admin, [(judge client, uid)])."""
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    revs = [make_user(app, f"r{i}@example.com", ["reviewer"]) for i in range(2)]
    for i in range(n_pool):
        seed_film(app, f"f{i}", f"Film {i}", creator=f"Maker {i}")
    admin.post("/api/admin/distribute")
    for c, _ in revs:
        for i in range(n_pool):
            c.post(f"/api/films/f{i}/ratings", json={"scores": {"aesthetic": 5, "sound": 5, "appeal": 5}})
    js = [make_user(app, f"j{i}@example.com", ["judge"]) for i in range(judges)]
    assert admin.post("/api/admin/judges-pool", json={"count": n_pool}).status_code == 201
    admin.post("/api/admin/judges-pool/assign")
    return admin, js


def rate(c, ident, a, s, p, comment="", **extra):
    r = c.post(f"/api/films/{ident}/ratings", json={"scores": {"aesthetic": a, "sound": s, "appeal": p}, "comment": comment, **extra})
    assert r.status_code == 200
    return r


def block(client, round):
    """The caller's block for one round, or None."""
    return next((b for b in client.get("/api/me/results").get_json()["rounds"] if b["round"] == round), None)


# ---- a judge's list (the judging round) ------------------------------------------------------

def test_the_list_is_ranked_by_total_with_ties_sharing_a_rank_and_listed_alphabetically(app):
    admin, [(j, _)] = pool_setup(app, 5)
    rate(j, "f0", 10, 10, 10, "Best")          # 30
    rate(j, "f1", 5, 5, 5)                     # 15
    rate(j, "f2", 6, 6, 3)                     # 15  (tie with f1)
    rate(j, "f3", 1, 1, 1)                     # 3
    rate(j, "f4", 9, 9, 9)                     # 27
    d = j.get("/api/me/results").get_json()
    assert [b["round"] for b in d["rounds"]] == ["judges"]                       # a judge-only person has no reviewing block
    b = d["rounds"][0]
    assert [(f["identifier"], f["rank"], f["total"]) for f in b["films"]] == [
        ("f0", 1, 30), ("f4", 2, 27), ("f1", 3, 15), ("f2", 3, 15), ("f3", 5, 3)]
    assert (b["label"], b["assigned"], b["rated"], b["complete"], b["locked"]) == ("Judging", 5, 5, True, False)
    assert b["films"][0] == {"identifier": "f0", "title": "Film 0", "creator": "Maker 0", "archiveUrl": "https://archive.org/details/f0",
                             "scores": {"aesthetic": 10, "sound": 10, "appeal": 10}, "total": 30, "comment": "Best", "round": "judges",
                             "rank": 1}


def test_partial_progress_is_not_complete(app):
    admin, [(j, _)] = pool_setup(app, 3)
    b = block(j, "judges")
    assert (b["assigned"], b["rated"], b["complete"], b["films"]) == (3, 0, False, [])        # holds films, none rated yet
    rate(j, "f1", 4, 4, 4)
    b = block(j, "judges")
    assert (b["rated"], b["complete"], [f["identifier"] for f in b["films"]]) == (1, False, ["f1"])


def test_only_the_callers_own_ratings_are_listed(app):
    admin, [(j1, _), (j2, _)] = pool_setup(app, 2, judges=2)
    rate(j1, "f0", 10, 10, 10)
    rate(j2, "f0", 1, 1, 1)
    assert [f["total"] for f in block(j1, "judges")["films"]] == [30]
    assert [f["total"] for f in block(j2, "judges")["films"]] == [3]
    assert [f["total"] for f in block(login_as(app, 2), "reviewers")["films"]] == [15, 15]   # a reviewer: only their own two


def test_judging_films_outside_the_pool_are_not_listed(app):
    admin, [(j, jid)] = pool_setup(app, 2)
    other = seed_film(app, "extra", "Extra")
    app.repos["assignments"].add(jid, other, "judges")        # a judging-round film that is not in the pool
    rate(j, "extra", 9, 9, 9)
    assert block(j, "judges")["films"] == []


def test_a_judge_who_also_reviewed_a_pool_film_rates_it_again_separately(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    a, aid = make_user(app, "a@example.com", ["reviewer"])
    b, bid = make_user(app, "b@example.com", ["reviewer"])
    for i in range(2):
        seed_film(app, f"f{i}", f"Film {i}")
    admin.post("/api/admin/distribute")
    for c in (a, b):
        c.post("/api/films/f0/ratings", json={"scores": {"aesthetic": 8, "sound": 8, "appeal": 8}, "comment": "reviewing round"})
        c.post("/api/films/f1/ratings", json={"scores": {"aesthetic": 2, "sound": 2, "appeal": 2}})
    app.repos["users"].set_roles(aid, ["reviewer", "judge"])
    assert admin.post("/api/admin/judges-pool", json={"count": 1}).status_code == 201     # pool: f0
    admin.post("/api/admin/judges-pool/assign")
    # Their reviewing rating is NOT their judging rating: the judging copy starts blank.
    d = a.get("/api/me/results").get_json()
    assert [(x["round"], x["assigned"], x["rated"], x["complete"]) for x in d["rounds"]] == [("reviewers", 2, 2, True), ("judges", 1, 0, False)]
    assert d["rounds"][1]["films"] == []
    jl = a.get("/api/me/films").get_json()["films"]
    assert [(f["identifier"], f["round"], f["in_judges_pool"], f["status"]) for f in jl] == [
        ("f0", "reviewers", True, "rated"), ("f0", "judges", True, "assigned"), ("f1", "reviewers", False, "rated")]
    nxt = a.get("/api/films/next").get_json()
    assert (nxt["identifier"], nxt["round"], nxt["status"]) == ("f0", "judges", "seen")     # only the judging copy is left
    # Posting without a round means the reviewing copy, which is closed now that the pool exists; the judging copy needs its round.
    assert a.post("/api/films/f0/ratings", json={"scores": all_scores(1)}).status_code == 409
    assert a.post("/api/films/f0/ratings", json={"scores": {"aesthetic": 10, "sound": 10, "appeal": 9}, "comment": "judging round", "round": "judges"}).status_code == 200
    d = a.get("/api/me/results").get_json()
    rev, jud = d["rounds"]
    assert (jud["rated"], jud["complete"]) == (1, True)
    assert (jud["films"][0]["identifier"], jud["films"][0]["total"], jud["films"][0]["comment"]) == ("f0", 29, "judging round")
    # ... and the reviewing list is exactly as it was: separate scores, separate ranking
    assert [(f["identifier"], f["total"], f["comment"]) for f in rev["films"]] == [("f0", 24, "reviewing round"), ("f1", 6, "")]
    assert app.repos["ratings"].get_for_user_film(aid, 1, "reviewers") == {"scores": {"aesthetic": 8, "sound": 8, "appeal": 8}, "comment": "reviewing round"}
    assert a.get("/api/films/next").get_json()["code"] == "all_rated"


# ---- a reviewer's list (the reviewing round) --------------------------------------------------

def test_a_reviewer_has_a_reviewing_list_before_any_pool_exists(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    revs = [make_user(app, f"r{i}@example.com", ["reviewer"]) for i in range(2)]
    for i in range(3):
        seed_film(app, f"f{i}", f"Film {i}", creator=f"Maker {i}")
    admin.post("/api/admin/distribute")
    c = revs[0][0]
    b = block(c, "reviewers")
    assert (b["label"], b["assigned"], b["rated"], b["complete"], b["locked"], b["films"]) == ("Reviewing", 3, 0, False, False, [])
    rate(c, "f0", 7, 7, 7, "so-so")
    rate(c, "f2", 9, 8, 10, "great")
    b = block(c, "reviewers")
    assert [(f["rank"], f["identifier"], f["total"], f["comment"]) for f in b["films"]] == [(1, "f2", 27, "great"), (2, "f0", 21, "so-so")]
    assert (b["rated"], b["complete"]) == (2, False)
    assert block(c, "judges") is None                                            # no judging block for a reviewer


def test_someone_with_no_films_has_no_blocks(app):
    c, _ = make_user(app, "new@example.com", ["reviewer"])
    assert c.get("/api/me/results").get_json() == {"rounds": []}                 # the page then says "you haven't rated any films yet"


def test_the_reviewing_list_is_marked_locked_while_the_pool_exists(app):
    admin, [(j, jid)] = pool_setup(app, 2)
    rid = app.repos["users"].get_by_email("r0@example.com")["id"]
    r0 = login_as(app, rid)
    assert block(r0, "reviewers")["locked"] is True
    assert admin.delete("/api/admin/judges-pool").status_code == 200             # clearing the pool reopens reviewing
    assert block(r0, "reviewers")["locked"] is False


def test_an_edit_moves_a_film_in_the_ranking(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    c, uid = make_user(app, "r@example.com", ["reviewer"])
    for i in range(2):
        seed_film(app, f"f{i}", f"Film {i}")
        assign(app, uid, i + 1)
    rate(c, "f0", 9, 9, 9)
    rate(c, "f1", 5, 5, 5)
    assert [f["identifier"] for f in block(c, "reviewers")["films"]] == ["f0", "f1"]
    rate(c, "f1", 10, 10, 10, "changed my mind")
    assert [(f["identifier"], f["total"], f["comment"]) for f in block(c, "reviewers")["films"]] == [("f1", 30, "changed my mind"), ("f0", 27, "")]


def test_reviewers_and_judges_can_ask_and_everyone_else_cannot(app, client):
    assert client.get("/api/me/results").status_code == 401
    assert client.get("/api/me/results.csv").status_code == 401
    for roles, status in (([], 404), (["admin"], 403)):                            # no role: not their place; admin alone: no rating role
        c, _ = make_user(app, f"{'-'.join(roles) or 'none'}@example.com", roles)
        assert c.get("/api/me/results").status_code == status, roles
        assert c.get("/api/me/results.csv").status_code == status, roles
    for roles in (["reviewer"], ["judge"], ["admin", "reviewer"], ["admin", "judge"]):
        c, _ = make_user(app, f"{'-'.join(roles)}@example.com", roles)
        assert c.get("/api/me/results").status_code == 200, roles
        assert c.get("/api/me/results.csv").status_code == 200, roles


# ---- the CSV --------------------------------------------------------------------------------

def test_the_export_is_a_csv_of_the_same_list(app):
    admin, [(j, _)] = pool_setup(app, 3)
    rate(j, "f0", 10, 9, 8, 'Lovely, "quoted"\nsecond line')
    rate(j, "f1", 5, 5, 5, "=HYPERLINK(\"http://evil.example\")")
    rate(j, "f2", 1, 2, 3)
    r = j.get("/api/me/results.csv")
    assert r.mimetype == "text/csv" and 'filename="my_ratings.csv"' in r.headers["Content-Disposition"]
    rows = list(csv.reader(io.StringIO(r.get_data(as_text=True))))
    assert rows[0] == ["round", "rank", "title", "creator", "aesthetic", "sound", "appeal", "total", "comment"]
    assert rows[1] == ["judges", "1", "Film 0", "Maker 0", "10", "9", "8", "27", 'Lovely, "quoted"\nsecond line']
    assert rows[2][8] == "'=HYPERLINK(\"http://evil.example\")"                        # formulas neutralised
    assert rows[3] == ["judges", "3", "Film 2", "Maker 2", "1", "2", "3", "6", ""]
    assert len(rows) == 4


def test_the_csv_has_every_round_with_a_round_column_or_just_one(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    a, aid = make_user(app, "a@example.com", ["reviewer"])
    b, bid = make_user(app, "b@example.com", ["reviewer"])
    for i in range(2):
        seed_film(app, f"f{i}", f"Film {i}")
    admin.post("/api/admin/distribute")
    for c in (a, b):
        rate(c, "f0", 8, 8, 8)
        rate(c, "f1", 2, 2, 2)
    app.repos["users"].set_roles(aid, ["reviewer", "judge"])
    admin.post("/api/admin/judges-pool", json={"count": 1})
    admin.post("/api/admin/judges-pool/assign")
    rate(a, "f0", 4, 4, 4, round="judges")
    rows = list(csv.DictReader(io.StringIO(a.get("/api/me/results.csv").get_data(as_text=True))))
    assert [(r["round"], r["rank"], r["title"], r["total"]) for r in rows] == [
        ("reviewers", "1", "Film 0", "24"), ("reviewers", "2", "Film 1", "6"), ("judges", "1", "Film 0", "12")]
    only = list(csv.DictReader(io.StringIO(a.get("/api/me/results.csv?round=judges").get_data(as_text=True))))
    assert [(r["round"], r["total"]) for r in only] == [("judges", "12")]
    assert a.get("/api/me/results.csv?round=finals").status_code == 400


def test_nobody_sees_other_peoples_scores_or_averages(app):
    admin, [(j, _)] = pool_setup(app, 2)
    rate(j, "f0", 7, 7, 7)
    text = j.get("/api/me/results").get_data(as_text=True) + j.get("/api/films/next").get_data(as_text=True)
    assert "average" not in text and "reviews" not in text and "r0@example.com" not in text
