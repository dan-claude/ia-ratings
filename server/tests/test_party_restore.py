"""Backups and restore with watch parties: the backup holds every place, a restore puts every place back, a backup from
before watch parties still restores (into the main contest), and the report and the emails say which place."""
import json

import pytest

from server.tests.helpers import add_member, all_scores, login_as, make_party, make_user, old_backup, pool_idents, seed_film, set_pool


def base(pid):
    return f"/api/parties/{pid}"


def backup_of(admin):
    return json.loads(admin.get("/api/admin/db/backup").data)


def restore(admin, backup, query="?email=false"):
    r = admin.post(f"/api/admin/db/restore{query}", json=backup)
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def rate(client, url, ident, n, comment=""):
    r = client.post(f"{url}/films/{ident}/ratings", json={"scores": all_scores(n), "comment": comment})
    assert r.status_code == 200, r.get_json()


@pytest.fixture()
def world(app):
    """The main contest (two reviewers) and a watch party (host, two reviewers, a judge), both with every film rated."""
    admin, aid = make_user(app, "site@example.org", ["admin"])
    for i in range(2):
        seed_film(app, f"f{i}", f"Film {i}")
    mains = [make_user(app, f"m{i}@example.org", ["reviewer"]) for i in range(2)]
    pid, host, hid = make_party(app, "Friday", "host@example.org")
    revs = [add_member(app, pid, f"p{i}@example.org", ["reviewer"]) for i in range(2)]
    judge, jid = add_member(app, pid, "pj@example.org", ["judge"])
    admin.post("/api/admin/distribute")
    host.post(f"{base(pid)}/admin/distribute")
    for client, _ in mains:
        rate(client, "/api", "f0", 5, "main"); rate(client, "/api", "f1", 6, "main")
    for client, _ in revs:
        rate(client, base(pid), "f0", 7, "party"); rate(client, base(pid), "f1", 8, "party")
    return dict(app=app, admin=admin, pid=pid, host=host, hid=hid, mains=mains, revs=revs, judge=judge)


def snapshot(app):
    return {t: [tuple(r) for r in app.db.fetchall(f"SELECT * FROM {t} ORDER BY 1, 2, 3")]
            for t in ("parties", "memberships", "finalists", "assignments", "ratings", "rating_scores", "settings")}


def test_the_backup_holds_every_place_and_a_restore_puts_it_all_back(world):
    app, admin, pid = world["app"], world["admin"], world["pid"]
    world["host"].put(f"{base(pid)}/admin/settings", json={"finalist_count": 4, "reviews_per_film": 2})
    set_pool(app, ["f0"], pid, by_hand=["f0"])
    backup = backup_of(admin)
    assert backup["schema_version"] == 11 and {"parties", "memberships", "finalists"} <= set(backup["tables"])
    assert [p["name"] for p in backup["tables"]["parties"]] == ["Main contest", "Friday"]
    assert {(m["party_id"], m["role"]) for m in backup["tables"]["memberships"]} == {(1, "reviewer"), (pid, "host"), (pid, "reviewer"), (pid, "judge")}
    before = snapshot(app)
    # damage everything, then restore
    world["host"].post(f"{base(pid)}/admin/distribute/reset", json={"confirm": "RESET"})
    admin.post("/api/admin/distribute/reset", json={"confirm": "RESET"})
    app.registry.get(pid).settings.update({"finalist_count": 9})
    add_member(app, pid, "late@example.org", ["judge"])
    restore(admin, backup)
    assert snapshot(app) == before
    assert login_as(app, world["hid"]).get(f"{base(pid)}/admin/settings").get_json()["finalist_count"] == 4
    assert pool_idents(app, pid) == ["f0"]


def test_a_restore_keeps_who_runs_which_party_and_signs_everyone_out_but_the_admin(world):
    app, admin, pid = world["app"], world["admin"], world["pid"]
    backup = backup_of(admin)
    restore(admin, backup)
    assert admin.get("/api/me").status_code == 200                       # the restoring admin's own login survives
    assert world["host"].get("/api/me").status_code == 401                  # everyone else has to sign in again
    host_again = login_as(app, world["hid"])
    assert host_again.get(f"{base(pid)}/members").status_code == 200


