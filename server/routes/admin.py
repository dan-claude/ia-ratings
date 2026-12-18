import json
import re
import sqlite3
from datetime import datetime, timezone
from flask import Blueprint, jsonify, current_app, Response, session, request

from ..auth_session import current_user_id
from ..db import SCHEMA_VERSION
from ..repositories.user_repo import ROLE_COLUMNS
from ..services.distribution_service import DistributionError
from ..services.ranking_service import PoolError
from ..services import import_service, restore_report
from ..services.email_link_service import EmailNotConfigured, EmailThrottled
from ..services.login_link_service import to_iso
from ..services.backup_email_service import BackupError
from ..services.backup_service import BACKUP_FORMAT_VERSION, HIDDEN_TABLES, build_backup, list_tables
from ..services.mailer import MailError
from .auth import dev_url

admin_bp = Blueprint("admin", __name__)

# ---------------------------------------------------------------------------
# Auth helper
# ---------------------------------------------------------------------------

def _require_admin_user():
    uid = current_user_id()
    if not uid:
        return False, (jsonify({"error": "Not logged in"}), 401)
    users = current_app.repos["users"]
    row = users.get_by_id(uid)
    if not row:
        return False, (jsonify({"error": "Not logged in"}), 401)
    if not ("is_admin" in row.keys() and bool(row["is_admin"])):
        return False, (jsonify({"error": "Forbidden"}), 403)
    return True, None

# ---------------------------------------------------------------------------
# DB inspection routes  (mirrors tools/print_db.py)
# ---------------------------------------------------------------------------

def _db_conn():
    """Return a raw sqlite3 connection to the app database."""
    import sqlite3
    conn = sqlite3.connect(current_app.config["DB_PATH"])
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn

# Internal tables that must never be dumped, browsed or backed up: see services/backup_service.py.
_HIDDEN_TABLES = HIDDEN_TABLES
_list_tables = list_tables

@admin_bp.get("/api/admin/db/tables")
def db_tables():
    """List all tables with row counts."""
    ok, err = _require_admin_user()
    if err:
        return err
    conn = _db_conn()
    try:
        tables = _list_tables(conn)
        result = {}
        for t in tables:
            row = conn.execute(f"SELECT COUNT(1) AS n FROM {t}").fetchone()
            result[t] = int(row["n"]) if row else 0
        return jsonify(result)
    finally:
        conn.close()

@admin_bp.get("/api/admin/db/schema")
def db_schema():
    """Return CREATE TABLE statements for all user tables."""
    ok, err = _require_admin_user()
    if err:
        return err
    conn = _db_conn()
    try:
        tables = _list_tables(conn)
        schema = {}
        for t in tables:
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)
            ).fetchone()
            schema[t] = row["sql"] if row else None
        return jsonify(schema)
    finally:
        conn.close()

_ORDER_BY_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*(\s+(ASC|DESC))?$", re.IGNORECASE)


@admin_bp.get("/api/admin/db/<table>")
def db_table(table: str):
    """
    Dump rows from any table.  Query params:
      order_by  — column name with optional ASC/DESC (e.g. "id DESC")
      limit     — integer row limit
      offset    — integer row offset

    Note: freeform WHERE is intentionally not supported to prevent SQL injection.
    Use the purpose-built endpoints (e.g. /api/admin/users) for filtered views.
    """
    ok, err = _require_admin_user()
    if err:
        return err
    conn = _db_conn()
    try:
        allowed = set(_list_tables(conn))
        if table not in allowed:
            return jsonify({"error": f"Unknown table: {table}"}), 404

        order_by = request.args.get("order_by", "").strip()
        limit    = request.args.get("limit", type=int)
        offset   = request.args.get("offset", type=int)

        # H1: Validate order_by to only allow a column name + optional ASC/DESC.
        if order_by and not _ORDER_BY_RE.match(order_by):
            return jsonify({"error": "order_by must be a column name with optional ASC/DESC"}), 400

        # For the films table, include a per-film rating count.
        # L5: For the users table, exclude the password_hash column.
        if table == "films":
            base = (
                "SELECT *, "
                "(SELECT COUNT(*) FROM ratings WHERE film_id = films.id) AS rating_count "
                "FROM films"
            )
        elif table == "users":
            base = "SELECT id, email, is_admin, is_reviewer, is_judge, created_at FROM users"
        else:
            base = f"SELECT * FROM {table}"

        sql = base
        params: list = []
        if order_by:
            sql += f" ORDER BY {order_by}"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        if offset is not None:
            sql += " OFFSET ?"
            params.append(offset)

        rows = conn.execute(sql, params).fetchall()
        return jsonify([{k: r[k] for k in r.keys()} for r in rows])
    finally:
        conn.close()

# ---------------------------------------------------------------------------
# User admin actions  (roles are changed with PUT .../roles; --make-admin / --revoke-admin in the CLI)
# ---------------------------------------------------------------------------

