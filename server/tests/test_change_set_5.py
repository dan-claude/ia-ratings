"""Change set 5: the smaller fixes (A1, C3, C1, B2, A2). Later groups of the change set add their own tests below."""
from server.tests.helpers import add_member, assign, make_party, make_user, seed_film


# ---- C3: a person who only belongs to watch parties has no part in the main contest ---------------------------------------------

def test_a_watch_party_guest_cannot_reach_the_main_contest_but_can_use_their_own_party(app):
    pid, host, _ = make_party(app)
    guest, gid = add_member(app, pid, "guest@example.org", ("reviewer",))
    film = seed_film(app, "f1")
    assign(app, gid, film)
    for path in ("/api/films/next", "/api/me/films", "/api/me/results", "/api/films/f1", "/api/parties/1"):
        assert guest.get(path).status_code == 404, path          # (the same answer as for a party that doesn't exist)
    assert guest.get(f"/api/parties/{pid}/me/films").status_code == 200
    me = guest.get("/api/me").get_json()
    assert [p["party_id"] for p in me["places"]] == [pid] and me["roles"] == []


def test_someone_with_no_role_anywhere_gets_404_for_the_main_contest_and_still_signs_in(app):
    nobody, _ = make_user(app, "nobody@example.org", [])
    assert nobody.get("/api/me").status_code == 200
    assert nobody.get("/api/me").get_json()["places"] == []
    assert nobody.get("/api/films/next").status_code == 404


def test_a_main_contest_reviewer_and_a_site_admin_still_get_in(app):
    rev, rid = make_user(app, "rev@example.org", ["reviewer"])
    admin, _ = make_user(app, "admin@example.org", ["admin"])
    assign(app, rid, seed_film(app, "f1"))
    assert rev.get("/api/me/films").status_code == 200
    assert admin.get("/api/admin/progress").status_code == 200


# ---- C1: a party without judging has no judges ---------------------------------------------------------------------------------

def _off(host, pid, **extra):
    return host.put(f"/api/parties/{pid}/admin/settings", json={"judging_enabled": False, **extra})


def test_nobody_can_be_made_a_judge_in_a_party_without_judging(app):
    pid, host, _ = make_party(app)
    assert _off(host, pid).status_code == 200
    r = host.post(f"/api/parties/{pid}/members", json={"email": "j@example.org", "roles": ["judge"]})
    assert r.status_code == 400 and "no judging round" in r.get_json()["error"]
    ok = host.post(f"/api/parties/{pid}/members", json={"email": "r@example.org", "roles": ["reviewer"]})
    assert ok.status_code in (200, 201)
    uid = ok.get_json()["member"]["id"]
    assert host.put(f"/api/parties/{pid}/members/{uid}", json={"roles": ["reviewer", "judge"]}).status_code == 400
    assert host.put(f"/api/parties/{pid}/admin/settings", json={"judging_enabled": True}).status_code == 200
    assert host.post(f"/api/parties/{pid}/members", json={"email": "j@example.org", "roles": ["judge"]}).status_code in (200, 201)


def test_switching_judging_off_asks_first_then_removes_the_judge_role(app):
    pid, host, _ = make_party(app)
    _, only_id = add_member(app, pid, "only@example.org", ("judge",))
    _, both_id = add_member(app, pid, "both@example.org", ("reviewer", "judge"))
    asked = _off(host, pid)
    body = asked.get_json()
    assert asked.status_code == 409 and body["code"] == "judges_would_leave"
    assert body["leaving"] == ["only@example.org"] and body["keeping"] == ["both@example.org"]
    assert host.get(f"/api/parties/{pid}/admin/settings").get_json()["judging_enabled"] is True      # nothing happened yet
    assert app.repos["memberships"].roles(pid, only_id) == ["judge"]
    assert _off(host, pid, confirm_remove_judges=True).status_code == 200
    assert host.get(f"/api/parties/{pid}/admin/settings").get_json()["judging_enabled"] is False
    assert app.repos["memberships"].roles(pid, only_id) == []                                          # their only role: they leave
    assert app.repos["memberships"].roles(pid, both_id) == ["reviewer"]
    assert app.repos["users"].get_by_id(only_id) is not None                                             # the account stays


