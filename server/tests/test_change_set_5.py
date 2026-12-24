"""Change set 5: the smaller fixes (A1, C3, C1, B2, A2). Later groups of the change set add their own tests below."""
from server.tests.helpers import add_member, assign, login_as, make_party, make_user, seed_film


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


# ---- B4: sign-in links one-time or reusable, and the site settings behind them ----------------------------------------------------

import pytest                                                                       # noqa: E402

from server.tests.test_email_links import build, invite, token_from               # noqa: E402


@pytest.fixture()
def mail(monkeypatch, tmp_path):
    app, fake = build(monkeypatch, tmp_path)
    admin, _ = make_user(app, "admin@example.org", ["admin"])
    return app, fake, admin


def _signin(app, token):
    return app.test_client().post("/api/auth/signin", json={"token": token})


def test_site_settings_start_as_the_app_has_always_worked_and_validate(mail):
    app, fake, admin = mail
    s = admin.get("/api/admin/site-settings").get_json()
    assert (s["site_email_link_type"], s["site_email_link_days"], s["site_reusable_link_days"]) == ("one_time", 7, 7)
    assert (s["site_new_party_reviews_per_film"], s["site_new_party_judging"], s["site_new_party_member_cap"]) == (2, True, 100)
    for bad in ({"site_email_link_days": 8}, {"site_email_link_days": 0}, {"site_email_link_type": "forever"}, {"nope": 1},
                {"site_new_party_member_cap": "100"}, {"site_import_lookup": "yes"}, {"site_reusable_link_days": True}):
        assert admin.put("/api/admin/site-settings", json=bad).status_code == 400, bad
    ok = admin.put("/api/admin/site-settings", json={"site_email_link_type": "reusable", "site_email_link_days": 3}).get_json()
    assert ok["site_email_link_type"] == "reusable" and ok["site_email_link_days"] == 3 and ok["site_reusable_link_days"] == 7
    rev, _ = make_user(app, "rev@example.org", ["reviewer"])
    assert rev.get("/api/admin/site-settings").status_code == 403 and rev.put("/api/admin/site-settings", json={}).status_code == 403


def test_a_one_time_link_still_works_once_by_default(mail):
    app, fake, admin = mail
    assert invite(admin).status_code == 201
    token = token_from(fake.calls[-1])
    assert "works once" in fake.calls[-1]["json"]["text"]
    assert _signin(app, token).status_code == 200 and _signin(app, token).status_code == 401


def test_a_reusable_emailed_link_works_again_until_it_expires_and_says_so(mail):
    app, fake, admin = mail
    admin.put("/api/admin/site-settings", json={"site_email_link_type": "reusable", "site_email_link_days": 2})
    assert invite(admin, "rev@example.org").status_code == 201
    mail_text = fake.calls[-1]["json"]["text"]
    assert "as many times as you like" in mail_text and "works once" not in mail_text
    token = token_from(fake.calls[-1])
    for _ in range(3):
        assert _signin(app, token).status_code == 200
    row = app.db.fetchone("SELECT reusable, use_count, used_at, expires_at FROM email_login_tokens")
    assert row["reusable"] == 1 and row["use_count"] == 3 and row["used_at"] is None
    users = {u["email"]: u for u in admin.get("/api/admin/users").get_json()}
    link = users["rev@example.org"]["email_link"]
    assert link["reusable"] is True and link["use_count"] == 3 and link["state"] == "pending"
    app.db.connect().execute("UPDATE email_login_tokens SET expires_at = datetime('now', '-1 minute')").connection.commit()
    assert _signin(app, token).status_code == 401


def test_the_admin_can_choose_for_one_send_and_a_newer_link_ends_the_old_one(mail):
    app, fake, admin = mail
    assert invite(admin, "rev@example.org", link_type="reusable", link_days=1).status_code == 201
    first = token_from(fake.calls[-1])
    assert _signin(app, first).status_code == 200
    app.db.connect().execute("UPDATE email_login_tokens SET created_at = datetime('now', '-2 hours')").connection.commit()
    uid = app.repos["users"].get_by_email("rev@example.org")["id"]
    assert admin.post(f"/api/admin/users/{uid}/email-link", json={"link_type": "one_time"}).status_code == 200
    assert _signin(app, first).status_code == 401                                   # replaced by the newer link
    assert "works once" in fake.calls[-1]["json"]["text"]
    assert admin.post(f"/api/admin/users/{uid}/email-link", json={"link_days": 9}).status_code == 400
    assert admin.post(f"/api/admin/users/{uid}/email-link", json={"link_type": "sometimes"}).status_code == 400


