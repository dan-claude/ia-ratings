"""Watch parties: the site admin creates and closes them, a host runs their people, and the rules that stop a host from
reaching anything outside their party (D1 to D8 of the plan)."""
import pytest

from server.tests.helpers import add_member, all_scores, login_as, make_party, make_user, seed_film


@pytest.fixture()
def site(app):
    admin, aid = make_user(app, "site@example.org", ["admin"])
    return admin


# ---- the site admin's side ---------------------------------------------------------------------------------------

def test_a_site_admin_creates_a_party_with_its_host_and_nothing_is_sent(app, site):
    r = site.post("/api/parties", json={"name": "  Friday   watch party ", "event_date": "2027-01-15", "host_email": "Host@Example.org"})
    assert r.status_code == 201
    party = r.get_json()["party"]
    assert (party["name"], party["event_date"], party["status"], party["member_cap"], party["hosts"], party["people"]) == \
           ("Friday watch party", "2027-01-15", "open", 100, ["host@example.org"], 1)
    pid = party["id"]
    assert pid == 2                                                                    # (the main contest is 1)
    assert app.repos["memberships"].roles(pid, r.get_json()["host_user_id"]) == ["host"]
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM login_links")["n"] == 0           # no link ...
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM email_login_tokens")["n"] == 0    # ... and no email
    listed = site.get("/api/parties").get_json()["parties"]
    assert [(p["id"], p["name"], p["is_main"]) for p in listed] == [(1, "Main contest", True), (2, "Friday watch party", False)]


def test_a_party_can_be_made_without_a_host_and_judging_can_start_off(app, site):
    r = site.post("/api/parties", json={"name": "Quiet one", "judging_enabled": False, "member_cap": 12})
    assert r.status_code == 201 and r.get_json()["party"]["hosts"] == [] and r.get_json()["party"]["member_cap"] == 12
    pid = r.get_json()["party"]["id"]
    assert app.registry.get(pid).settings.get()["judging_enabled"] is False
    assert app.registry.main.settings.get()["judging_enabled"] is True                  # (other places are not touched)


@pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "x" * 81}, {"name": 5}, {"name": "Main contest"}, {"name": "main CONTEST"},
                                  {"name": "Ok", "host_email": "not-an-email"}, {"name": "Ok", "member_cap": 0},
                                  {"name": "Ok", "member_cap": 1001}, {"name": "Ok", "member_cap": "100"},
                                  {"name": "Ok", "judging_enabled": "yes"}, {"name": "Ok", "event_date": "x" * 41},
                                  {"name": "bell\x07"}])
def test_bad_party_details_are_refused_and_nothing_is_made(app, site, body):
    assert site.post("/api/parties", json=body).status_code == 400
    assert [p["id"] for p in site.get("/api/parties").get_json()["parties"]] == [1]


def test_party_names_are_unique_whatever_the_case(app, site):
    assert site.post("/api/parties", json={"name": "Friday"}).status_code == 201
    r = site.post("/api/parties", json={"name": "FRIDAY"})
    assert r.status_code == 409 and r.get_json()["code"] == "name_taken"


def test_rename_change_the_cap_close_reopen(app, site):
    pid = site.post("/api/parties", json={"name": "Old name", "host_email": "h@example.org"}).get_json()["party"]["id"]
    r = site.patch(f"/api/parties/{pid}", json={"name": "New name", "member_cap": 5, "event_date": ""})
    assert r.status_code == 200 and (r.get_json()["party"]["name"], r.get_json()["party"]["member_cap"]) == ("New name", 5)
    assert site.patch(f"/api/parties/{pid}", json={"nope": 1}).status_code == 400
    assert site.patch(f"/api/parties/{pid}", json={"member_cap": 0}).status_code == 400
    assert site.post(f"/api/parties/{pid}/close").get_json()["party"]["status"] == "closed"
    assert site.post(f"/api/parties/{pid}/reopen").get_json()["party"]["status"] == "open"
    assert site.post("/api/parties/9999/close").status_code == 404
    other = site.post("/api/parties", json={"name": "Other"}).get_json()["party"]["id"]
    assert site.patch(f"/api/parties/{other}", json={"name": "new NAME"}).status_code == 409        # taken (any case)


