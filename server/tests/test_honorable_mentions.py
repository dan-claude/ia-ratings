"""Honorable mentions: each reviewer or judge picks one film they hold, per place and per round; hosts and the site admin see
everyone's picks. A reviewing pick locks when the finalists are chosen (like reviewing scores); a judging pick never does."""
import json

from server.tests.helpers import add_member, all_scores, assign, make_party, make_user, seed_film, set_pool

URL = "/api/me/honorable-mention"


def two_films_for(app, email="r@example.com", roles=("reviewer",)):
    c, uid = make_user(app, email, list(roles))
    f1, f2 = seed_film(app, "f1", "Alpha"), seed_film(app, "f2", "Beta")
    assign(app, uid, f1)
    assign(app, uid, f2)
    return c, uid, f1, f2


def test_a_reviewer_picks_one_film_and_choosing_another_moves_it(app):
    c, uid, f1, f2 = two_films_for(app)
    assert c.get(URL).get_json() == {"reviewers": None, "judges": None, "locked": {"reviewers": False, "judges": False}}
    r = c.put(URL, json={"identifier": "f1"})
    assert r.status_code == 200 and r.get_json()["replaced"] is None and r.get_json()["round"] == "reviewers"
    assert r.get_json()["honorable_mention"]["is_this"] is True
    r = c.put(URL, json={"identifier": "f2"})
    assert r.get_json()["replaced"] == "f1"
    assert c.get(URL).get_json()["reviewers"]["identifier"] == "f2"
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM honorable_mentions")["n"] == 1      # one pick, not two
    assert c.put(URL, json={"identifier": "f2"}).get_json()["replaced"] is None             # the same film again changes nothing
    assert c.delete(URL + "?round=reviewers").get_json()["removed"] is True
    assert c.get(URL).get_json()["reviewers"] is None
    assert c.delete(URL + "?round=reviewers").get_json()["removed"] is False                # nothing left to remove


def test_only_a_film_you_hold_and_only_for_reviewers_and_judges(app):
    c, uid, f1, f2 = two_films_for(app)
    seed_film(app, "other", "Not mine")
    assert c.put(URL, json={"identifier": "other"}).status_code == 404
    assert c.put(URL, json={"identifier": "nope"}).status_code == 404
    assert c.put(URL, json={}).status_code == 400
    assert c.put(URL, json={"identifier": "f1", "round": "bogus"}).status_code == 400
    assert c.put(URL, json={"identifier": "f1", "round": "judges"}).status_code == 404       # they don't hold it in the judging round
    assert c.delete(URL).status_code == 400                                                  # a round is required
    admin, _ = make_user(app, "a@example.com", ["admin"])                                    # admin alone doesn't rate
    assert admin.get(URL).status_code == 403
    assert admin.put(URL, json={"identifier": "f1"}).status_code == 403
    nobody, _ = make_user(app, "n@example.com")
    assert nobody.put(URL, json={"identifier": "f1"}).status_code == 404       # no role in this place at all


def test_picking_needs_no_rating_and_does_not_touch_scores(app):
    c, uid, f1, f2 = two_films_for(app)
    assert c.put(URL, json={"identifier": "f1"}).status_code == 200                           # not rated yet: fine
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM ratings")["n"] == 0
    assert c.post("/api/films/f1/ratings", json={"scores": all_scores(6), "comment": ""}).status_code == 200
    assert c.get(URL).get_json()["reviewers"]["identifier"] == "f1"                           # rating didn't move the pick


def test_a_person_who_reviews_and_judges_has_a_pick_in_each_round(app):
    c, uid, f1, f2 = two_films_for(app, roles=("reviewer", "judge"))
    app.registry.main.assignments.add(uid, f1, "judges")
    app.registry.main.assignments.add(uid, f2, "judges")
    assert c.put(URL, json={"identifier": "f1", "round": "reviewers"}).status_code == 200
    assert c.put(URL, json={"identifier": "f2", "round": "judges"}).status_code == 200
    mine = c.get(URL).get_json()
    assert mine["reviewers"]["identifier"] == "f1" and mine["judges"]["identifier"] == "f2"
    assert c.put(URL, json={"identifier": "f2"}).get_json()["round"] == "reviewers"           # no round: the reviewing copy
    assert c.get(URL).get_json()["judges"]["identifier"] == "f2"                              # the judging pick is untouched
    c.delete(URL + "?round=judges")
    assert c.get(URL).get_json()["reviewers"]["identifier"] == "f2" and c.get(URL).get_json()["judges"] is None


def test_the_film_screen_knows_whether_this_film_is_the_pick(app):
    c, uid, f1, f2 = two_films_for(app)
    c.put(URL, json={"identifier": "f1"})
    one = c.get("/api/films/f1").get_json()["honorable_mention"]
    two = c.get("/api/films/f2").get_json()["honorable_mention"]
    assert one["is_this"] is True and two["is_this"] is False
    assert two["current"]["identifier"] == "f1" and two["round"] == "reviewers" and two["locked"] is False
    assert c.get("/api/me/films").get_json()["honorable_mention"]["reviewers"]["identifier"] == "f1"


