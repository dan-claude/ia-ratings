import sqlite3
from typing import Optional

from ..db import Database


class HonorableMentionRepository:
    """Each reviewer's or judge's one honorable-mention film **per round**. **Bound to one place** (the main contest or one
    watch party): every query only sees and changes that place's picks, and one can't be built without naming the party.

    A pick is one row per (place, person, round): choosing another film replaces it. Whether the person may pick a film
    (they must hold it in that round) and whether the pick is locked are rules for the service, not for this class.
    """

    def __init__(self, db: Database, party_id: int):
        self.db = db
        self.party_id = int(party_id)

    def for_party(self, party_id: int) -> "HonorableMentionRepository":
        return HonorableMentionRepository(self.db, party_id)

    def get(self, user_id: int, round: str) -> Optional[sqlite3.Row]:
        """The person's pick in a round (with the film's identifier, title and creator), or None."""
        return self.db.fetchone(
            "SELECT m.film_id, m.round, m.created_at, m.updated_at, f.ia_identifier, f.title, f.creator "
            "FROM honorable_mentions m JOIN films f ON f.id = m.film_id "
            "WHERE m.party_id = ? AND m.user_id = ? AND m.round = ?",
            (self.party_id, int(user_id), round))

    def set(self, user_id: int, round: str, film_id: int) -> Optional[int]:
        """Make `film_id` the person's pick in a round, replacing any earlier one (one transaction). Returns the film id
        it replaced, or None when there was no pick or it was the same film."""
        conn = self.db.connect()
        try:
            with conn:
                old = conn.execute("SELECT film_id FROM honorable_mentions WHERE party_id = ? AND user_id = ? AND round = ?",
                                   (self.party_id, int(user_id), round)).fetchone()
                if old is not None and int(old["film_id"]) == int(film_id):
                    return None
                conn.execute(
                    "INSERT INTO honorable_mentions (party_id, user_id, round, film_id) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT (party_id, user_id, round) DO UPDATE SET film_id = excluded.film_id, updated_at = datetime('now')",
                    (self.party_id, int(user_id), round, int(film_id)))
                return int(old["film_id"]) if old is not None else None
        finally:
            conn.close()

    def clear(self, user_id: int, round: str) -> bool:
        """Remove the person's pick in a round. True if there was one."""
        conn = self.db.connect()
        try:
            with conn:
                return conn.execute("DELETE FROM honorable_mentions WHERE party_id = ? AND user_id = ? AND round = ?",
                                    (self.party_id, int(user_id), round)).rowcount > 0
        finally:
            conn.close()

    def for_user(self, user_id: int) -> dict[str, sqlite3.Row]:
        """The person's picks by round."""
        rows = self.db.fetchall(
            "SELECT m.round, m.film_id, f.ia_identifier, f.title, f.creator "
            "FROM honorable_mentions m JOIN films f ON f.id = m.film_id WHERE m.party_id = ? AND m.user_id = ?",
            (self.party_id, int(user_id)))
        return {r["round"]: r for r in rows}

    def list_round(self, round: str) -> list[sqlite3.Row]:
        """Every pick in a round with the person's email and the film's details (the host's list)."""
        return self.db.fetchall(
            "SELECT m.user_id, u.email, m.film_id, f.ia_identifier, f.title, f.creator, m.updated_at "
            "FROM honorable_mentions m JOIN users u ON u.id = m.user_id JOIN films f ON f.id = m.film_id "
            "WHERE m.party_id = ? AND m.round = ? ORDER BY lower(f.title), u.email",
            (self.party_id, round))
