"""The automatic emails: the record, the background sender, resending, and the invite that sends nothing."""
import json
import re

import pytest

from server.services.mailer import MailError
from server.tests.helpers import make_user, seed_film
from server.tests.test_email_links import FakeResend, build, mail, token_from  # noqa: F401  (fixtures and helpers)


class Resp:
    def __init__(self, status, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body or {}, headers or {}

    def json(self):
        return self._body


def plain_builder(user, link, expires_at):
    """A stand-in email: the person's address and their own link."""
    return (f"Hello {user['email']}", f"Your link: {link}\nValid until {expires_at}", f"<p>{link}</p>")


@pytest.fixture()
def n(mail):
    """(app, fake Resend, admin client, notification service) with a builder for every kind."""
    app, fake, admin = mail
    svc = app.services["notifications"]
    for kind in ("reviewers_ready", "all_reviewed", "judges_ready", "judges_done"):
        svc.register(kind, plain_builder)
    return app, fake, admin, svc


def reviewers(app, count=3, films=2):
    """`count` reviewers who were each handed `films` films (round: reviewers)."""
    fids = [seed_film(app, f"f{i}", f"Film {i}") for i in range(films)]
    people = []
    for i in range(count):
        client, uid = make_user(app, f"rev{i}@example.org", ["reviewer"])
        for fid in fids:
            app.repos["assignments"].add(uid, fid, "reviewers")
        people.append((client, uid))
    return people


def links_in(fake):
    return [token_from(c) for c in fake.calls]


# ---- adding a person sends nothing -------------------------------------------------------------

def test_adding_a_person_creates_the_account_and_sends_nothing(mail):
    app, fake, admin = mail
    r = admin.post("/api/admin/users", json={"email": "new@example.org", "roles": ["reviewer"]})
    assert r.status_code == 201
    body = r.get_json()
    assert body["link"] is None and "email" not in body and body["user"]["roles"] == ["reviewer"]
    assert fake.calls == []                                                                  # no email
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM login_links")["n"] == 0                # no link
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM email_login_tokens")["n"] == 0
    row = next(u for u in admin.get("/api/admin/users").get_json() if u["email"] == "new@example.org")
    assert row["link"] is None and row["email_link"] is None and row["emails"] == []


def test_the_two_opt_ins_are_separate(mail):
    app, fake, admin = mail
    shown = admin.post("/api/admin/users", json={"email": "a@example.org", "roles": [], "show_link": True}).get_json()
    assert shown["link"]["token"] and fake.calls == []                                       # a link to copy, nothing emailed
    emailed = admin.post("/api/admin/users", json={"email": "b@example.org", "roles": [], "send_email": True}).get_json()
    assert emailed["link"] is None and emailed["email"]["sent"] is True and len(fake.calls) == 1
    both = admin.post("/api/admin/users", json={"email": "c@example.org", "roles": [], "show_link": True, "send_email": True}).get_json()
    assert both["link"]["token"] and both["email"]["sent"] is True and len(fake.calls) == 2
    assert admin.post("/api/admin/users", json={"email": "d@example.org", "roles": [], "show_link": "yes"}).status_code == 400


# ---- the sender ----------------------------------------------------------------------------------

def test_each_person_gets_their_own_email_with_their_own_working_link(n):
    app, fake, admin, svc = n
    people = reviewers(app)
    assert svc.queue("reviewers_ready") == 3
    assert svc.wait_idle()
    assert sorted(c["json"]["to"][0] for c in fake.calls) == ["rev0@example.org", "rev1@example.org", "rev2@example.org"]
    tokens = links_in(fake)
    assert len(set(tokens)) == 3                                                            # a different link each
    for call in fake.calls:                                                                 # the link in a message is that person's
        who = call["json"]["to"][0]
        c = app.test_client()
        assert c.post("/api/auth/signin", json={"token": token_from(call)}).status_code == 200
        assert c.get("/api/me").get_json()["email"] == who
    status = svc.status()["reviewers_ready"]
    assert (status["sent"], status["failed"], status["waiting"]) == (3, 0, 0)
    assert all(p["sent_at"] for p in status["people"])


def test_the_audience_is_whoever_should_get_that_kind(n):
    app, fake, admin, svc = n
    reviewers(app, count=2)
    make_user(app, "idle@example.org", ["reviewer"])                                         # a reviewer with no films
    judge, jid = make_user(app, "j@example.org", ["judge"])
    fid = seed_film(app, "p1")
    app.repos["assignments"].add(jid, fid, "judges")
    make_user(app, "second-admin@example.org", ["admin"])
    assert sorted(svc.audience("reviewers_ready")) == [2, 3]
    assert svc.audience("judges_ready") == [jid]
    assert len(svc.audience("all_reviewed")) == len(svc.audience("judges_done")) == 2       # both admins
    with pytest.raises(ValueError):
        svc.audience("nope")


def test_each_email_is_sent_once(n):
    app, fake, admin, svc = n
    reviewers(app, count=2)
    assert svc.queue("reviewers_ready") == 2
    svc.wait_idle()
    assert svc.queue("reviewers_ready") == 0                                                # pressing it again does nothing
    assert svc.queue("reviewers_ready", "unsent") == 0
    svc.wait_idle()
    assert len(fake.calls) == 2


def test_a_failed_send_is_recorded_leaves_no_live_link_and_can_be_retried(n):
    app, fake, admin, svc = n
    reviewers(app, count=2)
    fake.status, fake.body = 422, {"message": "domain not verified"}
    svc.queue("reviewers_ready")
    svc.wait_idle()
    st = svc.status()["reviewers_ready"]
    assert (st["sent"], st["failed"]) == (0, 2)
    assert all("domain not verified" in p["error"] for p in st["people"])
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM email_login_tokens")["n"] == 0        # nothing undelivered stays alive
    fake.status, fake.body = 200, {"id": "ok"}
    before = len(fake.calls)
    assert svc.queue("reviewers_ready", "failed") == 2
    svc.wait_idle()
    st = svc.status()["reviewers_ready"]
    assert (st["sent"], st["failed"]) == (2, 0) and all(p["error"] is None for p in st["people"])
    assert len(fake.calls) == before + 2


def test_retrying_only_the_failed_ones_leaves_the_sent_ones_alone(n):
    app, fake, admin, svc = n
    people = reviewers(app, count=3)
    bad = people[1][1]
    real_send = app.services["notifications"].mailer.send

    def picky(to, subject, text, html, **kw):
        if to == "rev1@example.org":
            raise MailError("Resend refused the message (422): the address is not valid.", status=422)
        return real_send(to, subject, text, html, **kw)

    app.services["notifications"].mailer.send = picky
    svc.queue("reviewers_ready")
    svc.wait_idle()
    st = svc.status()["reviewers_ready"]
    assert (st["sent"], st["failed"]) == (2, 1)
    app.services["notifications"].mailer.send = real_send
    assert svc.queue("reviewers_ready", "failed") == 1
    svc.wait_idle()
    assert svc.status()["reviewers_ready"]["sent"] == 3
    assert [c["json"]["to"][0] for c in fake.calls].count("rev0@example.org") == 1        # not sent twice


def test_everyone_again_and_only_these_people(n):
    app, fake, admin, svc = n
    people = reviewers(app, count=3)
    svc.queue("reviewers_ready")
    svc.wait_idle()
    app.db.connect().execute("DELETE FROM email_login_tokens").connection.commit()         # (so the per-person throttle isn't in the way)
    assert svc.queue("reviewers_ready", "all", user_ids=[people[0][1]]) == 1
    svc.wait_idle()
    assert [c["json"]["to"][0] for c in fake.calls].count("rev0@example.org") == 2
    assert len(fake.calls) == 4
    with pytest.raises(ValueError):
        svc.queue("reviewers_ready", "all", user_ids="everyone")
    with pytest.raises(ValueError):
        svc.queue("reviewers_ready", "sometimes")
    with pytest.raises(ValueError):
        svc.queue("not_a_kind")


def test_a_429_is_waited_out_and_retried(n):
    app, fake, admin, svc = n
    reviewers(app, count=1)
    sleeps, answers = [], [Resp(429, {"message": "slow down"}, {"retry-after": "3"}), Resp(200, {"id": "ok"})]
    svc._sleep = sleeps.append
    mailer = svc.mailer
    mailer.http = type("H", (), {"post": lambda self, *a, **k: answers.pop(0), "RequestException": Exception})()
    svc.queue("reviewers_ready")
    svc.wait_idle()
    assert svc.status()["reviewers_ready"]["sent"] == 1 and 3.0 in sleeps                    # it waited what Resend asked


def test_a_429_that_never_clears_gives_up_and_says_so(n):
    app, fake, admin, svc = n
    reviewers(app, count=1)
    svc._sleep = lambda s: None
    svc.mailer.http = type("H", (), {"post": lambda self, *a, **k: Resp(429, {"message": "too many"}), "RequestException": Exception})()
    svc.queue("reviewers_ready")
    svc.wait_idle()
    st = svc.status()["reviewers_ready"]
    assert st["failed"] == 1 and "429" in st["people"][0]["error"]


def test_the_sender_pauses_between_emails(n):
    app, fake, admin, svc = n
    reviewers(app, count=3)
    sleeps = []
    svc._sleep, svc.min_interval = sleeps.append, 0.6
    svc.queue("reviewers_ready")
    svc.wait_idle()
    assert sleeps == [0.6, 0.6, 0.6]


def test_a_person_who_was_just_emailed_a_link_is_reported_not_skipped_silently(n):
    app, fake, admin, svc = n
    people = reviewers(app, count=1)
    admin.post(f"/api/admin/users/{people[0][1]}/email-link")                                # an admin just sent them a link
    svc.queue("reviewers_ready")
    svc.wait_idle()
    st = svc.status()["reviewers_ready"]
    assert st["failed"] == 1 and "minute" in st["people"][0]["error"]                       # the throttle's reason is shown
    assert len(fake.calls) == 1


def test_a_kind_without_an_email_defined_fails_with_that_reason(mail):
    app, fake, admin = mail
    reviewers(app, count=1)
    svc = app.services["notifications"]
    svc.builders.pop("reviewers_ready")                                                     # (the real one is registered at startup)
    svc.queue("reviewers_ready")
    svc.wait_idle()
    st = svc.status()["reviewers_ready"]
    assert st["failed"] == 1 and "No email is defined" in st["people"][0]["error"] and fake.calls == []


def test_a_bug_in_one_email_does_not_stop_the_rest(n):
    app, fake, admin, svc = n
    reviewers(app, count=3)

    def flaky(user, link, expires_at):
        if user["email"] == "rev1@example.org":
            raise RuntimeError("boom")
        return plain_builder(user, link, expires_at)

    svc.register("reviewers_ready", flaky)
    svc.queue("reviewers_ready")
    svc.wait_idle()
    st = svc.status()["reviewers_ready"]
    assert (st["sent"], st["failed"]) == (2, 1)
    bad = next(p for p in st["people"] if p["status"] == "failed")
    assert bad["email"] == "rev1@example.org" and "Unexpected error" in bad["error"]
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM email_login_tokens")["n"] == 2        # the failed one's link was thrown away


def test_waiting_emails_are_picked_up_again_at_startup(n):
    app, fake, admin, svc = n
    people = reviewers(app, count=2)
    app.repos["notifications"].queue("reviewers_ready", [u for _, u in people])           # queued, but the app "stopped" before sending
    assert fake.calls == []
    svc.resume()
    svc.wait_idle()
    assert len(fake.calls) == 2


def test_nothing_is_queued_when_email_is_not_set_up(app):
    reviewers(app, count=1)
    from server.services.email_link_service import EmailNotConfigured
    with pytest.raises(EmailNotConfigured):
        app.services["notifications"].queue("reviewers_ready")
    assert app.repos["notifications"].list_all() == []


# ---- the routes --------------------------------------------------------------------------------------

def test_the_status_route_lists_every_kind_and_person(n):
    app, fake, admin, svc = n
    reviewers(app, count=2)
    svc.queue("reviewers_ready")
    svc.wait_idle()
    d = admin.get("/api/admin/notifications").get_json()
    assert d["configured"] is True and set(d["kinds"]) == {"reviewers_ready", "all_reviewed", "judges_ready", "judges_done"}
    k = d["kinds"]["reviewers_ready"]
    assert (k["sent"], k["failed"], k["waiting"]) == (2, 0, 0)
    assert {p["email"] for p in k["people"]} == {"rev0@example.org", "rev1@example.org"}
    assert d["kinds"]["judges_done"] == {"waiting": 0, "sent": 0, "failed": 0, "audience": 1, "people": []}    # the one admin
    assert k["audience"] == 2                                                                              # two reviewers hold films
    people = {u["email"]: u["emails"] for u in admin.get("/api/admin/users").get_json()}
    assert people["rev0@example.org"][0]["kind"] == "reviewers_ready" and people["rev0@example.org"][0]["status"] == "sent"
    assert people["admin@example.org"] == []


def test_the_send_route_queues_and_validates(n):
    app, fake, admin, svc = n
    people = reviewers(app, count=2)
    r = admin.post("/api/admin/notifications/reviewers_ready/send", json={})
    assert r.status_code == 200 and r.get_json() == {"ok": True, "kind": "reviewers_ready", "queued": 2}
    svc.wait_idle()
    assert admin.post("/api/admin/notifications/reviewers_ready/send", json={}).get_json()["queued"] == 0
    assert admin.post("/api/admin/notifications/nope/send", json={}).status_code == 400
    assert admin.post("/api/admin/notifications/reviewers_ready/send", json={"only": "sometimes"}).status_code == 400
    assert admin.post("/api/admin/notifications/reviewers_ready/send", json={"only": "all", "user_ids": "x"}).status_code == 400


def test_the_send_route_says_when_email_is_not_set_up(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    reviewers(app, count=1)
    r = admin.post("/api/admin/notifications/reviewers_ready/send", json={})
    assert r.status_code == 409 and r.get_json()["code"] == "email_not_configured"
    assert admin.get("/api/admin/notifications").get_json()["configured"] is False


def test_only_admins_can_use_the_notification_routes(n, client):
    app, fake, admin, svc = n
    rev, _ = make_user(app, "r@example.org", ["reviewer"])
    for method, path in (("get", "/api/admin/notifications"), ("post", "/api/admin/notifications/reviewers_ready/send")):
        assert getattr(client, method)(path).status_code == 401
        assert getattr(rev, method)(path).status_code == 403


# ---- internal: not in the database browser, backups or restores ----------------------------------------

def test_the_record_is_hidden_from_the_browser_and_backups_and_wiped_by_a_restore(n):
    app, fake, admin, svc = n
    reviewers(app, count=1)
    svc.queue("reviewers_ready")
    svc.wait_idle()
    assert admin.get("/api/admin/db/notifications").status_code == 404
    assert "notifications" not in admin.get("/api/admin/db/tables").get_json()
    backup = json.loads(admin.get("/api/admin/db/backup").data)
    assert "notifications" not in backup["tables"]
    assert admin.post("/api/admin/db/restore", json=backup).status_code == 200
    assert app.repos["notifications"].list_all() == []
