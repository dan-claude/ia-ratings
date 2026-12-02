from typing import Iterable, Optional
import sqlite3

from ..db import Database


class NotificationRepository:
    """The record of the automatic emails: one row per (kind, person), so each is sent once.
    status: waiting (to be sent) -> sent, or failed (with Resend's reason; it can be tried again)."""

    def __init__(self, db: Database):
        self.db = db

    def queue(self, kind: str, user_ids: Iterable[int], mode: str = "unsent") -> int:
        """Put emails of `kind` for these people in the queue. Returns how many are now waiting that
        weren't before. mode: "unsent" (only people with no row yet; existing rows are left as they are),
        "failed" (turn the failed ones back into waiting) or "all" (also redo the ones already sent)."""
        ids = sorted({int(u) for u in user_ids})
        if not ids:
            return 0
        conn = self.db.connect()
        try:
            with conn:
                before = conn.total_changes
                conn.executemany(
                    "INSERT OR IGNORE INTO notifications (kind, user_id) VALUES (?, ?)", [(kind, u) for u in ids])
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
        return self.db.fetchone("SELECT id, kind, user_id FROM notifications WHERE status = 'waiting' ORDER BY id LIMIT 1")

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
