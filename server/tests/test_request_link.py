"""Self-service sign-in links: the signed-out page asks for an email address (Resend is faked)."""
import re

import pytest

from server.tests.helpers import make_user
from server.tests.test_email_links import build, mail, token_from  # noqa: F401  (fixtures and helpers)


def ask(client, email="new@example.org"):
    return client.post("/api/auth/request-link", json={"email": email})


def test_a_registered_address_gets_a_one_time_link_that_signs_in_once(mail):
    app, fake, admin = mail
    make_user(app, "new@example.org", ["reviewer"])
    anon = app.test_client()
    r = ask(anon)
    assert r.status_code == 202 and r.get_json()["ok"] is True
    app.services["email_links"].wait()
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["json"]["to"] == ["new@example.org"]
    assert "You asked for a sign-in link" in call["json"]["text"]
    assert call["json"]["text"].count("https://ratings.example.org/signin#") == 1
    tok = token_from(call)
    assert anon.post("/api/auth/signin", json={"token": tok}).status_code == 200
    assert anon.get("/api/me").get_json()["email"] == "new@example.org"
    assert app.test_client().post("/api/auth/signin", json={"token": tok}).status_code == 401   # used up


def test_the_address_is_matched_ignoring_case_and_spaces(mail):
    app, fake, _ = mail
    make_user(app, "new@example.org", ["reviewer"])
    ask(app.test_client(), "  New@Example.ORG ")
    app.services["email_links"].wait()
    assert len(fake.calls) == 1


def test_known_and_unknown_addresses_get_exactly_the_same_answer(mail):
    app, fake, _ = mail
    make_user(app, "known@example.org", ["reviewer"])
    a = ask(app.test_client(), "known@example.org")
    b = ask(app.test_client(), "stranger@example.org")
    app.services["email_links"].wait()
    assert (a.status_code, a.get_json()) == (b.status_code, b.get_json())
    assert len(fake.calls) == 1                                      # nothing is sent to a stranger
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM users")["n"] == 2   # admin + known: no self-signup


def test_a_throttled_address_gets_the_same_answer_and_no_second_email(mail):
    app, fake, _ = mail
    make_user(app, "new@example.org", ["reviewer"])
    first = ask(app.test_client())
    second = ask(app.test_client())
    app.services["email_links"].wait()
    assert (first.status_code, first.get_json()) == (second.status_code, second.get_json())
    assert len(fake.calls) == 1                                      # the per-person limit still applies


def test_a_failed_send_gives_the_same_answer_and_leaves_no_live_link(mail):
    app, fake, _ = mail
    make_user(app, "new@example.org", ["reviewer"])
    fake.status, fake.body = 422, {"message": "domain not verified"}
    r = ask(app.test_client())
    app.services["email_links"].wait()
    assert r.status_code == 202 and "domain not verified" not in r.get_data(as_text=True)
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM email_login_tokens")["n"] == 0


def test_the_answer_does_not_wait_for_the_send(mail):
    """The send happens off the request thread, so a slow Resend can't make known addresses slower."""
    import threading
    app, fake, _ = mail
    make_user(app, "new@example.org", ["reviewer"])
    release = threading.Event()
    original = fake.post

    def slow(*a, **kw):
        release.wait(10)
        return original(*a, **kw)

    fake.post = slow
    r = ask(app.test_client())
    assert r.status_code == 202 and fake.calls == []                  # answered before the send finished
    release.set()
    app.services["email_links"].wait()
    assert len(fake.calls) == 1


def test_it_keeps_the_users_existing_link_and_logins(mail):
    app, fake, admin = mail
    r = admin.post("/api/admin/users", json={"email": "new@example.org", "roles": ["reviewer"], "show_link": True})
    old_token = r.get_json()["link"]["token"]
    person = app.test_client()
    assert person.post("/api/auth/signin", json={"token": old_token}).status_code == 200
    ask(app.test_client())
    app.services["email_links"].wait()
    assert person.get("/api/me").status_code == 200                                    # still signed in
    assert app.test_client().post("/api/auth/signin", json={"token": old_token}).status_code == 200   # still reusable


@pytest.mark.parametrize("body", [{}, {"email": ""}, {"email": "   "}, {"email": 5}, {"email": ["a@b.c"]},
                                  {"email": "x" * 300}, [1]])
def test_bad_input_is_a_400(mail, body):
    app, _, _ = mail
    assert app.test_client().post("/api/auth/request-link", json=body).status_code == 400


def test_a_body_that_is_not_json_is_a_400(mail):
    app, _, _ = mail
    assert app.test_client().post("/api/auth/request-link", data="not json").status_code == 400


def test_the_form_is_offered_when_email_is_set_up(mail):
    app, _, _ = mail
    assert app.test_client().get("/api/auth/options").get_json() == {"email_link": True}


def test_without_email_set_up_the_form_is_hidden_and_the_route_refuses(app):
    assert app.test_client().get("/api/auth/options").get_json() == {"email_link": False}
    r = app.test_client().post("/api/auth/request-link", json={"email": "a@b.co"})
    assert r.status_code == 409 and "not set up" in r.get_json()["error"]


def test_it_is_rate_limited_per_visitor(mail):
    app, fake, _ = mail
    c = app.test_client()
    codes = [ask(c, f"nobody{i}@example.org").status_code for i in range(7)]
    assert codes[:5] == [202] * 5 and codes[5:] == [429, 429]       # 5 a minute, whatever the address


def test_the_secret_and_address_are_not_logged(mail, caplog):
    app, fake, _ = mail
    make_user(app, "new@example.org", ["reviewer"])
    with caplog.at_level("INFO"):
        ask(app.test_client())
        app.services["email_links"].wait()
    text = caplog.text
    assert "signin.link_requested" in text and "new@example.org" not in text
    assert not re.search(r"/signin#", text)


def test_simultaneous_requests_for_one_person_send_only_one_email(mail):
    """The throttle check and the new token are one step, so a burst can't all pass the check."""
    import threading
    app, fake, _ = mail
    _, uid = make_user(app, "new@example.org", ["reviewer"])
    svc = app.services["email_links"]
    start, outcomes = threading.Barrier(8), []

    def go():
        start.wait()
        try:
            svc.send_link(uid, "self")
            outcomes.append("sent")
        except Exception as exc:  # noqa: BLE001
            outcomes.append(type(exc).__name__)

    threads = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert outcomes.count("sent") == 1 and outcomes.count("EmailThrottled") == 7
    assert len(fake.calls) == 1
