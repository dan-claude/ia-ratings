"""Emailing one-time sign-in links through Resend (the Resend API is replaced by a fake)."""
import importlib
import json
import logging
import re

import pytest
import requests

from server.services.email_link_service import clean_public_url
from server.services.mailer import valid_sender
from server.tests.helpers import make_user

PUBLIC = "https://ratings.example.org"
SENDER = "IA Film Rater <login@example.org>"


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class FakeResend:
    """Stands in for the `requests` module: records every call, answers as set."""
    def __init__(self):
        self.calls = []
        self.status = 200
        self.body = {"id": "em_123"}
        self.error = None

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        if self.error:
            raise self.error
        return FakeResponse(self.status, self.body)

    # the real module's exception type is used by the mailer
    RequestException = requests.RequestException


def build(monkeypatch, tmp_path, key="re_secret_key", sender=SENDER, public=PUBLIC, dev=False):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "e.db"))
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    for name, value in (("RESEND_API_KEY", key), ("EMAIL_FROM", sender), ("PUBLIC_URL", public)):
        if value:
            monkeypatch.setenv(name, value)
    import server.app as app_module
    importlib.reload(app_module)
    app = app_module.create_app(dev=dev)
    app.config.update(TESTING=True)
    fake = FakeResend()
    mailer = app.services["email_links"].mailer
    if mailer is not None and hasattr(mailer, "http"):
        mailer.http = fake
    return app, fake


@pytest.fixture()
def mail(monkeypatch, tmp_path):
    """(app, fake Resend, logged-in admin client)."""
    app, fake = build(monkeypatch, tmp_path)
    admin, _ = make_user(app, "admin@example.org", ["admin"])
    return app, fake, admin


def token_from(call):
    m = re.search(r"/signin#([A-Za-z0-9_-]+)", call["json"]["text"])
    assert m, call["json"]["text"]
    return m.group(1)


def invite(admin, email="new@example.org", roles=("reviewer",), **extra):
    return admin.post("/api/admin/users", json={"email": email, "roles": list(roles), "send_email": True, **extra})


def backdate_tokens(app, minutes=2):
    conn = app.db.connect()
    with conn:
        conn.execute("UPDATE email_login_tokens SET created_at = datetime(created_at, ?)", (f"-{minutes} minutes",))
    conn.close()


# ---- not configured ------------------------------------------------------------------

def test_email_is_off_without_settings_and_says_what_is_missing(app):
    admin, _ = make_user(app, "a@example.org", ["admin"])
    st = admin.get("/api/admin/email").get_json()
    assert st["configured"] is False and "RESEND_API_KEY" in st["missing"][0] and any("PUBLIC_URL" in m for m in st["missing"])
    assert admin.post("/api/admin/email/test").status_code == 409
    r = invite(admin)
    assert r.status_code == 409 and r.get_json()["code"] == "email_not_configured"
    assert app.repos["users"].get_by_email("new@example.org") is None      # nobody was created
    uid = app.repos["users"].create_user("x@example.org", ["reviewer"])
    assert admin.post(f"/api/admin/users/{uid}/email-link").status_code == 409


def test_the_old_invite_still_gives_the_admin_a_link(app):
    admin, _ = make_user(app, "a@example.org", ["admin"])
    r = admin.post("/api/admin/users", json={"email": "n@example.org", "roles": ["reviewer"], "show_link": True})
    assert r.status_code == 201 and r.get_json()["link"]["path"].startswith("/signin#") and "email" not in r.get_json()


def test_a_key_without_a_valid_sender_keeps_email_off(monkeypatch, tmp_path):
    app, _ = build(monkeypatch, tmp_path, sender="not an address")
    assert app.services["email_links"].mailer is None
    admin, _ = make_user(app, "a@example.org", ["admin"])
    assert admin.get("/api/admin/email").get_json()["configured"] is False


def test_an_insecure_public_address_is_not_used(monkeypatch, tmp_path):
    app, _ = build(monkeypatch, tmp_path, public="http://ratings.example.org")
    admin, _ = make_user(app, "a@example.org", ["admin"])
    st = admin.get("/api/admin/email").get_json()
    assert st["configured"] is False and any("PUBLIC_URL" in m for m in st["missing"])