def test_a_reviewing_pick_locks_when_the_finalists_are_chosen_but_a_judging_pick_does_not(app):
    c, uid, f1, f2 = two_films_for(app, roles=("reviewer", "judge"))
    app.registry.main.assignments.add(uid, f1, "judges")
    app.registry.main.assignments.add(uid, f2, "judges")
    c.put(URL, json={"identifier": "f1", "round": "reviewers"})
    set_pool(app, ["f1"])                                                                       # the finalists exist: reviewing is closed
    r = c.put(URL, json={"identifier": "f2", "round": "reviewers"})
    assert r.status_code == 409 and r.get_json()["code"] == "reviewing_closed"
    assert c.delete(URL + "?round=reviewers").status_code == 409
    assert c.get(URL).get_json()["reviewers"]["identifier"] == "f1" and c.get(URL).get_json()["locked"]["reviewers"] is True
    assert c.get("/api/films/f2?round=reviewers").get_json()["honorable_mention"]["locked"] is True
    assert c.put(URL, json={"identifier": "f2", "round": "judges"}).status_code == 200          # judges still pick and change
    assert c.put(URL, json={"identifier": "f1", "round": "judges"}).status_code == 200
    set_pool(app, [])                                                                           # clearing the finalists reopens reviewing
    assert c.put(URL, json={"identifier": "f2", "round": "reviewers"}).status_code == 200


