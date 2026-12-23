import sqlite3
from typing import Optional

from ..db import Database

# The main contest is party 1: it always exists, is never closed or deleted, and has no member cap.
MAIN_PARTY_ID = 1
DEFAULT_MEMBER_CAP = 100


class PartyRepository:
    """The main contest (party 1) and every watch party."""

    def __init__(self, db: Database):
        self.db = db

    _COLUMNS = "id, name, event_date, status, member_cap, created_at, closed_at"

    def get(self, party_id: int) -> Optional[sqlite3.Row]:
        return self.db.fetchone(f"SELECT {self._COLUMNS} FROM parties WHERE id = ?", (int(party_id),))

    def get_by_name(self, name: str) -> Optional[sqlite3.Row]:
        return self.db.fetchone(f"SELECT {self._COLUMNS} FROM parties WHERE LOWER(name) = LOWER(?)", (name,))

    def list_all(self) -> list[sqlite3.Row]:
        """Every party, the main contest first, then by creation."""
        return self.db.fetchall(f"SELECT {self._COLUMNS} FROM parties ORDER BY id")

    def create(self, name: str, event_date: Optional[str], member_cap: int) -> int:
        """Add a watch party (open). sqlite3.IntegrityError if the name is taken."""
        conn = self.db.connect()
        try:
            with conn:
                cur = conn.execute("INSERT INTO parties (name, event_date, member_cap) VALUES (?, ?, ?)",
                                   (name, event_date, int(member_cap)))
            return int(cur.lastrowid)
        finally:
            conn.close()

    def update(self, party_id: int, name: Optional[str] = None, event_date: Optional[str] = None,
               member_cap: Optional[int] = None, clear_date: bool = False) -> None:
        sets, params = [], []
        if name is not None:
            sets.append("name = ?"); params.append(name)
        if event_date is not None:
            sets.append("event_date = ?"); params.append(event_date)
        elif clear_date:
            sets.append("event_date = NULL")
        if member_cap is not None:
            sets.append("member_cap = ?"); params.append(int(member_cap))
        if not sets:
            return
        conn = self.db.connect()
        try:
            with conn:
                conn.execute(f"UPDATE parties SET {', '.join(sets)} WHERE id = ?", [*params, int(party_id)])
        finally:
            conn.close()

    def set_status(self, party_id: int, status: str) -> None:
        conn = self.db.connect()
        try:
            with conn:
                conn.execute("UPDATE parties SET status = ?, closed_at = CASE WHEN ? = 'closed' THEN datetime('now') END "
                             "WHERE id = ?", (status, status, int(party_id)))
        finally:
            conn.close()

    def delete(self, party_id: int) -> dict:
        """Delete a watch party and everything that belongs to it (memberships, handed-out films, ratings and scores,
        finalists, settings and email records). People's accounts stay. One transaction. Returns the rows deleted per
        table. Never the main contest."""
        if int(party_id) == MAIN_PARTY_ID:
            raise ValueError("The main contest can't be deleted")
        pid = int(party_id)
        conn = self.db.connect()
        try:
            with conn:
                deleted = {}
                deleted["rating_scores"] = conn.execute(
                    "DELETE FROM rating_scores WHERE rating_id IN (SELECT id FROM ratings WHERE party_id = ?)", (pid,)).rowcount
                for table in ("ratings", "assignments", "finalists", "honorable_mentions", "settings", "notifications", "memberships"):
                    deleted[table] = conn.execute(f"DELETE FROM {table} WHERE party_id = ?", (pid,)).rowcount
                conn.execute("UPDATE users SET last_party_id = NULL WHERE last_party_id = ?", (pid,))
                deleted["parties"] = conn.execute("DELETE FROM parties WHERE id = ?", (pid,)).rowcount
            return deleted
        finally:
            conn.close()

    def counts(self) -> dict[int, dict]:
        """Per party: people, films handed out (assignments) and ratings, for the site admin's list."""
        out: dict[int, dict] = {r["id"]: {"people": 0, "assignments": 0, "ratings": 0} for r in self.list_all()}
        for r in self.db.fetchall("SELECT party_id, COUNT(DISTINCT user_id) AS n FROM memberships GROUP BY party_id"):
            if r["party_id"] in out:
                out[r["party_id"]]["people"] = int(r["n"])
        for r in self.db.fetchall("SELECT party_id, COUNT(*) AS n FROM assignments GROUP BY party_id"):
            if r["party_id"] in out:
                out[r["party_id"]]["assignments"] = int(r["n"])
        for r in self.db.fetchall("SELECT party_id, COUNT(*) AS n FROM ratings GROUP BY party_id"):
            if r["party_id"] in out:
                out[r["party_id"]]["ratings"] = int(r["n"])
        return out
