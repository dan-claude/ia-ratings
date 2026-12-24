"""The admin's Results page: the films and every rating as tables, with filters, sorting, paging and CSV downloads."""
import csv
import io

import pytest

from server.tests.helpers import all_scores, login_as, make_user, seed_film


def sc(a, s, p):
    return {"aesthetic": a, "sound": s, "appeal": p}


@pytest.fixture()
def data(app):
    """Admin, three reviewers and a judge; four films (one unrated); ratings with comments and fixed times."""
    admin, _ = make_user(app, "admin@example.org", ["admin"])
    people = {n: make_user(app, f"{n}@example.org", roles) for n, roles in
              (("ann", ["reviewer"]), ("bob", ["reviewer"]), ("cy", ["reviewer", "judge"]))}
    for i, (title, creator) in enumerate((("Alpha Film", "Maker One"), ("Beta Film", "Maker Two"),
                                          ("Gamma Film", "=Evil Maker"), ("Delta Film", "Maker Four"))):
        seed_film(app, f"film-{i}", title, creator=creator)
        for n, (_c, uid) in people.items():
            app.repos["assignments"].add(uid, i + 1, "reviewers")
    ratings = [  # (person, film index, scores, comment, saved at)
        ("ann", 0, sc(10, 8, 6), "Wonderful 100% sound", "2026-12-01 10:00:00"),
        ("bob", 0, sc(8, 8, 8), "", "2026-12-01 11:00:00"),
        ("ann", 1, sc(4, 4, 4), "meh_ok", "2026-12-01 12:00:00"),
        ("bob", 1, sc(6, 4, 2), "", "2026-12-01 13:00:00"),
        ("ann", 2, sc(9, 9, 9), "=SUM(A1) formula", "2026-12-01 14:00:00"),
    ]
    for who, i, s, comment, when in ratings:
        r = people[who][0].post(f"/api/films/film-{i}/ratings", json={"scores": s, "comment": comment})
        assert r.status_code == 200
    conn = app.db.connect()
    with conn:
        for n, (who, i, s, comment, when) in enumerate(ratings, 1):
            conn.execute("UPDATE ratings SET created_at = ?, updated_at = ? WHERE id = ?", (when, when, n))
    conn.close()
    return admin, people


def rows(client, path):
    return client.get(path).get_json()["rows"]


def csv_rows(client, path):
    r = client.get(path)
    assert r.mimetype == "text/csv"
    return list(csv.DictReader(io.StringIO(r.get_data(as_text=True))))


# ---- the films table --------------------------------------------------------------------------------------------

def test_the_films_table_has_exact_averages_in_rank_order_and_unrated_films_last(data):
    admin, _ = data
    d = admin.get("/api/admin/results/films").get_json()
    assert (d["total_films"], d["shown"]) == (4, 4)
    got = [(r["rank"], r["title"], r["reviews"], r["average"]) for r in d["rows"]]
    assert got == [(1, "Gamma Film", 1, 27.0), (2, "Alpha Film", 2, 24.0), (3, "Beta Film", 2, 12.0), (None, "Delta Film", 0, None)]
    alpha = d["rows"][1]
    assert alpha["category_averages"] == {"aesthetic": 9.0, "sound": 8.0, "appeal": 7.0} and alpha["creator"] == "Maker One"


def test_the_films_table_can_be_searched_and_sorted(data):
    admin, _ = data
    titles = lambda path: [r["title"] for r in rows(admin, path)]
    assert titles("/api/admin/results/films?q=MAKER t") == ["Beta Film"]                  # creator, ignoring case
    assert titles("/api/admin/results/films?q=film-3") == ["Delta Film"]                  # identifier
    assert titles("/api/admin/results/films?q=zzz") == []
    assert titles("/api/admin/results/films?sort=title") == ["Alpha Film", "Beta Film", "Delta Film", "Gamma Film"]
    assert titles("/api/admin/results/films?sort=title&dir=desc") == ["Gamma Film", "Delta Film", "Beta Film", "Alpha Film"]
    assert titles("/api/admin/results/films?sort=aesthetic") == ["Alpha Film", "Gamma Film", "Beta Film", "Delta Film"]     # numbers: highest first; the 9.0 tie is alphabetical
    assert titles("/api/admin/results/films?sort=aesthetic&dir=asc") == ["Beta Film", "Alpha Film", "Gamma Film", "Delta Film"]   # unrated still last
    assert titles("/api/admin/results/films?sort=reviews") == ["Alpha Film", "Beta Film", "Gamma Film", "Delta Film"]