def test_a_party_that_is_not_in_the_backup_is_gone_and_its_people_are_told(app, monkeypatch, tmp_path):
    from server.tests.test_email_links import build
    app, fake = build(monkeypatch, tmp_path)
    admin, _ = make_user(app, "site@example.org", ["admin"])
    make_user(app, "m@example.org", ["reviewer"])
    for email in ("host@example.org", "p0@example.org"):
        app.repos["users"].create_user(email, [])                           # (accounts that exist, with no part in anything yet)
    early = backup_of(admin)                                                # (made before the party existed)
    pid, host, hid = make_party(app, "Friday", "host@example.org")
    add_member(app, pid, "p0@example.org", ["reviewer"])
    r = restore(admin, early, "")
    assert [p["name"] for p in r["report"]["places"]] == ["Friday"] and r["report"]["places"][0]["gone"] is True
    assert app.repos["parties"].get(pid) is None and app.db.fetchone("SELECT COUNT(*) AS n FROM memberships WHERE party_id = ?", (pid,))["n"] == 0
    assert r["report"]["counts"]["before"]["parties"] == 1 and r["report"]["counts"]["after"]["parties"] == 0
    assert app.services["notifications"].wait_idle()
    mails = {c["json"]["to"][0]: c["json"] for c in fake.calls}
    assert 'The watch party "Friday" is not in the restored data' in mails["host@example.org"]["text"]       # the host hears of it
    assert 'The watch party "Friday"' in mails["p0@example.org"]["text"]                                       # and so do its people
    assert "Friday" not in mails["m@example.org"]["text"]                                                       # a main contest reviewer doesn't


def test_a_backup_from_before_watch_parties_restores_into_the_main_contest(world):
    app, admin, pid = world["app"], world["admin"], world["pid"]
    old = old_backup(backup_of(admin), schema_version=9)
    assert "parties" not in old["tables"] and "is_reviewer" in old["tables"]["users"][0] and "party_id" not in old["tables"]["ratings"][0]
    restore(admin, old)
    assert [r["name"] for r in app.db.fetchall("SELECT name FROM parties")] == ["Main contest"]
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM memberships WHERE party_id != 1")["n"] == 0
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM ratings WHERE party_id != 1")["n"] == 0
    main = app.registry.main
    assert main.members.user_ids_with_role("reviewer") == [m[1] for m in world["mains"]]
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM ratings WHERE party_id = 1")["n"] == 4         # the main contest's ratings are back
    assert admin.get("/api/me").get_json()["places"][0]["party_id"] == 1


@pytest.mark.parametrize("schema", [1, 3, 7, 8, 9])
def test_backups_of_every_older_schema_are_read_in_todays_layout(world, schema):
    app, admin = world["app"], world["admin"]
    old = old_backup(backup_of(admin), schema_version=schema)
    if schema < 3:
        for r in old["tables"]["ratings"]:
            r.pop("round", None); r.pop("updated_at", None)
    restore(admin, old)
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM ratings WHERE party_id = 1")["n"] == 4
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM parties")["n"] == 1


def test_party_rows_without_a_party_are_dropped_by_a_restore(world):
    """A hand-made backup with a membership or rating of a party that isn't in it can't leave rows attached to nothing."""
    app, admin = world["app"], world["admin"]
    backup = backup_of(admin)
    backup["tables"]["parties"] = [p for p in backup["tables"]["parties"] if p["id"] == 1]
    restore(admin, backup)
    for table in ("memberships", "finalists", "assignments", "ratings", "settings"):
        assert app.db.fetchone(f"SELECT COUNT(*) AS n FROM {table} WHERE party_id NOT IN (SELECT id FROM parties)")["n"] == 0, table
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM rating_scores WHERE rating_id NOT IN (SELECT id FROM ratings)")["n"] == 0
    assert app.db.fetchall("PRAGMA foreign_key_check") == []


def test_the_main_contest_row_always_exists_after_a_restore(world):
    app, admin = world["app"], world["admin"]
    backup = backup_of(admin)
    backup["tables"]["parties"] = []
    restore(admin, backup)
    assert [(r["id"], r["name"]) for r in app.db.fetchall("SELECT id, name FROM parties")] == [(1, "Main contest")]


# ---- the report and the emails, place by place -------------------------------------------------------------------

@pytest.fixture()
def mailed_world(monkeypatch, tmp_path):
    from server.tests.test_email_links import build
    app, fake = build(monkeypatch, tmp_path)
    admin, aid = make_user(app, "site@example.org", ["admin"])
    for i in range(2):
        seed_film(app, f"f{i}", f"Film {i}")
    mains = [make_user(app, f"m{i}@example.org", ["reviewer"]) for i in range(2)]
    pid, host, hid = make_party(app, "Friday", "host@example.org")
    revs = [add_member(app, pid, f"p{i}@example.org", ["reviewer"]) for i in range(2)]
    admin.post("/api/admin/distribute")
    host.post(f"{base(pid)}/admin/distribute")
    for client, _ in mains:
        rate(client, "/api", "f0", 5); rate(client, "/api", "f1", 6)
    for client, _ in revs:
        rate(client, base(pid), "f0", 7); rate(client, base(pid), "f1", 8)
    assert app.services["notifications"].wait_idle()
    fake.calls.clear()
    return app, fake, admin, pid, host, revs, mains


