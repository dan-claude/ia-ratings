"""Who can reach what: every route has an access class, and every route that belongs to a place is tried by people who
are outside it, who are only members of it, who run it and who run another one.

This is the safety net of the watch parties: a host must never see or change anything outside their party."""
import pytest

from server.access import CLASSES, HOST, MEMBER, PUBLIC, SIGNED_IN, SITE, route_classes
from server.tests.helpers import add_member, all_scores, assign, login_as, make_party, make_user, seed_film

NOT_FOUND = {"error": "Not found"}


# ---- every route is classified -----------------------------------------------------------------------------

def test_every_api_route_has_exactly_one_access_class(app):
    classes = route_classes(app)
    assert classes, "no /api/ routes found"
    unclassified = sorted(e for e, c in classes.items() if c is None)
    assert unclassified == [], f"these routes have no access class (use a decorator from server/access.py): {unclassified}"
    assert set(classes.values()) <= set(CLASSES)


def test_the_classes_match_what_the_routes_are_for(app):
    """Admin addresses are never open to a mere member, and the site-wide ones are never open to a host."""
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith("/api/"):
            continue
        cls = route_classes(app)[rule.endpoint]
        if "/admin/" in rule.rule:
            assert cls in (HOST, SITE), (rule.rule, cls)
        if rule.endpoint.startswith(("admin.",)):
            assert cls == SITE, (rule.rule, cls)             # the site-wide routes: files, accounts, links, database
        if rule.rule.startswith("/api/auth/") or rule.rule == "/api/health":
            assert cls == PUBLIC, (rule.rule, cls)


def test_a_host_has_no_way_to_issue_a_sign_in_link_or_end_a_session(app):
    """The routes that mint a reusable link, cancel one or change roles/accounts are site-admin only, and none is
    reachable under a party's address."""
    for rule in app.url_map.iter_rules():
        if "login-link" in rule.rule or rule.rule.endswith("/roles") or rule.rule.startswith("/api/admin/users"):
            assert route_classes(app)[rule.endpoint] == SITE, rule.rule
            assert "/parties/" not in rule.rule, rule.rule


def test_the_client_sends_every_place_route_to_the_right_place(app):
    """`PLACE_API` in client/src/place.js lists the paths the client rewrites to `/api/parties/<id>/...` inside a watch party.
    A place route missing from it would, in a party, quietly talk to the main contest (a site admin would see the whole
    site's activity there). Every route served under a party's address must match."""
    import re
    from pathlib import Path
    source = (Path(__file__).resolve().parents[2] / "client" / "src" / "place.js").read_text()
    m = re.search(r"const PLACE_API = /(.+)/\n", source)
    assert m, "PLACE_API not found in client/src/place.js"
    pattern = re.compile(m.group(1))
    checked = 0
    for rule in app.url_map.iter_rules():
        head = "/api/parties/<int:party_id>/"
        if rule.rule.startswith(head) and rule.endpoint.startswith("party."):
            checked += 1
            main_path = "/api/" + re.sub(r"<[^>]+>", "x", rule.rule[len(head):])
            assert pattern.match(main_path), f"client/src/place.js PLACE_API does not cover {main_path}"
    assert checked > 20


# ---- the people ---------------------------------------------------------------------------------------------

@pytest.fixture()
def world(app):
    seed_film(app, "f1", "Film 1")
    seed_film(app, "f2", "Film 2")
    admin, aid = make_user(app, "site@example.org", ["admin"])
    p, host_p, hp = make_party(app, "Party P", "host-p@example.org")
    q, host_q, hq = make_party(app, "Party Q", "host-q@example.org")
    rev_p, rp = add_member(app, p, "rev-p@example.org", ["reviewer"])
    rev_q, rq = add_member(app, q, "rev-q@example.org", ["reviewer"])
    stranger, sid = make_user(app, "stranger@example.org")
    main_rev, mr = make_user(app, "main-rev@example.org", ["reviewer"])
    return dict(app=app, p=p, q=q, admin=admin, host_p=host_p, host_q=host_q, rev_p=rev_p, rev_q=rev_q,
                stranger=stranger, main_rev=main_rev, ids=dict(hp=hp, hq=hq, rp=rp, rq=rq, mr=mr, aid=aid, sid=sid))


