"""The "films are ready" and "films to judge" emails, and what hands them out."""
import re

import pytest

from server.tests.helpers import all_scores, make_user, seed_film
from server.tests.test_email_links import PUBLIC, build, mail, token_from  # noqa: F401  (fixtures and helpers)


def setup(app, admin, reviewers=3, films=4, judges=2):
    """Admin + reviewers + judges (added without any email) and films. Returns (reviewer ids, judge ids)."""
    rids = [make_user(app, f"rev{i}@example.org", ["reviewer"])[1] for i in range(reviewers)]
    jids = [make_user(app, f"judge{i}@example.org", ["judge"])[1] for i in range(judges)]
    for i in range(films):
        seed_film(app, f"f{i}", f"Film {chr(65 + i)} & <Co>", creator=f"Maker {i}")
    return rids, jids


def to(fake):
    return sorted(c["json"]["to"][0] for c in fake.calls)


def settle(app):
    assert app.services["notifications"].wait_idle()


def hand_out(admin):
    """Hand the films out (which sends nothing) and press "Email the reviewers their films"."""
    assert admin.post("/api/admin/distribute").status_code == 200
    return admin.post("/api/admin/notifications/reviewers_ready/send", json={})


# ---- handing out the films -----------------------------------------------------------------------

def test_handing_out_sends_nothing_and_the_email_button_sends_each_reviewer_their_own_list(mail):
    app, fake, admin = mail
    rids, jids = setup(app, admin)
    assert fake.calls == []                                                                 # adding people sent nothing
    r = admin.post("/api/admin/distribute")
    assert r.status_code == 200 and "emails" not in r.get_json()
    settle(app)
    assert fake.calls == [] and app.repos["notifications"].list_all(1) == []                 # handing out sends and records nothing
    r = admin.post("/api/admin/notifications/reviewers_ready/send", json={})                # "Email the reviewers their films"
    assert r.status_code == 200 and r.get_json()["queued"] == 3
    settle(app)
    assert to(fake) == ["rev0@example.org", "rev1@example.org", "rev2@example.org"]         # reviewers only: not the judges or the admin
    all_titles = {f["title"] for f in app.repos["films"].list_all()}
    for call in fake.calls:
        uid = app.repos["users"].get_by_email(call["json"]["to"][0])["id"]
        mine = {f["title"] for f in app.services["rating"].my_films(uid)}
        body = call["json"]
        assert body["subject"] == "Your films are ready to review"
        assert f"{len(mine)} films have been assigned to you" in body["text"]
        assert all(t in body["text"] for t in mine)                                          # their own films are listed ...
        assert not any(t in body["text"] for t in all_titles - mine)                         # ... and nobody else's
        assert re.search(r"https://ratings\.example\.org/signin#[A-Za-z0-9_-]+", body["text"])


def test_a_reviewers_email_lists_exactly_their_films_and_a_link_that_signs_them_in(mail):
    app, fake, admin = mail
    rids, jids = setup(app, admin, reviewers=2, films=3)
    hand_out(admin)
    settle(app)
    call = next(c for c in fake.calls if c["json"]["to"] == ["rev0@example.org"])
    mine = app.services["rating"].my_films(rids[0])
    assert len(mine) == 3                                                                    # two reviewers: each gets every film
    html = call["json"]["html"]
    for f in mine:
        assert f"Film {chr(65 + int(f['identifier'][1:]))} &amp; &lt;Co&gt;" in html        # titles are escaped in the HTML
        assert f"https://ratings.example.org/#/film/{f['identifier']}" in html              # each links to its page
    assert "Film A & <Co>" in call["json"]["text"] and "(by Maker 0)" in call["json"]["text"]
    c = app.test_client()
    assert c.post("/api/auth/signin", json={"token": token_from(call)}).status_code == 200
    assert c.get("/api/me").get_json()["email"] == "rev0@example.org"
    assert "Email me a link" in call["json"]["text"] and "until the finalists are chosen" in call["json"]["text"]


def test_each_email_has_a_different_link(mail):
    app, fake, admin = mail
    setup(app, admin)
    hand_out(admin)
    settle(app)
    tokens = [token_from(c) for c in fake.calls]
    assert len(tokens) == len(set(tokens)) == 3


def test_the_emails_go_out_once_and_an_old_email_flag_changes_nothing(mail):
    app, fake, admin = mail
    setup(app, admin)
    assert admin.post("/api/admin/distribute", json={"email": True}).status_code == 200     # (an old client's flag is ignored)
    assert fake.calls == []
    assert admin.post("/api/admin/notifications/reviewers_ready/send", json={}).get_json()["queued"] == 3
    settle(app)
    assert len(fake.calls) == 3
    assert admin.post("/api/admin/notifications/reviewers_ready/send", json={}).get_json()["queued"] == 0   # not twice