def test_lost_ratings_are_reported_and_emailed_with_the_party_they_were_made_in(mailed_world):
    app, fake, admin, pid, host, revs, mains = mailed_world
    backup = backup_of(admin)
    rate(revs[0][0], base(pid), "f0", 9, "changed after the backup")                          # a score that will go back
    app.db.connect().execute("DELETE FROM rating_scores WHERE rating_id IN (SELECT id FROM ratings WHERE party_id = ? AND user_id = ? AND film_id = 2)",
                             (pid, revs[1][1])).connection.commit()
    app.db.connect().execute("DELETE FROM ratings WHERE party_id = ? AND user_id = ? AND film_id = 2", (pid, revs[1][1])).connection.commit()
    # (the backup has both of p1's ratings, so restoring gives f1 back to p1: "ratings back"; to lose one we take it from the backup)
    backup["tables"]["ratings"] = [r for r in backup["tables"]["ratings"] if not (r["party_id"] == pid and r["user_id"] == revs[0][1] and r["film_id"] == 2)]
    backup["tables"]["rating_scores"] = [s for s in backup["tables"]["rating_scores"] if s["rating_id"] in {r["id"] for r in backup["tables"]["ratings"]}]
    r = restore(admin, backup, "")
    report = r["report"]
    assert report["lost"] == [] and report["changed"] == []                                      # nothing in the main contest changed
    (place,) = report["places"]
    assert place["name"] == "Friday" and place["gone"] is False
    assert [(x["email"], [f["identifier"] for f in x["films"]]) for x in place["changed"]] == [("p0@example.org", ["f0"])]
    assert [(x["email"], [f["identifier"] for f in x["films"]]) for x in place["lost"]] == [("p0@example.org", ["f1"])]
    assert app.services["notifications"].wait_idle()
    mails = {c["json"]["to"][0]: c["json"] for c in fake.calls}
    assert {"m0@example.org", "m1@example.org", "host@example.org", "p0@example.org", "p1@example.org"} <= set(mails)    # everyone with a role
    text = mails["p0@example.org"]["text"]
    assert "Film 1 (Friday, Reviewing)" in text and f"/#/p/{pid}/film/f1" in text                  # names the party, links into it
    assert "Friday, Reviewing" in text and "/#/film/f1" not in text.replace(f"/#/p/{pid}/film/f1", "")
    assert "Friday" not in mails["m0@example.org"]["text"]                                         # main contest people see nothing about it


def test_a_partys_finalists_changing_is_told_to_that_partys_judges_and_reviewers_only(mailed_world):
    app, fake, admin, pid, host, revs, mains = mailed_world
    judge, jid = add_member(app, pid, "pj@example.org", ["judge"])
    backup = backup_of(admin)                                                                    # (no finalists yet)
    host.post(f"{base(pid)}/admin/judges-pool", json={"count": 1})
    r = restore(admin, backup, "")
    assert r["report"]["pool"] == "none" and r["report"]["places"][0]["pool"] == "gone"
    assert app.services["notifications"].wait_idle()
    mails = {c["json"]["to"][0]: c["json"]["text"] for c in fake.calls}
    assert "Friday: The finalists are no longer in place" in mails["pj@example.org"]
    assert "Friday: The finalists are no longer in place, so reviewing is open again" in mails["p0@example.org"]
    assert "finalists" not in mails["m0@example.org"]


def test_the_record_of_emails_already_sent_is_put_back_per_party_where_it_still_holds(mailed_world):
    app, fake, admin, pid, host, revs, mains = mailed_world
    host.post(f"{base(pid)}/admin/notifications/reviewers_ready/send", json={})
    admin.post("/api/admin/notifications/reviewers_ready/send", json={})
    assert app.services["notifications"].wait_idle()
    sent = lambda p: sorted(app.repos["notifications"].user_ids(p, "reviewers_ready"))
    assert len(sent(pid)) == 2 and len(sent(1)) == 2
    backup = backup_of(admin)
    r = restore(admin, backup, "?email=false")
    assert r["report"]["notifications_kept"] >= 4
    assert len(sent(pid)) == 2 and len(sent(1)) == 2                                               # the pages won't offer to send them again
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM notifications WHERE kind = 'reviewers_ready' AND status = 'sent'")["n"] == 4
