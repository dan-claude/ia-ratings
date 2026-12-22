"""After a restore: the report of what changed for each person, the "restored" email each person gets, the record of
automatic emails that is put back, and the emailed backups the restore switched off."""
import json

import pytest

from server.services import restore_report
from server.tests.helpers import all_scores, make_user, seed_film
from server.tests.test_email_links import FakeResend, build, mail, token_from  # noqa: F401  (fixtures and helpers)


def rate(client, ident, n, round=None):
    body = {"scores": all_scores(n), "comment": f"c{n}"}
    if round:
        body["round"] = round
    r = client.post(f"/api/films/{ident}/ratings", json=body)
    assert r.status_code == 200, r.get_json()
    return r


def backup_of(admin):
    return json.loads(admin.get("/api/admin/db/backup").data)


def restore(admin, backup, query=""):
    r = admin.post(f"/api/admin/db/restore{query}", json=backup)
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def sent_by_person(fake):
    return {c["json"]["to"][0]: c["json"] for c in fake.calls}


def world(mail, complete=True):
    """Admin (id 1), reviewers a@ and b@, a judge j@, films f0 and f1 handed out silently. Every film is
    reviewed unless `complete` is false (then b has not rated f1). Returns (app, fake, admin, a, b, j)."""
    app, fake, admin = mail
    a, _ = make_user(app, "a@example.org", ["reviewer"])
    b, _ = make_user(app, "b@example.org", ["reviewer"])
    j, _ = make_user(app, "j@example.org", ["judge"])
    seed_film(app, "f0", "Film Zero")
    seed_film(app, "f1", "Film One")
    assert admin.post("/api/admin/distribute", json={"email": False}).status_code == 200
    rate(a, "f0", 5); rate(a, "f1", 9); rate(b, "f0", 5)
    if complete:
        rate(b, "f1", 9)
    app.services["notifications"].wait_idle()
    fake.calls.clear()
    return app, fake, admin, a, b, j


def settle(app, fake):
    assert app.services["notifications"].wait_idle()
    return sent_by_person(fake)


# ---- the report and each person's email -----------------------------------------------------------------------

def test_each_person_is_told_only_what_they_lost_and_the_admin_gets_the_report(mail):
    app, fake, admin, a, b, j = world(mail, complete=False)
    backup = backup_of(admin)                                      # a has f0, f1; b has f0
    rate(b, "f1", 7)                                               # after the backup: b rates f1 (will be lost) ...
    rate(a, "f0", 9)                                               # ... a changes f0 (will go back) ...
    late, late_id = make_user(app, "late@example.org", ["reviewer"])        # ... and someone is added who rates
    app.repos["assignments"].add(late_id, 1, "reviewers")
    rate(late, "f0", 3)
    app.services["notifications"].wait_idle(); fake.calls.clear()

    d = restore(admin, backup)
    rep = d["report"]
    assert d["report_error"] is None and d["emails"] == {"queued": 3}              # a, b and j; the admin is still signed in
    assert [(p["email"], [(f["identifier"], f["round"]) for f in p["films"]]) for p in rep["lost"]] == [("b@example.org", [("f1", "reviewers")])]
    assert [(p["email"], p["films"][0]["before"], p["films"][0]["after"]) for p in rep["changed"]] == [("a@example.org", 27, 15)]
    assert rep["missing_people"] == [{"email": "late@example.org", "ratings": 1}]
    assert rep["need_new_link"] == 3 and rep["pool"] == "none" and rep["exported_at"] == backup["exported_at"]
    assert rep["counts"]["before"]["people"] == 5 and rep["counts"]["after"]["people"] == 4
    assert rep["counts"]["before"]["ratings"] == 5 and rep["counts"]["after"]["ratings"] == 3
    assert restore_report.friendly(backup["exported_at"]) in rep["message"] and "Email me a link" in rep["message"]

    mails = settle(app, fake)
    assert set(mails) == {"a@example.org", "b@example.org", "j@example.org"}
    assert "Film One" in mails["b@example.org"]["text"] and "rate them again" in mails["b@example.org"]["text"]
    assert "went back" not in mails["b@example.org"]["text"]
    assert "Film Zero" in mails["a@example.org"]["text"] and "total 27 before, 15 now" in mails["a@example.org"]["text"]
    assert "rate them again" not in mails["a@example.org"]["text"]
    assert "Nothing you saved was lost" in mails["j@example.org"]["text"]
    assert all("/signin#" in m["text"] and restore_report.friendly(backup["exported_at"]) in m["text"] for m in mails.values())
    assert "Film One" not in mails["a@example.org"]["text"] and "Film Zero" not in mails["b@example.org"]["text"]    # nobody sees anyone else's