def test_without_email_set_up_the_films_are_still_handed_out(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    setup(app, admin)
    r = admin.post("/api/admin/distribute")
    assert r.status_code == 200 and "emails" not in r.get_json()
    assert app.repos["assignments"].count() == 8                                             # 4 films x 2 reviewers
    r = admin.post("/api/admin/notifications/reviewers_ready/send", json={})
    assert r.status_code == 409 and r.get_json()["code"] == "email_not_configured"
    assert app.repos["notifications"].list_all(1) == []                                      # nothing recorded: sending works once it is set up


def test_resetting_the_distribution_forgets_the_emails_so_they_can_go_out_again(mail):
    app, fake, admin = mail
    setup(app, admin)
    hand_out(admin)
    settle(app)
    assert len(app.repos["notifications"].list_all(1)) == 3
    assert admin.post("/api/admin/distribute/reset", json={"confirm": "RESET"}).status_code == 200
    assert app.repos["notifications"].list_all(1) == []
    app.db.connect().execute("DELETE FROM email_login_tokens").connection.commit()           # (the per-person throttle: one a minute)
    assert hand_out(admin).get_json()["queued"] == 3
    settle(app)
    assert len(fake.calls) == 6


def test_a_failed_email_can_be_sent_again_from_the_status_route(mail):
    app, fake, admin = mail
    setup(app, admin, reviewers=2)
    fake.status, fake.body = 422, {"message": "address not valid"}
    hand_out(admin)
    settle(app)
    k = admin.get("/api/admin/notifications").get_json()["kinds"]["reviewers_ready"]
    assert (k["sent"], k["failed"]) == (0, 2) and "address not valid" in k["people"][0]["error"]
    fake.status, fake.body = 200, {"id": "ok"}
    assert admin.post("/api/admin/notifications/reviewers_ready/send", json={"only": "failed"}).get_json()["queued"] == 2
    settle(app)
    assert admin.get("/api/admin/notifications").get_json()["kinds"]["reviewers_ready"]["sent"] == 2


# ---- the judges' pool ----------------------------------------------------------------------------------

def pooled(app, admin, fake):
    """Everything reviewed (films f0..f3 scored 9, 7, 5, 3 by both reviewers), nothing emailed yet. Returns the ids."""
    rids, jids = setup(app, admin, reviewers=2, films=4, judges=2)
    admin.post("/api/admin/distribute")
    for i, score in enumerate((9, 7, 5, 3)):
        for rid in rids:
            app.services["rating"].submit_rating(rid, f"f{i}", all_scores(score), "", "reviewers")
    return rids, jids


def finalists_to_judges(admin, count=2):
    """Confirm the finalists, give them to the judges, and press "Email the judges their films"."""
    assert admin.post("/api/admin/judges-pool", json={"count": count}).status_code == 201
    assert admin.post("/api/admin/judges-pool/assign").status_code == 200
    return admin.post("/api/admin/notifications/judges_ready/send", json={})


def test_the_judges_emails_go_out_on_their_own_button_and_list_the_films_to_judge_without_scores(mail):
    app, fake, admin = mail
    rids, jids = pooled(app, admin, fake)
    r = admin.post("/api/admin/judges-pool", json={"count": 2})
    assert r.status_code == 201 and "emails" not in r.get_json()                            # confirming sends nothing ...
    r = admin.post("/api/admin/judges-pool/assign")
    assert r.status_code == 200 and "emails" not in r.get_json()                            # ... and neither does giving the films
    settle(app)
    assert fake.calls == []
    assert admin.post("/api/admin/notifications/judges_ready/send", json={}).get_json()["queued"] == 2
    settle(app)
    assert to(fake) == ["judge0@example.org", "judge1@example.org"]
    for call in fake.calls:
        body = call["json"]
        assert body["subject"] == "Films to judge"
        assert "2 films for you to judge" in body["text"] and "not shown" in body["text"]
        assert body["text"].index("Film A") < body["text"].index("Film B")                  # alphabetical
        assert "Film C" not in body["text"] and "Film D" not in body["text"]                # only the pool films
        assert "/judges" in body["html"]                                                    # links open the judging copy
        assert token_from(call)
        text = body["text"] + body["html"]
        assert not re.search(r"\b(average|rank|total)\b", text, re.I)                      # judges are not told the ratings
        assert "27.00" not in text and "21.00" not in text


def test_a_judge_added_later_is_emailed_when_the_finalists_are_given_again_and_the_button_is_pressed(mail):
    app, fake, admin = mail
    rids, jids = pooled(app, admin, fake)
    finalists_to_judges(admin)
    settle(app)
    make_user(app, "late@example.org", ["judge"])
    r = admin.post("/api/admin/judges-pool/assign")
    assert r.status_code == 200 and r.get_json()["assigned"] == 2
    assert admin.post("/api/admin/notifications/judges_ready/send", json={}).get_json()["queued"] == 1
    settle(app)
    assert to(fake) == ["judge0@example.org", "judge1@example.org", "late@example.org"]     # the first two are not emailed again


def test_clearing_the_pool_forgets_the_judges_emails(mail):
    app, fake, admin = mail
    rids, jids = pooled(app, admin, fake)
    finalists_to_judges(admin)
    settle(app)
    assert admin.delete("/api/admin/judges-pool").status_code == 200
    assert not app.repos["notifications"].exists(1, "judges_ready")


def test_emptying_the_database_forgets_all_the_emails(mail):
    app, fake, admin = mail
    setup(app, admin)
    hand_out(admin)
    settle(app)
    assert admin.post("/api/admin/db/empty", json={"confirm": "EMPTY"}).status_code == 409                 # still handed out
    assert admin.post("/api/admin/db/reset-all", json={"confirm": "RESET ALL"}).status_code == 200
    assert app.repos["notifications"].list_all(1) == []                                                       # the hand-out's emails are forgotten
    assert admin.post("/api/admin/db/empty", json={"confirm": "EMPTY"}).status_code == 200


def test_a_one_film_list_reads_properly(mail):
    app, fake, admin = mail
    rids, jids = setup(app, admin, reviewers=2, films=1, judges=0)
    hand_out(admin)
    settle(app)
    assert "1 film has been assigned to you" in fake.calls[0]["json"]["text"]