def test_the_films_csv_has_the_same_rows_in_the_same_order_and_neutralises_formulas(data):
    admin, _ = data
    out = csv_rows(admin, "/api/admin/results/films.csv")
    assert list(out[0]) == ["rank", "title", "creator", "reviews", "aesthetic_average", "sound_average", "appeal_average", "total_average", "identifier"]
    assert [r["title"] for r in out] == ["Gamma Film", "Alpha Film", "Beta Film", "Delta Film"]
    assert out[1]["aesthetic_average"] == "9.0" and out[1]["total_average"] == "24.0" and out[3]["rank"] == "" and out[3]["total_average"] == ""
    assert out[0]["creator"] == "'=Evil Maker"                                           # formulas neutralised
    only = csv_rows(admin, "/api/admin/results/films.csv?q=beta&sort=title")
    assert [r["title"] for r in only] == ["Beta Film"]                                     # the download follows the filter


def test_bad_films_parameters_are_refused(data):
    admin, _ = data
    for q in ("sort=nope", "dir=sideways"):
        assert admin.get(f"/api/admin/results/films?{q}").status_code == 400
        assert admin.get(f"/api/admin/results/films.csv?{q}").status_code == 400


# ---- the ratings table --------------------------------------------------------------------------------------------

def test_the_ratings_table_lists_every_rating_newest_first_with_its_scores(data):
    admin, _ = data
    d = admin.get("/api/admin/results/ratings").get_json()
    assert d["total"] == 5 and (d["limit"], d["offset"]) == (50, 0)
    first = d["rows"][0]
    assert (first["email"], first["title"], first["round"], first["total"]) == ("ann@example.org", "Gamma Film", "reviewers", 27)
    assert first["scores"] == sc(9, 9, 9) and first["comment"] == "=SUM(A1) formula" and first["updated_at"] == "2026-12-01T14:00:00Z"
    assert first["edited"] is False
    assert [r["email"] for r in d["rows"]] == ["ann@example.org", "bob@example.org", "ann@example.org", "bob@example.org", "ann@example.org"]
    assert [p["email"] for p in d["people"]] == ["ann@example.org", "bob@example.org"]    # who has rated, for the filter


def test_a_changed_rating_is_marked_edited_and_moves_to_the_top(data):
    admin, people = data
    r = people["bob"][0].post("/api/films/film-0/ratings", json={"scores": sc(1, 1, 1), "comment": "changed"})
    assert r.get_json()["saved"] == "updated"
    d = admin.get("/api/admin/results/ratings").get_json()
    top = d["rows"][0]
    assert (top["email"], top["title"], top["total"], top["comment"], top["edited"]) == ("bob@example.org", "Alpha Film", 3, "changed", True)
    assert [r["edited"] for r in d["rows"]].count(True) == 1
    out = csv_rows(admin, "/api/admin/results/ratings.csv")
    assert [r["edited"] for r in out].count("yes") == 1 and out[0]["last_saved"] != out[0]["first_saved"]


def test_paging_and_totals(data):
    admin, _ = data
    p1 = admin.get("/api/admin/results/ratings?limit=2").get_json()
    p2 = admin.get("/api/admin/results/ratings?limit=2&offset=2").get_json()
    p3 = admin.get("/api/admin/results/ratings?limit=2&offset=4").get_json()
    assert p1["total"] == p2["total"] == p3["total"] == 5
    ids = [r["id"] for r in p1["rows"] + p2["rows"] + p3["rows"]]
    assert ids == [5, 4, 3, 2, 1] and len(p3["rows"]) == 1
    assert admin.get("/api/admin/results/ratings?offset=99").get_json()["rows"] == []


def test_each_filter(data):
    admin, people = data
    ann, bob = people["ann"][1], people["bob"][1]
    titles = lambda qs: [(r["email"][:3], r["title"][:5]) for r in rows(admin, f"/api/admin/results/ratings?{qs}&sort=updated&dir=asc")]
    assert titles(f"person={bob}") == [("bob", "Alpha"), ("bob", "Beta ")]
    assert titles("has_comment=1") == [("ann", "Alpha"), ("ann", "Beta "), ("ann", "Gamma")]
    assert titles("q=wonderful") == [("ann", "Alpha")]                                      # comment, ignoring case
    assert titles("q=gamma") == [("ann", "Gamma")]                                          # film title
    assert titles("q=film-1") == [("ann", "Beta "), ("bob", "Beta ")]                      # film identifier
    assert titles("q=BOB@") == [("bob", "Alpha"), ("bob", "Beta ")]                        # person
    assert titles(f"person={ann}&has_comment=1&q=meh") == [("ann", "Beta ")]               # together
    assert titles("round=judges") == []


