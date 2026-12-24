import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Optional
from flask import Blueprint, jsonify, current_app, Response, session, request

from ..access import fresh_login, site
from ..services.audit_service import audited, who
from ..auth_session import current_user_id
from ..db import SCHEMA_VERSION
from ..repositories.party_repo import MAIN_PARTY_ID
from ..repositories.user_repo import ROLE_NAMES
from ..services import backup_upgrade, import_service, restore_report
from ..services.email_link_service import EmailNotConfigured, EmailThrottled
from ..services.login_link_service import to_iso
from ..services.backup_email_service import BackupError
from ..services.backup_service import BACKUP_FORMAT_VERSION, HIDDEN_TABLES, build_backup, list_tables
from ..services.mailer import MailError
from .auth import ADMIN_LINK_MESSAGE, admin_needs_email_link, dev_url

admin_bp = Blueprint("admin", __name__)

# Every route here is for the **site admin** only (`@site`): they act on the whole site (the film set, accounts and
# sign-in links, the database and its backups). What belongs to one place (the main contest or a watch party) is in
# routes/party.py.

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
@site
def db_tables():
    """List all tables with row counts."""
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
@site
def db_schema():
    """Return CREATE TABLE statements for all user tables."""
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
@site
def db_table(table: str):
    """
    Dump rows from any table.  Query params:
      order_by  — column name with optional ASC/DESC (e.g. "id DESC")
      limit     — integer row limit
      offset    — integer row offset

    Note: freeform WHERE is intentionally not supported to prevent SQL injection.
    Use the purpose-built endpoints (e.g. /api/admin/users) for filtered views.
    """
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
            base = ("SELECT u.id, u.email, u.is_admin, "
                    "EXISTS (SELECT 1 FROM memberships m WHERE m.user_id = u.id AND m.party_id = 1 AND m.role = 'reviewer') AS is_reviewer, "
                    "EXISTS (SELECT 1 FROM memberships m WHERE m.user_id = u.id AND m.party_id = 1 AND m.role = 'judge') AS is_judge, "
                    "u.last_party_id, u.created_at FROM users u")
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

@admin_bp.get("/api/admin/site-settings")
@site
def site_settings_get():
    """The site-wide settings: how emailed sign-in links work (`site_email_link_type` one_time | reusable,
    `site_email_link_days` 1 to 7, `site_reusable_link_days` 1 to 7) and the Defaults that new things start from."""
    return jsonify(current_app.services["site_settings"].get())


@admin_bp.put("/api/admin/site-settings")
@site
@audited("site_settings_changed", detail=lambda kw, b, o: {"settings": sorted((b or {}).keys()) if isinstance(b, dict) else None})
def site_settings_put():
    """Change some site-wide settings (the rest stay). A change affects only what is made or sent afterwards. 400 for an
    unknown setting or a bad value."""
    try:
        result = current_app.services["site_settings"].update(request.get_json(silent=True))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    current_app.logger.info("admin.site_settings.saved user_id=%s", session.get("user_id"))
    return jsonify(result)


@admin_bp.get("/api/admin/users")
@site
def list_users():
    """Every user with their roles and the state of their sign-in link (none / active / expired). People who were removed
    but kept (they have ratings) are left out; `?removed=1` lists only them."""
    users = current_app.services["links"].list_users(removed=request.args.get("removed") == "1")
    emailed = current_app.repos["email_tokens"].latest_states()
    sent = current_app.services["notifications"].for_party(MAIN_PARTY_ID).by_user()
    for u in users:
        e = emailed.get(u["id"])
        u["email_link"] = None if not e else {"state": e["state"], "sent_at": to_iso(e["sent_at"]), "reusable": e["reusable"],
                                              "use_count": e["use_count"], "expires_at": to_iso(e["expires_at"])}
        u["emails"] = sent.get(u["id"], [])          # the automatic emails (films ready, ...) and how each went
    return jsonify(users)