def test_the_link_in_the_email_signs_the_person_in(mail):
    app, fake, admin, a, b, j = world(mail)
    restore(admin, backup_of(admin))
    mails = settle(app, fake)
    c = app.test_client()
    assert c.post("/api/auth/signin", json={"token": token_from({"json": mails["a@example.org"]})}).status_code == 200
    assert c.get("/api/me").get_json()["email"] == "a@example.org"


def test_a_link_inside_the_email_opens_the_film_to_redo(mail):
    app, fake, admin, a, b, j = world(mail, complete=False)
    backup = backup_of(admin)
    rate(b, "f1", 7)
    app.services["notifications"].wait_idle(); fake.calls.clear()
    restore(admin, backup)
    html = settle(app, fake)["b@example.org"]["html"]
    assert 'href="https://ratings.example.org/#/film/f1"' in html or "/#/film/f1" in html


def test_without_the_email_box_nothing_is_sent_but_the_report_is_still_made(mail):
    app, fake, admin, a, b, j = world(mail, complete=False)
    backup = backup_of(admin)
    rate(b, "f1", 7)
    app.services["notifications"].wait_idle(); fake.calls.clear()
    d = restore(admin, backup, "?email=false")
    assert d["emails"] == {"skipped": "not_requested"} and d["report"]["lost"][0]["email"] == "b@example.org"
    assert settle(app, fake) == {} and app.repos["notifications"].user_ids(1, "restored") == []


def test_when_email_is_not_set_up_the_restore_and_report_still_work(app):
    admin, _ = make_user(app, "admin@example.org", ["admin"])
    make_user(app, "a@example.org", ["reviewer"])
    d = restore(admin, backup_of(admin))
    assert d["emails"]["skipped"] == "not_configured" and d["report"]["need_new_link"] == 1 and d["report"]["emails"] == d["emails"]


def test_a_problem_in_the_report_never_fails_the_restore(mail, monkeypatch):
    app, fake, admin, a, b, j = world(mail)
    backup = backup_of(admin)

    def boom(*args, **kwargs):
        raise RuntimeError("bug")
    monkeypatch.setattr(restore_report, "compare", boom)
    d = restore(admin, backup)
    assert d["ok"] is True and d["report"] is None and "could not be made" in d["report_error"]
    assert app.repos["users"].get_by_email("a@example.org") is not None            # the restore itself happened


def test_the_restoring_admin_is_only_emailed_when_there_is_news(mail):
    app, fake, admin, a, b, j = world(mail)
    restore(admin, backup_of(admin))
    assert "admin@example.org" not in settle(app, fake)                             # still signed in, nothing lost
    assert admin.get("/api/me").status_code == 200
    assert a.get("/api/me").status_code == 401                                     # everyone else was signed out


# ---- the judges' pool ----------------------------------------------------------------------------------------

def pool(admin, count=1):
    r = admin.post("/api/admin/judges-pool", json={"count": count, "email": False})
    assert r.status_code == 201, r.get_json()


def test_a_restore_that_removes_the_pool_tells_judges_and_reopens_reviewing(mail):
    app, fake, admin, a, b, j = world(mail)
    backup = backup_of(admin)                                                      # before the pool
    pool(admin)
    fake.calls.clear()
    d = restore(admin, backup)
    assert d["report"]["pool"] == "gone"
    assert "finalists are no longer in place" in d["report"]["message"]
    mails = settle(app, fake)
    assert "no longer in place" in mails["j@example.org"]["text"] and "another email when the judging round starts" in mails["j@example.org"]["text"]
    assert "reviewing is open again" in mails["a@example.org"]["text"]
    assert "reviewing is open again" not in mails["j@example.org"]["text"]


