"""Emailed backups: the encrypted file, each admin's settings, sending now, and the timer."""
import base64
import json
import re
import shutil
import subprocess
import threading
from datetime import datetime, timezone

import pytest

from server.services import backup_email_service as bes
from server.services import backup_file as bf
from server.services.backup_email_service import BackupScheduler, next_due
from server.tests.helpers import make_user, seed_film
from server.tests.test_email_links import FakeResend, build, mail  # noqa: F401  (fixtures and helpers)

PASSWORD = "correct horse battery"
SECRET_JSON = json.dumps({"tables": {"films": [{"title": "héllo ✓"}], "users": [], "ratings": []}}, ensure_ascii=False).encode()


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


def open_attachment(call, password=PASSWORD):
    """What a person does with the emailed file: decrypt it with the password. Returns the backup dict."""
    att = call["json"]["attachments"][0]
    page = base64.b64decode(att["content"]).decode("utf-8")
    p = bf.read_payload(page)
    plain = bf.decrypt(password, base64.b64decode(p["salt"]), p["iter"], base64.b64decode(p["nonce"]), base64.b64decode(p["data"]))
    return json.loads(plain)


def enable(admin, frequency="weekly", password=PASSWORD):
    r = admin.put("/api/admin/backup-email", json={"enabled": True, "frequency": frequency, "password": password})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


# ---- the encrypted file ----------------------------------------------------------------------------------------------

def test_the_file_decrypts_with_the_password_and_only_with_the_password():
    d = bf.derive(PASSWORD)
    page = bf.build_page(SECRET_JSON, d, "2 December 2026", "backup.json")
    p = bf.read_payload(page)
    args = (base64.b64decode(p["salt"]), p["iter"], base64.b64decode(p["nonce"]), base64.b64decode(p["data"]))
    assert bf.decrypt(PASSWORD, *args) == SECRET_JSON
    with pytest.raises(bf.WrongPassword):
        bf.decrypt("wrong password!!", *args)
    tampered = bytearray(args[3]); tampered[10] ^= 1
    with pytest.raises(bf.WrongPassword):
        bf.decrypt(PASSWORD, args[0], args[1], args[2], bytes(tampered))
    assert "héllo" not in page and '"films"' not in page and '"tables"' not in page      # the content is not readable in the file


def test_every_file_has_a_fresh_nonce_and_the_key_comes_from_the_password_and_salt():
    d = bf.derive(PASSWORD)
    a, b = bf.build_page(SECRET_JSON, d, "x", "b.json"), bf.build_page(SECRET_JSON, d, "x", "b.json")
    assert bf.read_payload(a)["nonce"] != bf.read_payload(b)["nonce"] and bf.read_payload(a)["data"] != bf.read_payload(b)["data"]
    assert bf.derive(PASSWORD, d["salt"])["key"] == d["key"]                 # the same password and salt: the same key
    assert bf.derive(PASSWORD)["salt"] != d["salt"] and bf.derive("another password!")["key"] != bf.derive(PASSWORD, d["salt"])["key"]
    assert d["iterations"] == bf.ITERATIONS and len(d["key"]) == 32
    assert bf.PRODUCTION_ITERATIONS == 600_000                                # what production uses


def test_the_page_is_self_contained_and_cannot_be_broken_out_of():
    page = bf.build_page(SECRET_JSON, bf.derive(PASSWORD), "<b>2 Dec</b>", "</script><script>alert(1)</script>.json")
    assert not re.search(r"https?://", page) and "src=" not in page and "<link" not in page          # nothing external
    assert page.count("</script>") == 2 and "<b>2 Dec</b>" not in page and "&lt;b&gt;" in page      # data and label can't inject markup
    assert bf.read_payload(page)["name"] == "</script><script>alert(1)</script>.json"                # (and it still round-trips)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's own JavaScript")