@admin_bp.post("/api/admin/users")
@site
@audited("user_invited", target=lambda kw, b, o: who(((o or {}).get("user") or {}).get("id")), detail=lambda kw, b, o: {"roles": (b or {}).get("roles"), "email_sent": bool((b or {}).get("send_email")), "reusable_link": bool((b or {}).get("show_link"))})
def invite_user():
    """Add a person: create their account (with roles). **By default nothing else happens**: no link and no
    email (reviewers are emailed when the films are handed out, judges when the pool is confirmed).
    Two opt-ins: `"show_link": true` returns a personal reusable sign-in link once (only its hash is stored)
    for the admin to pass on (`expires_at` sets how long it works); `"send_email": true` emails the person a
    one-time link instead. The account exists either way: if the email can't be sent the response says
    so (`email.sent` false, with the reason) and "Email link" can be tried again."""
    data = request.get_json(silent=True) or {}
    roles = data.get("roles", [])
    if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
        return jsonify({"error": "roles must be a list of role names"}), 400
    unknown = [r for r in roles if r not in ROLE_NAMES]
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
    old = current_app.repos["users"].get_by_email(email)
    restoring = bool(old and old["archived_at"])
    if restoring and data.get("restore") is not True:
        return jsonify({"error": "This address belongs to a person who was removed (their ratings were kept). Add them back to bring the same account back.",
                        "code": "archived_person", "email": old["email"], "archived_at": to_iso(old["archived_at"])}), 409
    if show_link and "admin" in roles and emails.status(dev_url())["configured"] and not current_app.config.get("DEV_MODE") \
            and not current_app.config.get("ALLOW_ADMIN_REUSABLE_LINKS"):
        return jsonify({"error": "Reusable links are not issued for administrators while email is set up: tick \"email a one-time link\" instead.",
                        "code": "admin_needs_email_link"}), 409
    try:
        override = link_override(data)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if send_email:
        try:
            emails.ensure_ready(dev_url())    # refuse before creating anyone if sending can't work
        except EmailNotConfigured as exc:
            return jsonify({"error": str(exc), "code": "email_not_configured"}), 409
    try:
        if restoring:
            # the same account comes back, with its ratings; it holds exactly the roles asked for
            wanted = list(dict.fromkeys(roles))
            current_app.services["links"].link_expiry_check(data.get("expires_at"), show_link)
            current_app.repos["users"].unarchive(int(old["id"]))
            current_app.repos["users"].set_roles(int(old["id"]), wanted)
            link = current_app.services["links"].reissue(int(old["id"]), data.get("expires_at")) if show_link else None
            res = {"user_id": int(old["id"]), "email": old["email"], "roles": wanted, "link": link, "restored": True}
        else:
            res = current_app.services["links"].invite(
                email, list(dict.fromkeys(roles)), data.get("expires_at"), issue_link=show_link)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except KeyError as exc:
        return jsonify({"error": exc.args[0]}), 409
    current_app.logger.info("admin.invite user_id=%s invited=%s emailed=%s link=%s", session.get("user_id"), res["user_id"], send_email, show_link)
    body = {"ok": True, "user": {"id": res["user_id"], "email": res["email"], "roles": res["roles"]}, "link": res["link"], "restored": bool(res.get("restored"))}
    if send_email:
        body["email"] = {k: v for k, v in _send_link(res["user_id"], "invite", override).items() if k != "status"}
    return jsonify(body), 201


def link_override(data) -> Optional[dict]:
    """What the admin picked for one send (`link_type`: one_time | reusable, `link_days`: 1 to 7), else None (the site
    settings decide). ValueError for a bad value."""
    if not isinstance(data, dict) or (data.get("link_type") is None and data.get("link_days") is None):
        return None
    out = {}
    if data.get("link_type") is not None:
        if data["link_type"] not in ("one_time", "reusable"):
            raise ValueError("link_type must be one_time or reusable")
        out["reusable"] = data["link_type"] == "reusable"
    if data.get("link_days") is not None:
        days = data["link_days"]
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 7:
            raise ValueError("link_days must be a whole number from 1 to 7")
        out["days"] = days
    return out


