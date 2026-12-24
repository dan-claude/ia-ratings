"""The full database backup: one JSON document with every table, shared by the Backup download and the
emailed backups so both hold exactly the same data."""
import sqlite3
from datetime import datetime, timezone

from ..db import Database

# Internal tables that must never be dumped, browsed or backed up (live logins and links, the record of
# automatic emails, and the emailed-backup settings with their derived keys).
HIDDEN_TABLES = {"user_sessions", "login_links", "email_login_tokens", "notifications", "admin_backup_settings", "audit_log"}

# BACKUP_FORMAT_VERSION (2) is the layout after the "major changes" rewrite; backups of the old app (1)
# can't be restored. Backups from any schema version this code can upgrade from can.
BACKUP_FORMAT_VERSION = 2


def list_tables(conn: sqlite3.Connection) -> list[str]:
    """The tables a person may see or back up (everything except the internal ones), alphabetical."""
    return [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall() if r[0] not in HIDDEN_TABLES]


def build_backup(db: Database) -> dict:
    """Every visible table as `{"app", "format_version", "schema_version", "exported_at", "tables"}`."""
    conn = db.connect()
    try:
        try:
            row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            schema_version = int(row["v"]) if row and row["v"] is not None else 0
        except Exception:
            schema_version = 0
        tables = {}
        for t in list_tables(conn):
            rows = conn.execute(f"SELECT * FROM {t}").fetchall()
            tables[t] = [{k: r[k] for k in r.keys()} for r in rows]
        return {
            "app": "ia_ratings",
            "format_version": BACKUP_FORMAT_VERSION,
            "schema_version": schema_version,
            "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tables": tables,
        }
    finally:
        conn.close()
