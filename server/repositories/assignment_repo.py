import sqlite3
from typing import Optional

from ..db import Database

# Order of progress. `assigned` -> `seen` -> `rated`; a status never goes backwards.
STATUSES = ("assigned", "seen", "rated")

# The two rounds. A person can hold one assignment per film *per round* (a reviewer and judge
# gets a pool film twice, once in each round, and rates it separately each time).
ROUNDS = ("reviewers", "judges")


class AssignmentRepository:
    """Which films each person has to rate, per round, and how far they are (assigned / seen / rated).

    **Bound to one place** (the main contest or one watch party): every query below only sees and changes that
    place's rows, and there is no way to build one without naming the party. `for_party(id)` gives another."""

    def __init__(self, db: Database, party_id: int):
        self.db = db
        self.party_id = int(party_id)

    def for_party(self, party_id: int) -> "AssignmentRepository":
        return AssignmentRepository(self.db, party_id)

    def add(self, user_id: int, film_id: int, round: str = "reviewers") -> bool:
        """Give `film_id` to `user_id` in `round`. False if they already had it in that round (their
        existing assignment, status and rating are left exactly as they are)."""
        conn = self.db.connect()
        try:
            with conn:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO assignments (party_id, user_id, film_id, round) VALUES (?, ?, ?, ?)",
                    (self.party_id, int(user_id), int(film_id), round),
                )
            return cur.rowcount == 1
        finally:
            conn.close()

    def get(self, user_id: int, film_id: int, round: str = "reviewers") -> Optional[sqlite3.Row]:
        """The person's assignment of a film in one round, or None."""
        return self.db.fetchone(
            "SELECT user_id, film_id, round, status, assigned_at, seen_at, rated_at "
            "FROM assignments WHERE party_id = ? AND user_id = ? AND film_id = ? AND round = ?",
            (self.party_id, int(user_id), int(film_id), round),
        )

    def rounds_for(self, user_id: int, film_id: int) -> list[sqlite3.Row]:
        """All the person's assignments of a film (one per round), reviewers' round first."""
        return self.db.fetchall(
            "SELECT user_id, film_id, round, status, assigned_at, seen_at, rated_at "
            "FROM assignments WHERE party_id = ? AND user_id = ? AND film_id = ? ORDER BY (round = 'judges')",
            (self.party_id, int(user_id), int(film_id)),
        )

    def count_for_user(self, user_id: int) -> int:
        row = self.db.fetchone("SELECT COUNT(1) AS n FROM assignments WHERE party_id = ? AND user_id = ?", (self.party_id, int(user_id)))
        return int(row["n"]) if row else 0

    def list_for_user(self, user_id: int) -> list[sqlite3.Row]:
        """The person's assignments with their status, alphabetical by title (one row per assignment,
        so a pool film a reviewer-and-judge holds in both rounds appears twice, reviewers' round first)."""
        return self.db.fetchall(
            """
            SELECT f.ia_identifier, f.title, f.creator,
                   EXISTS(SELECT 1 FROM finalists fin WHERE fin.party_id = a.party_id AND fin.film_id = f.id) AS in_judges_pool,
                   a.status, a.round
            FROM assignments a
            JOIN films f ON f.id = a.film_id
            WHERE a.party_id = ? AND a.user_id = ?
            ORDER BY LOWER(COALESCE(f.title, f.ia_identifier)), f.ia_identifier, (a.round = 'judges')
            """,
            (self.party_id, int(user_id)),
        )

    def count_films_needing_reviews(self, reviews_per_film: int) -> int:
        """How many films have fewer than `reviews_per_film` submitted reviewing-round ratings (a film
        nobody holds counts). Zero, with at least one film, means every film has all its reviews."""
        row = self.db.fetchone(
            """
            SELECT COUNT(*) AS n FROM films f
            WHERE (SELECT COUNT(*) FROM assignments a
                   WHERE a.party_id = ? AND a.film_id = f.id AND a.round = 'reviewers' AND a.status = 'rated') < ?
            """,
            (self.party_id, int(reviews_per_film)),
        )
        return int(row["n"])

    def count_in_round(self, round: str) -> int:
        row = self.db.fetchone("SELECT COUNT(1) AS n FROM assignments WHERE party_id = ? AND round = ?", (self.party_id, round))
        return int(row["n"]) if row else 0

    def user_ids_in_round(self, round: str) -> list[int]:
        """Everyone who holds at least one film in this round."""
        return [int(r["user_id"]) for r in self.db.fetchall(
            "SELECT DISTINCT user_id FROM assignments WHERE party_id = ? AND round = ?", (self.party_id, round))]

    def unrated_lengths(self, user_id: int, reviewing_open: bool = True) -> list:
        """The running time (seconds, or None if unknown) of every film the person hasn't rated yet, one per
        assignment. With `reviewing_open=False` (the finalists are chosen) the reviewing round is closed, so its
        unrated films, which can't be rated any more, are left out."""
        return [r["duration_seconds"] for r in self.db.fetchall(
            """
            SELECT f.duration_seconds AS duration_seconds FROM assignments a JOIN films f ON f.id = a.film_id
            WHERE a.party_id = ? AND a.user_id = ? AND a.status != 'rated' AND (? OR a.round = 'judges')
            """, (self.party_id, int(user_id), 1 if reviewing_open else 0))]

    def count_by_round(self, user_id: int) -> dict[str, int]:
        """How many assignments the person holds in each round, e.g. {"reviewers": 25, "judges": 20}
        (a round they have nothing in is missing)."""
        rows = self.db.fetchall("SELECT round, COUNT(1) AS n FROM assignments WHERE party_id = ? AND user_id = ? GROUP BY round", (self.party_id, int(user_id)))
        return {r["round"]: int(r["n"]) for r in rows}

    def count_unrated_reviewing(self, user_id: int) -> int:
        """How many reviewing-round films the person has not rated (used once reviewing is closed)."""
        row = self.db.fetchone(
            "SELECT COUNT(1) AS n FROM assignments WHERE party_id = ? AND user_id = ? AND round = 'reviewers' AND status != 'rated'",
            (self.party_id, int(user_id)),
        )
        return int(row["n"]) if row else 0

    def next_for_user(self, user_id: int, reviewing_open: bool = True, skip: Optional[tuple] = None) -> Optional[sqlite3.Row]:
        """The assignment to show next. The reviewers' round comes before the judges' round; within a
        round, one the person opened but did not finish (oldest first), otherwise a random one that
        has not been opened yet. None when nothing is left. With `reviewing_open=False` (the judges'
        pool has been chosen) the reviewing round is closed, so its unrated films are skipped. `skip` is a (film id, round)
        the person has just moved past: it is left out unless nothing else is left."""
        sql = """
            SELECT f.id AS film_id, a.status, a.round
            FROM assignments a
            JOIN films f ON f.id = a.film_id
            WHERE a.party_id = ? AND a.user_id = ? AND a.status IN ('assigned', 'seen')
              AND (? OR a.round = 'judges')
              {extra}
            ORDER BY (a.round = 'judges') ASC, (a.status = 'seen') DESC, a.seen_at ASC, RANDOM()
            LIMIT 1
            """
        params = (self.party_id, int(user_id), 1 if reviewing_open else 0)
        if skip:
            found = self.db.fetchone(sql.format(extra="AND NOT (a.film_id = ? AND a.round = ?)"), (*params, int(skip[0]), skip[1]))
            if found:
                return found
        return self.db.fetchone(sql.format(extra=""), params)

    def mark_seen(self, user_id: int, film_id: int, round: str) -> None:
        """First time a person opens a film in a round: assigned -> seen. Does nothing otherwise."""
        conn = self.db.connect()
        try:
            with conn:
                conn.execute(
                    "UPDATE assignments SET status = 'seen', seen_at = datetime('now') "
                    "WHERE party_id = ? AND user_id = ? AND film_id = ? AND round = ? AND status = 'assigned'",
                    (self.party_id, int(user_id), int(film_id), round),
                )
        finally:
            conn.close()

    def count(self) -> int:
        row = self.db.fetchone("SELECT COUNT(1) AS n FROM assignments WHERE party_id = ?", (self.party_id,))
        return int(row["n"]) if row else 0

    def add_many(self, pairs: list[tuple[int, int]], round: str = "reviewers") -> int:
        """Give many (user_id, film_id) pairs in one transaction. Returns how many were new."""
        conn = self.db.connect()
        try:
            with conn:
                before = conn.total_changes
                conn.executemany(
                    "INSERT OR IGNORE INTO assignments (party_id, user_id, film_id, round) VALUES (?, ?, ?, ?)",
                    [(self.party_id, int(u), int(f), round) for u, f in pairs],
                )
                return conn.total_changes - before
        finally:
            conn.close()

    def remove_unrated(self, user_id: int, film_id: int, round: Optional[str] = None) -> str:
        """Take a film off a person's list. Returns "removed", "missing", "rated" (a submitted
        rating is final, so its assignment stays) or "ambiguous" (no round given, but the person
        holds the film in both rounds)."""
        conn = self.db.connect()
        try:
            with conn:
                rows = conn.execute(
                    "SELECT round, status FROM assignments WHERE party_id = ? AND user_id = ? AND film_id = ?",
                    (self.party_id, int(user_id), int(film_id))
                ).fetchall()
                if round is not None:
                    rows = [r for r in rows if r["round"] == round]
                if not rows:
                    return "missing"
                if len(rows) > 1:
                    return "ambiguous"
                if rows[0]["status"] == "rated":
                    return "rated"
                conn.execute("DELETE FROM assignments WHERE party_id = ? AND user_id = ? AND film_id = ? AND round = ?",
                             (self.party_id, int(user_id), int(film_id), rows[0]["round"]))
                # a film they no longer hold can't stay their honorable mention
                conn.execute("DELETE FROM honorable_mentions WHERE party_id = ? AND user_id = ? AND film_id = ? AND round = ?",
                             (self.party_id, int(user_id), int(film_id), rows[0]["round"]))
                return "removed"
        finally:
            conn.close()

    def clear_judges_round(self) -> Optional[int]:
        """Remove the unrated judges'-round assignments (when the judges' pool is cleared).
        Returns how many were removed, or None (and changes nothing) if a judge has already
        rated one of them."""
        conn = self.db.connect()
        try:
            with conn:
                rated = conn.execute("SELECT COUNT(*) AS n FROM assignments WHERE party_id = ? AND round = 'judges' AND status = 'rated'",
                                     (self.party_id,)).fetchone()["n"]
                if rated:
                    return None
                conn.execute("DELETE FROM honorable_mentions WHERE party_id = ? AND round = 'judges'", (self.party_id,))
                return conn.execute("DELETE FROM assignments WHERE party_id = ? AND round = 'judges'", (self.party_id,)).rowcount
        finally:
            conn.close()

    def reset_all(self) -> dict:
        """Start this place's reviewing round over: delete every assignment AND every rating and score of this
        place (a rating without its assignment would block handing the film out again), and clear its finalists.
        Other places are untouched. One transaction. Returns the rows deleted per table."""
        conn = self.db.connect()
        try:
            with conn:
                deleted = {"rating_scores": conn.execute(
                    "DELETE FROM rating_scores WHERE rating_id IN (SELECT id FROM ratings WHERE party_id = ?)", (self.party_id,)).rowcount}
                for t in ("ratings", "assignments"):
                    deleted[t] = conn.execute(f"DELETE FROM {t} WHERE party_id = ?", (self.party_id,)).rowcount
                deleted["judges_pool_cleared"] = conn.execute("DELETE FROM finalists WHERE party_id = ?", (self.party_id,)).rowcount
                deleted["honorable_mentions"] = conn.execute("DELETE FROM honorable_mentions WHERE party_id = ?", (self.party_id,)).rowcount   # they point at films people no longer hold
                if conn.execute("SELECT 1 FROM ratings LIMIT 1").fetchone() is None:
                    conn.execute("DELETE FROM sqlite_sequence WHERE name = 'ratings'")    # ids start again only when no rating is left anywhere
            return deleted
        finally:
            conn.close()

    def list_with_people(self) -> list[sqlite3.Row]:
        """Every assignment with the person's email and the film's identifier (for progress views)."""
        return self.db.fetchall(
            """
            SELECT a.user_id, u.email, a.film_id, f.ia_identifier, a.status, a.round
            FROM assignments a
            JOIN users u ON u.id = a.user_id
            JOIN films f ON f.id = a.film_id
            WHERE a.party_id = ?
            ORDER BY f.id, u.email, (a.round = 'judges')
            """,
            (self.party_id,),
        )
