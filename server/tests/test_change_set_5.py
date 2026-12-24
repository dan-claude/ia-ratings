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
