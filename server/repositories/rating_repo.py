from typing import Optional

from ..db import Database


class RatingRepository:
    def __init__(self, db: Database):
        self.db = db

    def submit(self, user_id: int, film_id: int, round: str, scores: dict[str, int], comment: str) -> dict:
        """Create the person's rating of a film in one round, or replace it if they already have one,
        and mark that assignment `rated`.

        The rating row, its scores and the status change are one transaction, so a crash can't leave
        half of it, and two saves of the same copy can't interleave (the last one wins). Replacing swaps
        every score and the comment and sets `updated_at`; saving exactly what is already stored changes
        nothing (so it is never shown as an edit). Returns `{"id": rating_id, "saved": ...}` where
        `saved` is "created", "updated" or "unchanged". Raises LookupError if the film isn't assigned
        to the person in that round.
        """
        conn = self.db.connect()
        try:
            # IMMEDIATE: take the write lock first so two saves of one film can't interleave.
            conn.execute("BEGIN IMMEDIATE")
            try:
                a = conn.execute(
                    "SELECT status FROM assignments WHERE user_id = ? AND film_id = ? AND round = ?",
                    (user_id, film_id, round),
                ).fetchone()
                if a is None:
                    raise LookupError("This film is not assigned to you")
                row = conn.execute(
                    "SELECT id, comment FROM ratings WHERE user_id = ? AND film_id = ? AND round = ?",
                    (user_id, film_id, round),
                ).fetchone()
                if row is None:
                    cur = conn.execute(
                        "INSERT INTO ratings (user_id, film_id, round, comment) VALUES (?, ?, ?, ?)",
                        (user_id, film_id, round, comment),
                    )
                    rating_id, saved = int(cur.lastrowid), "created"
                    conn.executemany(
                        "INSERT INTO rating_scores (rating_id, category, score) VALUES (?, ?, ?)",
                        [(rating_id, key, n) for key, n in scores.items()],
                    )
                    conn.execute(
                        "UPDATE assignments SET status = 'rated', rated_at = datetime('now'), "
                        "seen_at = COALESCE(seen_at, datetime('now')) WHERE user_id = ? AND film_id = ? AND round = ?",
                        (user_id, film_id, round),
                    )
                else:
                    rating_id = int(row["id"])
                    old = {r["category"]: int(r["score"]) for r in conn.execute(
                        "SELECT category, score FROM rating_scores WHERE rating_id = ?", (rating_id,))}
                    if old == scores and row["comment"] == comment:
                        saved = "unchanged"
                    else:
                        saved = "updated"
                        conn.execute("UPDATE ratings SET comment = ?, updated_at = datetime('now') WHERE id = ?",
                                     (comment, rating_id))
                        conn.execute("DELETE FROM rating_scores WHERE rating_id = ?", (rating_id,))
                        conn.executemany(
                            "INSERT INTO rating_scores (rating_id, category, score) VALUES (?, ?, ?)",
                            [(rating_id, key, n) for key, n in scores.items()],
                        )
                conn.commit()
                return {"id": rating_id, "saved": saved}
            except BaseException:
                conn.rollback()
                raise
        finally:
            conn.close()

    def get_for_user_film(self, user_id: int, film_id: int, round: str = "reviewers") -> Optional[dict]:
        """The person's submitted rating of a film in one round: {"scores": {key: n}, "comment": str}, or None."""
        row = self.db.fetchone(
            "SELECT id, comment FROM ratings WHERE user_id = ? AND film_id = ? AND round = ?", (user_id, film_id, round)
        )
        if not row:
            return None
        scores = self.db.fetchall("SELECT category, score FROM rating_scores WHERE rating_id = ?", (row["id"],))
        return {"scores": {r["category"]: int(r["score"]) for r in scores}, "comment": row["comment"]}

    def list_for_user_round(self, user_id: int, round: str) -> list[dict]:
        """One person's own submitted ratings in one round: film details, scores by category and the
        comment. The other round's ratings (the same film can be rated once in each) are not included,
        and the judging round only has the pool films."""
        rows = self.db.fetchall(
            """
            SELECT r.id AS rating_id, r.comment, f.ia_identifier AS identifier, f.title AS title, f.creator AS creator,
                   r.round AS round
            FROM ratings r
            JOIN films f ON f.id = r.film_id
            WHERE r.user_id = ? AND r.round = ? AND (r.round = 'reviewers' OR f.in_judges_pool = 1)
            """,
            (int(user_id), round),
        )
        scores: dict[int, dict[str, int]] = {}
        for s in self.db.fetchall(
            "SELECT s.rating_id, s.category, s.score FROM rating_scores s JOIN ratings r ON r.id = s.rating_id WHERE r.user_id = ?",
            (int(user_id),),
        ):
            scores.setdefault(int(s["rating_id"]), {})[s["category"]] = int(s["score"])
        return [{**{k: r[k] for k in r.keys()}, "scores": scores.get(int(r["rating_id"]), {})} for r in rows]

    def review_totals(self) -> dict[int, tuple[int, int]]:
        """film_id -> (number of reviewers'-round ratings, sum of all their scores).

        Judges'-round ratings are left out, so the reviewers' average is stable once the judges
        start. A person's score for a film is the sum of their three category scores, so
        total / count is the film's average score (3-30), kept as two integers for exact comparison.
        """
        rows = self.db.fetchall(
            """
            SELECT r.film_id AS film_id, COUNT(DISTINCT r.id) AS n, SUM(s.score) AS total
            FROM ratings r
            JOIN rating_scores s ON s.rating_id = r.id
            WHERE r.round = 'reviewers'
            GROUP BY r.film_id
            """
        )
        return {int(r["film_id"]): (int(r["n"]), int(r["total"])) for r in rows}

    def _category_sums(self, round: str) -> dict[int, tuple[int, dict[str, int]]]:
        # The judging round only counts pool films and people who still hold the judge role (as judge_totals does).
        extra = ("JOIN users u ON u.id = r.user_id AND u.is_judge = 1 "
                 "JOIN films f ON f.id = r.film_id AND f.in_judges_pool = 1") if round == "judges" else ""
        rows = self.db.fetchall(
            f"""
            SELECT r.film_id AS film_id, s.category AS category, COUNT(DISTINCT r.id) AS n, SUM(s.score) AS total
            FROM ratings r
            {extra}
            JOIN rating_scores s ON s.rating_id = r.id
            WHERE r.round = ?
            GROUP BY r.film_id, s.category
            """,
            (round,),
        )
        out: dict[int, tuple[int, dict[str, int]]] = {}
        for r in rows:
            n, cats = out.get(int(r["film_id"]), (0, {}))
            out[int(r["film_id"])] = (int(r["n"]), {**cats, r["category"]: int(r["total"])})
        return out

    def review_category_sums(self) -> dict[int, tuple[int, dict[str, int]]]:
        """film_id -> (number of reviewers'-round ratings, {category: sum of that category's scores})."""
        return self._category_sums("reviewers")

    def judge_category_sums(self) -> dict[int, tuple[int, dict[str, int]]]:
        """The same for the judging round (pool films, people who still hold the judge role)."""
        return self._category_sums("judges")

    def judge_totals(self) -> dict[int, tuple[int, int]]:
        """film_id -> (number of judges' ratings, sum of all their scores) for judges' pool films.

        Only judges'-round ratings count (a judge's reviewing-round rating of the same film is
        separate and is never added in), and only people who still hold the judge role.
        """
        rows = self.db.fetchall(
            """
            SELECT r.film_id AS film_id, COUNT(DISTINCT r.id) AS n, SUM(s.score) AS total
            FROM ratings r
            JOIN films f ON f.id = r.film_id AND f.in_judges_pool = 1
            JOIN users u ON u.id = r.user_id AND u.is_judge = 1
            JOIN rating_scores s ON s.rating_id = r.id
            WHERE r.round = 'judges'
            GROUP BY r.film_id
            """
        )
        return {int(r["film_id"]): (int(r["n"]), int(r["total"])) for r in rows}

    def list_for_export(self) -> list[dict]:
        """Every submitted rating, newest first: who, which film, scores by category, comment."""
        rows = self.db.fetchall(
            """
            SELECT r.id AS rating_id, r.created_at, r.updated_at, r.round, r.comment, u.email AS user_email,
                   f.ia_identifier AS identifier, f.title AS title
            FROM ratings r
            JOIN users u ON u.id = r.user_id
            JOIN films f ON f.id = r.film_id
            ORDER BY r.created_at DESC, r.id DESC
            """
        )
        scores: dict[int, dict[str, int]] = {}
        for s in self.db.fetchall("SELECT rating_id, category, score FROM rating_scores"):
            scores.setdefault(int(s["rating_id"]), {})[s["category"]] = int(s["score"])
        return [{**{k: r[k] for k in r.keys()}, "scores": scores.get(int(r["rating_id"]), {})} for r in rows]
