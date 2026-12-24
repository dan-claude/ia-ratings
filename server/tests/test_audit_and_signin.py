"""Security audit, second batch: the audit trail (M5), and the sign-in rules (M2): administrators use emailed one-time links when
email is set up, a link's use is recorded, and destructive actions need a recent sign-in."""
import json
import sqlite3

import pytest

from server.tests.helpers import add_member, assign, login_as, make_party, make_user, seed_film
from server.tests.test_email_links import build, mail, token_from  # noqa: F401  (fixtures and helpers)


def rows(app, where="1=1", params=()):
    conn = sqlite3.connect(app.config["DB_PATH"]); conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(f"SELECT * FROM audit_log WHERE {where} ORDER BY id", params)]
    finally:
        conn.close()


def actions(app, where="1=1", params=()):
    return [r["action"] for r in rows(app, where, params)]


def age_sessions(app, minutes):
    conn = app.db.connect()
    with conn:
        conn.execute("UPDATE user_sessions SET created_at = datetime('now', ?)", (f"-{minutes} minutes",))
    conn.close()


# ---- the migration -------------------------------------------------------------------------------------------------------------

def test_schema_12_is_added_to_a_schema_11_database_and_keeps_everything(tmp_path):
    from server.db import Database
    path = str(tmp_path / "v11.db")
    db = Database(path)
    conn = db.connect()
    with conn:
        conn.execute("INSERT INTO users (email) VALUES ('a@example.org')")
        conn.execute("INSERT INTO login_links (token_hash, user_id, expires_at) VALUES ('h', 1, '2999-01-01 00:00:00')")
        conn.execute("DROP TABLE audit_log")                                       # make it look like a schema-11 file
        conn.execute("ALTER TABLE login_links DROP COLUMN last_used_at")
        conn.execute("ALTER TABLE login_links DROP COLUMN use_count")
        for column in ("archive_status", "archive_checked_at"):                    # ... and undo schema 13 too
            conn.execute(f"ALTER TABLE films DROP COLUMN {column}")
        for column in ("reusable", "use_count", "last_used_at"):
            conn.execute(f"ALTER TABLE email_login_tokens DROP COLUMN {column}")
        conn.execute("ALTER TABLE users DROP COLUMN archived_at")
        conn.execute("DELETE FROM schema_migrations WHERE version IN (12, 13)")
    conn.close()
    db2 = Database(path)                                                           # the next start upgrades it
    assert db2.fetchone("SELECT MAX(version) AS v FROM schema_migrations")["v"] == 13
    link = db2.fetchone("SELECT token_hash, last_used_at, use_count FROM login_links")
    assert (link["token_hash"], link["last_used_at"], link["use_count"]) == ("h", None, 0)
    assert db2.fetchone("SELECT COUNT(*) AS n FROM audit_log")["n"] == 0
    assert db2.fetchone("SELECT email FROM users")["email"] == "a@example.org"


