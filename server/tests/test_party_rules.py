"""What changes inside a watch party: its own settings (reviews per film, finalists, judging on or off), its own
distribution, finalists, results and emails, and that none of it leaks into the main contest or another party."""
import re

import pytest

from server.tests.helpers import add_member, all_scores, login_as, make_party, make_user, pool_idents, seed_film


def scores(n):
    return all_scores(n)


def base(pid):
    return f"/api/parties/{pid}"


def party_with(app, reviewers=3, films=4, judges=0, name="Friday", host="host@example.org"):
    """A party with a host, `reviewers` reviewers, `judges` judges and `films` films (shared with every place)."""
    for i in range(films):
        if not app.repos["films"].get_by_identifier(f"f{i}"):
            seed_film(app, f"f{i}", f"Film {i}")
    pid, host_client, hid = make_party(app, name, host)
    revs = [add_member(app, pid, f"{name[0].lower()}rev{i}@example.org", ["reviewer"]) for i in range(reviewers)]
    jud = [add_member(app, pid, f"{name[0].lower()}jud{i}@example.org", ["judge"]) for i in range(judges)]
    return pid, host_client, revs, jud


def rate_everything(pid, revs, value_for=lambda ri, fi: 5):
    """Every reviewer rates every film they hold (opens each one first, as the app does)."""
    for ri, (client, _) in enumerate(revs):
        for f in client.get(f"{base(pid)}/me/films").get_json()["films"]:
            fi = int(f["identifier"][1:])
            r = client.post(f"{base(pid)}/films/{f['identifier']}/ratings", json={"scores": scores(value_for(ri, fi))})
            assert r.status_code == 200, r.get_json()


# ---- one person, two places -------------------------------------------------------------------------------------