def test_the_cap_cannot_go_below_the_people_already_in(app, site):
    pid, host, _ = make_party(app, "P", "h@example.org")
    for i in range(3):
        add_member(app, pid, f"r{i}@example.org")
    assert site.patch(f"/api/parties/{pid}", json={"member_cap": 3}).get_json()["code"] == "cap_below_members"      # 4 people
    assert site.patch(f"/api/parties/{pid}", json={"member_cap": 4}).status_code == 200


def test_deleting_a_party_needs_its_name_and_removes_only_that_party(app, site):
    seed_film(app, "f1")
    p, host_p, _ = make_party(app, "Delete me", "h1@example.org")
    q, host_q, _ = make_party(app, "Keep me", "h2@example.org")
    for pid, email in ((p, "a@example.org"), (q, "b@example.org")):
        c, uid = add_member(app, pid, email)
        app.registry.get(pid).assignments.add(uid, 1)
        c.post(f"/api/parties/{pid}/films/f1/ratings", json={"scores": all_scores(5), "comment": "x"})
        app.registry.get(pid).settings.update({"finalist_count": 3})
        app.registry.get(pid).films.set_judges_pool([1])
    app.repos["users"].set_last_party(2, p)
    assert site.delete(f"/api/parties/{p}", json={}).status_code == 400
    assert site.delete(f"/api/parties/{p}", json={"confirm": "wrong"}).status_code == 400
    r = site.delete(f"/api/parties/{p}", json={"confirm": "Delete me"})
    assert r.status_code == 200 and r.get_json()["deleted"]["ratings"] == 1 and r.get_json()["deleted"]["parties"] == 1
    count = lambda table, pid: app.db.fetchone(f"SELECT COUNT(*) AS n FROM {table} WHERE party_id = ?", (pid,))["n"]
    for table in ("memberships", "assignments", "ratings", "finalists", "settings"):
        assert count(table, p) == 0 and count(table, q) >= 1, table
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM rating_scores")["n"] == 3                  # only Keep me's scores remain
    assert app.repos["users"].get_by_email("a@example.org") is not None                           # accounts stay
    assert app.repos["users"].get_by_id(2)["last_party_id"] is None
    assert host_p.get(f"/api/parties/{p}/members").status_code == 404                              # gone for everyone
    assert site.get(f"/api/parties/{p}/admin/progress").status_code == 404


# ---- a host's people ---------------------------------------------------------------------------------------------

@pytest.fixture()
def party(app, site):
    pid, host, hid = make_party(app, "Friday", "host@example.org")
    return pid, host, hid


def test_a_host_adds_people_by_email_and_it_creates_accounts_sends_nothing(app, party):
    pid, host, _ = party
    r = host.post(f"/api/parties/{pid}/members", json={"email": " New@Example.org ", "roles": ["reviewer", "judge"]})
    assert r.status_code == 201
    assert r.get_json()["member"]["email"] == "new@example.org" and r.get_json()["member"]["roles"] == ["reviewer", "judge"]
    assert "email" not in r.get_json()
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM email_login_tokens")["n"] == 0 and app.db.fetchone("SELECT COUNT(*) AS n FROM login_links")["n"] == 0
    user = app.repos["users"].get_by_email("new@example.org")
    assert (user["is_admin"], user["is_reviewer"], user["is_judge"]) == (0, 0, 0)         # (no role in the main contest)
    assert app.repos["memberships"].roles(pid, user["id"]) == ["reviewer", "judge"]


@pytest.mark.parametrize("body", [{}, {"email": "x"}, {"email": "a@example.org"}, {"email": "a@example.org", "roles": []},
                                  {"email": "a@example.org", "roles": "reviewer"}, {"email": "a@example.org", "roles": ["admin"]},
                                  {"email": "a@example.org", "roles": ["owner"]}, {"email": "a@example.org", "roles": [1]},
                                  {"email": "a@example.org", "roles": ["reviewer"], "send_email": "yes"}])