def _send_link(user_id: int, kind: str, override: Optional[dict] = None) -> dict:
    """Email a sign-in link (one-time or reusable, as the site settings or `override` say) and describe the outcome:
    {"sent": true, ...} or {"sent": false, "error"} (plus "status", the HTTP status a route should use for it)."""
    try:
        res = current_app.services["email_links"].send_link(user_id, kind, dev_url(), override=override)
    except (EmailNotConfigured, EmailThrottled, MailError) as exc:
        current_app.logger.info("admin.email_link.not_sent user_id=%s target=%s", session.get("user_id"), user_id)
        status = 409 if isinstance(exc, EmailNotConfigured) else 429 if isinstance(exc, EmailThrottled) else 502
        return {"sent": False, "error": str(exc), "status": status}
    current_app.logger.info("admin.email_link.sent user_id=%s target=%s", session.get("user_id"), user_id)
    return {"sent": True, **res}


@admin_bp.delete("/api/admin/users/<int:user_id>")
@site
@fresh_login(15)
@audited("person_removed", target=lambda kw, b, o: who(kw["user_id"]), detail=lambda kw, b, o: {"result": (o or {}).get("result")})
def remove_person(user_id: int):
    """Remove a person completely: their sign-ins, links and roles in every place end, and they are never emailed again.
    With no films held or rated the account is deleted ("deleted"); otherwise it is kept but hidden and unable to sign in,
    so the results do not change ("archived"; adding the same email address again brings the account back). Body
    `{"confirm": "<their email address>"}`. Not yourself. 400 bad confirmation, 404 no such person, 409 you can't remove yourself."""
    users = current_app.repos["users"]
    row = users.get_by_id(user_id)
    if not row or row["archived_at"]:
        return jsonify({"error": "User not found"}), 404
    if user_id == session.get("user_id"):
        return jsonify({"error": "You can't remove yourself. Ask another administrator.", "code": "cannot_remove_self"}), 409
    if (request.get_json(silent=True) or {}).get("confirm") != row["email"]:
        return jsonify({"error": "Send the person's email address as \"confirm\" to remove them"}), 400
    result = users.remove_everywhere(user_id)
    current_app.logger.warning("admin.person.removed user_id=%s target=%s result=%s", session.get("user_id"), user_id, result)
    return jsonify({"ok": True, "user_id": user_id, "result": result})


@admin_bp.post("/api/admin/users/<int:user_id>/email-link")
@site
@audited("link_emailed", target=lambda kw, b, o: who(kw["user_id"]))
def email_link(user_id: int):
    """Email the person a fresh sign-in link: one-time or reusable and for how many days (1 to 7) as the site
    settings say, or as `{"link_type", "link_days"}` in the body say for this one send (administrators always get a
    one-time link). Doesn't touch their existing link or logins. 400 bad choice, 404 no such user, 409 email not set up,
    429 too soon, 502 not sent."""
    if not current_app.repos["users"].get_by_id(user_id):
        return jsonify({"error": "User not found"}), 404
    try:
        override = link_override(request.get_json(silent=True))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    res = _send_link(user_id, "link", override)
    if res["sent"]:
        return jsonify({"ok": True, "user_id": user_id, **res})
    return jsonify({"error": res["error"]}), res["status"]




@admin_bp.get("/api/admin/backup-email")
@site
def backup_email_get():
    """The calling admin's own emailed-backup settings (never the password or the key it makes)."""
    return jsonify(current_app.services["backup_email"].get(current_user_id()))


@admin_bp.put("/api/admin/backup-email")
@site
@audited("backup_email_settings", detail=lambda kw, b, o: {"enabled": (b or {}).get("enabled"), "frequency": (b or {}).get("frequency"), "password_changed": "password" in (b or {})})
def backup_email_put():
    """Change the calling admin's emailed-backup settings: `{"enabled": bool, "frequency": "daily"|"weekly",
    "password": "..."}`, each optional. Turning it on needs a password (this request or an earlier one). The password
    is never stored, only a key derived from it. 400 bad value, 409 `no_password`."""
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
@site
@audited("backup_email_sent_now")
def backup_email_send():
    """Email the calling admin a backup now (the encrypted file is attached). 409 `email_not_configured` /
    `no_password`, 502 if Resend refuses or can't be reached."""
    try:
        result = current_app.services["backup_email"].send_now(current_user_id())
    except BackupError as exc:
        return jsonify({"error": str(exc), "code": exc.code}), 409
    except MailError as exc:
        return jsonify({"error": str(exc)}), 502
    current_app.logger.info("admin.backup_email.sent_now user_id=%s", session.get("user_id"))
    return jsonify({"ok": True, **result, "settings": current_app.services["backup_email"].get(current_user_id())})