def test_switching_judging_off_with_no_judges_needs_no_confirmation(app):
    pid, host, _ = make_party(app)
    add_member(app, pid, "r@example.org", ("reviewer",))
    assert _off(host, pid).status_code == 200


# ---- A2: a film archive.org can't play is explained, scoring stays allowed ----------------------------------------------------

from server.services.ia_service import classify_item


def test_classify_item_reads_what_archive_org_says():
    video = {"files": [{"name": "film.mp4", "length": "60"}], "metadata": {"title": "x"}}
    assert classify_item(video) == "ok"
    assert classify_item({}) == "missing" and classify_item(None) == "missing"
    assert classify_item({"is_dark": True, "files": video["files"]}) == "dark"
    assert classify_item({**video, "metadata": {"access-restricted-item": "true"}}) == "restricted"
    assert classify_item({"files": [{"name": "notes.txt"}], "metadata": {}}) == "no_video"


class FakeArchive:
    def __init__(self, verdicts):
        self.verdicts = verdicts

    def check_items(self, identifiers, progress=None, **_):
        return {i: self.verdicts.get(i, "ok") for i in identifiers}


def test_the_check_stores_a_verdict_per_film_and_the_rating_screen_explains_a_bad_one(app):
    admin, _ = make_user(app, "admin@example.org", ["admin"])
    rev, rid = make_user(app, "rev@example.org", ["reviewer"])
    good, bad = seed_film(app, "good", "Good film"), seed_film(app, "gone", "Gone film")
    assign(app, rid, good)
    assign(app, rid, bad)
    app.services["import"].ia = FakeArchive({"gone": "dark"})
    r = admin.post("/api/admin/films/check", json={})
    assert r.status_code == 200 and r.get_json() == {"ok": True, "started": True, "films": 2}
    app.services["jobs"].wait(5)
    result = admin.get("/api/admin/films/check").get_json()
    assert result["counts"] == {"ok": 1, "dark": 1}
    assert [(p["identifier"], p["status"]) for p in result["problems"]] == [("gone", "dark")]
    shown = rev.get("/api/films/gone").get_json()
    assert shown["archiveStatus"] == "dark" and "hidden" in shown["archiveProblem"]
    fine = rev.get("/api/films/good").get_json()
    assert fine["archiveStatus"] == "ok" and fine["archiveProblem"] is None
    scored = rev.post("/api/films/gone/ratings", json={"scores": {"aesthetic": 5, "sound": 5, "appeal": 5}, "comment": ""})
    assert scored.status_code == 200                                                          # scoring a film that won't play is allowed


def test_the_check_is_for_site_admins_and_a_film_never_checked_has_no_problem(app):
    rev, rid = make_user(app, "rev@example.org", ["reviewer"])
    assign(app, rid, seed_film(app, "f1"))
    assert rev.post("/api/admin/films/check", json={}).status_code == 403
    assert rev.get("/api/admin/films/check").status_code == 403
    film = rev.get("/api/films/f1").get_json()
    assert film["archiveStatus"] is None and film["archiveProblem"] is None


def test_skipping_a_film_shows_another_one_unless_it_is_the_only_one_left(app):
    rev, rid = make_user(app, "rev@example.org", ["reviewer"])
    assign(app, rid, seed_film(app, "a"))
    assign(app, rid, seed_film(app, "b"))
    first = rev.get("/api/films/next").get_json()["identifier"]
    other = "b" if first == "a" else "a"
    for _ in range(5):                                                                          # (the choice among unopened films is random)
        assert rev.get(f"/api/films/next?skip={first}&round=reviewers").get_json()["identifier"] == other
        first, other = other, first                                                             # (each skipped film has been opened)
    solo, sid = make_user(app, "solo@example.org", ["reviewer"])
    assign(app, sid, seed_film(app, "only"))
    assert solo.get("/api/films/next?skip=only&round=reviewers").get_json()["identifier"] == "only"


# ---- B5: reviewers per film in the main contest, and handing out to more reviewers ----------------------------------------------

