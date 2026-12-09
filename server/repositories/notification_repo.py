from typing import Iterable, Optional
import sqlite3

from ..db import Database


class NotificationRepository:
    """The record of the automatic emails: one row per (kind, person), so each is sent once.
    status: waiting (to be sent) -> sent, or failed (with Resend's reason; it can be tried again)."""

    def __init__(self, db: Database):
        self.db = db

    def queue(self, kind: str, user_ids: Iterable[int], mode: str = "unsent", payloads: Optional[dict] = None) -> int:
        """Put emails of `kind` for these people in the queue. Returns how many are now waiting that
        weren't before. mode: "unsent" (only people with no row yet; existing rows are left as they are),
        "failed" (turn the failed ones back into waiting) or "all" (also redo the ones already sent).
        `payloads` ({user_id: json text}) is each person's own content for kinds that have some; it is stored with
        a new row and kept when a row is queued again."""
        ids = sorted({int(u) for u in user_ids})
        if not ids:
            return 0
        conn = self.db.connect()
        try:
            with conn:
                before = conn.total_changes
                conn.executemany(
                    "INSERT OR IGNORE INTO notifications (kind, user_id, payload) VALUES (?, ?, ?)",
                    [(kind, u, (payloads or {}).get(u)) for u in ids])
                added = conn.total_changes - before
                marks = ",".join("?" * len(ids))
                if mode == "failed":
                    states = "('failed')"
                elif mode == "all":
                    states = "('failed', 'sent')"
                else:
                    states = None
                requeued = 0
                if states:
                    cur = conn.execute(
                        f"UPDATE notifications SET status = 'waiting', error = NULL, sent_at = NULL "
                        f"WHERE kind = ? AND user_id IN ({marks}) AND status IN {states}", (kind, *ids))
                    requeued = cur.rowcount
                return added + requeued
        finally:
            conn.close()

    def next_waiting(self) -> Optional[sqlite3.Row]:
        return self.db.fetchone("SELECT id, kind, user_id, payload FROM notifications WHERE status = 'waiting' ORDER BY id LIMIT 1")

    def waiting_count(self) -> int:
        return int(self.db.fetchone("SELECT COUNT(*) AS n FROM notifications WHERE status = 'waiting'")["n"])

    def mark_sent(self, notification_id: int) -> None:
        self._set(notification_id, "sent", None)

    def mark_failed(self, notification_id: int, error: str) -> None:
        self._set(notification_id, "failed", (error or "Not sent")[:300])

    def _set(self, notification_id: int, status: str, error: Optional[str]) -> None:
        conn = self.db.connect()
        try:
            with conn:
                conn.execute(
                    "UPDATE notifications SET status = ?, error = ?, sent_at = CASE WHEN ? = 'sent' THEN datetime('now') END "
                    "WHERE id = ? AND status = 'waiting'", (status, error, status, int(notification_id)))
        finally:
            conn.close()

    def put_sent(self, kind: str, user_id: int, sent_at: Optional[str]) -> None:
        """Record that this person already has this email (used to rebuild the record after a restore, so the
        pages don't offer to send it again). Does nothing if there is a row already."""
        conn = self.db.connect()
        try:
            with conn:
                conn.execute("INSERT OR IGNORE INTO notifications (kind, user_id, status, sent_at) VALUES (?, ?, 'sent', ?)",
                             (kind, int(user_id), sent_at))
        finally:
            conn.close()

    def user_ids(self, kind: str) -> list[int]:
        """Everyone who has a row of this kind, whatever its state."""
        return [int(r["user_id"]) for r in self.db.fetchall("SELECT user_id FROM notifications WHERE kind = ? ORDER BY id", (kind,))]

    def exists(self, kind: str) -> bool:
        return self.db.fetchone("SELECT 1 FROM notifications WHERE kind = ? LIMIT 1", (kind,)) is not None

    def list_all(self) -> list[sqlite3.Row]:
        """Every row with the person's email, oldest first."""
        return self.db.fetchall(
            "SELECT n.id, n.kind, n.user_id, u.email, n.status, n.error, n.created_at, n.sent_at "
            "FROM notifications n JOIN users u ON u.id = n.user_id ORDER BY n.id")

    def delete_kinds(self, kinds: Iterable[str]) -> int:
        kinds = list(kinds)
        if not kinds:
            return 0
        conn = self.db.connect()
        try:
            with conn:
                return conn.execute(
                    f"DELETE FROM notifications WHERE kind IN ({','.join('?' * len(kinds))})", kinds).rowcount
        finally:
            conn.close()