def test_bad_member_requests_are_refused(app, party, body):
    pid, host, _ = party
    assert host.post(f"/api/parties/{pid}/members", json=body).status_code == 400
    assert [m["email"] for m in host.get(f"/api/parties/{pid}/members").get_json()["members"]] == ["host@example.org"]


def test_a_host_cannot_make_anyone_a_site_admin_or_touch_the_main_contest(app, party):
    pid, host, _ = party
    r = host.post(f"/api/parties/{pid}/members", json={"email": "main-admin@example.org", "roles": ["reviewer"]})
    assert r.status_code == 201
    user = app.repos["users"].get_by_email("main-admin@example.org")
    assert user["is_admin"] == 0 and app.repos["memberships"].roles(1, user["id"]) == []
    assert host.put(f"/api/admin/users/{user['id']}/roles", json={"roles": ["admin"]}).status_code == 403
    assert host.post("/api/admin/users", json={"email": "z@example.org", "roles": ["admin"]}).status_code == 403
    assert host.get("/api/admin/users").status_code == 403


def test_adding_someone_who_already_has_an_account_looks_the_same(app, party):
    """The host never learns whether an account existed (or what else it holds)."""
    pid, host, _ = party
    make_user(app, "known@example.org", ["admin", "reviewer"])                             # a main-contest admin and reviewer
    fresh = host.post(f"/api/parties/{pid}/members", json={"email": "fresh@example.org", "roles": ["reviewer"]})
    known = host.post(f"/api/parties/{pid}/members", json={"email": "known@example.org", "roles": ["reviewer"]})
    assert (fresh.status_code, known.status_code) == (201, 201)
    shape = lambda r: {"ok": r.get_json()["ok"], "keys": sorted(r.get_json()["member"]), "roles": r.get_json()["member"]["roles"]}
    assert shape(fresh) == shape(known) == {"ok": True, "keys": ["email", "id", "roles"], "roles": ["reviewer"]}
    listing = host.get(f"/api/parties/{pid}/members").get_json()["members"]
    assert {m["email"]: m["roles"] for m in listing if m["email"] == "known@example.org"} == {"known@example.org": ["reviewer"]}
    assert all(set(m) <= {"id", "email", "roles", "email_link", "emails"} for m in listing)   # no is_admin, no other places
    # and the account kept everything it had
    known_row = app.repos["users"].get_by_email("known@example.org")
    assert known_row["is_admin"] == 1 and known_row["is_reviewer"] == 1


def test_adding_a_member_twice_changes_nothing_and_adding_a_role_adds_it(app, party):
    pid, host, _ = party
    assert host.post(f"/api/parties/{pid}/members", json={"email": "a@example.org", "roles": ["reviewer"]}).status_code == 201
    again = host.post(f"/api/parties/{pid}/members", json={"email": "a@example.org", "roles": ["reviewer"]})
    assert again.status_code == 200 and again.get_json()["member"]["roles"] == ["reviewer"]
    more = host.post(f"/api/parties/{pid}/members", json={"email": "a@example.org", "roles": ["judge"]})
    assert more.get_json()["member"]["roles"] == ["reviewer", "judge"]


def test_the_cap_counts_everyone_hosts_included(app, site):
    pid = site.post("/api/parties", json={"name": "Small", "host_email": "h@example.org", "member_cap": 3}).get_json()["party"]["id"]
    host = login_as(app, app.repos["users"].get_by_email("h@example.org")["id"])
    for email in ("a@example.org", "b@example.org"):
        assert host.post(f"/api/parties/{pid}/members", json={"email": email, "roles": ["reviewer"]}).status_code == 201
    r = host.post(f"/api/parties/{pid}/members", json={"email": "c@example.org", "roles": ["reviewer"]})
    assert r.status_code == 409 and r.get_json()["code"] == "party_full"
    assert app.repos["users"].get_by_email("c@example.org") is None                          # (no account was made either)
    # someone already in can still get another role, and the site admin can raise the cap
    assert host.post(f"/api/parties/{pid}/members", json={"email": "a@example.org", "roles": ["judge"]}).status_code == 200
    assert site.patch(f"/api/parties/{pid}", json={"member_cap": 4}).status_code == 200
    assert host.post(f"/api/parties/{pid}/members", json={"email": "c@example.org", "roles": ["reviewer"]}).status_code == 201