def test_the_same_person_rates_the_same_film_in_two_places_and_gets_two_separate_ratings(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    me, uid = make_user(app, "me@example.org", ["reviewer"])                      # a main-contest reviewer ...
    other, oid = make_user(app, "other@example.org", ["reviewer"])
    pid, host, _, _ = party_with(app, reviewers=0, films=1)
    app.repos["memberships"].add_roles(pid, uid, ["reviewer", "host"])               # ... who also runs, and rates in, a party
    app.repos["memberships"].add_roles(pid, oid, ["reviewer"])
    admin.post("/api/admin/distribute")                                              # two reviewers in the main contest: both get f0
    me_party = login_as(app, uid)
    me_party.post(f"{base(pid)}/admin/distribute")
    assert me.post("/api/films/f0/ratings", json={"scores": scores(3), "comment": "main"}).status_code == 200
    assert me.post(f"{base(pid)}/films/f0/ratings", json={"scores": scores(9), "comment": "party"}).status_code == 200
    assert me.get("/api/films/f0").get_json()["rating"] == {"scores": scores(3), "comment": "main"}
    assert me.get(f"{base(pid)}/films/f0").get_json()["rating"] == {"scores": scores(9), "comment": "party"}
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM ratings WHERE user_id = ?", (uid,))["n"] == 2
    # nothing is added or averaged between them
    assert app.registry.main.ratings.review_totals() == {1: (1, 9)}                     # 3 x 3
    assert app.registry.get(pid).ratings.review_totals() == {1: (1, 27)}                # 3 x 9
    assert [r["total"] for r in me.get("/api/me/results").get_json()["rounds"][0]["films"]] == [9]
    assert [r["total"] for r in me.get(f"{base(pid)}/me/results").get_json()["rounds"][0]["films"]] == [27]
    # editing one doesn't touch the other
    me.post(f"{base(pid)}/films/f0/ratings", json={"scores": scores(1)})
    assert me.get("/api/films/f0").get_json()["rating"]["scores"] == scores(3)


def test_my_films_and_my_ranked_films_are_per_place(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    me, uid = make_user(app, "me@example.org", ["reviewer"])
    make_user(app, "other@example.org", ["reviewer"])
    pid, host, _, _ = party_with(app, reviewers=1, films=3)
    app.repos["memberships"].add_roles(pid, uid, ["reviewer"])
    admin.post("/api/admin/distribute")                                              # main: every film to both
    host.post(f"{base(pid)}/admin/distribute")                                       # party: 1 reviewer... 2 needed? see below
    main_films = [f["identifier"] for f in me.get("/api/me/films").get_json()["films"]]
    party_films = [f["identifier"] for f in me.get(f"{base(pid)}/me/films").get_json()["films"]]
    assert main_films == ["f0", "f1", "f2"]
    assert set(party_films) <= {"f0", "f1", "f2"} and party_films == sorted(party_films)
    assert me.get("/api/films/next").get_json()["identifier"] in main_films
    assert me.get(f"{base(pid)}/films/next").get_json()["identifier"] in party_films


# ---- distribution and "fully reviewed" are per party -------------------------------------------------------------

def test_a_party_hands_out_only_to_its_own_reviewers_and_only_in_that_party(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    main_rev, mid = make_user(app, "main@example.org", ["reviewer"])
    make_user(app, "main2@example.org", ["reviewer"])
    pid, host, revs, _ = party_with(app, reviewers=2, films=3)
    r = host.post(f"{base(pid)}/admin/distribute")
    assert r.status_code == 200 and r.get_json()["reviewers"] == 2 and r.get_json()["assignments"] == 6
    held = {(row["party_id"], row["user_id"]) for row in app.db.fetchall("SELECT DISTINCT party_id, user_id FROM assignments")}
    assert held == {(pid, uid) for _, uid in revs}                                    # the main contest's reviewers got nothing
    assert main_rev.get("/api/me/films").get_json()["films"] == []
    # the main contest hasn't been handed out, so it can be, and the two don't disturb each other
    assert admin.post("/api/admin/distribute").status_code == 200
    again = host.post(f"{base(pid)}/admin/distribute")
    assert again.status_code == 409 and again.get_json()["code"] == "already_distributed"


def test_resetting_one_party_leaves_the_others_alone(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    make_user(app, "m1@example.org", ["reviewer"]); make_user(app, "m2@example.org", ["reviewer"])
    p, host_p, revs_p, _ = party_with(app, reviewers=2, films=2, name="Pone", host="hp@example.org")
    q, host_q, revs_q, _ = party_with(app, reviewers=2, films=2, name="Qtwo", host="hq@example.org")
    for pid, h in ((p, host_p), (q, host_q)):
        h.post(f"{base(pid)}/admin/distribute")
    admin.post("/api/admin/distribute")
    rate_everything(p, revs_p); rate_everything(q, revs_q)
    before = {pid: app.db.fetchone("SELECT COUNT(*) AS n FROM ratings WHERE party_id = ?", (pid,))["n"] for pid in (1, p, q)}
    r = host_p.post(f"{base(p)}/admin/distribute/reset", json={"confirm": "RESET"})
    assert r.status_code == 200
    count = lambda pid, table: app.db.fetchone(f"SELECT COUNT(*) AS n FROM {table} WHERE party_id = ?", (pid,))["n"]
    assert (count(p, "assignments"), count(p, "ratings")) == (0, 0)
    assert (count(q, "assignments"), count(q, "ratings")) == (4, before[q] == 4 and 4)
    assert count(1, "assignments") == 4


def test_a_party_needs_as_many_reviews_per_film_as_its_host_chose(app):
    pid, host, revs, _ = party_with(app, reviewers=4, films=4)
    assert host.get(f"{base(pid)}/admin/settings").get_json()["reviews_per_film"] == 2           # the default
    assert host.put(f"{base(pid)}/admin/settings", json={"reviews_per_film": 3}).get_json()["reviews_per_film"] == 3
    assert host.post(f"{base(pid)}/admin/distribute").get_json()["assignments"] == 12            # 4 films x 3
    progress = host.get(f"{base(pid)}/admin/progress").get_json()
    assert progress["overall"]["reviews_per_film"] == 3
    assert all(len(f["assignees"]) == 3 for f in progress["films"])
    # the finalists wait until each film has all three
    for client, _ in revs[:2]:
        for f in client.get(f"{base(pid)}/me/films").get_json()["films"]:
            client.post(f"{base(pid)}/films/{f['identifier']}/ratings", json={"scores": scores(5)})
    blocked = host.get(f"{base(pid)}/admin/judges-pool/preview")
    assert blocked.status_code == 409 and blocked.get_json()["code"] == "reviews_missing"
    assert "all 3 of its reviews" in blocked.get_json()["error"] and blocked.get_json()["missing"][0]["needed"] == 3
    # changing the setting afterwards doesn't change what was handed out
    host.put(f"{base(pid)}/admin/settings", json={"reviews_per_film": 1})
    assert host.get(f"{base(pid)}/admin/progress").get_json()["overall"]["reviews_per_film"] == 3


def test_everyone_rates_every_film_and_the_number_is_fixed_when_they_are_handed_out(app):
    pid, host, revs, _ = party_with(app, reviewers=3, films=2)
    host.put(f"{base(pid)}/admin/settings", json={"reviews_per_film": "everyone"})
    assert host.get(f"{base(pid)}/admin/settings").get_json()["reviews_per_film"] == "everyone"
    d = host.post(f"{base(pid)}/admin/distribute").get_json()
    assert d["assignments"] == 6
    for client, _ in revs:
        assert len(client.get(f"{base(pid)}/me/films").get_json()["films"]) == 2
    assert host.get(f"{base(pid)}/admin/progress").get_json()["overall"]["reviews_per_film"] == 3
    add_member(app, pid, "latecomer@example.org", ["reviewer"])                              # joins afterwards: "everyone" was 3
    assert host.get(f"{base(pid)}/admin/progress").get_json()["overall"]["reviews_per_film"] == 3
    host.post(f"{base(pid)}/admin/distribute/reset", json={"confirm": "RESET"})
    assert host.get(f"{base(pid)}/admin/progress").get_json()["overall"]["reviews_per_film"] == 4     # worked out afresh


def test_a_party_with_too_few_reviewers_for_its_number_is_told(app):
    pid, host, _, _ = party_with(app, reviewers=2, films=2)
    host.put(f"{base(pid)}/admin/settings", json={"reviews_per_film": 5})
    r = host.post(f"{base(pid)}/admin/distribute")
    assert r.status_code == 409 and r.get_json()["code"] == "too_few_reviewers" and "5 different reviewers" in r.get_json()["error"]
    empty, host2, _, _ = party_with(app, reviewers=0, films=2, name="Empty", host="e@example.org")
    host2.put(f"{base(empty)}/admin/settings", json={"reviews_per_film": "everyone"})
    assert host2.post(f"{base(empty)}/admin/distribute").get_json()["code"] == "too_few_reviewers"


@pytest.mark.parametrize("value", [0, 101, -1, "3", 2.5, True, "all", None, [2]])
def test_bad_reviews_per_film_are_refused(app, value):
    pid, host, _, _ = party_with(app, reviewers=0, films=1)
    assert host.put(f"{base(pid)}/admin/settings", json={"reviews_per_film": value}).status_code == 400
    assert host.get(f"{base(pid)}/admin/settings").get_json()["reviews_per_film"] == 2


def test_the_main_contest_always_has_judging_and_starts_at_two_reviewers(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    assert admin.put("/api/admin/settings", json={"reviews_per_film": 2, "judging_enabled": True}).status_code == 200
    r = admin.put("/api/admin/settings", json={"judging_enabled": False})
    assert r.status_code == 400 and "main contest" in r.get_json()["error"].lower()
    assert admin.get("/api/admin/settings").get_json() == {"finalist_count": 20, "watch_time_enabled": True,
                                                            "reviews_per_film": 2, "judging_enabled": True,
                                                            "participants_start_with_film": False, "film_scope": "all"}
    # (the number of reviewers per film is a setting like in any other place now: see test_change_set_5.py)


def test_each_party_has_its_own_settings(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    p, host_p, _, _ = party_with(app, reviewers=0, films=1, name="Pone", host="hp@example.org")
    q, host_q, _, _ = party_with(app, reviewers=0, films=1, name="Qtwo", host="hq@example.org")
    host_p.put(f"{base(p)}/admin/settings", json={"finalist_count": 3, "watch_time_enabled": False})
    assert host_q.get(f"{base(q)}/admin/settings").get_json()["finalist_count"] == 20
    assert admin.get("/api/admin/settings").get_json()["finalist_count"] == 20
    assert admin.get("/api/admin/settings").get_json()["watch_time_enabled"] is True
    assert host_p.get(f"{base(p)}/admin/results/films").get_json()["finalist_count"] == 3


# ---- finalists and results are per party ---------------------------------------------------------------------------

def run_to_finalists(app, pid, host, revs, count=1):
    host.post(f"{base(pid)}/admin/distribute")
    rate_everything(pid, revs, lambda ri, fi: 3 + fi)                                  # f3 highest, f0 lowest
    return host.post(f"{base(pid)}/admin/judges-pool", json={"count": count})


def test_finalists_chosen_in_one_place_are_not_finalists_anywhere_else(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    p, host_p, revs_p, jud_p = party_with(app, reviewers=2, films=4, judges=1, name="Pone", host="hp@example.org")
    q, host_q, revs_q, _ = party_with(app, reviewers=2, films=4, name="Qtwo", host="hq@example.org")
    assert run_to_finalists(app, p, host_p, revs_p, 2).status_code == 201
    assert pool_idents(app, p) == ["f2", "f3"] and pool_idents(app, q) == [] and pool_idents(app) == []
    rows = {r["identifier"]: r for r in host_q.get(f"{base(q)}/admin/rankings").get_json()["films"]}
    assert not any(r["in_judges_pool"] for r in rows.values())
    # reviewing is closed in P only
    host_q.post(f"{base(q)}/admin/distribute")
    first = revs_q[0][0].get(f"{base(q)}/me/films").get_json()["films"][0]["identifier"]
    assert revs_q[0][0].post(f"{base(q)}/films/{first}/ratings", json={"scores": scores(4)}).status_code == 200
    late = revs_p[0][0].post(f"{base(p)}/films/f0/ratings", json={"scores": scores(4)})
    assert late.status_code == 409 and late.get_json()["code"] == "reviewing_closed"
    # the judges of P get the finalists; nobody in the main contest or Q does
    assert host_p.post(f"{base(p)}/admin/judges-pool/assign").get_json() == {"ok": True, "judges": 1, "films": 2, "assigned": 2}
    assert [f["identifier"] for f in jud_p[0][0].get(f"{base(p)}/me/films").get_json()["films"]] == ["f2", "f3"]
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM assignments WHERE party_id IN (1, ?) AND round = 'judges'", (q,))["n"] == 0
    assert admin.get("/api/admin/judges-pool").get_json()["exists"] is False
    # clearing the finalists in P reopens reviewing there and changes nothing in Q
    assert host_p.delete(f"{base(p)}/admin/judges-pool").status_code == 200
    assert revs_p[0][0].post(f"{base(p)}/films/f0/ratings", json={"scores": scores(4)}).status_code == 200


def test_a_partys_results_hold_only_that_partys_ratings(app):
    p, host_p, revs_p, _ = party_with(app, reviewers=2, films=3, name="Pone", host="hp@example.org")
    q, host_q, revs_q, _ = party_with(app, reviewers=2, films=3, name="Qtwo", host="hq@example.org")
    for pid, host, revs, level in ((p, host_p, revs_p, 8), (q, host_q, revs_q, 2)):
        host.post(f"{base(pid)}/admin/distribute")
        rate_everything(pid, revs, lambda ri, fi, level=level: level)
    p_rows = host_p.get(f"{base(p)}/admin/results/films").get_json()["rows"]
    q_rows = host_q.get(f"{base(q)}/admin/results/films").get_json()["rows"]
    assert {r["average"] for r in p_rows} == {24.0} and {r["average"] for r in q_rows} == {6.0}
    assert host_p.get(f"{base(p)}/admin/rankings").get_json()["overall"]["fully_reviewed"] == 3
    csv = host_p.get(f"{base(p)}/admin/results/films.csv").get_data(as_text=True)
    assert "24.0" in csv and "6.0" not in csv


def test_the_judges_results_of_a_party_count_only_its_judges_on_its_finalists(app):
    p, host_p, revs_p, jud_p = party_with(app, reviewers=2, films=3, judges=2, name="Pone", host="hp@example.org")
    assert run_to_finalists(app, p, host_p, revs_p, 2).status_code == 201
    host_p.post(f"{base(p)}/admin/judges-pool/assign")
    for client, _ in jud_p:
        for f in client.get(f"{base(p)}/me/films").get_json()["films"]:
            client.post(f"{base(p)}/films/{f['identifier']}/ratings", json={"scores": scores(7), "round": "judges"})
    data = host_p.get(f"{base(p)}/admin/judges-pool/results").get_json()
    assert data["judges"] == 2 and data["pool_size"] == 2 and data["ratings"] == 4 and data["complete"] is True
    assert {r["average"] for r in data["films"]} == {21.0}


# ---- the judging round can be switched off per party --------------------------------------------------------------

def judging_off(app, **kw):
    pid, host, revs, jud = party_with(app, **kw)
    assert host.put(f"{base(pid)}/admin/settings", json={"judging_enabled": False, "confirm_remove_judges": True}).get_json()["judging_enabled"] is False
    return pid, host, revs, jud


JUDGING_ROUTES = [("GET", "/admin/judges-pool", None), ("GET", "/admin/judges-pool/preview", None),
                  ("GET", "/admin/judges-pool/results", None), ("GET", "/admin/judges-pool/results.csv", None),
                  ("POST", "/admin/judges-pool", {"count": 1}), ("PATCH", "/admin/judges-pool", {"add": ["f0"]}),
                  ("POST", "/admin/judges-pool/assign", None), ("DELETE", "/admin/judges-pool", None)]


def test_with_judging_off_every_finalist_and_judging_route_says_so(app):
    pid, host, revs, _ = judging_off(app, reviewers=2, films=2)
    host.post(f"{base(pid)}/admin/distribute")
    rate_everything(pid, revs)
    for method, path, body in JUDGING_ROUTES:
        r = host.open(base(pid) + path, method=method, json=body) if body is not None else host.open(base(pid) + path, method=method)
        assert r.status_code == 409 and r.get_json()["code"] == "judging_off", (method, path, r.status_code)
    assert pool_idents(app, pid) == []
    # reviewing never closes, the ranking is the result, and the finalist line is gone
    assert revs[0][0].post(f"{base(pid)}/films/f0/ratings", json={"scores": scores(9)}).status_code == 200
    table = host.get(f"{base(pid)}/admin/results/films").get_json()
    assert table["judging_enabled"] is False and table["finalist_count"] is None
    assert [r["rank"] for r in table["rows"]] in ([1, 2], [1, 1])


def test_with_judging_off_no_judges_emails_exist_and_my_ranked_films_has_one_block(mailed_party):
    app, fake, pid, host, revs, jud = mailed_party
    host.put(f"{base(pid)}/admin/settings", json={"judging_enabled": False, "confirm_remove_judges": True})
    kinds = host.get(f"{base(pid)}/admin/notifications").get_json()["kinds"]
    assert sorted(kinds) == ["all_reviewed", "restored", "reviewers_ready"]
    for kind in ("judges_ready", "judges_done"):
        r = host.post(f"{base(pid)}/admin/notifications/{kind}/send", json={})
        assert r.status_code == 400 and "no judging round" in r.get_json()["error"]
    host.post(f"{base(pid)}/admin/distribute")
    rate_everything(pid, revs)
    assert [b["round"] for b in revs[0][0].get(f"{base(pid)}/me/results").get_json()["rounds"]] == ["reviewers"]
    assert jud[0][0].get(f"{base(pid)}/me/films").status_code == 404                   # a judge whose only role was judge has left the party
    assert app.repos["memberships"].roles(pid, jud[0][1]) == []


def test_switching_judging_off_is_refused_once_there_are_finalists_and_switching_on_is_always_allowed(app):
    pid, host, revs, _ = party_with(app, reviewers=2, films=2, judges=1)
    assert run_to_finalists(app, pid, host, revs, 1).status_code == 201
    r = host.put(f"{base(pid)}/admin/settings", json={"judging_enabled": False})
    assert r.status_code == 409 and r.get_json()["code"] == "finalists_exist"
    assert host.get(f"{base(pid)}/admin/settings").get_json()["judging_enabled"] is True
    host.delete(f"{base(pid)}/admin/judges-pool")                                              # clear them first, as today
    assert host.put(f"{base(pid)}/admin/settings", json={"judging_enabled": False}).status_code == 409   # the judges would leave: asks first
    assert host.put(f"{base(pid)}/admin/settings", json={"judging_enabled": False, "confirm_remove_judges": True}).status_code == 200
    assert host.put(f"{base(pid)}/admin/settings", json={"judging_enabled": True}).status_code == 200
    assert host.put(f"{base(pid)}/admin/settings", json={"judging_enabled": "no"}).status_code == 400


def test_a_party_can_start_with_judging_off_and_turn_it_on_later(app):
    site, _ = make_user(app, "site@example.org", ["admin"])
    pid = site.post("/api/parties", json={"name": "Reviews only", "host_email": "h@example.org", "judging_enabled": False}).get_json()["party"]["id"]
    host = login_as(app, app.repos["users"].get_by_email("h@example.org")["id"])
    assert host.get(f"{base(pid)}/admin/judges-pool").status_code == 409
    host.put(f"{base(pid)}/admin/settings", json={"judging_enabled": True})
    assert host.get(f"{base(pid)}/admin/judges-pool").status_code == 200


# ---- the automatic emails name the party and go to its people ---------------------------------------------------------

@pytest.fixture()
def mailed_party(monkeypatch, tmp_path):
    from server.tests.test_email_links import build
    app, fake = build(monkeypatch, tmp_path)
    make_user(app, "site@example.org", ["admin"])
    pid, host, revs, jud = party_with(app, reviewers=2, films=2, judges=1)
    return app, fake, pid, host, revs, jud


def settle(app):
    assert app.services["notifications"].wait_idle()


def sent_to(fake):
    return {c["json"]["to"][0]: c["json"] for c in fake.calls}


def test_the_films_ready_email_names_the_party_its_host_and_links_into_it(mailed_party):
    app, fake, pid, host, revs, _ = mailed_party
    assert host.post(f"{base(pid)}/admin/distribute").status_code == 200
    assert fake.calls == []                                                                  # handing out sends nothing
    r = host.post(f"{base(pid)}/admin/notifications/reviewers_ready/send", json={})
    assert r.status_code == 200 and r.get_json()["queued"] == 2
    settle(app)
    mails = sent_to(fake)
    assert set(mails) == {"frev0@example.org", "frev1@example.org"}
    m = mails["frev0@example.org"]
    assert m["subject"] == "Friday: Your films are ready to review"
    assert 'This is about the watch party "Friday". Hosted by host@example.org.' in m["text"]
    assert f"/#/p/{pid}/film/f0" in m["html"] and "/#/film/f0" not in m["html"].replace(f"/#/p/{pid}/film", "")
    # the person lands in that party when they sign in with the link in the email
    uid = app.repos["users"].get_by_email("frev0@example.org")["id"]
    assert app.repos["users"].get_by_id(uid)["last_party_id"] == pid
    # sent once, and only for this party
    again = host.post(f"{base(pid)}/admin/notifications/reviewers_ready/send", json={})
    assert again.get_json()["queued"] == 0
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM notifications WHERE party_id != ?", (pid,))["n"] == 0


def test_the_judges_email_is_alphabetical_and_shows_no_scores(mailed_party):
    app, fake, pid, host, revs, jud = mailed_party
    assert run_to_finalists(app, pid, host, revs, 2).status_code == 201
    host.post(f"{base(pid)}/admin/judges-pool/assign")
    assert host.post(f"{base(pid)}/admin/notifications/judges_ready/send", json={}).get_json()["queued"] == 1
    settle(app)
    m = sent_to(fake)["fjud0@example.org"]
    assert m["subject"] == "Friday: Films to judge" and 'watch party "Friday"' in m["text"]
    assert m["text"].index("Film 0") < m["text"].index("Film 1")
    assert "average" not in m["text"].lower() and f"/#/p/{pid}/film/f0/judges" in m["html"]


def test_the_everything_is_reviewed_email_goes_to_the_hosts_of_that_party_only(mailed_party):
    app, fake, pid, host, revs, _ = mailed_party
    make_user(app, "another-admin@example.org", ["admin"])
    q, host_q, _, _ = party_with(app, reviewers=0, films=2, name="Qtwo", host="hq@example.org")
    host.post(f"{base(pid)}/admin/distribute")
    rate_everything(pid, revs)
    settle(app)
    assert set(sent_to(fake)) == {"host@example.org"}                                        # not the site admins, not host Q
    m = sent_to(fake)["host@example.org"]
    assert m["subject"].startswith("Friday: All 2 films have their reviews")
    assert f"/#/p/{pid}/admin/results" in m["text"] or "All 2 films" in m["subject"]
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM notifications WHERE party_id = 1")["n"] == 0
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM notifications WHERE kind = 'all_reviewed' AND party_id = ?", (pid,))["n"] == 1


def test_a_party_with_two_hosts_emails_both_once(mailed_party):
    app, fake, pid, host, revs, _ = mailed_party
    host.post(f"{base(pid)}/members", json={"email": "second@example.org", "roles": ["host"]})
    host.post(f"{base(pid)}/admin/distribute")
    rate_everything(pid, revs)
    settle(app)
    assert set(sent_to(fake)) == {"host@example.org", "second@example.org"} and len(fake.calls) == 2


def test_the_main_contests_everything_is_reviewed_email_still_goes_to_the_site_admins(monkeypatch, tmp_path):
    from server.tests.test_email_links import build
    app, fake = build(monkeypatch, tmp_path)
    admin, _ = make_user(app, "site@example.org", ["admin"])
    make_user(app, "second-admin@example.org", ["admin"])
    revs = [make_user(app, f"r{i}@example.org", ["reviewer"]) for i in range(2)]
    for i in range(2):
        seed_film(app, f"f{i}", f"Film {i}")
    party_with(app, reviewers=0, films=2, name="Idle", host="idle@example.org")             # a party that does nothing
    admin.post("/api/admin/distribute")
    for client, _ in revs:
        for f in client.get("/api/me/films").get_json()["films"]:
            client.post(f"/api/films/{f['identifier']}/ratings", json={"scores": scores(5)})
    settle(app)
    assert set(sent_to(fake)) == {"site@example.org", "second-admin@example.org"}
    assert sent_to(fake)["site@example.org"]["subject"] == "All 2 films have their reviews"       # (no party named)
    assert "watch party" not in sent_to(fake)["site@example.org"]["text"]


def test_resetting_a_party_forgets_only_its_emails(mailed_party):
    app, fake, pid, host, revs, _ = mailed_party
    host.post(f"{base(pid)}/admin/distribute")
    host.post(f"{base(pid)}/admin/notifications/reviewers_ready/send", json={})
    settle(app)
    app.repos["notifications"].queue(1, "reviewers_ready", [1])
    host.post(f"{base(pid)}/admin/distribute/reset", json={"confirm": "RESET"})
    assert app.repos["notifications"].user_ids(pid, "reviewers_ready") == []
    assert app.repos["notifications"].user_ids(1, "reviewers_ready") == [1]