# A request for every route that belongs to a place: endpoint -> (method, path under the party, JSON body).
PARTY_REQUESTS = {
    "party.next_film": ("GET", "/films/next", None),
    "party.film": ("GET", "/films/f1", None),
    "party.rate": ("POST", "/films/f1/ratings", {"scores": all_scores(5)}),
    "party.my_films": ("GET", "/me/films", None),
    "party.my_results": ("GET", "/me/results", None),
    "party.my_results_csv": ("GET", "/me/results.csv", None),
    "party.activity": ("GET", "/admin/activity", None),
    "party.activity_csv": ("GET", "/admin/activity.csv", None),
    "party.my_honorable_mention": ("GET", "/me/honorable-mention", None),
    "party.choose_honorable_mention": ("PUT", "/me/honorable-mention", {"identifier": "f1"}),
    "party.remove_honorable_mention": ("DELETE", "/me/honorable-mention?round=reviewers", None),
    "party.honorable_mentions": ("GET", "/admin/honorable-mentions?round=reviewers", None),
    "party.honorable_mentions_csv": ("GET", "/admin/honorable-mentions.csv?round=reviewers", None),
    "party.notifications_status": ("GET", "/admin/notifications", None),
    "party.notifications_send": ("POST", "/admin/notifications/reviewers_ready/send", {}),
    "party.settings_get": ("GET", "/admin/settings", None),
    "party.settings_put": ("PUT", "/admin/settings", {"finalist_count": 5}),
    "party.progress": ("GET", "/admin/progress", None),
    "party.distribute": ("POST", "/admin/distribute", None),
    "party.distribute_reset": ("POST", "/admin/distribute/reset", {"confirm": "nope"}),
    "party.distribute_more": ("POST", "/admin/distribute/more", {"reviews_per_film": 99}),
    "party.assign_film": ("POST", "/admin/assignments", {"user_id": 1, "identifier": "f1"}),
    "party.unassign_film": ("DELETE", "/admin/assignments/1/f1", None),
    "party.rankings": ("GET", "/admin/rankings", None),
    "party.rankings_csv": ("GET", "/admin/rankings.csv", None),
    "party.judges_pool": ("GET", "/admin/judges-pool", None),
    "party.judges_pool_results": ("GET", "/admin/judges-pool/results", None),
    "party.judges_pool_results_csv": ("GET", "/admin/judges-pool/results.csv", None),
    "party.judges_pool_preview": ("GET", "/admin/judges-pool/preview", None),
    "party.confirm_judges_pool": ("POST", "/admin/judges-pool", {"count": 1}),
    "party.edit_judges_pool": ("PATCH", "/admin/judges-pool", {"add": ["f1"]}),
    "party.assign_judges_pool": ("POST", "/admin/judges-pool/assign", None),
    "party.clear_judges_pool": ("DELETE", "/admin/judges-pool", None),
    "party.results_films": ("GET", "/admin/results/films", None),
    "party.results_films_csv": ("GET", "/admin/results/films.csv", None),
    "party.results_ratings": ("GET", "/admin/results/ratings", None),
    "party.results_ratings_csv": ("GET", "/admin/results/ratings.csv", None),
    "party.ratings_csv": ("GET", "/admin/ratings.csv", None),
}
# ... and for the party and people routes (full paths; {p} is the party's id, {u} someone in it).
PARTIES_REQUESTS = {
    "parties.get_party": ("GET", "/api/parties/{p}", None),
    "parties.list_members": ("GET", "/api/parties/{p}/members", None),
    "parties.add_member": ("POST", "/api/parties/{p}/members", {"email": "new@example.org", "roles": ["reviewer"]}),
    "parties.set_member_roles": ("PUT", "/api/parties/{p}/members/{u}", {"roles": ["judge"]}),
    "parties.remove_member": ("DELETE", "/api/parties/{p}/members/{u}", None),
    "parties.email_member_link": ("POST", "/api/parties/{p}/members/{u}/email-link", None),
    "parties.update_party": ("PATCH", "/api/parties/{p}", {"name": "Renamed"}),
    "parties.close_party": ("POST", "/api/parties/{p}/close", None),
    "parties.reopen_party": ("POST", "/api/parties/{p}/reopen", None),
    "parties.delete_party": ("DELETE", "/api/parties/{p}", {"confirm": "x"}),
}
SITE_ONLY_NO_PARTY = {"parties.list_parties": ("GET", "/api/parties", None),
                      "parties.create_party": ("POST", "/api/parties", {"name": "Another"})}