def test_address_helpers():
    assert clean_public_url("https://a.example.org/") == "https://a.example.org"
    assert clean_public_url("http://localhost:5001") == "http://localhost:5001"
    for bad in ("", "http://a.example.org", "https://a.example.org/x", "https://a.example.org?x=1",
                "https://u:p@a.example.org", "ftp://a.example.org", "javascript:alert(1)"):
        assert clean_public_url(bad) is None, bad
    assert valid_sender("login@example.org") and valid_sender(SENDER)
    for bad in ("", "nope", "a@b", "x@example.org\nBcc: y@example.org", "<a@b.co>", "Name <a@b.co>\r\nBcc: x@y.zz", "a" * 300 + "@example.org"):
        assert not valid_sender(bad), bad


# ---- sending an invitation -----------------------------------------------------------

def test_invite_by_email_creates_the_account_and_sends_one_message(mail):
    app, fake, admin = mail
    r = invite(admin, "New@Example.org", ("reviewer", "judge"))
    body = r.get_json()
    assert r.status_code == 201 and body["link"] is None
    assert body["email"]["sent"] is True and body["email"]["to"] == "new@example.org"
    user = app.repos["users"].get_by_email("new@example.org")
    assert app.repos["users"].roles_of(user) == ["reviewer", "judge"]
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM login_links")["n"] == 0       # no reusable link was made

    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["url"] == "https://api.resend.com/emails"
    assert call["headers"]["Authorization"] == "Bearer re_secret_key" and call["headers"]["Idempotency-Key"]
    sent = call["json"]
    assert sent["from"] == SENDER and sent["to"] == ["new@example.org"] and sent["subject"]
    assert re.search(rf"{re.escape(PUBLIC)}/signin#[A-Za-z0-9_-]{{40,}}", sent["text"])
    assert "reviewer and judge" in sent["text"] and "works once" in sent["text"]
    assert f'href="{PUBLIC}/signin#' in sent["html"]
    assert call["timeout"] and call["timeout"] <= 15


def test_the_secret_is_stored_only_as_a_hash(mail):
    app, fake, admin = mail
    invite(admin)
    token = token_from(fake.calls[0])
    rows = app.db.fetchall("SELECT * FROM email_login_tokens")
    assert len(rows) == 1 and token not in json.dumps([dict(r) for r in rows])
    assert re.fullmatch(r"[0-9a-f]{64}", rows[0]["token_hash"])


def test_the_link_in_the_email_uses_public_url_not_the_host_header(mail):
    app, fake, admin = mail
    uid = app.repos["users"].create_user("p@example.org", ["reviewer"])
    cookie = admin.get_cookie("session")
    admin.set_cookie("session", cookie.value, domain="evil.example")     # so the forged request is still "logged in"
    r = admin.post(f"/api/admin/users/{uid}/email-link", base_url="http://evil.example",
                   headers={"X-Forwarded-Host": "evil.example", "Origin": "http://evil.example"})
    assert r.status_code == 200
    text = fake.calls[0]["json"]["text"]
    assert f"{PUBLIC}/signin#" in text and "evil.example" not in text and "evil.example" not in fake.calls[0]["json"]["html"]


# ---- using the link: once only -------------------------------------------------------

def test_an_emailed_link_signs_in_once_and_then_is_dead(mail):
    app, fake, admin = mail
    invite(admin, "new@example.org")
    token = token_from(fake.calls[0])
    person = app.test_client()
    assert person.get("/signin").status_code in (200, 500)            # opening the page uses nothing up
    r = person.post("/api/auth/signin", json={"token": token})
    assert r.status_code == 200
    me = person.get("/api/me").get_json()
    assert me["email"] == "new@example.org" and me["roles"] == ["reviewer"]
    other = app.test_client()
    again = other.post("/api/auth/signin", json={"token": token})
    assert again.status_code == 401 and "not valid any more" in again.get_json()["error"]
    assert other.get("/api/me").status_code == 401
    assert person.get("/api/me").status_code == 200                   # the first login stays


def test_an_expired_emailed_link_is_refused(mail):
    app, fake, admin = mail
    invite(admin)
    conn = app.db.connect()
    with conn:
        conn.execute("UPDATE email_login_tokens SET expires_at = datetime('now', '-1 minute')")
    conn.close()
    assert app.test_client().post("/api/auth/signin", json={"token": token_from(fake.calls[0])}).status_code == 401


def test_a_newer_link_cancels_the_older_unused_one(mail):
    app, fake, admin = mail
    r = invite(admin)
    uid = r.get_json()["user"]["id"]
    backdate_tokens(app)
    assert admin.post(f"/api/admin/users/{uid}/email-link").status_code == 200
    first, second = token_from(fake.calls[0]), token_from(fake.calls[1])
    assert first != second
    assert app.test_client().post("/api/auth/signin", json={"token": first}).status_code == 401
    assert app.test_client().post("/api/auth/signin", json={"token": second}).status_code == 200