def test_the_javascript_in_the_page_decrypts_a_file_made_here(tmp_path):
    """The browser's side of the same algorithm: PBKDF2 + AES-GCM + gunzip, run with Node's WebCrypto."""
    page = bf.build_page(SECRET_JSON, bf.derive(PASSWORD, iterations=bf.PRODUCTION_ITERATIONS), "2 December 2026", "backup.json")   # the real count
    f = tmp_path / "b.html"
    f.write_text(page, encoding="utf-8")
    js = r"""
    const fs=require('fs');const page=fs.readFileSync(process.argv[1],'utf8');
    const mark='<script id="payload" type="application/json">';const start=page.indexOf(mark)+mark.length;
    const payload=JSON.parse(page.slice(start,page.indexOf('</script>',start)));
    const code=page.slice(page.lastIndexOf('<script>')+8,page.lastIndexOf('</script>'));
    const m={exports:{}}; new Function('module',code)(m);
    (async()=>{
      const ok=await m.exports.decryptBackup(process.argv[2],payload); console.log('OK '+Buffer.from(ok).toString());
      try{await m.exports.decryptBackup('wrong password!!',payload)}catch(e){console.log('WRONG '+e.name)}
    })();
    """
    out = subprocess.run(["node", "-e", js, str(f), PASSWORD], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines() == ["OK " + SECRET_JSON.decode("utf-8"), "WRONG OperationError"]


# ---- the schedule ----------------------------------------------------------------------------------------------------

def test_the_next_time_is_the_next_0300_utc_or_the_next_monday_0300():
    assert next_due("daily", utc(2026, 12, 2, 1, 0)) == utc(2026, 12, 2, 3, 0)
    assert next_due("daily", utc(2026, 12, 2, 3, 0)) == utc(2026, 12, 3, 3, 0)          # exactly on the hour: the next one
    assert next_due("daily", utc(2026, 12, 2, 23, 59)) == utc(2026, 12, 3, 3, 0)
    assert next_due("weekly", utc(2026, 12, 2, 12, 0)) == utc(2026, 12, 7, 3, 0)        # a Wednesday -> the Monday after
    assert next_due("weekly", utc(2026, 12, 7, 1, 0)) == utc(2026, 12, 7, 3, 0)         # Monday before 03:00 -> today
    assert next_due("weekly", utc(2026, 12, 7, 4, 0)) == utc(2026, 12, 14, 3, 0)        # Monday after -> next week
    assert next_due("weekly", utc(2026, 12, 7, 4, 0)).weekday() == 0


# ---- each admin's settings ---------------------------------------------------------------------------------------------

def test_the_defaults_and_what_turning_it_on_needs(mail):
    app, fake, admin = mail
    d = admin.get("/api/admin/backup-email").get_json()
    assert d == {"email_configured": True, "enabled": False, "frequency": "weekly", "password_set": False, "next_due_at": None,
                 "last_sent_at": None, "last_status": None, "last_error": None, "last_bytes": None}
    r = admin.put("/api/admin/backup-email", json={"enabled": True})
    assert r.status_code == 409 and r.get_json()["code"] == "no_password"
    assert admin.get("/api/admin/backup-email").get_json()["enabled"] is False
    d = enable(admin, "weekly")
    assert d["enabled"] and d["password_set"] and d["frequency"] == "weekly"
    due = datetime.strptime(d["next_due_at"], "%Y-%m-%dT%H:%M:%SZ")
    assert due.weekday() == 0 and due.hour == 3                                          # a Monday at 03:00 UTC
    assert PASSWORD not in json.dumps(d) and not {"password", "key", "key_hex"} & set(d)      # never echoed back


def test_the_password_is_never_stored_only_a_key_made_from_it(mail):
    app, fake, admin = mail
    enable(admin)
    rows = app.db.fetchall("SELECT * FROM admin_backup_settings")
    assert len(rows) == 1
    stored = " ".join(str(v) for v in tuple(rows[0]))
    assert PASSWORD not in stored and len(rows[0]["key_hex"]) == 64 and len(rows[0]["key_salt"]) == 32
    assert rows[0]["key_iterations"] == bf.ITERATIONS
    # and the key is what the password makes with that salt
    again = bf.derive(PASSWORD, bytes.fromhex(rows[0]["key_salt"]), rows[0]["key_iterations"])
    assert again["key"].hex() == rows[0]["key_hex"]


def test_bad_settings_are_refused(mail):
    app, fake, admin = mail
    assert admin.put("/api/admin/backup-email", json={"password": "short"}).status_code == 400            # under 12 characters
    assert admin.put("/api/admin/backup-email", json={"password": "x" * 201}).status_code == 400
    assert admin.put("/api/admin/backup-email", json={"password": 12345678901234}).status_code == 400
    assert admin.put("/api/admin/backup-email", json={"frequency": "hourly"}).status_code == 400
    assert admin.put("/api/admin/backup-email", json={"enabled": "yes", "password": PASSWORD}).status_code == 400
    assert admin.put("/api/admin/backup-email", json=[1]).status_code == 400
    assert admin.get("/api/admin/backup-email").get_json()["password_set"] is False                      # nothing was saved


def test_changing_the_schedule_the_password_or_turning_it_off(mail):
    app, fake, admin = mail
    enable(admin, "weekly")
    t0 = datetime.now(timezone.utc)
    d = admin.put("/api/admin/backup-email", json={"frequency": "daily"}).get_json()
    t1 = datetime.now(timezone.utc)
    # The due time moves to the next daily slot. (Not "differs from the weekly one": on a Sunday
    # after 03:00 UTC the next daily and next weekly slots are the same Monday 03:00.)
    expected = {next_due("daily", t).strftime("%Y-%m-%dT%H:%M:%SZ") for t in (t0, t1)}
    assert d["frequency"] == "daily" and d["enabled"] and d["next_due_at"] in expected
    key = app.repos["backup_settings"].get(1)["key_hex"]
    admin.put("/api/admin/backup-email", json={"password": "a brand new password"})
    row = app.repos["backup_settings"].get(1)
    assert row["key_hex"] != key and row["enabled"] == 1                                                  # a new key, still on
    admin.put("/api/admin/backup-email", json={"enabled": False})
    row = app.repos["backup_settings"].get(1)
    assert row["enabled"] == 0 and row["next_due_at"] is None and row["key_hex"]                          # off; the key is kept
    admin.put("/api/admin/backup-email", json={"enabled": True})                                          # on again needs no password
    assert app.repos["backup_settings"].get(1)["next_due_at"] is not None


def test_each_admin_has_their_own_settings_and_only_admins_have_any(mail, client):
    app, fake, admin = mail
    other, _ = make_user(app, "admin2@example.org", ["admin"])
    rev, _ = make_user(app, "rev@example.org", ["reviewer"])
    enable(admin)
    assert other.get("/api/admin/backup-email").get_json()["enabled"] is False
    for method, path in (("get", "/api/admin/backup-email"), ("put", "/api/admin/backup-email"), ("post", "/api/admin/backup-email/send")):
        assert getattr(client, method)(path).status_code == 401
        assert getattr(rev, method)(path).status_code == 403


# ---- sending now ------------------------------------------------------------------------------------------------------------

def test_send_me_one_now_emails_the_caller_an_encrypted_copy_of_the_whole_backup(mail):
    app, fake, admin = mail
    seed_film(app, "f1", "A Film")
    enable(admin)
    r = admin.post("/api/admin/backup-email/send")
    assert r.status_code == 200 and r.get_json()["sent"] is True and r.get_json()["to"] == "admin@example.org"
    assert len(fake.calls) == 1
    body = fake.calls[0]["json"]
    assert body["to"] == ["admin@example.org"] and re.fullmatch(r"IA Film Rater backup, \d{1,2} \w+ \d{4}", body["subject"])
    att = body["attachments"]
    assert len(att) == 1 and re.fullmatch(r"ia-film-rater-backup-\d{4}-\d{2}-\d{2}\.html", att[0]["filename"])
    assert PASSWORD not in json.dumps(body) and "the password is not in this email" in body["text"]
    opened = open_attachment(fake.calls[0])
    manual = json.loads(admin.get("/api/admin/db/backup").data)
    opened.pop("exported_at"); manual.pop("exported_at")
    assert opened == manual                                                      # exactly what the Backup download holds
    assert [f["ia_identifier"] for f in opened["tables"]["films"]] == ["f1"]
    assert "admin_backup_settings" not in opened["tables"] and "key_hex" not in json.dumps(opened)      # no keys in a backup
    s = admin.get("/api/admin/backup-email").get_json()
    assert s["last_status"] == "sent" and s["last_sent_at"] and s["last_bytes"] == len(base64.b64decode(att[0]["content"]))


def test_only_the_backup_email_has_an_attachment(mail):
    app, fake, admin = mail
    admin.post("/api/admin/users/1/email-link")
    assert "attachments" not in fake.calls[0]["json"]
    enable(admin)
    admin.post("/api/admin/backup-email/send")
    assert "attachments" in fake.calls[1]["json"]


def test_it_cannot_be_sent_without_a_password(mail):
    app, fake, admin = mail
    r = admin.post("/api/admin/backup-email/send")
    assert r.status_code == 409 and r.get_json()["code"] == "no_password" and fake.calls == []


def test_it_cannot_be_sent_without_email_set_up(app):
    plain, _ = make_user(app, "a@example.com", ["admin"])                       # an app with no email set up
    r = plain.post("/api/admin/backup-email/send")
    assert r.status_code == 409 and r.get_json()["code"] == "email_not_configured"
    assert plain.get("/api/admin/backup-email").get_json()["email_configured"] is False


def test_a_refused_send_is_reported_and_remembered(mail):
    app, fake, admin = mail
    enable(admin)
    fake.status, fake.body = 422, {"message": "domain not verified"}
    r = admin.post("/api/admin/backup-email/send")
    assert r.status_code == 502 and "domain not verified" in r.get_json()["error"]
    s = admin.get("/api/admin/backup-email").get_json()
    assert s["last_status"] == "failed" and "domain not verified" in s["last_error"] and s["last_sent_at"] is None
    fake.status, fake.body = 200, {"id": "ok"}
    admin.post("/api/admin/backup-email/send")
    s = admin.get("/api/admin/backup-email").get_json()
    assert s["last_status"] == "sent" and s["last_error"] is None


def test_a_backup_too_big_to_email_says_so(mail, monkeypatch):
    app, fake, admin = mail
    enable(admin)
    monkeypatch.setattr(bes, "MAX_ATTACHMENT_BYTES", 1000)
    r = admin.post("/api/admin/backup-email/send")
    assert r.status_code == 502 and "too big to email" in r.get_json()["error"] and fake.calls == []


def test_the_settings_table_is_internal(mail):
    app, fake, admin = mail
    enable(admin)
    assert admin.get("/api/admin/db/admin_backup_settings").status_code == 404
    assert "admin_backup_settings" not in admin.get("/api/admin/db/tables").get_json()
    backup = json.loads(admin.get("/api/admin/db/backup").data)
    assert "admin_backup_settings" not in backup["tables"]
    assert admin.post("/api/admin/db/restore", json=backup).status_code == 200
    row = app.repos["backup_settings"].get(1)                                    # a restore wipes the old settings (they point at user ids) ...
    assert row["enabled"] == 0 and row["key_hex"] is None and row["next_due_at"] is None
    assert row["last_status"] == "failed" and "switched your emailed backups off" in row["last_error"]   # ... and says it did


# ---- the timer ---------------------------------------------------------------------------------------------------------------

def make_due(app, uid=1, when="2026-12-01 03:00:00"):
    app.repos["backup_settings"].save(uid, next_due_at=when)


def test_a_due_backup_is_sent_once_and_the_next_time_moves_on(mail):
    app, fake, admin = mail
    enable(admin, "daily")
    make_due(app)
    service = app.services["backup_email"]
    assert service.run_due(utc(2026, 12, 2, 3, 5)) == 1
    assert len(fake.calls) == 1 and fake.calls[0]["json"]["to"] == ["admin@example.org"]
    assert app.repos["backup_settings"].get(1)["next_due_at"] == "2026-12-03 03:00:00"
    assert service.run_due(utc(2026, 12, 2, 3, 6)) == 0 and len(fake.calls) == 1        # not due again until tomorrow
    assert service.run_due(utc(2026, 12, 3, 3, 1)) == 1                                 # tomorrow it is


def test_nothing_is_sent_before_it_is_due_or_when_it_is_off(mail):
    app, fake, admin = mail
    enable(admin, "daily")
    service = app.services["backup_email"]
    make_due(app, when="2026-12-05 03:00:00")
    assert service.run_due(utc(2026, 12, 2, 12, 0)) == 0
    make_due(app, when="2026-12-01 03:00:00")
    admin.put("/api/admin/backup-email", json={"enabled": False})
    assert service.run_due(utc(2026, 12, 2, 12, 0)) == 0 and fake.calls == []


def test_a_backup_missed_while_the_app_was_down_is_sent_once_not_once_per_missed_day(mail):
    app, fake, admin = mail
    enable(admin, "daily")
    make_due(app, when="2026-11-01 03:00:00")                                           # a month ago
    assert app.services["backup_email"].run_due(utc(2026, 12, 2, 9, 0)) == 1
    assert len(fake.calls) == 1 and app.repos["backup_settings"].get(1)["next_due_at"] == "2026-12-03 03:00:00"


def test_two_runs_at_the_same_moment_send_one_backup(mail):
    app, fake, admin = mail
    enable(admin, "daily")
    make_due(app)
    service, start, counts = app.services["backup_email"], threading.Barrier(4), []

    def go():
        start.wait()
        counts.append(service.run_due(utc(2026, 12, 2, 3, 5)))

    threads = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert sum(counts) == 1 and len(fake.calls) == 1


def test_a_failed_scheduled_backup_is_recorded_and_tried_again_in_an_hour(mail):
    app, fake, admin = mail
    enable(admin, "daily")
    make_due(app)
    fake.status, fake.body = 422, {"message": "nope"}
    service = app.services["backup_email"]
    assert service.run_due(utc(2026, 12, 2, 3, 5)) == 0                                  # does not raise
    row = app.repos["backup_settings"].get(1)
    assert row["last_status"] == "failed" and "nope" in row["last_error"] and row["next_due_at"] == "2026-12-02 04:05:00"
    fake.status, fake.body = 200, {"id": "ok"}
    assert service.run_due(utc(2026, 12, 2, 4, 6)) == 1                                  # the retry
    assert app.repos["backup_settings"].get(1)["next_due_at"] == "2026-12-03 03:00:00"


def test_someone_who_is_no_longer_an_admin_stops_getting_backups(mail):
    app, fake, admin = mail
    enable(admin, "daily")
    make_due(app)
    app.repos["users"].set_roles(1, ["reviewer"])
    assert app.services["backup_email"].run_due(utc(2026, 12, 2, 3, 5)) == 0 and fake.calls == []
    assert app.repos["backup_settings"].get(1)["enabled"] == 0


def test_the_timer_thread_calls_run_due_and_survives_an_error():
    calls = []

    class Stub:
        def run_due(self):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")

    t = BackupScheduler(Stub(), interval=0.02, initial_delay=0)
    t.start()
    for _ in range(200):
        if len(calls) >= 3:
            break
        threading.Event().wait(0.01)
    t.stop()
    assert len(calls) >= 3                                                              # it kept going after the first error


def test_tests_do_not_start_the_timer(app):
    assert app.scheduler._thread is None


# ---- attachments in the mailer ------------------------------------------------------------------------------------------------

def test_the_mailer_sends_attachments_as_base64_and_only_when_there_are_some(mail):
    app, fake, admin = mail
    mailer = app.services["notifications"].mailer
    mailer.send("a@example.org", "s", "t", "<p>h</p>")
    assert "attachments" not in fake.calls[-1]["json"]
    mailer.send("a@example.org", "s", "t", "<p>h</p>", attachments=[{"filename": "f.bin", "content": b"\x00\x01binary"}])
    assert fake.calls[-1]["json"]["attachments"] == [{"filename": "f.bin", "content": base64.b64encode(b"\x00\x01binary").decode()}]


def test_the_dev_mailer_logs_the_attachment_instead_of_sending_it(caplog):
    from server.services.mailer import ConsoleMailer
    with caplog.at_level("INFO"):
        ConsoleMailer().send("a@example.org", "s", "t", "h", attachments=[{"filename": "f.html", "content": b"12345"}])
    assert "[attachment f.html, 5 bytes]" in caplog.text