def request_for(client, endpoint, pid, uid):
    if endpoint in PARTY_REQUESTS:
        method, path, body = PARTY_REQUESTS[endpoint]
        url = f"/api/parties/{pid}{path}"
    else:
        method, path, body = {**PARTIES_REQUESTS, **SITE_ONLY_NO_PARTY}[endpoint]
        url = path.format(p=pid, u=uid)
    return client.open(url, method=method, json=body) if body is not None else client.open(url, method=method)


def test_every_route_that_belongs_to_a_place_is_in_the_matrix(app):
    """Adding a route means adding it here, so the cross-party checks below always cover it."""
    classes = route_classes(app)
    scoped = {e for e, c in classes.items() if e.startswith(("party.", "parties.")) and c in (MEMBER, HOST, SITE)}
    assert scoped <= set(PARTY_REQUESTS) | set(PARTIES_REQUESTS) | set(SITE_ONLY_NO_PARTY), \
        sorted(scoped - set(PARTY_REQUESTS) - set(PARTIES_REQUESTS) - set(SITE_ONLY_NO_PARTY))
    # the old addresses (the main contest) are the same handlers under another name
    assert {e.split(".", 1)[1] for e in classes if e.startswith("main.")} == {e.split(".", 1)[1] for e in classes if e.startswith("party.")}


def endpoints_of(app, *classes):
    return sorted(e for e, c in route_classes(app).items() if c in classes and e in {**PARTY_REQUESTS, **PARTIES_REQUESTS, **SITE_ONLY_NO_PARTY})


def test_signed_out_people_get_401_everywhere(world):
    app = world["app"]
    anyone = app.test_client()
    for endpoint in endpoints_of(app, MEMBER, HOST, SITE):
        r = request_for(anyone, endpoint, world["p"], world["ids"]["rp"])
        assert r.status_code == 401, endpoint


def test_a_person_outside_the_party_gets_404_and_learns_nothing(world):
    """A stranger, a member of another party and the host of another party can't tell Party P exists."""
    app = world["app"]
    for who in ("stranger", "rev_q", "host_q", "main_rev"):
        for endpoint in endpoints_of(app, MEMBER, HOST):
            r = request_for(world[who], endpoint, world["p"], world["ids"]["rp"])
            assert (r.status_code, r.get_json()) == (404, NOT_FOUND), (who, endpoint, r.status_code)
        for endpoint in endpoints_of(app, SITE):
            assert request_for(world[who], endpoint, world["p"], world["ids"]["rp"]).status_code == 403, (who, endpoint)
    # and a party that doesn't exist looks the same
    for endpoint in endpoints_of(app, MEMBER, HOST):
        r = request_for(world["host_q"], endpoint, 9999, world["ids"]["rp"])
        assert (r.status_code, r.get_json()) == (404, NOT_FOUND), endpoint


def test_a_member_who_is_not_the_host_is_refused_the_hosts_pages(world):
    app = world["app"]
    for endpoint in endpoints_of(app, HOST):
        r = request_for(world["rev_p"], endpoint, world["p"], world["ids"]["rp"])
        assert r.status_code == 403, endpoint
    for endpoint in endpoints_of(app, SITE):
        assert request_for(world["rev_p"], endpoint, world["p"], world["ids"]["rp"]).status_code == 403, endpoint


