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

    def issue(self, user_id: int, expires_at: str, cancel_earlier: bool = True, reusable: bool = False) -> str:
        """Create a token for the user. By default their earlier unused tokens stop working; with
        `cancel_earlier=False` (the automatic emails) they stay valid until used or expired. A `reusable` token works
        any number of times until it expires (each use is counted); the others work once. Returns the secret."""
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
                    "INSERT INTO email_login_tokens (token_hash, user_id, expires_at, reusable) VALUES (?, ?, ?, ?)",
                    (_hash(token), int(user_id), expires_at, 1 if reusable else 0),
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
        """Use a token: the user id (see `redeem_detail`), else None."""
        found = self.redeem_detail(token)
        return found[0] if found else None

    def redeem_detail(self, token: str) -> Optional[tuple[int, bool]]:
        """Use a token: `(user id, reusable)` if it exists, is not ended and is unexpired, else None. A one-time token is
        now used up; a reusable one stays valid until it expires, and the use is counted. The check and the use are one
        UPDATE, so two simultaneous requests cannot both use a one-time token."""
        conn = self.db.connect()
        try:
            with conn:
                cur = conn.execute(
                    "UPDATE email_login_tokens SET "
                    "used_at = CASE WHEN reusable = 1 THEN used_at ELSE datetime('now') END, "
                    "use_count = use_count + 1, last_used_at = datetime('now') "
                    "WHERE token_hash = ? AND used_at IS NULL AND expires_at > datetime('now')",
                    (_hash(token),),
                )
                if cur.rowcount != 1:
                    return None
                row = conn.execute(
                    "SELECT user_id, reusable FROM email_login_tokens WHERE token_hash = ?", (_hash(token),)
                ).fetchone()
            return (int(row["user_id"]), bool(row["reusable"])) if row else None
        finally:
            conn.close()

    def cancel_for_user(self, user_id: int) -> int:
        """End every unused or still-valid emailed link of this person (reusable ones included); returns how many."""
        conn = self.db.connect()
        try:
            with conn:
                return conn.execute("UPDATE email_login_tokens SET used_at = datetime('now') WHERE user_id = ? AND used_at IS NULL",
                                    (int(user_id),)).rowcount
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
            "SELECT t.user_id, t.created_at, t.used_at, t.expires_at, t.reusable, t.use_count, t.last_used_at, "
            "t.expires_at <= datetime('now') AS expired "
            "FROM email_login_tokens t "
            "WHERE t.created_at = (SELECT MAX(created_at) FROM email_login_tokens WHERE user_id = t.user_id) "
            "ORDER BY t.rowid"
        )
        out = {}
        for r in rows:
            if r["reusable"]:
                # a reusable link is "used up" only when it was cancelled (a newer link replaced it)
                state = "cancelled" if r["used_at"] else ("expired" if r["expired"] else "pending")
            else:
                state = "used" if r["used_at"] else ("expired" if r["expired"] else "pending")
            out[int(r["user_id"])] = {"sent_at": r["created_at"], "state": state, "reusable": bool(r["reusable"]),
                                      "use_count": int(r["use_count"]), "last_used_at": r["last_used_at"], "expires_at": r["expires_at"]}
        return out