def test_a_host_sees_only_their_partys_people(app, party):
    pid, host, _ = party
    other, other_host, _ = make_party(app, "Other", "other-host@example.org")
    add_member(app, other, "other-reviewer@example.org")
    add_member(app, pid, "mine@example.org")
    listing = host.get(f"/api/parties/{pid}/members").get_json()
    assert sorted(m["email"] for m in listing["members"]) == ["host@example.org", "mine@example.org"]
    assert listing["member_cap"] == 100 and listing["count"] == 2
    progress = host.get(f"/api/parties/{pid}/admin/progress").get_json()
    assert all(p["email"] in ("mine@example.org", "host@example.org") for p in progress["people"])


def test_changing_and_removing_roles_keeps_the_ratings(app, party):
    pid, host, _ = party
    seed_film(app, "f1")
    rev, rid = add_member(app, pid, "r@example.org")
    app.registry.get(pid).assignments.add(rid, 1)
    rev.post(f"/api/parties/{pid}/films/f1/ratings", json={"scores": all_scores(6)})
    r = host.put(f"/api/parties/{pid}/members/{rid}", json={"roles": ["judge"]})
    assert r.status_code == 200 and r.get_json()["roles"] == ["judge"]
    assert host.put(f"/api/parties/{pid}/members/{rid}", json={"roles": []}).status_code == 400
    assert host.put(f"/api/parties/{pid}/members/{rid}", json={"roles": ["admin"]}).status_code == 400
    assert host.delete(f"/api/parties/{pid}/members/{rid}").status_code == 200
    assert host.delete(f"/api/parties/{pid}/members/{rid}").status_code == 404                       # no longer in it
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM ratings WHERE party_id = ?", (pid,))["n"] == 1   # D3
    assert rev.get(f"/api/parties/{pid}/me/films").status_code == 404                                  # and they can't get in
    other = app.repos["users"].create_user("outsider@example.org", [])
    assert host.put(f"/api/parties/{pid}/members/{other}", json={"roles": ["judge"]}).status_code == 404   # not their person
    assert host.delete(f"/api/parties/{pid}/members/{other}").status_code == 404
    assert app.repos["users"].get_by_id(other) is not None


def test_a_party_always_keeps_a_host_unless_the_site_admin_says_otherwise(app, party, site):
    pid, host, hid = party
    r = host.delete(f"/api/parties/{pid}/members/{hid}")
    assert r.status_code == 409 and r.get_json()["code"] == "last_host"
    assert host.put(f"/api/parties/{pid}/members/{hid}", json={"roles": ["reviewer"]}).status_code == 409
    assert host.post(f"/api/parties/{pid}/members", json={"email": "second@example.org", "roles": ["host"]}).status_code == 201     # D5
    assert host.put(f"/api/parties/{pid}/members/{hid}", json={"roles": ["reviewer"]}).status_code == 200        # now there is another
    assert host.get(f"/api/parties/{pid}/members").status_code == 403                                             # (and they stepped down)
    second = login_as(app, app.repos["users"].get_by_email("second@example.org")["id"])
    assert second.delete(f"/api/parties/{pid}/members/{app.repos['users'].get_by_email('second@example.org')['id']}").status_code == 409
    assert site.delete(f"/api/parties/{pid}/members/{app.repos['users'].get_by_email('second@example.org')['id']}").status_code == 200


# ---- links and emails: a host can only email a one-time link ----------------------------------------------------------

@pytest.fixture()
def mailed(monkeypatch, tmp_path):
    """(app with email set up, the fake Resend, party id, the host's client): a party on an app that can send email."""
    from server.tests.test_email_links import build
    app, fake = build(monkeypatch, tmp_path)
    make_user(app, "site@example.org", ["admin"])
    pid, host, _ = make_party(app, "Friday", "host@example.org")
    return app, fake, pid, host