def test_a_host_is_never_refused_in_their_own_party_but_never_gets_the_site_wide_routes(world):
    app = world["app"]
    for endpoint in endpoints_of(app, HOST):
        r = request_for(world["host_p"], endpoint, world["p"], world["ids"]["rp"])
        assert r.status_code not in (401, 403) and r.get_json(silent=True) != NOT_FOUND, (endpoint, r.status_code)
    for endpoint in endpoints_of(app, MEMBER):                  # (the pages for people who rate say 403 to someone who doesn't)
        r = request_for(world["host_p"], endpoint, world["p"], world["ids"]["rp"])
        assert r.status_code != 401 and r.get_json(silent=True) != NOT_FOUND, (endpoint, r.status_code)
    for endpoint in endpoints_of(app, SITE):
        assert request_for(world["host_p"], endpoint, world["p"], world["ids"]["rp"]).status_code == 403, endpoint


def test_a_site_admin_can_act_in_any_party(world):
    app = world["app"]
    for endpoint in endpoints_of(app, MEMBER, HOST):
        for pid in (world["p"], world["q"]):
            r = request_for(world["admin"], endpoint, pid, world["ids"]["rp"] if pid == world["p"] else world["ids"]["rq"])
            assert r.status_code != 401 and r.get_json(silent=True) != NOT_FOUND, (endpoint, pid, r.status_code)
            if endpoint in endpoints_of(app, HOST, SITE):
                assert r.status_code != 403, (endpoint, pid)


def test_the_main_contests_host_pages_are_for_site_admins_only(world):
    """Party 1 has no hosts: a host of a watch party has no more power over the main contest than anyone else."""
    host_paths = [("GET", "/api/admin/progress"), ("GET", "/api/admin/rankings"), ("GET", "/api/admin/results/ratings"),
                  ("GET", "/api/admin/ratings.csv"), ("GET", "/api/admin/judges-pool"), ("GET", "/api/admin/settings"),
                  ("POST", "/api/admin/distribute"), ("GET", "/api/admin/notifications")]
    for who in ("host_p", "host_q", "rev_p", "stranger", "main_rev"):
        for method, path in host_paths:
            # a main-contest reviewer is a member (403: not a host); everyone else holds no role there at all (404)
            assert world[who].open(path, method=method).status_code == (403 if who == "main_rev" else 404), (who, path)
    for method, path in host_paths[:3]:
        assert world["admin"].open(path, method=method).status_code == 200, path


def test_a_host_cannot_reach_the_main_contests_party_routes_by_number(world):
    """`/api/parties/1/...` is the main contest too, and gets the same answers as the old addresses."""
    for path in ("/admin/progress", "/admin/rankings", "/admin/results/ratings", "/admin/settings", "/admin/judges-pool"):
        assert world["host_p"].get(f"/api/parties/1{path}").status_code == 404, path
        assert world["admin"].get(f"/api/parties/1{path}").status_code in (200, 409), path


def test_the_main_contests_people_routes_are_not_for_hosts_or_the_site_admins_party_tools(world):
    for method, path in [("GET", "/api/parties/1/members"), ("POST", "/api/parties/1/members")]:
        assert world["host_p"].open(path, method=method, json={}).status_code == 404
        r = world["admin"].open(path, method=method, json={"email": "x@example.org", "roles": ["reviewer"]})
        assert r.status_code == 409 and r.get_json()["code"] == "main_contest"           # (managed on the People page)