@admin_bp.get("/api/admin/users")
def list_users():
    """Every user with their roles and the state of their sign-in link (none / active / expired)."""
    ok, err = _require_admin_user()
    if err:
        return err
    users = current_app.services["links"].list_users()
    emailed = current_app.repos["email_tokens"].latest_states()
    sent = current_app.services["notifications"].by_user()
    for u in users:
        e = emailed.get(u["id"])
        u["email_link"] = None if not e else {"state": e["state"], "sent_at": to_iso(e["sent_at"])}
        u["emails"] = sent.get(u["id"], [])          # the automatic emails (films ready, ...) and how each went
    return jsonify(users)


@admin_bp.post("/api/admin/users")
def invite_user():
    """Add a person: create their account (with roles). **By default nothing else happens**: no link and no
    email (reviewers are emailed when the films are handed out, judges when the pool is confirmed).
    Two opt-ins: `"show_link": true` returns a personal reusable sign-in link once (only its hash is stored)
    for the admin to pass on (`expires_at` sets how long it works); `"send_email": true` emails the person a
    one-time link instead. The account exists either way: if the email can't be sent the response says
    so (`email.sent` false, with the reason) and "Email link" can be tried again."""
    ok, err = _require_admin_user()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    roles = data.get("roles", [])
    if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
        return jsonify({"error": "roles must be a list of role names"}), 400
    unknown = [r for r in roles if r not in ROLE_COLUMNS]
    if unknown:
        return jsonify({"error": f"Unknown role: {unknown[0]}"}), 400
    email = data.get("email")
    if not isinstance(email, str):
        return jsonify({"error": "email is required"}), 400
    send_email = data.get("send_email", False)
    if not isinstance(send_email, bool):
        return jsonify({"error": "send_email must be true or false"}), 400
    show_link = data.get("show_link", False)
    if not isinstance(show_link, bool):
        return jsonify({"error": "show_link must be true or false"}), 400
    emails = current_app.services["email_links"]
    if send_email:
        try:
            emails.ensure_ready(dev_url())    # refuse before creating anyone if sending can't work
        except EmailNotConfigured as exc:
            return jsonify({"error": str(exc), "code": "email_not_configured"}), 409
    try:
        res = current_app.services["links"].invite(
            email, list(dict.fromkeys(roles)), data.get("expires_at"), issue_link=show_link)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except KeyError as exc:
        return jsonify({"error": exc.args[0]}), 409
    current_app.logger.info("admin.invite user_id=%s invited=%s emailed=%s link=%s", session.get("user_id"), res["user_id"], send_email, show_link)
    body = {"ok": True, "user": {"id": res["user_id"], "email": res["email"], "roles": res["roles"]}, "link": res["link"]}
    if send_email:
        body["email"] = {k: v for k, v in _send_link(res["user_id"], "invite").items() if k != "status"}
    return jsonify(body), 201


def _send_link(user_id: int, kind: str) -> dict:
    """Email a one-time link and describe the outcome: {"sent": true, ...} or {"sent": false, "error"}
    (plus "status", the HTTP status a route should use for it)."""
    try:
        res = current_app.services["email_links"].send_link(user_id, kind, dev_url())
    except (EmailNotConfigured, EmailThrottled, MailError) as exc:
        current_app.logger.info("admin.email_link.not_sent user_id=%s target=%s", session.get("user_id"), user_id)
        status = 409 if isinstance(exc, EmailNotConfigured) else 429 if isinstance(exc, EmailThrottled) else 502
        return {"sent": False, "error": str(exc), "status": status}
    current_app.logger.info("admin.email_link.sent user_id=%s target=%s", session.get("user_id"), user_id)
    return {"sent": True, **res}


@admin_bp.post("/api/admin/users/<int:user_id>/email-link")
def email_link(user_id: int):
    """Email the person a fresh one-time link (valid 7 days, works once). Doesn't touch their
    existing link or logins. 404 no such user, 409 email not set up, 429 too soon, 502 not sent."""
    ok, err = _require_admin_user()
    if err:
        return err
    if not current_app.repos["users"].get_by_id(user_id):
        return jsonify({"error": "User not found"}), 404
    res = _send_link(user_id, "link")
    if res["sent"]:
        return jsonify({"ok": True, "user_id": user_id, **res})
    return jsonify({"error": res["error"]}), res["status"]


@admin_bp.get("/api/admin/notifications")
def notifications_status():
    """The automatic emails and how each went: per kind, how many are waiting / sent / failed and, per
    person, the status with Resend's reason for a failure. `configured` says whether sending can work."""
    ok, err = _require_admin_user()
    if err:
        return err
    return jsonify({"configured": current_app.services["email_links"].status(dev_url())["configured"],
                    "kinds": current_app.services["notifications"].status()})


@admin_bp.post("/api/admin/notifications/<kind>/send")
def notifications_send(kind: str):
    """Send, or send again, the automatic emails of one kind: `{"only": "unsent" | "failed" | "all",
    "user_ids"?: [..]}` (default "unsent": everyone who has none yet). They are queued and sent in the
    background; the status route shows progress. 409 if email isn't set up."""
    ok, err = _require_admin_user()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    try:
        queued = current_app.services["notifications"].queue(
            kind, data.get("only", "unsent"), data.get("user_ids"), dev_url())
    except EmailNotConfigured as exc:
        return jsonify({"error": str(exc), "code": "email_not_configured"}), 409
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    current_app.logger.info("admin.notifications.send user_id=%s kind=%s only=%s queued=%s",
                            session.get("user_id"), kind, data.get("only", "unsent"), queued)
    return jsonify({"ok": True, "kind": kind, "queued": queued})


