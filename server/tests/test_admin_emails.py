"""The emails to admins: "all films reviewed" and "the judges have finished". The tables are in the message;
nothing is attached."""
import re
import threading

import pytest

from server.tests.helpers import all_scores, login_as, make_user, seed_film
from server.tests.test_email_links import build, mail, token_from  # noqa: F401  (fixtures and helpers)

FILMS = [  # (title, creator, reviewer 0's scores, reviewer 1's scores)
    ("Alpha", "Ann <A>", (10, 6, 8), (8, 6, 6)),      # averages 9 / 6 / 7, total 22
    ("Beta & Co", "Bob", (5, 5, 5), (5, 5, 5)),        # 5 / 5 / 5, total 15
    ("Gamma", "", (7, 9, 8), (7, 9, 8)),               # 7 / 9 / 8, total 24
    ("Delta", "Dee", (5, 5, 5), (5, 5, 5)),            # ties with Beta
]


def sc(t):
    return {"aesthetic": t[0], "sound": t[1], "appeal": t[2]}


def setup(app, admin, films=FILMS, extra_admins=1):
    """Admins, two reviewers (each holds every film) and the films, handed out silently. Returns (rev clients, ids)."""
    for i in range(extra_admins):
        make_user(app, f"admin{i + 2}@example.org", ["admin"])
    revs = [make_user(app, f"rev{i}@example.org", ["reviewer"]) for i in range(2)]
    for i, (title, creator, *_rest) in enumerate(films):
        seed_film(app, f"f{i}", title, creator=creator)
    assert admin.post("/api/admin/distribute", json={"email": False}).status_code == 200
    return revs


def rate_all(app, revs, films=FILMS, skip=()):
    for i, (_t, _c, s0, s1) in enumerate(films):
        for (client, _uid), s in zip(revs, (s0, s1)):
            if (i, revs.index((client, _uid))) in skip:
                continue
            r = client.post(f"/api/films/f{i}/ratings", json={"scores": sc(s)})
            assert r.status_code == 200, r.get_json()


def settle(app):
    assert app.services["notifications"].wait_idle()


def admin_mail(fake, subject_start):
    return [c for c in fake.calls if c["json"]["subject"].startswith(subject_start)]


# ---- all films reviewed ------------------------------------------------------------------------------------

def test_the_last_review_emails_every_admin_their_own_copy(mail):
    app, fake, admin = mail
    revs = setup(app, admin)
    rate_all(app, revs, skip={(3, 1)})                          # everything reviewed except the last film's second review
    settle(app)
    assert fake.calls == []                                     # nothing yet
    r = revs[1][0].post("/api/films/f3/ratings", json={"scores": sc(FILMS[3][3])})
    assert r.status_code == 200
    settle(app)
    mails = admin_mail(fake, "All 4 films")
    assert sorted(c["json"]["to"][0] for c in mails) == ["admin2@example.org", "admin@example.org"]
    assert len(fake.calls) == 2                                 # and only the admins: not the reviewers
    tokens = [token_from(c) for c in mails]
    assert len(set(tokens)) == 2                                # each admin has their own link
    for c in mails:
        client = app.test_client()
        assert client.post("/api/auth/signin", json={"token": token_from(c)}).status_code == 200
        assert client.get("/api/me").get_json()["email"] == c["json"]["to"][0]


def test_nothing_is_sent_until_every_film_has_both_reviews(mail):
    app, fake, admin = mail
    revs = setup(app, admin)
    for i in range(3):                                           # three films fully reviewed, the fourth has one review
        for (client, _), s in zip(revs, FILMS[i][2:]):
            client.post(f"/api/films/f{i}/ratings", json={"scores": sc(s)})
    revs[0][0].post("/api/films/f3/ratings", json={"scores": sc(FILMS[3][2])})
    settle(app)
    assert fake.calls == [] and not app.repos["notifications"].exists(1, "all_reviewed")


def test_the_table_is_in_the_email_ranked_with_exact_category_averages(mail):
    app, fake, admin = mail
    revs = setup(app, admin)
    rate_all(app, revs)
    settle(app)
    body = admin_mail(fake, "All 4 films")[0]["json"]
    assert "attachments" not in body and set(body) == {"from", "to", "subject", "text", "html"}        # nothing is attached
    assert "Every film has now been rated by 2 reviewers" in body["text"] and "Highest average total first" in body["text"]
    lines = [ln for ln in body["text"].splitlines() if re.match(r"\s*\d+\. ", ln)]
    assert [re.sub(r"^\s*(\d+)\. (.*?) - .*$", r"\1 \2", ln) for ln in lines] == ["1 Gamma", "2 Alpha", "3 Beta & Co", "3 Delta"]
    assert "Alpha - aesthetic 9.00, sound 6.00, appeal 7.00, total 22.00 (2 reviews)" in body["text"]
    assert "Gamma - aesthetic 7.00, sound 9.00, appeal 8.00, total 24.00 (2 reviews)" in body["text"]
    html = body["html"]
    assert "<table" in html and html.count("<tr>") == 5                      # a header and four films
    assert "<b>22.00</b>" in html and "<b>24.00</b>" in html and "9.00" in html
    assert html.index("Gamma") < html.index("Alpha") < html.index("Beta &amp; Co")      # ranked order, escaped
    assert "Ann &lt;A&gt;" in html and "<small>Dee</small>" in html
    assert "Results" in html and "Sign in" in html