def test_the_audit_log_is_internal_not_in_backups_or_the_db_browser(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    admin.post("/api/admin/users", json={"email": "x@example.com", "roles": ["reviewer"]})
    assert rows(app)                                                               # something was recorded ...
    assert "audit_log" not in admin.get("/api/admin/db/tables").get_json()         # ... but it isn't browsable
    assert admin.get("/api/admin/db/audit_log").status_code == 404
    assert "audit_log" not in json.loads(admin.get("/api/admin/db/backup").data)["tables"]


# ---- what is recorded ------------------------------------------------------------------------------------------------------------

def test_sign_ins_and_failed_sign_ins_are_recorded_without_secrets(app):
    admin, aid = make_user(app, "a@example.com", ["admin"])
    link = admin.post("/api/admin/users", json={"email": "r@example.com", "roles": ["reviewer"], "show_link": True}).get_json()["link"]
    c = app.test_client()
    assert c.post("/api/auth/signin", json={"token": link["token"]}).status_code == 200
    assert app.test_client().post("/api/auth/signin", json={"token": "not-a-real-token"}).status_code == 401
    ok = rows(app, "action = 'signin'")[0]
    assert ok["actor_email"] == "r@example.com" and json.loads(ok["detail"]) == {"via": "reusable_link"} and ok["ip"]
    bad = rows(app, "action = 'signin_failed'")[0]
    assert bad["actor_email"] is None and bad["detail"] is None
    blob = json.dumps(rows(app))
    assert link["token"] not in blob and "not-a-real-token" not in blob            # no token ever lands in the log


def test_failed_sign_ins_are_capped_so_a_flood_cannot_fill_the_table(app):
    from server.services import audit_service
    for _ in range(audit_service.MAX_FAILED_SIGNINS_PER_HOUR + 20):
        app.services["audit"].record_failed_signin()
    assert len(rows(app, "action = 'signin_failed'")) == audit_service.MAX_FAILED_SIGNINS_PER_HOUR


def test_privileged_actions_are_recorded_with_who_what_and_where_but_only_when_they_succeed(app):
    admin, aid = make_user(app, "a@example.com", ["admin"])
    r = admin.post("/api/admin/users", json={"email": "p@example.com", "roles": ["reviewer", "judge"], "show_link": True})
    assert r.status_code == 201
    uid = r.get_json()["user"]["id"]
    assert admin.post("/api/admin/users", json={"email": "p@example.com", "roles": ["reviewer"]}).status_code == 409      # refused: not recorded
    admin.put(f"/api/admin/users/{uid}/roles", json={"roles": ["reviewer"]})
    admin.post("/api/admin/import", json={"csv_text": "link\nhttps://archive.org/details/x\n", "mapping": {"link": 0}, "dry_run": True})
    seen = actions(app)
    assert seen.count("user_invited") == 1 and "roles_set" in seen and "films_imported" not in seen       # a dry run isn't an import
    inv = rows(app, "action = 'user_invited'")[0]
    assert inv["actor_id"] == aid and inv["actor_email"] == "a@example.com" and inv["target"] == "p@example.com"
    assert json.loads(inv["detail"])["roles"] == ["reviewer", "judge"] and json.loads(inv["detail"])["reusable_link"] is True
    assert json.loads(rows(app, "action = 'roles_set'")[0]["detail"]) == {"roles": ["reviewer"]}


def test_host_actions_are_recorded_against_their_party(app):
    pid, host, hid = make_party(app)
    m, mid = add_member(app, pid, "m@example.com", ["reviewer"])
    host.post(f"/api/parties/{pid}/members", json={"email": "new@example.com", "roles": ["reviewer"]})
    seed_film(app, "f1")
    host.put(f"/api/parties/{pid}/admin/settings", json={"watch_time_enabled": False})
    host.post(f"/api/parties/{pid}/admin/distribute")
    got = rows(app, "party_id = ?", (pid,))
    assert {"member_added", "settings_changed", "films_handed_out"} <= {r["action"] for r in got}
    assert all(r["actor_email"] == "host@example.com" for r in got)


# ---- the Activity page -----------------------------------------------------------------------------------------------------------

def test_activity_is_for_the_site_admin_and_hosts_and_each_sees_their_own_place(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    pid, host, hid = make_party(app)
    make_party(app, "Sunday", "host2@example.com")                                  # another party the first host must not see into
    admin.post("/api/admin/users", json={"email": "r@example.com", "roles": ["reviewer"]})
    host.post(f"/api/parties/{pid}/members", json={"email": "x@example.com", "roles": ["reviewer"]})
    site = admin.get("/api/admin/activity").get_json()
    assert {"user_invited", "member_added"} <= {e["action"] for e in site["entries"]} and site["total"] >= 2
    mine = host.get(f"/api/parties/{pid}/admin/activity").get_json()
    assert {e["action"] for e in mine["entries"]} == {"member_added"}                # only that party's, not the site's
    assert make_user(app, "rev@example.com", ["reviewer"])[0].get("/api/admin/activity").status_code == 403
    assert make_user(app, "nobody@example.com")[0].get(f"/api/parties/{pid}/admin/activity").status_code == 404


def test_activity_can_be_searched_filtered_paged_and_downloaded_safely(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    for i in range(3):
        admin.post("/api/admin/users", json={"email": f"=cmd{i}@example.com", "roles": ["reviewer"]})
    admin.post("/api/admin/users", json={"email": "plain@example.com", "roles": ["judge"]})
    got = admin.get("/api/admin/activity?q=plain").get_json()
    assert got["total"] == 1 and got["entries"][0]["target"] == "plain@example.com"
    assert admin.get("/api/admin/activity?action=user_invited&limit=2").get_json()["entries"].__len__() == 2
    assert admin.get("/api/admin/activity?q=%25").get_json()["total"] == 0           # "%" is taken literally
    assert "user_invited" in admin.get("/api/admin/activity").get_json()["actions"]
    csv = admin.get("/api/admin/activity.csv?action=user_invited")
    assert csv.status_code == 200 and csv.mimetype == "text/csv"
    text = csv.get_data(as_text=True)
    assert text.splitlines()[0].startswith("when_utc,who,action") and "'=cmd0" not in text.splitlines()[0]
    assert all(("'=cmd" in l or "plain@example.com" in l) for l in text.splitlines()[1:])


def test_old_audit_rows_are_deleted_after_the_retention_period(app):
    from server.services import audit_service
    admin, _ = make_user(app, "a@example.com", ["admin"])
    app.services["audit"].record("old_event")
    conn = app.db.connect()
    with conn:
        conn.execute("UPDATE audit_log SET at = datetime('now', ?) WHERE action = 'old_event'", (f"-{audit_service.RETENTION_DAYS + 5} days",))
    conn.close()
    assert "old_event" in actions(app)                                             # still there until someone looks or it restarts
    admin.get("/api/admin/activity")                                               # opening the page purges what is past retention
    assert "old_event" not in actions(app)


# ---- link use ------------------------------------------------------------------------------------------------------------------

def test_a_reusable_links_use_is_recorded_and_shown_on_the_people_page(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    link = admin.post("/api/admin/users", json={"email": "r@example.com", "roles": ["reviewer"], "show_link": True}).get_json()["link"]
    for _ in range(2):
        assert app.test_client().post("/api/auth/signin", json={"token": link["token"]}).status_code == 200
    info = [u for u in admin.get("/api/admin/users").get_json() if u["email"] == "r@example.com"][0]["link"]
    assert info["use_count"] == 2 and info["last_used_at"].endswith("Z")
    assert app.test_client().post("/api/auth/signin", json={"token": "nope"}).status_code == 401
    assert [u for u in admin.get("/api/admin/users").get_json() if u["email"] == "r@example.com"][0]["link"]["use_count"] == 2   # failures don't count


def test_the_default_life_of_a_reusable_link_is_seven_days(app):
    from server.services.login_link_service import DEFAULT_LINK_DAYS, parse_expiry
    assert DEFAULT_LINK_DAYS == 7
    from datetime import datetime, timedelta, timezone
    got = datetime.strptime(parse_expiry(None), "%Y-%m-%d %H:%M:%S")
    assert timedelta(days=6, hours=23) < got - datetime.now(timezone.utc).replace(tzinfo=None) <= timedelta(days=7, minutes=1)


# ---- administrators use emailed links when email is set up ------------------------------------------------------------------------

def test_with_email_set_up_an_admins_reusable_link_is_refused_but_a_reviewers_works(mail):
    app, fake, admin = mail
    admin_id = app.repos["users"].get_by_email("admin@example.org")["id"]
    token = app.repos["login_links"].issue(admin_id, "2999-01-01 00:00:00")        # a reusable link that already exists
    r = app.test_client().post("/api/auth/signin", json={"token": token})
    assert r.status_code == 401 and r.get_json()["code"] == "admin_needs_email_link" and "Email me a link" in r.get_json()["error"]
    assert "signin_refused" in actions(app)
    rev = app.repos["users"].create_user("rev@example.org", ["reviewer"])
    assert app.test_client().post("/api/auth/signin", json={"token": app.repos["login_links"].issue(rev, "2999-01-01 00:00:00")}).status_code == 200


def test_an_admin_can_still_sign_in_with_an_emailed_one_time_link(mail):
    app, fake, admin = mail
    assert admin.post("/api/admin/users/%d/email-link" % app.repos["users"].get_by_email("admin@example.org")["id"]).status_code == 200
    assert app.test_client().post("/api/auth/signin", json={"token": token_from(fake.calls[-1])}).status_code == 200
    assert json.loads(rows(app, "action = 'signin'")[-1]["detail"]) == {"via": "emailed_link"}


def test_reusable_links_are_not_issued_for_admins_while_email_is_set_up(mail):
    app, fake, admin = mail
    other, oid = make_user(app, "second@example.org", ["admin"])
    r = admin.post(f"/api/admin/users/{oid}/login-link", json={})
    assert r.status_code == 409 and r.get_json()["code"] == "admin_needs_email_link"
    r = admin.post("/api/admin/users", json={"email": "new-admin@example.org", "roles": ["admin"], "show_link": True})
    assert r.status_code == 409 and app.repos["users"].get_by_email("new-admin@example.org") is None      # nothing was created
    rev, rid = make_user(app, "rev@example.org", ["reviewer"])
    assert admin.post(f"/api/admin/users/{rid}/login-link", json={}).status_code == 201                   # reviewers still get them


def test_the_rule_is_off_without_email_or_with_the_break_glass_setting(app, monkeypatch, tmp_path):
    admin, aid = make_user(app, "a@example.com", ["admin"])
    token = app.repos["login_links"].issue(aid, "2999-01-01 00:00:00")
    assert app.test_client().post("/api/auth/signin", json={"token": token}).status_code == 200            # no email: allowed
    monkeypatch.setenv("ALLOW_ADMIN_REUSABLE_LINKS", "1")
    app2, fake = build(monkeypatch, tmp_path)                                                              # email on, but break-glass set
    a2 = app2.repos["users"].create_user("admin2@example.org", ["admin"])
    t2 = app2.repos["login_links"].issue(a2, "2999-01-01 00:00:00")
    assert app2.test_client().post("/api/auth/signin", json={"token": t2}).status_code == 200


# ---- a recent sign-in for destructive actions ---------------------------------------------------------------------------------------

DESTRUCTIVE = [("POST", "/api/admin/db/reset-all", {"confirm": "RESET ALL"}), ("POST", "/api/admin/db/empty", {"confirm": "EMPTY"}),
               ("POST", "/api/admin/db/restore", {}), ("PUT", "/api/admin/users/1/roles", {"roles": ["admin"]}),
               ("POST", "/api/admin/users/1/login-link", {})]


def test_destructive_actions_need_a_recent_sign_in_when_email_is_set_up(mail):
    app, fake, admin = mail
    age_sessions(app, 30)                                                         # signed in half an hour ago
    for method, path, body in DESTRUCTIVE:
        r = admin.open(path, method=method, json=body)
        assert r.status_code == 401 and r.get_json()["code"] == "reauth_required", path
    pid, host, hid = make_party(app)
    admin2, _ = make_user(app, "root2@example.org", ["admin"])
    age_sessions(app, 30)
    assert admin2.delete(f"/api/parties/{pid}", json={"confirm": "Friday watch party"}).get_json()["code"] == "reauth_required"
    assert admin.get("/api/admin/db/backup").status_code == 200                   # a routine backup download is not held up
    assert admin.get("/api/admin/users").status_code == 200


def test_a_fresh_sign_in_or_turning_the_rule_off_lets_them_through(mail, monkeypatch):
    app, fake, admin = mail
    assert admin.post("/api/admin/db/reset-all", json={"confirm": "RESET ALL"}).status_code == 200          # just signed in
    age_sessions(app, 30)
    assert admin.post("/api/admin/db/reset-all", json={"confirm": "RESET ALL"}).status_code == 401
    app.config["REQUIRE_FRESH_LOGIN"] = False                                       # REQUIRE_FRESH_LOGIN=0
    assert admin.post("/api/admin/db/reset-all", json={"confirm": "RESET ALL"}).status_code == 200


def test_without_email_nothing_asks_for_a_fresh_sign_in(app):
    admin, _ = make_user(app, "a@example.com", ["admin"])
    age_sessions(app, 60)                                                           # an hour old, no email set up: nothing is asked
    assert admin.post("/api/admin/db/reset-all", json={"confirm": "RESET ALL"}).status_code == 200