def test_a_search_for_a_percent_or_underscore_matches_only_that_character(data):
    admin, _ = data
    assert [r["comment"] for r in rows(admin, "/api/admin/results/ratings?q=100%25")] == ["Wonderful 100% sound"]
    assert [r["comment"] for r in rows(admin, "/api/admin/results/ratings?q=meh_")] == ["meh_ok"]
    assert rows(admin, "/api/admin/results/ratings?q=%25") != [] and len(rows(admin, "/api/admin/results/ratings?q=%25")) == 1   # not "everything"
    assert len(rows(admin, "/api/admin/results/ratings?q=_")) == 1


def test_both_rounds_of_one_person_are_separate_rows_and_filterable(data):
    admin, people = data
    cy, cid = people["cy"]
    cy.post("/api/films/film-0/ratings", json={"scores": sc(7, 7, 7), "comment": "as reviewer"})
    conn = admin.application.db.connect()
    with conn:
        conn.execute("INSERT INTO finalists (party_id, film_id) SELECT 1, id FROM films WHERE ia_identifier = 'film-0'")
        conn.execute("INSERT INTO assignments (party_id, user_id, film_id, round) VALUES (1, ?, 1, 'judges')", (cid,))
    conn.close()
    cy.post("/api/films/film-0/ratings", json={"scores": sc(2, 2, 2), "comment": "as judge", "round": "judges"})
    both = [(r["round"], r["total"]) for r in rows(admin, f"/api/admin/results/ratings?person={cid}&sort=round&dir=asc")]
    assert both == [("judges", 6), ("reviewers", 21)]
    assert [r["comment"] for r in rows(admin, "/api/admin/results/ratings?round=judges")] == ["as judge"]


def test_sorting(data):
    admin, _ = data
    names = lambda qs: [(r["email"][:3], r["title"][:5], r["total"]) for r in rows(admin, f"/api/admin/results/ratings?{qs}")]
    assert [t for _, _, t in names("sort=total&dir=asc")] == [12, 12, 24, 24, 27]
    assert [t for _, _, t in names("sort=total&dir=desc")] == [27, 24, 24, 12, 12]
    assert [x[1] for x in names("sort=film&dir=asc")] == ["Alpha", "Alpha", "Beta ", "Beta ", "Gamma"]
    assert [x[0] for x in names("sort=person&dir=asc")] == ["ann", "ann", "ann", "bob", "bob"]
    assert names("sort=aesthetic&dir=desc")[0] == ("ann", "Alpha", 24)                       # 10
    assert [x[2] for x in names("sort=sound&dir=desc")][0] == 27
    assert admin.get("/api/admin/results/ratings?sort=created&dir=asc").get_json()["rows"][0]["id"] == 1


def test_the_ratings_csv_has_every_matching_rating_not_just_one_page_and_follows_the_filter(data):
    admin, people = data
    allrows = csv_rows(admin, "/api/admin/results/ratings.csv?limit=1&offset=3")             # paging is ignored: it's a download
    assert len(allrows) == 5
    assert list(allrows[0]) == ["last_saved", "first_saved", "edited", "person", "round", "identifier", "title",
                                "aesthetic", "sound", "appeal", "total", "comment"]
    assert allrows[0]["person"] == "ann@example.org" and allrows[0]["total"] == "27" and allrows[0]["comment"] == "'=SUM(A1) formula"
    bob = csv_rows(admin, f"/api/admin/results/ratings.csv?person={people['bob'][1]}&sort=total&dir=asc")
    assert [(r["title"], r["total"]) for r in bob] == [("Beta Film", "12"), ("Alpha Film", "24")]
    assert csv_rows(admin, "/api/admin/results/ratings.csv?has_comment=1&q=meh")[0]["comment"] == "meh_ok"


def test_bad_ratings_parameters_are_refused(data):
    admin, _ = data
    for qs in ("sort=nope", "dir=up", "round=finals", "limit=0", "limit=201", "limit=abc", "offset=-1", "offset=x", "person=me"):
        assert admin.get(f"/api/admin/results/ratings?{qs}").status_code == 400, qs
    for qs in ("sort=nope", "dir=up", "round=finals", "person=me"):
        assert admin.get(f"/api/admin/results/ratings.csv?{qs}").status_code == 400, qs


def test_only_admins_see_the_results(app, client, data):
    rev = data[1]["ann"][0]
    for path in ("/api/admin/results/films", "/api/admin/results/films.csv",
                 "/api/admin/results/ratings", "/api/admin/results/ratings.csv"):
        assert client.get(path).status_code == 401, path
        assert rev.get(path).status_code == 403, path                                        # comments stay admin-only


