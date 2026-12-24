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