def test_data_never_crosses_between_two_parties(world):
    """The same film rated in two parties: each host sees only their own party's rating, comment and person."""
    app = world["app"]
    f = app.repos["films"].get_by_identifier("f1")["id"]
    for pid, reviewer, rid in ((world["p"], world["rev_p"], world["ids"]["rp"]), (world["q"], world["rev_q"], world["ids"]["rq"])):
        app.registry.get(pid).assignments.add(rid, f)
        assert reviewer.post(f"/api/parties/{pid}/films/f1/ratings", json={"scores": all_scores(5), "comment": f"in {pid}"}).status_code == 200
    rows = world["host_p"].get(f"/api/parties/{world['p']}/admin/results/ratings").get_json()["rows"]
    assert [r["comment"] for r in rows] == [f"in {world['p']}"] and [r["email"] for r in rows] == ["rev-p@example.org"]
    csv_text = world["host_p"].get(f"/api/parties/{world['p']}/admin/ratings.csv").get_data(as_text=True)
    assert "rev-p@example.org" in csv_text and "rev-q@example.org" not in csv_text and f"in {world['q']}" not in csv_text
    progress = world["host_p"].get(f"/api/parties/{world['p']}/admin/progress").get_json()
    assert {p["email"] for p in progress["people"]} == {"rev-p@example.org"}
    # nothing of either party shows in the main contest
    assert world["admin"].get("/api/admin/results/ratings").get_json()["rows"] == []
    assert world["admin"].get("/api/admin/ratings.csv").get_data(as_text=True).count("\n") == 1      # only the header


def test_a_party_member_cannot_rate_a_film_that_was_given_to_them_in_another_party(world):
    app = world["app"]
    f = app.repos["films"].get_by_identifier("f1")["id"]
    app.registry.get(world["q"]).assignments.add(world["ids"]["rq"], f)               # given in Q ...
    r = world["rev_q"].post(f"/api/parties/{world['p']}/films/f1/ratings", json={"scores": all_scores(5)})
    assert (r.status_code, r.get_json()) == (404, NOT_FOUND)                          # ... Q's reviewer can't use P's address
    ok = world["rev_q"].post(f"/api/parties/{world['q']}/films/f1/ratings", json={"scores": all_scores(5)})
    assert ok.status_code == 200
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM ratings WHERE party_id = ?", (world["p"],))["n"] == 0


def test_a_closed_party_can_be_read_but_nobody_can_change_it(world):
    app = world["app"]
    f = app.repos["films"].get_by_identifier("f1")["id"]
    app.registry.get(world["p"]).assignments.add(world["ids"]["rp"], f)
    assert world["admin"].post(f"/api/parties/{world['p']}/close").status_code == 200
    base = f"/api/parties/{world['p']}"
    for who in ("host_p", "admin"):
        assert world[who].get(f"{base}/admin/progress").status_code == 200                        # reading still works
        assert world[who].get(f"{base}/admin/ratings.csv").status_code == 200
        for method, path, body in [("POST", "/admin/distribute", None), ("PUT", "/admin/settings", {"finalist_count": 3}),
                                   ("POST", "/admin/assignments", {"user_id": 1, "identifier": "f1"}),
                                   ("POST", "/members", {"email": "late@example.org", "roles": ["reviewer"]})]:
            r = world[who].open(base + path, method=method, json=body or {})
            assert r.status_code == 409 and r.get_json()["code"] == "party_closed", (who, path)
    r = world["rev_p"].post(f"{base}/films/f1/ratings", json={"scores": all_scores(5)})        # members can't rate any more
    assert r.status_code == 409 and r.get_json()["code"] == "party_closed"
    assert world["rev_p"].get(f"{base}/films/f1").status_code == 200                           # but can look
    assert world["rev_p"].get(f"{base}/films/f1").get_json()["status"] == "assigned"           # (and looking marks nothing)
    assert world["admin"].post(f"{base}/reopen").status_code == 200
    assert world["rev_p"].post(f"{base}/films/f1/ratings", json={"scores": all_scores(5)}).status_code == 200


def test_the_main_contest_can_never_be_closed_or_deleted(world):
    for path, method, body in [("/api/parties/1/close", "POST", None), ("/api/parties/1/reopen", "POST", None),
                               ("/api/parties/1", "DELETE", {"confirm": "Main contest"}), ("/api/parties/1", "PATCH", {"name": "x"})]:
        r = world["admin"].open(path, method=method, json=body) if body else world["admin"].open(path, method=method)
        assert r.status_code == 409 and r.get_json()["code"] == "main_contest", path