# ---- sorting by round, the finalist count and the cut-off line ----------------------------------------------

def test_sorting_by_round_puts_the_highest_total_first_inside_each_round(app, data):
    admin, people = data
    cy, cid = people["cy"]
    # a judge's own ratings of two pool films, in the judging round
    conn = app.db.connect()
    with conn:
        conn.execute("INSERT INTO finalists (party_id, film_id) SELECT 1, id FROM films WHERE ia_identifier IN ('film-0', 'film-1', 'film-2')")
    conn.close()
    for i in (0, 1, 2):
        app.repos["assignments"].add(cid, i + 1, "judges")
    for i, s in ((0, sc(5, 5, 5)), (1, sc(9, 9, 9)), (2, sc(7, 7, 7))):
        assert cy.post(f"/api/films/film-{i}/ratings", json={"scores": s, "round": "judges"}).status_code == 200
    for direction in ("asc", "desc"):
        got = [(r["round"], r["total"]) for r in rows(admin, f"/api/admin/results/ratings?sort=round&dir={direction}")]
        for rnd in ("reviewers", "judges"):
            totals = [t for r, t in got if r == rnd]
            assert totals == sorted(totals, reverse=True), (direction, rnd, got)
        assert [r for r, _ in got] == sorted((r for r, _ in got), reverse=direction == "desc")
    # other sorts keep their own order
    by_total = [r["total"] for r in rows(admin, "/api/admin/results/ratings?sort=total&dir=asc")]
    assert by_total == sorted(by_total)


# The main contest's settings: what a fresh database holds (two reviewers per film and the judging round are fixed there).
MAIN_SETTINGS = {"finalist_count": 20, "watch_time_enabled": True, "reviews_per_film": 2, "judging_enabled": True,
                 "participants_start_with_film": False, "film_scope": "all"}


def test_the_finalist_count_is_a_setting_that_defaults_to_20(app, data):
    admin, _ = data
    assert admin.get("/api/admin/settings").get_json() == MAIN_SETTINGS
    assert admin.get("/api/admin/results/films").get_json()["finalist_count"] == 20
    r = admin.put("/api/admin/settings", json={"finalist_count": 3})
    assert r.status_code == 200 and r.get_json() == {**MAIN_SETTINGS, "finalist_count": 3}
    assert admin.get("/api/admin/settings").get_json()["finalist_count"] == 3
    assert admin.get("/api/admin/results/films").get_json()["finalist_count"] == 3


@pytest.mark.parametrize("body", [{"finalist_count": 0}, {"finalist_count": 1001}, {"finalist_count": "5"},
                                  {"finalist_count": True}, {"finalist_count": 2.5}, {"nope": 1}, [1]])
def test_bad_settings_are_refused_and_change_nothing(app, data, body):
    admin, _ = data
    assert admin.put("/api/admin/settings", json=body).status_code == 400
    assert admin.get("/api/admin/settings").get_json() == MAIN_SETTINGS


def test_settings_are_admin_only(app, data):
    _, people = data
    ann = people["ann"][0]
    assert ann.get("/api/admin/settings").status_code == 403
    assert ann.put("/api/admin/settings", json={"finalist_count": 5}).status_code == 403
    assert app.test_client().get("/api/admin/settings").status_code == 401


def test_the_pool_preview_defaults_to_the_finalist_count(app, data):
    admin, people = data
    # every film needs its two reviews before the preview works: rate the rest
    for who in ("ann", "bob"):
        for i in range(4):
            people[who][0].post(f"/api/films/film-{i}/ratings", json={"scores": sc(3 + i, 3, 3)})
    admin.put("/api/admin/settings", json={"finalist_count": 2})
    assert admin.get("/api/admin/judges-pool/preview").get_json()["count"] == 2
    assert admin.get("/api/admin/judges-pool/preview?count=3").get_json()["count"] == 3


def test_settings_travel_in_a_backup(app, data):
    admin, _ = data
    admin.put("/api/admin/settings", json={"finalist_count": 7})
    backup = admin.get("/api/admin/db/backup").get_json()
    assert backup["tables"]["settings"] == [{"party_id": 1, "key": "finalist_count", "value": "7"}]
    admin.put("/api/admin/settings", json={"finalist_count": 12})
    assert admin.post("/api/admin/db/restore?email=false", json=backup).status_code == 200
    assert admin.get("/api/admin/settings").get_json()["finalist_count"] == 7