def test_the_hosts_list_ranks_films_by_picks_and_names_who_picked_and_who_has_not(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    f = {k: seed_film(app, k, k.title()) for k in ("alpha", "beta", "gamma")}
    people = {}
    for name in ("ann", "bob", "cy", "di", "ed"):
        c, uid = make_user(app, f"{name}@example.com", ["reviewer"])
        for fid in f.values():
            assign(app, uid, fid)
        people[name] = c
    for name, pick in (("ann", "beta"), ("bob", "alpha"), ("cy", "beta"), ("di", "alpha")):
        assert people[name].put(URL, json={"identifier": pick}).status_code == 200
    rep = admin.get("/api/admin/honorable-mentions?round=reviewers").get_json()
    assert rep["people_total"] == 5 and rep["picked"] == 4
    assert [(r["rank"], r["identifier"], r["count"]) for r in rep["films"]] == [(1, "alpha", 2), (1, "beta", 2)]    # a tie shares the rank
    assert rep["films"][0]["people"] == ["bob@example.com", "di@example.com"]
    assert rep["not_picked"] == ["ed@example.com"]
    assert admin.get("/api/admin/honorable-mentions?round=judges").get_json()["people_total"] == 0
    assert admin.get("/api/admin/honorable-mentions").status_code == 400
    people["ed"].put(URL, json={"identifier": "gamma"})
    rep = admin.get("/api/admin/honorable-mentions?round=reviewers").get_json()
    assert [(r["rank"], r["identifier"]) for r in rep["films"]] == [(1, "alpha"), (1, "beta"), (3, "gamma")]
    # someone who no longer holds the role isn't counted (their pick is kept, in case they come back)
    app.repos["memberships"].remove_all(1, int(app.repos["users"].get_by_email("ed@example.com")["id"]))
    rep = admin.get("/api/admin/honorable-mentions?round=reviewers").get_json()
    assert rep["people_total"] == 4 and rep["picked"] == 4 and [r["identifier"] for r in rep["films"]] == ["alpha", "beta"]
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM honorable_mentions")["n"] == 5


def test_reviewers_and_judges_are_listed_separately(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    c, uid, f1, f2 = two_films_for(app, roles=("reviewer", "judge"))
    app.registry.main.assignments.add(uid, f1, "judges")
    c.put(URL, json={"identifier": "f1", "round": "reviewers"})
    rev = admin.get("/api/admin/honorable-mentions?round=reviewers").get_json()
    jud = admin.get("/api/admin/honorable-mentions?round=judges").get_json()
    assert rev["picked"] == 1 and jud["picked"] == 0 and jud["not_picked"] == ["r@example.com"]


def test_the_csv_has_one_row_per_pick_and_is_safe_in_a_spreadsheet(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    c, uid = make_user(app, "r@example.com", ["reviewer"])
    assign(app, uid, seed_film(app, "f1", "=HYPERLINK(\"x\")"))
    c.put(URL, json={"identifier": "f1"})
    r = admin.get("/api/admin/honorable-mentions.csv?round=reviewers")
    assert r.status_code == 200 and r.mimetype == "text/csv"
    lines = r.get_data(as_text=True).strip().splitlines()
    assert lines[0] == "film,creator,identifier,person,round" and len(lines) == 2
    assert lines[1].startswith("\"'=HYPERLINK") or lines[1].startswith("'=HYPERLINK")
    assert admin.get("/api/admin/honorable-mentions.csv").status_code == 400


def test_a_reviewer_cannot_see_the_list(app):
    c, uid, f1, f2 = two_films_for(app)
    assert c.get("/api/admin/honorable-mentions?round=reviewers").status_code == 403


def test_picks_are_separate_in_every_place_and_a_host_sees_only_their_own(app):
    p, host, hid = make_party(app)
    c, uid = make_user(app, "both@example.com", ["reviewer"])
    add_member(app, p, "both@example.com", ["reviewer"])
    f1, f2 = seed_film(app, "f1", "Alpha"), seed_film(app, "f2", "Beta")
    for place in (1, p):
        app.registry.get(place).assignments.add(uid, f1)
        app.registry.get(place).assignments.add(uid, f2)
    assert c.put(URL, json={"identifier": "f1"}).status_code == 200
    assert c.put(f"/api/parties/{p}/me/honorable-mention", json={"identifier": "f2"}).status_code == 200
    assert c.get(URL).get_json()["reviewers"]["identifier"] == "f1"
    assert c.get(f"/api/parties/{p}/me/honorable-mention").get_json()["reviewers"]["identifier"] == "f2"
    rep = host.get(f"/api/parties/{p}/admin/honorable-mentions?round=reviewers").get_json()
    assert [r["identifier"] for r in rep["films"]] == ["f2"] and rep["people_total"] == 1
    main_rep = make_user(app, "root@example.com", ["admin"])[0].get("/api/admin/honorable-mentions?round=reviewers").get_json()
    assert [r["identifier"] for r in main_rep["films"]] == ["f1"]
    assert host.get("/api/admin/honorable-mentions?round=reviewers").status_code == 404         # not the main contest's list


def test_a_closed_party_refuses_new_picks(app):
    p, host, hid = make_party(app)
    c, uid = add_member(app, p, "r@example.com", ["reviewer"])
    app.registry.get(p).assignments.add(uid, seed_film(app, "f1", "Alpha"))
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    assert admin.post(f"/api/parties/{p}/close").status_code == 200
    r = c.put(f"/api/parties/{p}/me/honorable-mention", json={"identifier": "f1"})
    assert r.status_code == 409 and r.get_json()["code"] == "party_closed"
    assert c.get(f"/api/parties/{p}/me/honorable-mention").status_code == 200                   # looking still works


def test_taking_a_film_off_a_persons_list_removes_their_pick_of_it(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    c, uid, f1, f2 = two_films_for(app)
    c.put(URL, json={"identifier": "f1"})
    assert admin.delete(f"/api/admin/assignments/{uid}/f1").status_code == 200
    assert c.get(URL).get_json()["reviewers"] is None


def test_resetting_the_hand_out_and_emptying_the_database_clear_the_picks(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    c, uid, f1, f2 = two_films_for(app)
    c.put(URL, json={"identifier": "f1"})
    r = admin.post("/api/admin/distribute/reset", json={"confirm": "RESET"})
    assert r.status_code == 200 and r.get_json()["deleted"]["honorable_mentions"] == 1
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM honorable_mentions")["n"] == 0
    assign(app, uid, f1)
    c.put(URL, json={"identifier": "f1"})
    assert admin.post("/api/admin/db/empty", json={"confirm": "EMPTY"}).status_code == 409                    # films can't be emptied while handed out
    r = admin.post("/api/admin/db/reset-all", json={"confirm": "RESET ALL"})
    assert r.get_json()["deleted"]["honorable_mentions"] == 1
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM honorable_mentions")["n"] == 0
    assert admin.post("/api/admin/db/empty", json={"confirm": "EMPTY"}).status_code == 200
    app.services["jobs"].wait(10)


def test_deleting_a_party_removes_its_picks_and_leaves_the_main_contests(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    p, host, hid = make_party(app)
    c, uid = make_user(app, "both@example.com", ["reviewer"])
    add_member(app, p, "both@example.com", ["reviewer"])
    f1 = seed_film(app, "f1", "Alpha")
    app.registry.get(1).assignments.add(uid, f1)
    app.registry.get(p).assignments.add(uid, f1)
    c.put(URL, json={"identifier": "f1"})
    c.put(f"/api/parties/{p}/me/honorable-mention", json={"identifier": "f1"})
    assert admin.delete(f"/api/parties/{p}", json={"confirm": "Friday watch party"}).status_code == 200
    assert [r["party_id"] for r in app.db.fetchall("SELECT party_id FROM honorable_mentions")] == [1]


def test_picks_travel_in_a_backup_and_come_back_in_a_restore(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    c, uid, f1, f2 = two_films_for(app)
    c.put(URL, json={"identifier": "f2"})
    backup = json.loads(admin.get("/api/admin/db/backup").data)
    assert [(r["party_id"], r["round"]) for r in backup["tables"]["honorable_mentions"]] == [(1, "reviewers")]
    c.put(URL, json={"identifier": "f1"})                                                      # change, then restore the backup
    assert admin.post("/api/admin/db/restore?email=false", json=backup).status_code == 200
    row = app.db.fetchone("SELECT f.ia_identifier AS i FROM honorable_mentions m JOIN films f ON f.id = m.film_id")
    assert row["i"] == "f2"