@admin_bp.get("/api/admin/backup-email")
def backup_email_get():
    """The calling admin's own emailed-backup settings (never the password or the key it makes)."""
    ok, err = _require_admin_user()
    if err:
        return err
    return jsonify(current_app.services["backup_email"].get(current_user_id()))


@admin_bp.put("/api/admin/backup-email")
def backup_email_put():
    """Change the calling admin's emailed-backup settings: `{"enabled": bool, "frequency": "daily"|"weekly",
    "password": "..."}`, each optional. Turning it on needs a password (this request or an earlier one). The password
    is never stored, only a key derived from it. 400 bad value, 409 `no_password`."""
    ok, err = _require_admin_user()
    if err:
        return err
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400
    try:
        result = current_app.services["backup_email"].save(
            current_user_id(), data.get("enabled"), data.get("frequency"), data.get("password"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except BackupError as exc:
        return jsonify({"error": str(exc), "code": exc.code}), 409
    current_app.logger.info("admin.backup_email.saved user_id=%s enabled=%s frequency=%s password_changed=%s",
                            session.get("user_id"), result["enabled"], result["frequency"], "password" in data)
    return jsonify(result)


@admin_bp.post("/api/admin/backup-email/send")
def backup_email_send():
    """Email the calling admin a backup now (the encrypted file is attached). 409 `email_not_configured` /
    `no_password`, 502 if Resend refuses or can't be reached."""
    ok, err = _require_admin_user()
    if err:
        return err
    try:
        result = current_app.services["backup_email"].send_now(current_user_id())
    except BackupError as exc:
        return jsonify({"error": str(exc), "code": exc.code}), 409
    except MailError as exc:
        return jsonify({"error": str(exc)}), 502
    current_app.logger.info("admin.backup_email.sent_now user_id=%s", session.get("user_id"))
    return jsonify({"ok": True, **result, "settings": current_app.services["backup_email"].get(current_user_id())})


@admin_bp.get("/api/admin/settings")
def settings_get():
    """The site-wide settings (`finalist_count`, ...) with their current values."""
    ok, err = _require_admin_user()
    if err:
        return err
    return jsonify(current_app.services["settings"].get())


@admin_bp.put("/api/admin/settings")
def settings_put():
    """Change settings: `{"finalist_count": 20}`, each optional. 400 for an unknown setting or a bad value."""
    ok, err = _require_admin_user()
    if err:
        return err
    try:
        result = current_app.services["settings"].update(request.get_json(silent=True))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    current_app.logger.info("admin.settings.saved user_id=%s settings=%s", session.get("user_id"), result)
    return jsonify(result)


@admin_bp.get("/api/admin/email")
def email_status():
    """Whether emailing works here (no secrets): configured, the sender address, what is missing."""
    ok, err = _require_admin_user()
    if err:
        return err
    return jsonify(current_app.services["email_links"].status(dev_url()))


@admin_bp.post("/api/admin/email/test")
def email_test():
    """Send a test message (no link) to the admin's own address, to check the Resend setup."""
    ok, err = _require_admin_user()
    if err:
        return err
    me = current_app.repos["users"].get_by_id(current_user_id())
    try:
        res = current_app.services["email_links"].send_test(me["email"])
    except EmailNotConfigured as exc:
        return jsonify({"error": str(exc), "code": "email_not_configured"}), 409
    except MailError as exc:
        return jsonify({"error": str(exc)}), 502
    return jsonify({"ok": True, **res})


@admin_bp.post("/api/admin/users/<int:user_id>/login-link")
def new_login_link(user_id: int):
    """A new sign-in link for a user. The old link stops working and the person is logged out
    everywhere (except the admin's own current login, when it is their own link)."""
    ok, err = _require_admin_user()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    try:
        link = current_app.services["links"].reissue(user_id, data.get("expires_at"), _own_sid(user_id))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    current_app.logger.info("admin.login_link.issued user_id=%s target=%s", session.get("user_id"), user_id)
    return jsonify({"ok": True, "user_id": user_id, "link": link}), 201


@admin_bp.put("/api/admin/users/<int:user_id>/login-link")
def change_login_link_expiry(user_id: int):
    """Change the expiry of the user's active link."""
    ok, err = _require_admin_user()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    try:
        expires_at = current_app.services["links"].change_expiry(user_id, data.get("expires_at"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    return jsonify({"ok": True, "user_id": user_id, "expires_at": expires_at})


@admin_bp.delete("/api/admin/users/<int:user_id>/login-link")
def cancel_login_link(user_id: int):
    """Cancel the user's link and end their current logins."""
    ok, err = _require_admin_user()
    if err:
        return err
    try:
        current_app.services["links"].cancel(user_id, _own_sid(user_id))
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    current_app.logger.info("admin.login_link.cancelled user_id=%s target=%s", session.get("user_id"), user_id)
    return jsonify({"ok": True, "user_id": user_id})


def _own_sid(target_user_id: int):
    """The admin's own session id when they act on themselves (so they aren't logged out of the panel)."""
    return session.get("sid") if current_user_id() == target_user_id else None


@admin_bp.put("/api/admin/users/<int:user_id>/roles")
def set_roles(user_id: int):
    """Set a user's roles to exactly the given list (checkboxes in the admin UI)."""
    ok, err = _require_admin_user()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    roles = data.get("roles")
    if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
        return jsonify({"error": "roles must be a list of role names"}), 400
    users = current_app.repos["users"]
    unknown = [r for r in roles if r not in ROLE_COLUMNS]
    if unknown:
        return jsonify({"error": f"Unknown role: {unknown[0]}"}), 400
    row = users.get_by_id(user_id)
    if not row:
        return jsonify({"error": f"User not found: {user_id}"}), 404
    # Don't let admins lock themselves out of the admin panel.
    if user_id == current_user_id() and "admin" not in roles:
        return jsonify({"error": "You can't remove your own admin role"}), 400
    users.set_roles(user_id, roles)
    return jsonify({"ok": True, "user_id": user_id, "roles": users.roles_of(users.get_by_id(user_id))})

# ---------------------------------------------------------------------------
# Backup / restore
# ---------------------------------------------------------------------------

# Tables in dependency order for restore (parents before children).
# (schema_migrations is not restored: the schema version belongs to the running code.)
_RESTORE_ORDER = [
    "users",
    "films",
    "assignments",
    "ratings",
    "rating_scores",
    "settings",
]

# Tables that point at users and/or films: restoring either of those without also
# restoring these would leave rows attached to the wrong people or films.
_DEPENDENT_TABLES = ("assignments", "ratings", "rating_scores")



@admin_bp.get("/api/admin/db/backup")
def db_backup():
    """Export the entire database as a versioned JSON file."""
    ok, err = _require_admin_user()
    if err:
        return err
    backup = build_backup(current_app.db)
    filename = f"ia_ratings_backup_{backup['exported_at'].replace(':', '-')}.json"
    return Response(
        json.dumps(backup, indent=2, ensure_ascii=False),
        mimetype="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@admin_bp.post("/api/admin/db/restore")
def db_restore():
    """
    Restore the database from a backup JSON produced by /api/admin/db/backup.
    DESTRUCTIVE: all existing rows in every restored table are replaced.

    Besides restoring, it works out what changed for each person (`report` in the response: who lost ratings,
    whose scores went back, who no longer has an account, the judges' pool) and, unless `?email=false`, emails
    everyone with a role a fresh sign-in link and the part of that which concerns them.
    """
    ok, err = _require_admin_user()
    if err:
        return err
    wants_email = request.args.get("email", "true").strip().lower() not in ("0", "false", "no", "off")

    backup = request.get_json(silent=True)
    if not isinstance(backup, dict) or not backup:
        return jsonify({"error": "Request body must be a JSON object"}), 400
    if backup.get("app") != "ia_ratings":
        return jsonify({"error": "Invalid backup: unexpected app identifier"}), 400
    if backup.get("format_version") == 1:
        return jsonify({"error": "This backup was made by the old version of the app (format 1) and can't be "
                                 "restored into the new one, which stores its data differently. "
                                 "Start fresh instead: import the spreadsheet and invite people again."}), 400
    if backup.get("format_version") != BACKUP_FORMAT_VERSION:
        return jsonify({"error": f"Unsupported format_version: {backup.get('format_version')}"}), 400

    if not isinstance(backup.get("schema_version"), int) or not 1 <= backup["schema_version"] <= SCHEMA_VERSION:
        return jsonify({"error": f"Unsupported schema_version: {backup.get('schema_version')}"}), 400

    tables_data = backup.get("tables")
    if not isinstance(tables_data, dict):
        return jsonify({"error": "Invalid backup: 'tables' must be an object"}), 400
    for table in _RESTORE_ORDER:
        rows = tables_data.get(table)
        if rows is not None and (not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows)):
            return jsonify({"error": f"Invalid backup: table '{table}' must be a list of row objects"}), 400

    # A restore replaces the users table, so ids can end up belonging to different people.
    # Every login session is therefore revoked; the admin doing the restore keeps theirs
    # only if their account (same id and email) is still there afterwards.
    keep_sid = session.get("sid")
    keep_uid = current_user_id()
    keep_row = current_app.repos["users"].get_by_id(keep_uid) if keep_uid else None
    keep_email = keep_row["email"] if keep_row else None

    conn = _db_conn()
    try:
        try:
            before = restore_report.read_state(conn)      # what people have right now, to compare with afterwards
        except Exception:
            current_app.logger.exception("admin.restore.snapshot_failed")
            before = None
        conn.execute("PRAGMA foreign_keys = OFF")
        restored = {}
        try:
            with conn:  # single atomic transaction — rolls back on any exception
                conn.execute("DELETE FROM user_sessions")
                conn.execute("DELETE FROM login_links")  # they point at user ids, which the restore replaces
                conn.execute("DELETE FROM email_login_tokens")
                conn.execute("DELETE FROM notifications")          # they point at user ids too
                conn.execute("DELETE FROM admin_backup_settings")  # and so do the emailed-backup settings
                # A backup that replaces users or films but lacks a dependent table would leave
                # that table's rows attached to the wrong people or films.
                if tables_data.get("films") is not None or tables_data.get("users") is not None:
                    for dep in _DEPENDENT_TABLES:
                        if tables_data.get(dep) is None:
                            conn.execute(f"DELETE FROM {dep}")
                for table in _RESTORE_ORDER:
                    rows = tables_data.get(table)
                    if rows is None:
                        continue  # table not in backup — leave as-is
                    conn.execute(f"DELETE FROM {table}")
                    if not rows:
                        restored[table] = 0
                        continue
                    # M2: Validate column names against the real schema before use.
                    actual_cols = {
                        r["name"]
                        for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
                    }
                    given_cols = set(rows[0].keys())
                    unknown = given_cols - actual_cols
                    if unknown:
                        raise ValueError(
                            f"Backup contains unknown columns for table '{table}': {sorted(unknown)}"
                        )
                    cols = [c for c in rows[0].keys() if c in actual_cols]
                    placeholders = ", ".join("?" * len(cols))
                    col_names = ", ".join(f'"{c}"' for c in cols)
                    for r in rows:
                        conn.execute(
                            f"INSERT INTO {table} ({col_names}) VALUES ({placeholders})",
                            [r.get(c) for c in cols],
                        )
                    # Keep SQLite AUTOINCREMENT sequences consistent.
                    ids = [r["id"] for r in rows if r.get("id") is not None]
                    if ids:
                        conn.execute(
                            "INSERT OR REPLACE INTO sqlite_sequence (name, seq) VALUES (?, ?)",
                            (table, max(ids)),
                        )
                    restored[table] = len(rows)
                if backup["schema_version"] < 3 and tables_data.get("ratings"):
                    # Backups made before schema version 3 have no `round` on ratings: each rating takes
                    # the round of the assignment it was made under (the same fill-in the migration does).
                    conn.execute(
                        "UPDATE ratings SET updated_at = created_at, round = COALESCE("
                        "(SELECT a.round FROM assignments a WHERE a.user_id = ratings.user_id "
                        "AND a.film_id = ratings.film_id), 'reviewers')"
                    )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except (TypeError, sqlite3.Error) as exc:
            # Rows that don't fit the schema (wrong types, a failed CHECK, ...): nothing was changed.
            return jsonify({"error": f"Invalid backup: its data does not fit the database ({exc}). Nothing was changed."}), 400
        finally:
            conn.execute("PRAGMA foreign_keys = ON")

        sessions = current_app.repos["sessions"]
        kept_email = None
        if keep_sid and keep_uid and keep_email:
            after = current_app.repos["users"].get_by_id(keep_uid)
            if after and after["email"] == keep_email:
                sessions.create(keep_uid, sid=keep_sid)
                kept_email = keep_email
        report, emails, report_error = None, {"skipped": "not_requested"}, None
        if before is None:
            report_error = "The report of what changed could not be made."
        else:
            try:
                report, emails = _after_restore(conn, before, backup.get("exported_at"), kept_email, wants_email)
            except Exception:
                # The restore itself is done and committed; only the report and the emails are missing.
                current_app.logger.exception("admin.restore.report_failed")
                report_error = "The restore worked, but the report of what changed could not be made."
        current_app.logger.warning("admin.restore user_id=%s exported_at=%s emails=%s", keep_uid, backup.get("exported_at"), emails)
        return jsonify({
            "ok": True,
            "exported_at": backup.get("exported_at"),
            "schema_version": backup.get("schema_version"),
            "restored": restored,
            "report": report,
            "report_error": report_error,
            "emails": emails,
        })
    finally:
        conn.close()


def _after_restore(conn, before: dict, exported_at, kept_email, wants_email: bool):
    """Everything that follows a committed restore: compare with what was there before, put back the record of
    automatic emails that still holds, mark the admins whose emailed backups it switched off, and queue the email
    to each person. Returns (report, emails)."""
    after = restore_report.read_state(conn)
    report, notify = restore_report.compare(before, after, exported_at, kept_email)
    notifications = current_app.services["notifications"]
    kept = restore_report.sent_to_keep(before, after, notifications.still_true)
    report["notifications_kept"] = notifications.rebuild_after_restore(kept)
    for email in report["backup_off"]:
        current_app.repos["backup_settings"].mark_switched_off(after["users"][email]["id"], restore_report.BACKUP_OFF_REASON)
    emails: dict = {"skipped": "not_requested"}
    if wants_email:
        try:
            queued = notifications.queue_restored({after["users"][e]["id"]: n for e, n in notify.items()}, dev_url())
            emails = {"queued": queued}
        except EmailNotConfigured as exc:
            emails = {"skipped": "not_configured", "message": str(exc)}
    report["emails"] = emails
    return report, emails


# ---------------------------------------------------------------------------
# Handing films out to reviewers, and progress
# ---------------------------------------------------------------------------

@admin_bp.get("/api/admin/progress")
def progress():
    """How far reviewing has got: overall counter, one row per person, one row per film."""
    ok, err = _require_admin_user()
    if err:
        return err
    return jsonify(current_app.services["distribution"].progress())


# Everything that announces something the distribution made: forgotten when the distribution is reset.
_ALL_NOTIFICATIONS = ("reviewers_ready", "all_reviewed", "judges_ready", "judges_done")


@admin_bp.post("/api/admin/distribute")
def distribute():
    """Give every film to two different reviewers, chosen at random. Runs once (409 if films
    have already been handed out; reset first). It sends nothing: the reviewers' "films are ready" emails are
    sent separately (`POST /api/admin/notifications/reviewers_ready/send`)."""
    ok, err = _require_admin_user()
    if err:
        return err
    try:
        result = current_app.services["distribution"].distribute()
    except DistributionError as exc:
        return jsonify({"error": str(exc), "code": exc.code}), 409
    current_app.logger.warning("admin.distribute user_id=%s result=%s", session.get("user_id"), result)
    return jsonify({"ok": True, **result})


@admin_bp.post("/api/admin/distribute/reset")
def distribute_reset():
    """**Destructive.** Delete every assignment and every rating, and clear the judges' pool, so
    the films can be handed out again. Body `{"confirm": "RESET"}`."""
    ok, err = _require_admin_user()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    if data.get("confirm") != "RESET":
        return jsonify({"error": 'Send {"confirm": "RESET"} to reset the distribution'}), 400
    deleted = current_app.services["distribution"].reset()
    current_app.services["notifications"].reset(_ALL_NOTIFICATIONS)
    current_app.logger.warning("admin.distribute.reset user_id=%s deleted=%s", session.get("user_id"), deleted)
    return jsonify({"ok": True, "deleted": deleted})


@admin_bp.post("/api/admin/assignments")
def assign_film():
    """Hand one film to one reviewer or judge by hand: `{"user_id": 3, "identifier": "film-a"}`."""
    ok, err = _require_admin_user()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    user_id, identifier = data.get("user_id"), data.get("identifier")
    if isinstance(user_id, bool) or not isinstance(user_id, int) or not isinstance(identifier, str):
        return jsonify({"error": "user_id (number) and identifier (text) are required"}), 400
    try:
        added = current_app.services["distribution"].assign(user_id, identifier)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    return jsonify({"ok": True, "added": added}), 201 if added else 200


@admin_bp.delete("/api/admin/assignments/<int:user_id>/<identifier>")
def unassign_film(user_id: int, identifier: str):
    """Take a film off a person's list (not once they have rated it: ratings are final). A person who
    holds the film in both rounds needs `?round=reviewers|judges` to say which."""
    ok, err = _require_admin_user()
    if err:
        return err
    try:
        outcome = current_app.services["distribution"].unassign(user_id, identifier, request.args.get("round"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    if outcome == "ambiguous":
        return jsonify({"error": "That person holds this film in both rounds: add ?round=reviewers or ?round=judges"}), 400
    if outcome == "missing":
        return jsonify({"error": "That film is not assigned to that person"}), 404
    if outcome == "rated":
        return jsonify({"error": "They have already rated this film, so it can't be taken away"}), 409
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Rankings and the judges' pool
# ---------------------------------------------------------------------------

def _pool_error(exc: PoolError):
    return jsonify({"error": str(exc), "code": exc.code, **exc.extra}), 409


@admin_bp.get("/api/admin/rankings")
def rankings():
    """Every film with its reviewers' average score (highest first) and all its details."""
    ok, err = _require_admin_user()
    if err:
        return err
    films = [{k: v for k, v in r.items() if k != "id"} for r in current_app.services["ranking"].rankings()]
    return jsonify({"films": films, "overall": current_app.services["distribution"].progress()["overall"]})


@admin_bp.get("/api/admin/rankings.csv")
def rankings_csv():
    ok, err = _require_admin_user()
    if err:
        return err
    return Response(
        current_app.services["ranking"].rankings_csv(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="rankings.csv"'},
    )


@admin_bp.get("/api/admin/judges-pool")
def judges_pool():
    """The current judges' pool (ranked, with averages) and each judge's progress on it."""
    ok, err = _require_admin_user()
    if err:
        return err
    status = current_app.services["ranking"].pool_status()
    status["films"] = [{k: v for k, v in r.items() if k != "id"} for r in status["films"]]
    return jsonify(status)


@admin_bp.get("/api/admin/judges-pool/results")
def judges_pool_results():
    """The pool films ranked by the judges' own average score (ratings submitted so far), with the
    reviewers' average beside it. Admin only; judges never see this. 409 `no_pool` before the pool is set."""
    ok, err = _require_admin_user()
    if err:
        return err
    try:
        data = current_app.services["ranking"].judge_rankings()
    except PoolError as exc:
        return _pool_error(exc)
    data["films"] = [{k: v for k, v in r.items() if k != "id"} for r in data["films"]]
    return jsonify(data)


@admin_bp.get("/api/admin/judges-pool/results.csv")
def judges_pool_results_csv():
    ok, err = _require_admin_user()
    if err:
        return err
    try:
        text = current_app.services["ranking"].judge_rankings_csv()
    except PoolError as exc:
        return _pool_error(exc)
    return Response(text, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="judges_results.csv"'})


@admin_bp.get("/api/admin/judges-pool/preview")
def judges_pool_preview():
    """The ranked list a pool of `count` films (default 20) would be, with the tie check.
    Changes nothing. 409 `reviews_missing` until every film has both of its reviews."""
    ok, err = _require_admin_user()
    if err:
        return err
    raw = request.args.get("count")
    try:
        count = None if raw is None else int(raw)
        preview = current_app.services["ranking"].preview(count)
    except PoolError as exc:
        return _pool_error(exc)
    except ValueError:
        return jsonify({"error": "count must be a whole number between 1 and the number of films"}), 400
    preview["films"] = [{k: v for k, v in r.items() if k != "id"} for r in preview["films"]]
    return jsonify(preview)


@admin_bp.post("/api/admin/judges-pool")
def confirm_judges_pool():
    """Confirm the finalists: the top `count` films, less any in `remove` and plus any in `add` (identifiers).
    Same checks as the preview, plus: no tie at the cut-off, and no finalists yet. It closes the reviewing round
    but gives the films to no judge and sends no email (`.../assign` and the notifications routes do those)."""
    ok, err = _require_admin_user()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    try:
        result = current_app.services["ranking"].confirm(data.get("count"), data.get("add"), data.get("remove"))
    except PoolError as exc:
        return _pool_error(exc)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    current_app.logger.warning("admin.judges_pool.confirmed user_id=%s result=%s", session.get("user_id"), result)
    return jsonify({"ok": True, **result}), 201


@admin_bp.patch("/api/admin/judges-pool")
def edit_judges_pool():
    """Add films to the confirmed finalists by hand and/or take films out: `{"add": [identifiers], "remove": [identifiers]}`,
    each optional. Only until the finalists are given to the judges (409 `finalists_given`); 409 `no_pool` when there
    are none. 400 for a bad list, an unknown film, removing a film that isn't a finalist or removing them all."""
    ok, err = _require_admin_user()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    try:
        result = current_app.services["ranking"].edit_finalists(data.get("add"), data.get("remove"))
    except PoolError as exc:
        return _pool_error(exc)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    current_app.logger.warning("admin.judges_pool.edited user_id=%s result=%s", session.get("user_id"), result)
    return jsonify({"ok": True, **result})


@admin_bp.post("/api/admin/judges-pool/assign")
def assign_judges_pool():
    """Give every finalist to every judge (idempotent: run it again for judges added later). Sends nothing:
    the judges' email is sent separately (`POST /api/admin/notifications/judges_ready/send`)."""
    ok, err = _require_admin_user()
    if err:
        return err
    try:
        result = current_app.services["ranking"].assign_pool()
    except PoolError as exc:
        return _pool_error(exc)
    return jsonify({"ok": True, **result})


@admin_bp.delete("/api/admin/judges-pool")
def clear_judges_pool():
    """Clear the pool and the judges' unrated pool assignments so it can be chosen again.
    409 `judges_have_rated` once a judge has rated a pool film."""
    ok, err = _require_admin_user()
    if err:
        return err
    try:
        result = current_app.services["ranking"].clear_pool()
    except PoolError as exc:
        return _pool_error(exc)
    current_app.services["notifications"].reset(("judges_ready", "judges_done"))
    current_app.logger.warning("admin.judges_pool.cleared user_id=%s", session.get("user_id"))
    return jsonify({"ok": True, **result})


# ---------------------------------------------------------------------------
# Films: background jobs, emptying the database, spreadsheet import
# ---------------------------------------------------------------------------

def _job_status_payload() -> dict:
    payload = current_app.services["jobs"].status()
    payload["film_count"] = current_app.repos["films"].count()
    payload["lengths_known"] = current_app.repos["films"].count_with_length()
    return payload


@admin_bp.get("/api/admin/jobs/status")
def job_status():
    """Progress of the background job (currently only the title lookup after an import)."""
    ok, err = _require_admin_user()
    if err:
        return err
    return jsonify(_job_status_payload())


@admin_bp.post("/api/admin/films/lengths")
def look_up_lengths():
    """Look up the running time of every film that has none, from archive.org, in the background (the status is
    on `GET /api/admin/jobs/status`, `kind: "lengths"`). 409 while another background job runs."""
    ok, err = _require_admin_user()
    if err:
        return err
    result = current_app.services["import"].start_length_lookup()
    if result["films"] and not result["started"]:
        return jsonify({"error": "Wait for the running background job to finish first"}), 409
    return jsonify({"ok": True, **result})


@admin_bp.post("/api/admin/db/empty")
def empty_db():
    """Delete all films, assignments and ratings (users are kept).

    DESTRUCTIVE. The body must be {"confirm": "EMPTY"} so a stray request can't
    wipe the data. Refused while a background job is running.
    """
    ok, err = _require_admin_user()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    if data.get("confirm") != "EMPTY":
        return jsonify({"error": 'Send {"confirm": "EMPTY"} to empty the database'}), 400
    if current_app.services["jobs"].is_running():
        return jsonify({"error": "Wait for the running background job to finish first"}), 409
    deleted = current_app.repos["films"].delete_all_with_ratings()
    current_app.services["notifications"].reset(_ALL_NOTIFICATIONS)
    current_app.logger.warning("admin.db.emptied user_id=%s deleted=%s", session.get("user_id"), deleted)
    return jsonify({"ok": True, "deleted": deleted})


# ---------------------------------------------------------------------------
# Populate films from a spreadsheet (CSV)
# ---------------------------------------------------------------------------

def _parse_import_request(data: dict):
    """Return (headers, rows, mapping) from an import request body, or raise ValueError."""
    headers, rows = import_service.parse_csv(data.get("csv_text") or "")
    mapping = import_service.validate_mapping(data.get("mapping"), len(headers))
    return headers, rows, mapping


@admin_bp.post("/api/admin/import/preview")
def import_preview():
    """Read a CSV and suggest a column mapping. Saves nothing."""
    ok, err = _require_admin_user()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    try:
        headers, rows = import_service.parse_csv(data.get("csv_text") or "")
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({
        "headers": headers,
        "row_count": len(rows),
        "sample_rows": [[c[:200] for c in cells] for _, cells in rows[:5]],
        "suggested_mapping": import_service.suggest_mapping(headers, rows),
    })


@admin_bp.post("/api/admin/import")
def import_films():
    """Import films from a CSV using a column mapping; `dry_run` only reports what would happen."""
    ok, err = _require_admin_user()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    dry_run = bool(data.get("dry_run"))
    on_existing = data.get("on_existing")
    if not dry_run:
        if on_existing not in ("skip", "update"):
            return jsonify({"error": 'on_existing must be "skip" or "update"'}), 400
        if current_app.services["jobs"].is_running():
            return jsonify({"error": "Wait for the running background job to finish first"}), 409
    try:
        headers, rows, mapping = _parse_import_request(data)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    importer = current_app.services["import"]
    items = importer.build_plan(headers, rows, mapping)
    summary = importer.summarize(items)
    skipped = importer.skipped_rows(items)
    if dry_run:
        return jsonify({"ok": True, "dry_run": True, "summary": summary, "skipped": skipped, "samples": importer.samples(items)})
    if summary["new"] + summary["existing"] == 0:
        return jsonify({"error": "No rows with an archive.org link to import", "summary": summary, "skipped": skipped}), 400
    result = importer.run(items, on_existing, bool(data.get("lookup_titles")))
    current_app.logger.info("admin.import user_id=%s result=%s", session.get("user_id"), result)
    return jsonify({"ok": True, "result": result, "summary": summary, "skipped": skipped})


# ---------------------------------------------------------------------------
# Results: the films and every rating as tables, each with a CSV of what is shown
# ---------------------------------------------------------------------------

def _csv_response(text: str, filename: str):
    return Response(text, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _int_arg(name: str, default=None):
    raw = request.args.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number")


def _ratings_args(paged: bool) -> dict:
    """The filters of the ratings table from the query string (ValueError if one is bad)."""
    args = {
        "person": _int_arg("person"),
        "round": request.args.get("round") or None,
        "q": request.args.get("q", ""),
        "has_comment": request.args.get("has_comment", "").lower() in ("1", "true", "yes"),
        "sort": request.args.get("sort", "updated"),
        "direction": request.args.get("dir", "desc"),
    }
    if paged:
        args["limit"] = _int_arg("limit", 50)
        args["offset"] = _int_arg("offset", 0)
    return args


@admin_bp.get("/api/admin/results/films")
def results_films():
    """Every film with its reviewers' averages (per category and in total): `?q=` (title, creator or identifier),
    `?sort=rank|title|creator|reviews|aesthetic|sound|appeal|total`, `?dir=asc|desc`."""
    ok, err = _require_admin_user()
    if err:
        return err
    try:
        return jsonify(current_app.services["ranking"].results_films(
            request.args.get("q", ""), request.args.get("sort", "rank"), request.args.get("dir")))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@admin_bp.get("/api/admin/results/films.csv")
def results_films_csv():
    """The films table as a CSV, with the same filter and order."""
    ok, err = _require_admin_user()
    if err:
        return err
    try:
        text = current_app.services["ranking"].results_films_csv(
            request.args.get("q", ""), request.args.get("sort", "rank"), request.args.get("dir"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return _csv_response(text, "results_films.csv")


@admin_bp.get("/api/admin/results/ratings")
def results_ratings():
    """Every rating, one page at a time: `?person=<user id>`, `?round=reviewers|judges`, `?q=` (film, person or
    comment), `?has_comment=1`, `?sort=updated|created|person|round|film|total|aesthetic|sound|appeal`,
    `?dir=asc|desc`, `?limit=` (1-200, default 50), `?offset=`."""
    ok, err = _require_admin_user()
    if err:
        return err
    try:
        return jsonify(current_app.services["summary"].ratings_table(**_ratings_args(paged=True)))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@admin_bp.get("/api/admin/results/ratings.csv")
def results_ratings_csv():
    """The ratings table as a CSV: every rating that matches the filters (not just one page), in the order shown."""
    ok, err = _require_admin_user()
    if err:
        return err
    try:
        text = current_app.services["summary"].ratings_table_csv(**_ratings_args(paged=False))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return _csv_response(text, "results_ratings.csv")


@admin_bp.get("/api/admin/ratings.csv")
def ratings_csv():
    ok, err = _require_admin_user()
    if err:
        return err
    ss = current_app.services["summary"]
    csv_text = ss.admin_ratings_csv()
    return Response(
        csv_text,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="ratings.csv"'},
    )