def test_it_is_sent_once_and_an_edit_afterwards_sends_nothing_more(mail):
    app, fake, admin = mail
    revs = setup(app, admin)
    rate_all(app, revs)
    settle(app)
    assert len(fake.calls) == 2
    r = revs[0][0].post("/api/films/f0/ratings", json={"scores": sc((1, 1, 1))})           # a change after the fact
    assert r.get_json()["saved"] == "updated"
    seed_film(app, "late", "Late film")                                                     # and a film added later
    settle(app)
    assert len(fake.calls) == 2
    assert app.services["notifications"].for_party(1).queue("all_reviewed") == 0


def test_two_last_reviews_at_the_same_moment_send_one_email_per_admin(mail):
    app, fake, admin = mail
    revs = setup(app, admin)
    rate_all(app, revs, skip={(3, 0), (3, 1)})
    start, codes = threading.Barrier(2), []

    def go(i):
        c = login_as(app, revs[i][1])
        start.wait()
        codes.append(c.post("/api/films/f3/ratings", json={"scores": sc(FILMS[3][2 + i])}).status_code)

    threads = [threading.Thread(target=go, args=(i,)) for i in range(2)]
    [t.start() for t in threads]
    [t.join(15) for t in threads]
    settle(app)
    assert codes == [200, 200]
    assert len(admin_mail(fake, "All 4 films")) == 2


def test_a_failed_email_to_an_admin_is_recorded_and_can_be_sent_again(mail):
    app, fake, admin = mail
    revs = setup(app, admin)
    fake.status, fake.body = 422, {"message": "address not valid"}
    rate_all(app, revs)
    settle(app)
    k = admin.get("/api/admin/notifications").get_json()["kinds"]["all_reviewed"]
    assert (k["failed"], k["audience"]) == (2, 2)
    fake.status, fake.body = 200, {"id": "ok"}
    assert admin.post("/api/admin/notifications/all_reviewed/send", json={"only": "failed"}).get_json()["queued"] == 2
    settle(app)
    assert admin.get("/api/admin/notifications").get_json()["kinds"]["all_reviewed"]["sent"] == 2


def test_without_email_set_up_the_rating_still_works_and_the_email_can_be_sent_later(app):
    admin, _ = make_user(app, "admin@example.com", ["admin"])
    revs = setup(app, admin)
    rate_all(app, revs)                                          # every call returns 200
    assert app.repos["notifications"].list_all(1) == []           # nothing recorded
    assert admin.post("/api/admin/notifications/all_reviewed/send", json={}).status_code == 409


def test_resetting_the_distribution_lets_the_email_fire_again(mail):
    app, fake, admin = mail
    revs = setup(app, admin)
    rate_all(app, revs)
    settle(app)
    assert admin.post("/api/admin/distribute/reset", json={"confirm": "RESET"}).status_code == 200
    assert not app.repos["notifications"].exists(1, "all_reviewed")


# ---- how big the email is --------------------------------------------------------------------------------------

def bulk_reviewed(app, n_films):
    """n_films films, two reviewers, every film reviewed by both: written straight into the tables."""
    uids = [app.repos["users"].create_user(f"rev{i}@example.org", ["reviewer"]) for i in range(2)]
    conn = app.db.connect()
    with conn:
        for i in range(n_films):
            fid = conn.execute("INSERT INTO films (ia_identifier, title, creator) VALUES (?, ?, ?)",
                               (f"film-{i:04d}", f"An Average Film Title Number {i}", f"A Creator Name {i % 50}")).lastrowid
            for k, uid in enumerate(uids):
                conn.execute("INSERT INTO assignments (party_id, user_id, film_id, round, status) VALUES (1, ?, ?, 'reviewers', 'rated')", (uid, fid))
                rid = conn.execute("INSERT INTO ratings (party_id, user_id, film_id, round) VALUES (1, ?, ?, 'reviewers')", (uid, fid)).lastrowid
                for cat, base in (("aesthetic", 3), ("sound", 5), ("appeal", 7)):
                    conn.execute("INSERT INTO rating_scores (rating_id, category, score) VALUES (?, ?, ?)", (rid, cat, 1 + (i * 7 + base + k) % 10))
    conn.close()