def test_administrators_always_get_one_time_links(mail):
    app, fake, admin = mail
    admin.put("/api/admin/site-settings", json={"site_email_link_type": "reusable"})
    other, oid = make_user(app, "other-admin@example.org", ["admin"])
    assert admin.post(f"/api/admin/users/{oid}/email-link", json={"link_type": "reusable"}).status_code == 200
    token = token_from(fake.calls[-1])
    assert "works once" in fake.calls[-1]["json"]["text"]
    assert _signin(app, token).status_code == 200 and _signin(app, token).status_code == 401
    # a reusable emailed link that exists for someone who has since become an administrator is refused at sign-in
    rev, rid = make_user(app, "rev@example.org", ["reviewer"])
    assert admin.post(f"/api/admin/users/{rid}/email-link", json={}).status_code == 200
    reusable_token = token_from(fake.calls[-1])
    app.repos["users"].set_roles(rid, ["admin", "reviewer"]) if hasattr(app.repos["users"], "set_roles") else None
    r = _signin(app, reusable_token)
    assert r.status_code == 401 and r.get_json()["code"] == "admin_needs_email_link"


def test_automatic_emails_follow_the_setting_too(mail):
    app, fake, admin = mail
    admin.put("/api/admin/site-settings", json={"site_email_link_type": "reusable", "site_email_link_days": 4})
    rev, rid = make_user(app, "rev@example.org", ["reviewer"])
    prepared = app.services["email_links"].prepare_link(rid, system=True)
    assert prepared["reusable"] is True
    row = app.db.fetchone("SELECT reusable FROM email_login_tokens WHERE user_id = ?", (rid,))
    assert row["reusable"] == 1