def test_who_can_look_at_the_party_itself(world):
    r = world["rev_p"].get(f"/api/parties/{world['p']}")
    assert r.status_code == 200 and r.get_json()["roles"] == ["reviewer"] and "hosts" not in r.get_json()["party"]
    r = world["host_p"].get(f"/api/parties/{world['p']}")
    assert r.get_json()["party"]["hosts"] == ["host-p@example.org"]
    assert world["stranger"].get(f"/api/parties/{world['p']}").status_code == 404


def test_me_lists_only_the_places_a_person_belongs_to(world):
    app = world["app"]
    me = world["rev_p"].get("/api/me").get_json()
    assert [(p["party_id"], p["roles"]) for p in me["places"]] == [(world["p"], ["reviewer"])]
    assert me["roles"] == [] and me["last_party_id"] is None                     # (their main contest roles: none)
    host_and_main = login_as(app, world["ids"]["mr"])
    app.repos["memberships"].add_roles(world["q"], world["ids"]["mr"], ["host"])
    me = host_and_main.get("/api/me").get_json()
    assert [(p["party_id"], p["roles"]) for p in me["places"]] == [(1, ["reviewer"]), (world["q"], ["host"])]
    admin_places = world["admin"].get("/api/me").get_json()["places"]
    assert [p["party_id"] for p in admin_places] == [1, world["p"], world["q"]]   # a site admin can act in all of them
    assert [p["acting_as_admin"] for p in admin_places] == [True, True, True]
    assert world["stranger"].get("/api/me").get_json()["places"] == []


def test_the_last_place_is_remembered_and_only_for_places_the_person_is_in(world):
    c = world["host_p"]
    assert c.put("/api/me/place", json={"party_id": world["p"]}).status_code == 200
    assert c.get("/api/me").get_json()["last_party_id"] == world["p"]
    assert c.put("/api/me/place", json={"party_id": world["q"]}).status_code == 404         # not theirs
    assert c.put("/api/me/place", json={"party_id": 9999}).status_code == 404
    assert c.put("/api/me/place", json={"party_id": "1"}).status_code == 400
    assert c.get("/api/me").get_json()["last_party_id"] == world["p"]
    # a place they have been taken out of is no longer offered
    world["app"].repos["memberships"].remove_all(world["p"], world["ids"]["hp"])
    assert c.get("/api/me").get_json()["last_party_id"] is None


# ---- the structure itself: no route or service can reach a place's data without naming the place ---------------------

def test_routes_never_use_the_main_contests_services_or_party_repositories_directly():
    """The main contest's bound repositories and services exist for tests and the old addresses' defaults; a route
    must get a place's own through `ctx()` (after the access check), or it would answer for the wrong place."""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[1]
    forbidden = re.compile(r"""(repos|services)\[["'](assignments|ratings|settings|rating|ranking|distribution|summary)["']\]""")
    offenders = []
    for folder in ("routes", "services"):
        for path in (root / folder).glob("*.py"):
            for n, line in enumerate(path.read_text().splitlines(), 1):
                if forbidden.search(line):
                    offenders.append(f"{path.name}:{n}: {line.strip()}")
    assert offenders == [], offenders


def test_the_party_bound_repositories_cannot_be_built_without_a_party():
    import inspect
    from server.repositories.assignment_repo import AssignmentRepository
    from server.repositories.rating_repo import RatingRepository
    from server.repositories.settings_repo import SettingsRepository
    for cls in (AssignmentRepository, RatingRepository, SettingsRepository):
        assert inspect.signature(cls.__init__).parameters["party_id"].default is inspect.Parameter.empty, cls.__name__
    from server.repositories.film_repo import FilmRepository
    import pytest as _pytest
    with _pytest.raises(RuntimeError):
        FilmRepository(None).count_in_judges_pool()          # the shared film set has no idea who the finalists are