def test_three_hundred_films_fit_in_one_email_under_the_gmail_limit(mail):
    app, fake, _ = mail
    bulk_reviewed(app, 300)
    admin_row = app.repos["users"].get_by_email("admin@example.org")
    emails = app.services["notifications"].builders["all_reviewed"].__self__
    subject, text, html = emails.all_reviewed(1, admin_row, "https://ratings.example.org/signin#abc", "2026-12-09T00:00:00Z")
    assert subject == "All 300 films have their reviews"
    assert html.count("<tr>") == 301                                         # every film, plus the header
    assert len(html.encode("utf-8")) < 95_000, len(html.encode("utf-8"))      # under Gmail's cut-off (about 102 KB)
    assert "Showing the top" not in html
    assert text.count("\n") > 300


def test_a_table_that_would_be_too_big_is_cut_and_points_to_the_results_page(mail):
    app, fake, _ = mail
    bulk_reviewed(app, 300)
    admin_row = app.repos["users"].get_by_email("admin@example.org")
    emails = app.services["notifications"].builders["all_reviewed"].__self__
    emails.table_budget = 5_000
    subject, text, html = emails.all_reviewed(1, admin_row, "https://ratings.example.org/signin#abc", "2026-12-09T00:00:00Z")
    shown = html.count("<tr>") - 1
    assert 5 < shown < 60
    assert f"Showing the top {shown} of 300 films" in html and "https://ratings.example.org/#/admin/results" in html
    assert f"Showing the top {shown} of 300 films" in text
    assert len(html.encode("utf-8")) < 8_000


# ---- the judges have finished ----------------------------------------------------------------------------------------

def judged(app, admin, fake):
    """Reviewing done (silently), pool of 2 confirmed (silently), two judges. Returns the judge clients."""
    revs = setup(app, admin)
    rate_all(app, revs)
    settle(app)
    fake.calls.clear()
    app.db.connect().execute("DELETE FROM email_login_tokens").connection.commit()        # (the per-person throttle: one a minute)
    js = [make_user(app, f"judge{i}@example.org", ["judge"]) for i in range(2)]
    assert admin.post("/api/admin/judges-pool", json={"count": 2, "email": False}).status_code == 201
    admin.post("/api/admin/judges-pool/assign")
    return js


def test_the_last_judge_finishing_emails_every_admin_the_judges_table(mail):
    app, fake, admin = mail
    js = judged(app, admin, fake)                                               # pool: Gamma (24) and Alpha (22)
    j0, j1 = js[0][0], js[1][0]
    for ident, a, b in (("f2", (9, 9, 9), (7, 7, 7)), ("f0", (8, 8, 8), (6, 6, 6))):
        assert j0.post(f"/api/films/{ident}/ratings", json={"scores": sc(a)}).status_code == 200
    settle(app)
    assert fake.calls == []                                                     # one judge is done, the other not
    j1.post("/api/films/f0/ratings", json={"scores": sc((6, 6, 6))})
    settle(app)
    assert fake.calls == []                                                     # and a judge is still missing a film
    j1.post("/api/films/f2/ratings", json={"scores": sc((7, 7, 7))})
    settle(app)
    mails = admin_mail(fake, "The judges have finished")
    assert sorted(c["json"]["to"][0] for c in mails) == ["admin2@example.org", "admin@example.org"]
    assert len(fake.calls) == 2 and len({token_from(c) for c in mails}) == 2
    body = mails[0]["json"]
    assert "attachments" not in body
    assert "All 2 judges have rated all 2 films" in body["text"]
    lines = [ln for ln in body["text"].splitlines() if re.match(r"\s*\d+\. ", ln)]
    assert lines[0].startswith("  1. Gamma") and "judges' total 24.00" in lines[0] and "aesthetic 8.00" in lines[0]    # (9 + 7) / 2
    assert "reviewers' total 24.00" in lines[0]                                                                      # beside the reviewers'
    assert lines[1].startswith("  2. Alpha") and "judges' total 21.00" in lines[1] and "reviewers' total 22.00" in lines[1]
    assert body["html"].index("Gamma") < body["html"].index("Alpha")


def test_reviewing_ratings_never_fire_the_judges_email_and_edits_never_repeat_it(mail):
    app, fake, admin = mail
    js = judged(app, admin, fake)
    for client, _ in js:
        for ident in ("f2", "f0"):
            client.post(f"/api/films/{ident}/ratings", json={"scores": sc((5, 5, 5))})
    settle(app)
    assert len(admin_mail(fake, "The judges have finished")) == 2
    js[0][0].post("/api/films/f2/ratings", json={"scores": sc((1, 1, 1))})
    settle(app)
    assert len(admin_mail(fake, "The judges have finished")) == 2


def test_clearing_the_pool_forgets_the_judges_done_email(mail):
    app, fake, admin = mail
    js = judged(app, admin, fake)
    app.repos["notifications"].queue(1, "judges_done", [1], "all")
    assert admin.delete("/api/admin/judges-pool").status_code == 200
    assert not app.repos["notifications"].exists(1, "judges_done")