def test_garbage_tokens_are_refused(mail):
    app, fake, admin = mail
    c = app.test_client()
    for token in (None, "", "x" * 500, 12, ["a"], {"a": 1}, "nope"):
        assert c.post("/api/auth/signin", json={"token": token}).status_code == 401


def test_sending_a_link_leaves_the_existing_link_and_logins_alone(mail):
    app, fake, admin = mail
    r = admin.post("/api/admin/users", json={"email": "old@example.org", "roles": ["reviewer"], "show_link": True})
    old_token = r.get_json()["link"]["token"]
    person = app.test_client()
    assert person.post("/api/auth/signin", json={"token": old_token}).status_code == 200
    uid = r.get_json()["user"]["id"]
    assert admin.post(f"/api/admin/users/{uid}/email-link").status_code == 200
    assert person.get("/api/me").status_code == 200                                    # still signed in
    assert app.test_client().post("/api/auth/signin", json={"token": old_token}).status_code == 200   # still reusable


def test_the_redeem_is_atomic_in_the_repository(mail):
    app, fake, admin = mail
    uid = app.repos["users"].create_user("r@example.org", ["reviewer"])
    token = app.repos["email_tokens"].issue(uid, "2999-01-01 00:00:00")
    assert app.repos["email_tokens"].redeem(token) == uid
    assert app.repos["email_tokens"].redeem(token) is None


# ---- throttle -----------------------------------------------------------------------

def test_only_one_email_a_minute_and_five_an_hour_per_person(mail):
    app, fake, admin = mail
    uid = invite(admin).get_json()["user"]["id"]
    r = admin.post(f"/api/admin/users/{uid}/email-link")
    assert r.status_code == 429 and "minute" in r.get_json()["error"] and len(fake.calls) == 1
    for _ in range(4):                                  # 1 + 4 = five in the hour
        backdate_tokens(app, 2)
        assert admin.post(f"/api/admin/users/{uid}/email-link").status_code == 200
    backdate_tokens(app, 2)
    r = admin.post(f"/api/admin/users/{uid}/email-link")
    assert r.status_code == 429 and "hour" in r.get_json()["error"] and len(fake.calls) == 5
    other = invite(admin, "other@example.org").get_json()["user"]["id"]                 # someone else is unaffected
    assert other and len(fake.calls) == 6


# ---- failures ------------------------------------------------------------------------

def test_a_refused_send_reports_resends_reason_and_leaves_no_live_link(mail):
    app, fake, admin = mail
    uid = app.repos["users"].create_user("f@example.org", ["reviewer"])
    fake.status, fake.body = 403, {"statusCode": 403, "name": "validation_error", "message": "The example.org domain is not verified."}
    r = admin.post(f"/api/admin/users/{uid}/email-link")
    assert r.status_code == 502 and "domain is not verified" in r.get_json()["error"]
    assert "re_secret_key" not in r.get_data(as_text=True)
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM email_login_tokens")["n"] == 0


def test_a_failed_invite_email_still_creates_the_account_and_says_so(mail):
    app, fake, admin = mail
    fake.status, fake.body = 500, None
    r = invite(admin, "keep@example.org")
    body = r.get_json()
    assert r.status_code == 201 and body["email"]["sent"] is False and "500" in body["email"]["error"]
    assert "status" not in body["email"]
    assert app.repos["users"].get_by_email("keep@example.org") is not None
    fake.status, fake.body = 200, {"id": "em_1"}                       # ... and sending again works
    assert admin.post(f"/api/admin/users/{body['user']['id']}/email-link").status_code == 200


def test_a_network_error_is_reported_without_details(mail):
    app, fake, admin = mail
    fake.error = requests.ConnectionError("dns failure at 10.0.0.1")
    uid = app.repos["users"].create_user("n@example.org", ["reviewer"])
    r = admin.post(f"/api/admin/users/{uid}/email-link")
    assert r.status_code == 502 and "Could not reach Resend" in r.get_json()["error"] and "10.0.0.1" not in r.get_data(as_text=True)
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM email_login_tokens")["n"] == 0


def test_unknown_user_and_bad_input(mail):
    app, fake, admin = mail
    assert admin.post("/api/admin/users/9999/email-link").status_code == 404
    assert admin.post("/api/admin/users", json={"email": "x@example.org", "roles": [], "send_email": "yes"}).status_code == 400
    assert admin.post("/api/admin/users", json={"email": "not-an-address", "roles": [], "send_email": True}).status_code == 400
    assert fake.calls == []