def _main_with(app, reviewers, films):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    revs = [make_user(app, f"r{i}@example.org", ["reviewer"]) for i in range(reviewers)]
    for i in range(films):
        seed_film(app, f"f{i}")
    return admin, revs


def test_the_main_contest_can_choose_reviewers_per_film_before_the_hand_out(app):
    admin, revs = _main_with(app, 4, 3)
    assert admin.put("/api/admin/settings", json={"reviews_per_film": 3}).get_json()["reviews_per_film"] == 3
    assert admin.post("/api/admin/distribute").get_json()["assignments"] == 9
    assert admin.get("/api/admin/progress").get_json()["overall"]["reviews_per_film"] == 3
    # once handed out the number is fixed (raise it with "more reviewers"); saying the same number again is harmless
    assert admin.put("/api/admin/settings", json={"reviews_per_film": 3}).status_code == 200
    r = admin.put("/api/admin/settings", json={"reviews_per_film": 4})
    assert r.status_code == 409 and r.get_json()["code"] == "handed_out"


def test_handing_out_to_more_reviewers_adds_and_never_removes(app):
    admin, revs = _main_with(app, 4, 3)
    admin.post("/api/admin/distribute")                                                        # 2 each: the default
    before = {(r["user_id"], r["ia_identifier"]) for r in app.repos["assignments"].list_with_people()}
    r = admin.post("/api/admin/distribute/more", json={"reviews_per_film": 3})
    assert r.status_code == 200 and r.get_json()["added"] == 3 and r.get_json()["reviews_per_film"] == 3
    after = [(x["user_id"], x["ia_identifier"]) for x in app.repos["assignments"].list_with_people()]
    assert before <= set(after) and len(after) == len(set(after)) == 9
    per_film = {}
    for _, ident in after:
        per_film[ident] = per_film.get(ident, 0) + 1
    assert set(per_film.values()) == {3}
    progress = admin.get("/api/admin/progress").get_json()["overall"]
    assert progress["reviews_per_film"] == 3 and progress["fully_reviewed"] == 0
    assert admin.get("/api/admin/settings").get_json()["reviews_per_film"] == 3
    assert admin.post("/api/admin/distribute/more", json={"reviews_per_film": "everyone"}).get_json()["reviews_per_film"] == 4
    assert len(app.repos["assignments"].list_with_people()) == 12


def test_more_reviewers_has_to_be_more_and_possible(app):
    admin, revs = _main_with(app, 3, 2)
    assert admin.post("/api/admin/distribute/more", json={"reviews_per_film": 3}).get_json()["code"] == "not_distributed"
    admin.post("/api/admin/distribute")
    assert admin.post("/api/admin/distribute/more", json={"reviews_per_film": 2}).get_json()["code"] == "not_more"
    assert admin.post("/api/admin/distribute/more", json={"reviews_per_film": 1}).get_json()["code"] == "not_more"
    assert admin.post("/api/admin/distribute/more", json={"reviews_per_film": 4}).get_json()["code"] == "too_few_reviewers"
    assert admin.post("/api/admin/distribute/more", json={"reviews_per_film": "lots"}).status_code == 400
    assert admin.post("/api/admin/distribute/more", json={}).status_code == 400
    assert len(app.repos["assignments"].list_with_people()) == 4                                  # nothing changed


def test_more_reviewers_is_refused_once_finalists_exist_and_works_in_a_party(app):
    from server.tests.helpers import set_pool
    admin, revs = _main_with(app, 3, 2)
    admin.post("/api/admin/distribute")
    set_pool(app, ["f0"])
    assert admin.post("/api/admin/distribute/more", json={"reviews_per_film": 3}).get_json()["code"] == "finalists_exist"
    pid, host, _ = make_party(app)
    for i in range(3):
        add_member(app, pid, f"p{i}@example.org", ("reviewer",))
    assert host.post(f"/api/parties/{pid}/admin/distribute").status_code == 200
    assert host.post(f"/api/parties/{pid}/admin/distribute/more", json={"reviews_per_film": 3}).status_code == 200
    stranger, _ = make_user(app, "stranger@example.org", [])
    assert stranger.post(f"/api/parties/{pid}/admin/distribute/more", json={"reviews_per_film": 3}).status_code == 404