@admin_bp.get("/api/admin/email")
@site
def email_status():
    """Whether emailing works here (no secrets): configured, the sender address, what is missing."""
    return jsonify(current_app.services["email_links"].status(dev_url()))


@admin_bp.post("/api/admin/email/test")
@site
def email_test():
    """Send a test message (no link) to the admin's own address, to check the Resend setup."""
    me = current_app.repos["users"].get_by_id(current_user_id())
    try:
        res = current_app.services["email_links"].send_test(me["email"])
    except EmailNotConfigured as exc:
        return jsonify({"error": str(exc), "code": "email_not_configured"}), 409
    except MailError as exc:
        return jsonify({"error": str(exc)}), 502
    return jsonify({"ok": True, **res})


@admin_bp.post("/api/admin/users/<int:user_id>/login-link")
@site
@fresh_login(15)
@audited("login_link_issued", target=lambda kw, b, o: who(kw["user_id"]))
def new_login_link(user_id: int):
    """A new sign-in link for a user. The old link stops working and the person is logged out
    everywhere (except the admin's own current login, when it is their own link)."""
    data = request.get_json(silent=True) or {}
    if admin_needs_email_link(current_app.repos["users"].get_by_id(user_id)):
        return jsonify({"error": ADMIN_LINK_MESSAGE.replace("Use ", "Reusable links are not issued for administrators. Use ", 1), "code": "admin_needs_email_link"}), 409
    try:
        link = current_app.services["links"].reissue(user_id, data.get("expires_at"), _own_sid(user_id))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    current_app.logger.info("admin.login_link.issued user_id=%s target=%s", session.get("user_id"), user_id)
    return jsonify({"ok": True, "user_id": user_id, "link": link}), 201