# ---- admin only, status, test message -------------------------------------------------

def test_only_admins_can_use_the_email_routes(mail):
    app, fake, admin = mail
    rev, _ = make_user(app, "r@example.org", ["reviewer"])
    uid = app.repos["users"].create_user("t@example.org", ["reviewer"])
    for c, code in ((rev, 403), (app.test_client(), 401)):
        assert c.get("/api/admin/email").status_code == code
        assert c.post("/api/admin/email/test").status_code == code
        assert c.post(f"/api/admin/users/{uid}/email-link").status_code == code
        assert c.post("/api/admin/users", json={"email": "z@example.org", "roles": [], "send_email": True}).status_code == code
    assert fake.calls == []


def test_status_shows_the_sender_but_never_the_key(mail):
    app, fake, admin = mail
    r = admin.get("/api/admin/email")
    st = r.get_json()
    assert st["configured"] is True and st["from"] == SENDER and st["public_url"] == PUBLIC and st["missing"] == []
    assert "re_secret_key" not in r.get_data(as_text=True)


def test_the_test_message_goes_to_the_admin_and_has_no_link(mail):
    app, fake, admin = mail
    r = admin.post("/api/admin/email/test")
    assert r.status_code == 200 and r.get_json()["to"] == "admin@example.org"
    sent = fake.calls[0]["json"]
    assert sent["to"] == ["admin@example.org"] and "/signin" not in sent["text"] + sent["html"]
    fake.status, fake.body = 401, {"message": "API key is invalid"}
    r = admin.post("/api/admin/email/test")
    assert r.status_code == 502 and "API key is invalid" in r.get_json()["error"]


def test_the_users_list_shows_the_state_of_the_emailed_link(mail):
    app, fake, admin = mail
    uid = invite(admin).get_json()["user"]["id"]
    row = next(u for u in admin.get("/api/admin/users").get_json() if u["id"] == uid)
    assert row["email_link"]["state"] == "pending" and row["email_link"]["sent_at"].endswith("Z") and row["link"] is None
    app.test_client().post("/api/auth/signin", json={"token": token_from(fake.calls[0])})
    row = next(u for u in admin.get("/api/admin/users").get_json() if u["id"] == uid)
    assert row["email_link"]["state"] == "used"
    assert next(u for u in admin.get("/api/admin/users").get_json() if u["email"] == "admin@example.org")["email_link"] is None


# ---- internal table ------------------------------------------------------------------

def test_tokens_are_hidden_from_the_database_browser_and_backups(mail):
    app, fake, admin = mail
    invite(admin)
    assert "email_login_tokens" not in admin.get("/api/admin/db/tables").get_data(as_text=True)
    assert "login_links" not in admin.get("/api/admin/db/tables").get_data(as_text=True)      # (the same rule as before)
    assert admin.get("/api/admin/db/email_login_tokens").status_code in (400, 404)
    assert "email_login_tokens" not in admin.get("/api/admin/db/backup").get_data(as_text=True)


def test_a_restore_deletes_unused_emailed_links(mail):
    app, fake, admin = mail
    backup = json.loads(admin.get("/api/admin/db/backup").data)
    invite(admin)
    token = token_from(fake.calls[0])
    assert admin.post("/api/admin/db/restore", json=backup).status_code == 200
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM email_login_tokens")["n"] == 0
    assert app.test_client().post("/api/auth/signin", json={"token": token}).status_code == 401


# ---- local development ---------------------------------------------------------------

def test_local_dev_prints_the_email_instead_of_sending_it(monkeypatch, tmp_path, caplog):
    app, _ = build(monkeypatch, tmp_path, key="", sender="", public="", dev=True)
    admin, _ = make_user(app, "a@example.org", ["admin"])
    caplog.set_level(logging.INFO)
    st = admin.get("/api/admin/email").get_json()
    assert st["configured"] is True
    r = admin.post("/api/admin/users", json={"email": "d@example.org", "roles": ["reviewer"], "send_email": True})
    assert r.status_code == 201 and r.get_json()["email"]["sent"] is True
    log = " ".join(rec.getMessage() for rec in caplog.records)
    token = re.search(r"http://localhost/signin#([A-Za-z0-9_-]+)", log).group(1)      # the browser's own address
    assert app.test_client().post("/api/auth/signin", json={"token": token}).status_code == 200