def test_a_restore_that_brings_the_pool_back_tells_reviewers_it_is_closed(mail):
    app, fake, admin, a, b, j = world(mail)
    pool(admin)
    backup = backup_of(admin)                                                      # with the pool
    assert admin.delete("/api/admin/judges-pool").status_code == 200
    fake.calls.clear()
    d = restore(admin, backup)
    assert d["report"]["pool"] == "new"
    mails = settle(app, fake)
    assert "reviewing is closed" in mails["a@example.org"]["text"]
    assert "finalists are now in place" in mails["j@example.org"]["text"]


def test_a_reviewing_rating_that_cannot_be_redone_is_not_asked_for(mail):
    app, fake, admin, a, b, j = world(mail)
    pool(admin)
    backup = backup_of(admin)                                                      # pool exists: reviewing is closed
    a_id = app.repos["users"].get_by_email("a@example.org")["id"]
    gone = [r["id"] for r in backup["tables"]["ratings"] if r["user_id"] == a_id and r["round"] == "reviewers"][:1]
    backup["tables"]["ratings"] = [r for r in backup["tables"]["ratings"] if r["id"] not in gone]
    backup["tables"]["rating_scores"] = [s for s in backup["tables"]["rating_scores"] if s["rating_id"] not in gone]
    fake.calls.clear()
    d = restore(admin, backup)
    assert d["report"]["locked_lost"] == 1 and d["report"]["lost"] == []
    assert "rate them again" not in settle(app, fake)["a@example.org"]["text"]


# ---- the record of automatic emails -----------------------------------------------------------------------------

def test_the_record_of_sent_emails_is_put_back_where_it_still_holds(mail):
    app, fake, admin, a, b, j = world(mail, complete=False)
    svc = app.services["notifications"].for_party(1)
    svc.queue("reviewers_ready"); svc.wait_idle()
    backup = backup_of(admin)                                                      # b has not rated f1
    rate(b, "f1", 9)                                                               # fires "all reviewed" to the admin
    svc.wait_idle()
    before = {(r["kind"], r["email"]) for r in app.repos["notifications"].list_all(1)}
    assert before == {("reviewers_ready", "a@example.org"), ("reviewers_ready", "b@example.org"), ("all_reviewed", "admin@example.org")}
    d = restore(admin, backup, "?email=false")
    assert d["report"]["notifications_kept"] == 2
    kept = {(r["kind"], r["email"], r["status"]) for r in app.repos["notifications"].list_all(1)}
    assert kept == {("reviewers_ready", "a@example.org", "sent"), ("reviewers_ready", "b@example.org", "sent")}   # all_reviewed is no longer true
    k = admin.get("/api/admin/notifications").get_json()["kinds"]
    assert (k["reviewers_ready"]["sent"], k["all_reviewed"]["sent"]) == (2, 0)     # so the pages don't offer to send the films email again


def test_a_judges_email_is_forgotten_when_the_pool_is_gone(mail):
    app, fake, admin, a, b, j = world(mail)
    backup = backup_of(admin)
    pool(admin)
    svc = app.services["notifications"].for_party(1)
    svc.queue("judges_ready"); svc.wait_idle()
    restore(admin, backup, "?email=false")
    assert [r for r in app.repos["notifications"].list_all(1) if r["kind"] == "judges_ready"] == []


# ---- the emailed backups the restore switches off ------------------------------------------------------------

