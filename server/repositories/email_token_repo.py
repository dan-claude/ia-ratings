import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from ..db import Database

_DB_FORMAT = "%Y-%m-%d %H:%M:%S"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class EmailTokenRepository:
    """One-time sign-in links that were sent by email. Only the SHA-256 of a secret is stored.
    A token works once (`used_at`) and only before `expires_at`. Times are UTC strings in
    SQLite's `YYYY-MM-DD HH:MM:SS` format."""

    def __init__(self, db: Database):
        self.db = db

    def issue(self, user_id: int, expires_at: str, cancel_earlier: bool = True) -> str:
        """Create a token for the user. By default their earlier unused tokens stop working; with
        `cancel_earlier=False` (the automatic emails) they stay valid until used or expired. Returns the secret."""
        token = secrets.token_urlsafe(32)
        conn = self.db.connect()
        try:
            with conn:
                if cancel_earlier:
                    conn.execute(
                        "UPDATE email_login_tokens SET used_at = datetime('now') WHERE user_id = ? AND used_at IS NULL",
                        (int(user_id),),
                    )
                conn.execute(
                    "INSERT INTO email_login_tokens (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                    (_hash(token), int(user_id), expires_at),
                )
                # Housekeeping: rows that can no longer matter.
                conn.execute(
                    "DELETE FROM email_login_tokens WHERE created_at < datetime('now', '-60 days')"
                )
        finally:
            conn.close()
        return token

    def discard(self, token: str) -> None:
        """Forget a token that was never delivered (the email could not be sent)."""
        conn = self.db.connect()
        try:
            with conn:
                conn.execute("DELETE FROM email_login_tokens WHERE token_hash = ?", (_hash(token),))
        finally:
            conn.close()

    def redeem(self, token: str) -> Optional[int]:
        """Use a token: the user id if it exists, is unused and unexpired (and it is now used up), else None.
        The check and the use are one UPDATE, so two simultaneous requests cannot both succeed."""
        conn = self.db.connect()
        try:
            with conn:
                cur = conn.execute(
                    "UPDATE email_login_tokens SET used_at = datetime('now') "
                    "WHERE token_hash = ? AND used_at IS NULL AND expires_at > datetime('now')",
                    (_hash(token),),
                )
                if cur.rowcount != 1:
                    return None
                row = conn.execute(
                    "SELECT user_id FROM email_login_tokens WHERE token_hash = ?", (_hash(token),)
                ).fetchone()
            return int(row["user_id"]) if row else None
        finally:
            conn.close()

    def recent_count(self, user_id: int, seconds: int) -> int:
        """How many tokens were issued to the user in the last `seconds` seconds."""
        since = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).strftime(_DB_FORMAT)
        row = self.db.fetchone(
            "SELECT COUNT(*) AS n FROM email_login_tokens WHERE user_id = ? AND created_at >= ?",
            (int(user_id), since),
        )
        return int(row["n"])

    def latest_states(self) -> dict[int, dict]:
        """user_id -> {"sent_at", "state"} for each person's most recent token: pending / used / expired."""
        rows = self.db.fetchall(
            "SELECT t.user_id, t.created_at, t.used_at, t.expires_at <= datetime('now') AS expired "
            "FROM email_login_tokens t "
            "WHERE t.created_at = (SELECT MAX(created_at) FROM email_login_tokens WHERE user_id = t.user_id) "
            "ORDER BY t.rowid"
        )
        out = {}
        for r in rows:
            state = "used" if r["used_at"] else ("expired" if r["expired"] else "pending")
            out[int(r["user_id"])] = {"sent_at": r["created_at"], "state": state}
        return out