def test_a_host_can_email_a_member_a_one_time_link_naming_the_party(mailed):
    app, fake, pid, host = mailed
    r = host.post(f"/api/parties/{pid}/members", json={"email": "new@example.org", "roles": ["reviewer"], "send_email": True})
    assert r.status_code == 201 and r.get_json()["email"]["sent"] is True
    (call,) = [c["json"] for c in fake.calls]
    assert call["to"] == ["new@example.org"] and call["subject"] == "Friday: your sign-in link for IA Film Rater"
    assert 'watch party "Friday"' in call["text"] and "host@example.org has invited you" in call["text"] and "(as reviewer)" in call["text"]
    assert "/signin#" in call["text"]
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM login_links")["n"] == 0                  # one-time only, never a reusable link
    uid = r.get_json()["member"]["id"]
    again = host.post(f"/api/parties/{pid}/members/{uid}/email-link")
    assert again.status_code == 429                                                             # the per-person limit: 1 a minute
    app.db.connect().execute("UPDATE email_login_tokens SET created_at = datetime('now', '-2 minutes')").connection.commit()
    assert host.post(f"/api/parties/{pid}/members/{uid}/email-link").status_code == 200
    last = fake.calls[-1]["json"]
    assert last["subject"] == "Friday: your sign-in link for IA Film Rater" and "new sign-in link" in last["text"]


def test_a_host_cannot_email_a_link_to_someone_outside_their_party(mailed):
    app, fake, pid, host = mailed
    uid = app.repos["users"].create_user("outsider@example.org", ["admin"])
    assert host.post(f"/api/parties/{pid}/members/{uid}/email-link").status_code == 404
    assert fake.calls == []


def test_email_that_is_not_set_up_refuses_before_anything_is_made(app, party):
    pid, host, _ = party
    r = host.post(f"/api/parties/{pid}/members", json={"email": "new@example.org", "roles": ["reviewer"], "send_email": True})
    assert r.status_code == 409 and r.get_json()["code"] == "email_not_configured"
    assert app.repos["users"].get_by_email("new@example.org") is None


def test_a_host_has_no_route_to_a_reusable_link_or_to_end_a_session(app, party):
    pid, host, hid = party
    rev, rid = add_member(app, pid, "r@example.org")
    for method, path in [("POST", f"/api/admin/users/{rid}/login-link"), ("PUT", f"/api/admin/users/{rid}/login-link"),
                         ("DELETE", f"/api/admin/users/{rid}/login-link"), ("POST", f"/api/admin/users/{rid}/email-link"),
                         ("POST", f"/api/parties/{pid}/members/{rid}/login-link"), ("DELETE", f"/api/parties/{pid}/members/{rid}/login-link")]:
        assert host.open(path, method=method, json={}).status_code in (403, 404, 405), path
    assert rev.get("/api/me").status_code == 200


def test_a_host_gets_no_site_wide_pages(app, party):
    pid, host, _ = party
    for path in ("/api/admin/db/tables", "/api/admin/db/backup", "/api/admin/db/users", "/api/admin/email", "/api/admin/jobs/status",
                 "/api/admin/backup-email", "/api/parties"):
        assert host.get(path).status_code == 403, path
    for method, path in [("POST", "/api/admin/db/empty"), ("POST", "/api/admin/db/reset-all"), ("POST", "/api/admin/db/restore"), ("POST", "/api/admin/import"),
                         ("POST", "/api/admin/films/lengths"), ("POST", "/api/admin/email/test"), ("POST", "/api/parties")]:
        assert host.open(path, method=method, json={}).status_code == 403, path


def test_the_main_people_list_says_who_is_only_in_watch_parties(app, site):
    pid, host, hid = make_party(app, "Friday", "host@example.org")
    add_member(app, pid, "p@example.org")
    make_user(app, "main@example.org", ["reviewer"])
    both = make_user(app, "both@example.org", ["reviewer"])[1]
    app.repos["memberships"].add_roles(pid, both, ["reviewer"])
    rows = {u["email"]: u for u in site.get("/api/admin/users").get_json()}
    assert (rows["host@example.org"]["roles"], rows["host@example.org"]["watch_parties"]) == ([], 1)       # no main role, one party
    assert rows["main@example.org"]["watch_parties"] == 0
    assert (rows["both@example.org"]["roles"], rows["both@example.org"]["watch_parties"]) == (["reviewer"], 1)