def test_emailed_backups_are_switched_off_and_the_admin_is_told(mail):
    app, fake, admin, a, b, j = world(mail)
    assert admin.put("/api/admin/backup-email", json={"password": "a long enough password", "enabled": True}).status_code == 200
    d = restore(admin, backup_of(admin))
    assert d["report"]["backup_off"] == ["admin@example.org"]
    s = admin.get("/api/admin/backup-email").get_json()
    assert (s["enabled"], s["password_set"], s["last_status"]) == (False, False, "failed") and "switched your emailed backups off" in s["last_error"]
    text = settle(app, fake)["admin@example.org"]["text"]                          # the admin who restored is told too
    assert "emailed backups were switched off" in text and "still signed in" in text
    # setting the password again is a fresh start: the old failure is gone and it works
    r = admin.put("/api/admin/backup-email", json={"password": "another long password", "enabled": True})
    s = r.get_json()
    assert r.status_code == 200 and s["enabled"] and s["password_set"] and s["last_status"] is None and s["last_error"] is None
    assert app.services["backup_email"].repo.get(1)["key_hex"]
    assert admin.post("/api/admin/backup-email/send").status_code == 200


def test_other_admins_with_backups_on_are_told_too(mail):
    app, fake, admin, a, b, j = world(mail)
    other, _ = make_user(app, "other@example.org", ["admin"])
    assert other.put("/api/admin/backup-email", json={"password": "a long enough password", "enabled": True}).status_code == 200
    d = restore(admin, backup_of(admin))
    assert d["report"]["backup_off"] == ["other@example.org"]
    mails = settle(app, fake)
    assert "emailed backups were switched off" in mails["other@example.org"]["text"]
    assert "emailed backups were switched off" not in mails["a@example.org"]["text"]


# ---- the panel, resending and what the status route shows ---------------------------------------------------------

def test_a_failed_restored_email_can_be_sent_again_with_the_same_content(mail):
    app, fake, admin, a, b, j = world(mail, complete=False)
    backup = backup_of(admin)
    rate(b, "f1", 7)
    app.services["notifications"].wait_idle(); fake.calls.clear()
    fake.status, fake.body = 422, {"message": "domain not verified"}
    restore(admin, backup)
    settle(app, fake)
    k = admin.get("/api/admin/notifications").get_json()["kinds"]["restored"]
    assert (k["sent"], k["failed"]) == (0, 3) and all("domain not verified" in p["error"] for p in k["people"])
    assert all("payload" not in p for p in k["people"])
    fake.status, fake.body = 200, {"id": "x"}
    fake.calls.clear()
    r = admin.post("/api/admin/notifications/restored/send", json={"only": "failed"})
    assert r.status_code == 200 and r.get_json()["queued"] == 3
    mails = settle(app, fake)
    assert "Film One" in mails["b@example.org"]["text"] and "rate them again" in mails["b@example.org"]["text"]
    assert admin.post("/api/admin/notifications/restored/send", json={"only": "unsent"}).get_json()["queued"] == 0   # nobody new is added later


def test_a_second_restore_starts_the_restored_emails_over(mail):
    app, fake, admin, a, b, j = world(mail)
    backup = backup_of(admin)
    restore(admin, backup); settle(app, fake)
    fake.calls.clear()
    restore(admin, backup)
    assert len(settle(app, fake)) == 3                                             # not "already sent": the record is per restore


# ---- the comparison itself -----------------------------------------------------------------------------------------

def state(users=None, films=None, holds=(), ratings=None, pool=(), sent=(), backups_on=()):
    """A state as `read_state` makes it, for the main contest (party 1). Keys are given as (email, film, round)."""
    users = {e: {"id": i + 1, "roles": set(r), "places": {1: {x for x in r if x in ("reviewer", "judge")}}}
             for i, (e, r) in enumerate((users or {}).items())}
    films = {i: {"title": t} for i, t in (films or {}).items()}
    ratings = {(1, *k): {"scores": {"aesthetic": v, "sound": v, "appeal": v}, "comment": c, "total": 3 * v} for k, (v, c) in (ratings or {}).items()}
    return {"users": users, "parties": {1: "Main contest"}, "films": films, "holds": {(1, *h) for h in holds}, "ratings": ratings,
            "sent": [(1, *x) for x in sent], "backups_on": set(backups_on), "pool": {1: set(pool)} if pool else {}}


def test_the_backup_time_is_written_for_people():
    assert restore_report.friendly("2026-12-09T01:24:09Z") == "9 December 2026, 01:24 UTC"
    assert restore_report.friendly(None) == "an earlier time" and restore_report.friendly("garbage") == "garbage"