def test_the_default_life_of_a_link_an_admin_issues_follows_the_setting(mail):
    app, fake, admin = mail
    from datetime import datetime, timedelta, timezone
    admin.put("/api/admin/site-settings", json={"site_reusable_link_days": 2})
    r = admin.post("/api/admin/users", json={"email": "x@example.org", "roles": ["reviewer"], "show_link": True}).get_json()
    expires = datetime.strptime(r["link"]["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    assert timedelta(days=1, hours=23) < expires - datetime.now(timezone.utc) < timedelta(days=2, minutes=1)


def test_a_new_party_starts_from_the_defaults(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    admin.put("/api/admin/site-settings", json={"site_new_party_reviews_per_film": 3, "site_new_party_judging": False,
                                                "site_new_party_member_cap": 12, "site_new_party_finalist_count": 5, "site_new_party_watch_time": False})
    pid = admin.post("/api/parties", json={"name": "Defaults party"}).get_json()["party"]["id"]
    s = app.registry.get(pid).settings.get()
    assert (s["reviews_per_film"], s["judging_enabled"], s["finalist_count"], s["watch_time_enabled"]) == (3, False, 5, False)
    assert app.repos["parties"].get(pid)["member_cap"] == 12
    # what the form asks for wins over the defaults
    pid2 = admin.post("/api/parties", json={"name": "Asked", "member_cap": 40, "judging_enabled": True}).get_json()["party"]["id"]
    assert app.repos["parties"].get(pid2)["member_cap"] == 40 and app.registry.get(pid2).settings.get()["judging_enabled"] is True


# ---- B1: the participant role ---------------------------------------------------------------------------------------------------------

def _party_with_participants(app, participants=2, reviewers=1, films=2):
    pid, host, _ = make_party(app)
    for i in range(films):
        seed_film(app, f"f{i}")
    people = [add_member(app, pid, f"p{i}@example.org", ("participant",)) for i in range(participants)]
    revs = [add_member(app, pid, f"r{i}@example.org", ("reviewer",)) for i in range(reviewers)]
    host.put(f"/api/parties/{pid}/admin/settings", json={"reviews_per_film": "everyone"})          # everyone gets every film
    return pid, host, people, revs


def test_a_participant_is_handed_films_like_a_reviewer(app):
    pid, host, people, revs = _party_with_participants(app, participants=2, reviewers=1, films=2)
    r = host.post(f"/api/parties/{pid}/admin/distribute")
    assert r.status_code == 200 and r.get_json()["reviewers"] == 3 and r.get_json()["assignments"] == 6
    (p, pid_user) = people[0]
    films = p.get(f"/api/parties/{pid}/me/films").get_json()["films"]
    assert len(films) == 2
    nxt = p.get(f"/api/parties/{pid}/films/next").get_json()
    assert nxt["screen"] == {"kind": "participant", "showFilm": False}
    saved = p.post(f"/api/parties/{pid}/films/{nxt['identifier']}/ratings", json={"scores": {"aesthetic": 7, "sound": 7, "appeal": 7}, "comment": ""})
    assert saved.status_code == 200
    progress = host.get(f"/api/parties/{pid}/admin/progress").get_json()
    assert {"participant"} in [set(x["roles"]) for x in progress["people"]]
    assert progress["overall"]["reviews_per_film"] == 3


def test_a_reviewer_has_the_standard_screen_and_a_party_with_both_roles_gets_the_participant_one(app):
    pid, host, people, revs = _party_with_participants(app, participants=1, reviewers=1, films=1)
    both, both_id = add_member(app, pid, "both@example.org", ("reviewer", "participant"))
    host.put(f"/api/parties/{pid}/admin/settings", json={"reviews_per_film": "everyone"})
    host.post(f"/api/parties/{pid}/admin/distribute")
    for client in (people[0][0], both):
        assert client.get(f"/api/parties/{pid}/films/next").get_json()["screen"]["kind"] == "participant"
    rev = revs[0][0]
    if rev.get(f"/api/parties/{pid}/me/films").get_json()["films"]:
        assert rev.get(f"/api/parties/{pid}/films/next").get_json()["screen"] == {"kind": "standard"}


def test_the_host_chooses_whether_participants_start_with_the_film(app):
    pid, host, people, revs = _party_with_participants(app, participants=1, reviewers=0, films=1)
    host.post(f"/api/parties/{pid}/admin/distribute")
    p = people[0][0]
    assert p.get(f"/api/parties/{pid}/films/next").get_json()["screen"]["showFilm"] is False
    assert host.put(f"/api/parties/{pid}/admin/settings", json={"participants_start_with_film": True}).get_json()["participants_start_with_film"] is True
    assert p.get(f"/api/parties/{pid}/films/next").get_json()["screen"]["showFilm"] is True
    assert host.put(f"/api/parties/{pid}/admin/settings", json={"participants_start_with_film": "yes"}).status_code == 400


def test_a_participant_can_pick_an_honorable_mention_and_is_emailed_with_the_reviewers(app):
    pid, host, people, revs = _party_with_participants(app, participants=1, reviewers=0, films=1)
    host.post(f"/api/parties/{pid}/admin/distribute")
    p, uid = people[0]
    assert p.put(f"/api/parties/{pid}/me/honorable-mention", json={"identifier": "f0", "round": "reviewers"}).status_code in (200, 201)
    assert uid in app.services["notifications"].audience(pid, "reviewers_ready")
    assert host.get(f"/api/parties/{pid}/admin/honorable-mentions?round=reviewers").get_json()["people_total"] == 1


def test_participants_exist_only_in_watch_parties(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    r = admin.put(f"/api/admin/users/{make_user(app, 'x@example.org')[1]}/roles", json={"roles": ["participant"]})
    assert r.status_code == 400


# ---- B3: removing a person completely --------------------------------------------------------------------------------------------------

def _remove(admin, uid, email):
    return admin.delete(f"/api/admin/users/{uid}", json={"confirm": email})


def test_a_person_who_never_held_a_film_is_deleted_completely(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    pid, host, _ = make_party(app)
    guest, gid = add_member(app, pid, "gone@example.org", ("reviewer",))
    r = _remove(admin, gid, "gone@example.org")
    assert r.status_code == 200 and r.get_json()["result"] == "deleted"
    assert app.repos["users"].get_by_id(gid) is None
    assert app.repos["memberships"].roles(pid, gid) == []
    assert guest.get("/api/me").status_code == 401                              # their sign-in ended at once


def test_a_person_with_ratings_is_archived_and_the_results_do_not_change(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    rev, rid = make_user(app, "rev@example.org", ["reviewer"])
    other, oid = make_user(app, "other@example.org", ["reviewer"])
    for who_id in (rid, oid):
        assign(app, who_id, seed_film(app, "f1") if who_id == rid else app.repos["films"].get_by_identifier("f1")["id"])
    for c in (rev, other):
        assert c.post("/api/films/f1/ratings", json={"scores": {"aesthetic": 8, "sound": 8, "appeal": 8}, "comment": ""}).status_code == 200
    before = admin.get("/api/admin/results/films").get_json()
    r = _remove(admin, rid, "rev@example.org")
    assert r.status_code == 200 and r.get_json()["result"] == "archived"
    assert admin.get("/api/admin/results/films").get_json() == before                               # nothing in the results moved
    assert rev.get("/api/me").status_code == 401 and rev.get("/api/me/films").status_code == 401
    emails = [u["email"] for u in admin.get("/api/admin/users").get_json()]
    assert "rev@example.org" not in emails
    removed = admin.get("/api/admin/users?removed=1").get_json()
    assert [u["email"] for u in removed] == ["rev@example.org"] and removed[0]["archived_at"]
    assert rid not in app.services["notifications"].audience(1, "reviewers_ready")


def test_an_archived_person_cannot_sign_in_or_ask_for_a_link_and_their_old_link_is_dead(mail):
    app, fake, admin = mail
    rev, rid = make_user(app, "rev@example.org", ["reviewer"])
    assign(app, rid, seed_film(app, "f1"))
    assert rev.post("/api/films/f1/ratings", json={"scores": {"aesthetic": 5, "sound": 5, "appeal": 5}, "comment": ""}).status_code == 200
    link = admin.post(f"/api/admin/users/{rid}/login-link", json={}).get_json()["link"]
    token = link["path"].split("#", 1)[1]
    assert _remove(admin, rid, "rev@example.org").get_json()["result"] == "archived"
    assert _signin(app, token).status_code == 401
    before = len(fake.calls)
    app.services["email_links"].request_link("rev@example.org")
    app.services["email_links"].wait()
    assert len(fake.calls) == before                                                                  # nothing is emailed to a removed person


def test_adding_a_removed_persons_address_asks_first_and_then_brings_the_account_back(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    rev, rid = make_user(app, "rev@example.org", ["reviewer"])
    assign(app, rid, seed_film(app, "f1"))
    rev.post("/api/films/f1/ratings", json={"scores": {"aesthetic": 5, "sound": 5, "appeal": 5}, "comment": ""})
    _remove(admin, rid, "rev@example.org")
    asked = admin.post("/api/admin/users", json={"email": "Rev@Example.org", "roles": ["reviewer"]})
    assert asked.status_code == 409 and asked.get_json()["code"] == "archived_person" and asked.get_json()["archived_at"]
    back = admin.post("/api/admin/users", json={"email": "rev@example.org", "roles": ["judge"], "restore": True})
    assert back.status_code == 201 and back.get_json()["restored"] is True and back.get_json()["user"]["id"] == rid
    row = app.repos["users"].get_by_id(rid)
    assert row["archived_at"] is None and row["is_judge"] == 1 and row["is_reviewer"] == 0
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM ratings WHERE user_id = ?", (rid,))["n"] == 1      # the ratings are still theirs
    assert "rev@example.org" in [u["email"] for u in admin.get("/api/admin/users").get_json()]


def test_removing_needs_the_email_the_admin_and_not_yourself(app):
    admin, aid = make_user(app, "site@example.org", ["admin"])
    other, oid = make_user(app, "o@example.org", ["reviewer"])
    assert admin.delete(f"/api/admin/users/{oid}", json={"confirm": "wrong@example.org"}).status_code == 400
    assert admin.delete(f"/api/admin/users/{oid}").status_code == 400
    assert _remove(admin, aid, "site@example.org").status_code == 409
    assert other.delete(f"/api/admin/users/{aid}", json={"confirm": "site@example.org"}).status_code == 403
    assert admin.delete("/api/admin/users/9999", json={"confirm": "x"}).status_code == 404


def test_a_host_cannot_add_a_removed_persons_address_to_a_party(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    rev, rid = make_user(app, "rev@example.org", ["reviewer"])
    assign(app, rid, seed_film(app, "f1"))
    rev.post("/api/films/f1/ratings", json={"scores": {"aesthetic": 5, "sound": 5, "appeal": 5}, "comment": ""})
    _remove(admin, rid, "rev@example.org")
    pid, host, _ = make_party(app)
    r = host.post(f"/api/parties/{pid}/members", json={"email": "rev@example.org", "roles": ["reviewer"]})
    assert r.status_code == 400 and app.repos["memberships"].roles(pid, rid) == []


def test_a_backup_from_schema_12_still_restores(app):
    """A backup made before schema 13 has none of its columns; restoring it leaves them at their defaults."""
    import json
    admin, _ = make_user(app, "site@example.org", ["admin"])
    rev, rid = make_user(app, "rev@example.org", ["reviewer"])
    assign(app, rid, seed_film(app, "f1"))
    backup = json.loads(admin.get("/api/admin/db/backup").data)
    backup["schema_version"] = 12
    for row in backup["tables"]["users"]:
        row.pop("archived_at", None)
    for row in backup["tables"]["films"]:
        row.pop("archive_status", None)
        row.pop("archive_checked_at", None)
    r = admin.post("/api/admin/db/restore", json=backup)
    assert r.status_code == 200, r.get_json()
    assert app.repos["users"].get_by_email("rev@example.org")["archived_at"] is None
    assert app.repos["films"].get_by_identifier("f1")["archive_status"] is None
    assert admin.get("/api/admin/results/films").status_code == 200


def test_a_backup_keeps_a_removed_person_removed(app):
    import json
    admin, _ = make_user(app, "site@example.org", ["admin"])
    rev, rid = make_user(app, "rev@example.org", ["reviewer"])
    assign(app, rid, seed_film(app, "f1"))
    rev.post("/api/films/f1/ratings", json={"scores": {"aesthetic": 5, "sound": 5, "appeal": 5}, "comment": ""})
    _remove(admin, rid, "rev@example.org")
    backup = json.loads(admin.get("/api/admin/db/backup").data)
    assert admin.post("/api/admin/db/restore", json=backup).status_code == 200
    assert app.repos["users"].get_by_email("rev@example.org")["archived_at"]


# ---- C2: a party after the finalists exist rates just the finalists ---------------------------------------------------------------------

def _main_finalists(app, n_films=4, finalists=("f1", "f3")):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    for i in range(n_films):
        seed_film(app, f"f{i}")
    from server.tests.helpers import set_pool
    set_pool(app, list(finalists))
    return admin


def test_a_party_made_after_the_finalists_defaults_to_them_with_no_judging(app):
    admin = _main_finalists(app)
    assert admin.get("/api/parties").get_json()["defaults"] == {"film_scope": "finalists", "main_has_finalists": True, "member_cap": 100, "judging_enabled": False}
    pid = admin.post("/api/parties", json={"name": "After the finals", "host_email": "h@example.org"}).get_json()["party"]["id"]
    s = app.registry.get(pid).settings.get()
    assert s["film_scope"] == "finalists" and s["judging_enabled"] is False
    # asked for explicitly, the form wins
    q = admin.post("/api/parties", json={"name": "Everything", "film_scope": "all"}).get_json()["party"]["id"]
    assert app.registry.get(q).settings.get()["film_scope"] == "all" and app.registry.get(q).settings.get()["judging_enabled"] is True
    assert admin.post("/api/parties", json={"name": "Odd", "film_scope": "some"}).status_code == 400


def test_a_party_before_any_finalists_rates_everything_unless_the_site_default_says_otherwise(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    assert admin.get("/api/parties").get_json()["defaults"]["film_scope"] == "all"
    admin.put("/api/admin/site-settings", json={"site_new_party_films": "finalists"})
    pid = admin.post("/api/parties", json={"name": "Finalists later"}).get_json()["party"]["id"]
    assert app.registry.get(pid).settings.get()["film_scope"] == "finalists"


def test_a_finalists_only_party_hands_out_and_shows_only_those_films_as_they_were_at_hand_out(app):
    from server.tests.helpers import set_pool
    admin = _main_finalists(app, n_films=4, finalists=("f1", "f3"))
    pid = admin.post("/api/parties", json={"name": "Finals night", "host_email": "h@example.org"}).get_json()["party"]["id"]
    host = login_as(app, app.repos["users"].get_by_email("h@example.org")["id"])
    guests = [add_member(app, pid, f"g{i}@example.org", ("participant",)) for i in range(2)]
    host.put(f"/api/parties/{pid}/admin/settings", json={"reviews_per_film": "everyone"})
    assert [f["identifier"] for f in host.get(f"/api/parties/{pid}/admin/progress").get_json()["films"]] == ["f1", "f3"]     # (live until the hand-out)
    assert host.post(f"/api/parties/{pid}/admin/distribute").get_json()["assignments"] == 4                              # 2 films x 2 people
    set_pool(app, ["f0", "f2"])                                                                                              # the main contest changes its mind
    assert [f["identifier"] for f in host.get(f"/api/parties/{pid}/admin/progress").get_json()["films"]] == ["f1", "f3"]    # ... the party keeps its films
    held = {f["identifier"] for f in guests[0][0].get(f"/api/parties/{pid}/me/films").get_json()["films"]}
    assert held == {"f1", "f3"}
    assert guests[0][0].get(f"/api/parties/{pid}/films/f0").status_code == 404
    # the main contest is unaffected, and resetting the hand-out follows the main contest's finalists again
    assert len(admin.get("/api/admin/progress").get_json()["films"]) == 4
    host.post(f"/api/parties/{pid}/admin/distribute/reset", json={"confirm": "RESET"})
    assert [f["identifier"] for f in host.get(f"/api/parties/{pid}/admin/progress").get_json()["films"]] == ["f0", "f2"]


def test_a_finalists_only_party_cannot_be_handed_out_before_the_main_contest_has_finalists(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    seed_film(app, "f0")
    pid = admin.post("/api/parties", json={"name": "Too early", "film_scope": "finalists", "host_email": "h@example.org"}).get_json()["party"]["id"]
    host = login_as(app, app.repos["users"].get_by_email("h@example.org")["id"])
    add_member(app, pid, "g@example.org", ("participant",))
    host.put(f"/api/parties/{pid}/admin/settings", json={"reviews_per_film": 1})
    r = host.post(f"/api/parties/{pid}/admin/distribute")
    assert r.status_code == 409 and r.get_json()["code"] == "no_finalists_yet"


def test_the_films_choice_is_for_parties_and_fixed_once_handed_out(app):
    admin, _ = make_user(app, "site@example.org", ["admin"])
    assert admin.put("/api/admin/settings", json={"film_scope": "finalists"}).status_code == 400            # the main contest rates every film
    pid, host, _ = make_party(app)
    seed_film(app, "f0")
    add_member(app, pid, "g@example.org", ("reviewer",))
    host.put(f"/api/parties/{pid}/admin/settings", json={"reviews_per_film": 1})
    assert host.put(f"/api/parties/{pid}/admin/settings", json={"film_scope": "finalists"}).status_code == 200
    assert host.put(f"/api/parties/{pid}/admin/settings", json={"film_scope": "all"}).status_code == 200
    host.post(f"/api/parties/{pid}/admin/distribute")
    r = host.put(f"/api/parties/{pid}/admin/settings", json={"film_scope": "finalists"})
    assert r.status_code == 409 and r.get_json()["code"] == "handed_out"
    assert host.put(f"/api/parties/{pid}/admin/settings", json={"film_scope": "all"}).status_code == 200      # (the same value is harmless)
