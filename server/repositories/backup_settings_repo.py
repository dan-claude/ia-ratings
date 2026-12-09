import sqlite3
from typing import Optional

from ..db import Database

_FMT = "%Y-%m-%d %H:%M:%S"
_COLS = ("user_id, enabled, frequency, key_salt, key_iterations, key_hex, next_due_at, last_sent_at, "
         "last_status, last_error, last_bytes")


class BackupSettingsRepository:
    """Each admin's emailed-backup settings. The password is never stored: only the key derived from it
    (`key_hex`, with `key_salt` and `key_iterations`). Times are UTC strings in SQLite's format."""

    def __init__(self, db: Database):
        self.db = db

    def get(self, user_id: int) -> Optional[sqlite3.Row]:
        return self.db.fetchone(f"SELECT {_COLS} FROM admin_backup_settings WHERE user_id = ?", (int(user_id),))

    def save(self, user_id: int, **fields) -> None:
        """Create the row if there is none, then set the given columns."""
        allowed = {"enabled", "frequency", "key_salt", "key_iterations", "key_hex", "next_due_at"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"Unknown settings: {sorted(bad)}")
        conn = self.db.connect()
        try:
            with conn:
                conn.execute("INSERT OR IGNORE INTO admin_backup_settings (user_id) VALUES (?)", (int(user_id),))
                if fields:
                    conn.execute(
                        f"UPDATE admin_backup_settings SET {', '.join(f'{k} = ?' for k in fields)} WHERE user_id = ?",
                        (*fields.values(), int(user_id)))
        finally:
            conn.close()

    def mark_switched_off(self, user_id: int, reason: str) -> None:
        """Create a row that is off and has no key, with `reason` showing as the last failure (after a restore
        switched this admin's emailed backups off). Does nothing if the person has settings already."""
        conn = self.db.connect()
        try:
            with conn:
                conn.execute(
                    "INSERT OR IGNORE INTO admin_backup_settings (user_id, enabled, last_status, last_error) "
                    "VALUES (?, 0, 'failed', ?)", (int(user_id), reason[:300]))
        finally:
            conn.close()

    def clear_last(self, user_id: int) -> None:
        """Forget the last result (a new password is a fresh start)."""
        conn = self.db.connect()
        try:
            with conn:
                conn.execute("UPDATE admin_backup_settings SET last_status = NULL, last_error = NULL, last_bytes = NULL "
                             "WHERE user_id = ? AND last_status = 'failed'", (int(user_id),))
        finally:
            conn.close()

    def due(self, now: str) -> list[sqlite3.Row]:
        """Enabled backups with a key whose time has come (or passed while the app was down)."""
        return self.db.fetchall(
            f"SELECT {_COLS} FROM admin_backup_settings WHERE enabled = 1 AND key_hex IS NOT NULL "
            "AND next_due_at IS NOT NULL AND next_due_at <= ? ORDER BY next_due_at", (now,))

    def claim(self, user_id: int, old_due: str, new_due: str) -> bool:
        """Take a due backup: move its time on, but only if it is still the time we saw, so two runs at once
        send it once."""
        conn = self.db.connect()
        try:
            with conn:
                return conn.execute(
                    "UPDATE admin_backup_settings SET next_due_at = ? WHERE user_id = ? AND next_due_at = ? AND enabled = 1",
                    (new_due, int(user_id), old_due)).rowcount == 1
        finally:
            conn.close()

    def record(self, user_id: int, status: str, error: Optional[str], size: Optional[int]) -> None:
        conn = self.db.connect()
        try:
            with conn:
                conn.execute(
                    "UPDATE admin_backup_settings SET last_status = ?, last_error = ?, last_bytes = ?, "
                    "last_sent_at = CASE WHEN ? = 'sent' THEN datetime('now') ELSE last_sent_at END WHERE user_id = ?",
                    (status, (error or None) and error[:300], size, status, int(user_id)))
        finally:
            conn.close()