def test_ratings_that_are_the_same_are_not_reported():
    s = state({"a@x": {"reviewer"}}, {"f": "F"}, [("a@x", "f", "reviewers")], {("a@x", "f", "reviewers"): (5, "ok")})
    report, notes = restore_report.compare(s, s, "t", None)
    assert report["lost"] == [] and report["changed"] == [] and report["missing_people"] == []
    assert notes["a@x"]["lost"] == notes["a@x"]["changed"] == []


def test_a_comment_that_differs_counts_as_a_change_even_if_the_total_is_the_same():
    key = ("a@x", "f", "reviewers")
    base = dict(users={"a@x": {"reviewer"}}, films={"f": "F"}, holds=[key])
    report, notes = restore_report.compare(state(**base, ratings={key: (5, "old")}), state(**base, ratings={key: (5, "new")}), "t", None)
    assert report["changed"][0]["films"][0]["comment_changed"] is True and report["changed"][0]["films"][0]["before"] == 15


def test_a_lost_rating_is_not_asked_for_when_the_person_no_longer_holds_the_film():
    key = ("a@x", "f", "reviewers")
    before = state({"a@x": {"reviewer"}}, {"f": "F"}, [key], {key: (5, "")})
    after = state({"a@x": {"reviewer"}}, {"f": "F"}, [], {})
    report, notes = restore_report.compare(before, after, "t", None)
    assert report["lost"] == [] and notes["a@x"]["lost"] == []


def test_ratings_of_films_that_no_longer_exist_are_counted_not_asked_for():
    key = ("a@x", "gone", "reviewers")
    before = state({"a@x": {"reviewer"}}, {"gone": "G"}, [key], {key: (5, "")})
    after = state({"a@x": {"reviewer"}}, {}, [], {})
    report, notes = restore_report.compare(before, after, "t", None)
    assert report["films_gone"] == 1 and report["lost"] == []


def test_ratings_the_backup_brings_back_are_counted():
    key = ("a@x", "f", "reviewers")
    before = state({"a@x": {"reviewer"}}, {"f": "F"}, [key], {})
    after = state({"a@x": {"reviewer"}}, {"f": "F"}, [key], {key: (5, "")})
    assert restore_report.compare(before, after, "t", None)[0]["ratings_back"] == 1


def test_people_without_a_role_are_not_emailed_and_the_kept_admin_only_with_news():
    users = {"adm@x": {"admin"}, "none@x": set(), "r@x": {"reviewer"}}
    s = state(users, {}, [], {})
    report, notes = restore_report.compare(s, s, "t", kept_email="adm@x")
    assert set(notes) == {"r@x"} and report["need_new_link"] == 1
    s2 = state(users, {}, [], {}, backups_on=["adm@x"])
    report, notes = restore_report.compare(s2, s2, "t", kept_email="adm@x")
    assert set(notes) == {"adm@x", "r@x"} and notes["adm@x"]["backup_off"] is True and notes["adm@x"]["signed_out"] is False


@pytest.mark.parametrize("before,after,expected", [
    (set(), set(), "none"), ({"f"}, {"f"}, "same"), ({"f"}, set(), "gone"), (set(), {"f"}, "new"), ({"f"}, {"g"}, "changed")])
def test_the_pool_change_is_named(before, after, expected):
    assert restore_report.pool_change(before, after) == expected


def test_a_snapshot_of_a_real_database_is_keyed_by_email_and_identifier(mail):
    app, fake, admin, a, b, j = world(mail)
    conn = app.db.connect()
    try:
        s = restore_report.read_state(conn)
    finally:
        conn.close()
    assert set(s["users"]) == {"admin@example.org", "a@example.org", "b@example.org", "j@example.org"}
    assert (1, "a@example.org", "f0", "reviewers") in s["holds"]
    r = s["ratings"][(1, "a@example.org", "f1", "reviewers")]
    assert r["total"] == 27 and r["comment"] == "c9" and set(r["scores"]) == {"aesthetic", "sound", "appeal"}