@admin_bp.put("/api/admin/users/<int:user_id>/login-link")
@site
@audited("login_link_expiry_changed", target=lambda kw, b, o: who(kw["user_id"]))
def change_login_link_expiry(user_id: int):
    """Change the expiry of the user's active link."""
    data = request.get_json(silent=True) or {}
    try:
        expires_at = current_app.services["links"].change_expiry(user_id, data.get("expires_at"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    return jsonify({"ok": True, "user_id": user_id, "expires_at": expires_at})


@admin_bp.delete("/api/admin/users/<int:user_id>/login-link")
@site
@audited("login_link_cancelled", target=lambda kw, b, o: who(kw["user_id"]))
def cancel_login_link(user_id: int):
    """Cancel the user's link and end their current logins."""
    try:
        current_app.services["links"].cancel(user_id, _own_sid(user_id))
        current_app.repos["email_tokens"].cancel_for_user(user_id)          # a reusable emailed link is ended too
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    current_app.logger.info("admin.login_link.cancelled user_id=%s target=%s", session.get("user_id"), user_id)
    return jsonify({"ok": True, "user_id": user_id})


def _own_sid(target_user_id: int):
    """The admin's own session id when they act on themselves (so they aren't logged out of the panel)."""
    return session.get("sid") if current_user_id() == target_user_id else None


@admin_bp.put("/api/admin/users/<int:user_id>/roles")
@site
@fresh_login(15)
@audited("roles_set", target=lambda kw, b, o: who(kw["user_id"]), detail=lambda kw, b, o: {"roles": (b or {}).get("roles")})
def set_roles(user_id: int):
    """Set a user's roles to exactly the given list (checkboxes in the admin UI)."""
    data = request.get_json(silent=True) or {}
    roles = data.get("roles")
    if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
        return jsonify({"error": "roles must be a list of role names"}), 400
    users = current_app.repos["users"]
    unknown = [r for r in roles if r not in ROLE_NAMES]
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
    "parties",
    "users",
    "films",
    "memberships",
    "finalists",
    "assignments",
    "ratings",
    "rating_scores",
    "settings",
    "honorable_mentions",
]

# Tables that point at users and/or films: restoring either of those without also
# restoring these would leave rows attached to the wrong people or films.
_DEPENDENT_TABLES = ("memberships", "finalists", "assignments", "ratings", "rating_scores", "honorable_mentions")

# Tables with a `party_id`: after a restore, rows of a party the restored data doesn't have are removed.
_PARTY_TABLES = ("memberships", "finalists", "assignments", "ratings", "settings", "honorable_mentions")



@admin_bp.get("/api/admin/db/backup")
@site
def db_backup():
    """Export the entire database as a versioned JSON file."""
    backup = build_backup(current_app.db)
    filename = f"ia_ratings_backup_{backup['exported_at'].replace(':', '-')}.json"
    return Response(
        json.dumps(backup, indent=2, ensure_ascii=False),
        mimetype="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@admin_bp.post("/api/admin/db/restore")
@site
@fresh_login(15)
@audited("database_restored", detail=lambda kw, b, o: {"exported_at": (o or {}).get("exported_at"), "from_schema": (o or {}).get("schema_version"), "rows": sum(int(v) for v in ((o or {}).get("restored") or {}).values() if isinstance(v, int))})
def db_restore():
    """
    Restore the database from a backup JSON produced by /api/admin/db/backup.
    DESTRUCTIVE: all existing rows in every restored table are replaced.

    Besides restoring, it works out what changed for each person (`report` in the response: who lost ratings,
    whose scores went back, who no longer has an account, the judges' pool) and, unless `?email=false`, emails
    everyone with a role a fresh sign-in link and the part of that which concerns them.
    """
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
    for table in (*_RESTORE_ORDER, "users", "films"):
        rows = tables_data.get(table)
        if rows is not None and (not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows)):
            return jsonify({"error": f"Invalid backup: table '{table}' must be a list of row objects"}), 400
    # A backup from before watch parties holds the main contest's roles and finalists in columns: read it in today's layout.
    tables_data = backup_upgrade.upgrade_tables(tables_data, backup["schema_version"])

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
                conn.execute("DELETE FROM notifications")          # they point at user ids too (and parties)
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
                # The main contest is always there; rows of a party the restored data doesn't have are dropped, and so is
                # a "last place" that no longer exists.
                conn.execute("INSERT OR IGNORE INTO parties (id, name, status, member_cap) VALUES (1, 'Main contest', 'open', NULL)")
                for table in _PARTY_TABLES:
                    if table == "ratings":
                        conn.execute("DELETE FROM rating_scores WHERE rating_id IN (SELECT id FROM ratings WHERE party_id NOT IN (SELECT id FROM parties))")
                    conn.execute(f"DELETE FROM {table} WHERE party_id NOT IN (SELECT id FROM parties)")
                conn.execute("UPDATE users SET last_party_id = NULL WHERE last_party_id IS NOT NULL AND last_party_id NOT IN (SELECT id FROM parties)")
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
# Films: background jobs, emptying the database, spreadsheet import
# ---------------------------------------------------------------------------

def _job_status_payload() -> dict:
    payload = current_app.services["jobs"].status()
    payload["film_count"] = current_app.repos["films"].count()
    payload["lengths_known"] = current_app.repos["films"].count_with_length()
    return payload


@admin_bp.get("/api/admin/jobs/status")
@site
def job_status():
    """Progress of the background job (currently only the title lookup after an import)."""
    return jsonify(_job_status_payload())


@admin_bp.post("/api/admin/films/lengths")
@site
@audited("film_lengths_lookup_started")
def look_up_lengths():
    """Look up the running time of every film that has none, from archive.org, in the background (the status is
    on `GET /api/admin/jobs/status`, `kind: "lengths"`). 409 while another background job runs."""
    result = current_app.services["import"].start_length_lookup()
    if result["films"] and not result["started"]:
        return jsonify({"error": "Wait for the running background job to finish first"}), 409
    return jsonify({"ok": True, **result})


@admin_bp.post("/api/admin/films/check")
@site
@audited("film_check_started")
def check_films():
    """Ask archive.org whether each film can be played (`{"only_unchecked": true}` for just the ones never checked), in
    the background (status on `GET /api/admin/jobs/status`, `kind: "check"`). The verdict is kept on each film. 409 while
    another background job runs."""
    data = request.get_json(silent=True) or {}
    result = current_app.services["import"].start_archive_check(bool(data.get("only_unchecked")))
    if result["films"] and not result["started"]:
        return jsonify({"error": "Wait for the running background job to finish first"}), 409
    return jsonify({"ok": True, **result})


@admin_bp.get("/api/admin/films/check")
@site
def film_check_result():
    """What the last check found: `counts` per verdict (`ok`, `missing`, `dark`, `restricted`, `no_video`, `unreachable`,
    `unchecked`), `last_checked_at` and `problems` (every film that can't be played, with its verdict)."""
    return jsonify(current_app.repos["films"].archive_summary())


# Everything that announces something the distribution made: forgotten when the database is emptied.
_ALL_NOTIFICATIONS = ("reviewers_ready", "all_reviewed", "judges_ready", "judges_done")


@admin_bp.post("/api/admin/db/reset-all")
@site
@fresh_login(15)
@audited("reset_all", detail=lambda kw, b, o: (o or {}).get("deleted"))
def reset_all_places():
    """**Destructive.** Delete every assignment and every rating (with its scores), the finalists and the honorable mentions
    in **every** place (the main contest and all watch parties, closed ones too), and forget the automatic emails that
    announced them. The films, the people and their roles, and the settings stay, so the films can be handed out again.

    The body must be {"confirm": "RESET ALL"}. This is the first of the two steps to empty the film database
    (`/api/admin/db/empty` refuses while anything is handed out). Returns the totals and one entry per place.
    """
    data = request.get_json(silent=True) or {}
    if data.get("confirm") != "RESET ALL":
        return jsonify({"error": 'Send {"confirm": "RESET ALL"} to delete every assignment and rating in every place'}), 400
    places, totals = [], {}
    for p in current_app.repos["parties"].list_all():
        deleted = current_app.registry.get(int(p["id"])).distribution.reset()
        places.append({"party_id": int(p["id"]), "name": p["name"], "deleted": deleted})
        for k, v in deleted.items():
            totals[k] = totals.get(k, 0) + int(v)
    current_app.services["notifications"].reset_everywhere(_ALL_NOTIFICATIONS)
    current_app.logger.warning("admin.db.reset_all user_id=%s deleted=%s", session.get("user_id"), totals)
    return jsonify({"ok": True, "deleted": totals, "places": places})


@admin_bp.post("/api/admin/db/empty")
@site
@fresh_login(15)
@audited("films_emptied", detail=lambda kw, b, o: (o or {}).get("deleted"))
def empty_db():
    """Delete all films (users, roles and settings are kept). Only when nothing is handed out: ratings can't exist without
    their film, so the assignments and ratings of every place have to be deleted first (`/api/admin/db/reset-all`);
    otherwise 409 `still_handed_out` with the counts.

    DESTRUCTIVE. The body must be {"confirm": "EMPTY"} so a stray request can't
    wipe the data. Refused while a background job is running.
    """
    data = request.get_json(silent=True) or {}
    if data.get("confirm") != "EMPTY":
        return jsonify({"error": 'Send {"confirm": "EMPTY"} to empty the database'}), 400
    if current_app.services["jobs"].is_running():
        return jsonify({"error": "Wait for the running background job to finish first"}), 409
    left = current_app.repos["films"].handed_out()
    if left["assignments"] or left["ratings"]:
        return jsonify({"error": f"Films are still handed out ({left['assignments']} assignments, {left['ratings']} ratings). "
                                 "Delete the assignments and ratings first, then empty the film database.",
                        "code": "still_handed_out", **left}), 409
    deleted = current_app.repos["films"].delete_all_with_ratings()
    current_app.services["notifications"].reset_everywhere(_ALL_NOTIFICATIONS)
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
@site
def import_preview():
    """Read a CSV and suggest a column mapping. Saves nothing."""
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
@site
@audited("films_imported", when=lambda kw, b, o: not (b or {}).get("dry_run"), detail=lambda kw, b, o: {"on_existing": (b or {}).get("on_existing"), "lookup_titles": bool((b or {}).get("lookup_titles")), "result": (o or {}).get("summary") or {k: v for k, v in (o or {}).items() if isinstance(v, int)}})
def import_films():
    """Import films from a CSV using a column mapping; `dry_run` only reports what would happen."""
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


