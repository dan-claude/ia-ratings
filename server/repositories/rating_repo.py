from typing import Optional

from ..db import Database


class RatingRepository:
    """Ratings and their scores. **Bound to one place** (the main contest or one watch party): every query only sees
    and changes that place's ratings, and one can't be built without naming the party."""

    def __init__(self, db: Database, party_id: int):
        self.db = db
        self.party_id = int(party_id)

    def for_party(self, party_id: int) -> "RatingRepository":
        return RatingRepository(self.db, party_id)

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
                    "SELECT status FROM assignments WHERE party_id = ? AND user_id = ? AND film_id = ? AND round = ?",
                    (self.party_id, user_id, film_id, round),
                ).fetchone()
                if a is None:
                    raise LookupError("This film is not assigned to you")
                row = conn.execute(
                    "SELECT id, comment FROM ratings WHERE party_id = ? AND user_id = ? AND film_id = ? AND round = ?",
                    (self.party_id, user_id, film_id, round),
                ).fetchone()
                if row is None:
                    cur = conn.execute(
                        "INSERT INTO ratings (party_id, user_id, film_id, round, comment) VALUES (?, ?, ?, ?, ?)",
                        (self.party_id, user_id, film_id, round, comment),
                    )
                    rating_id, saved = int(cur.lastrowid), "created"
                    conn.executemany(
                        "INSERT INTO rating_scores (rating_id, category, score) VALUES (?, ?, ?)",
                        [(rating_id, key, n) for key, n in scores.items()],
                    )
                    conn.execute(
                        "UPDATE assignments SET status = 'rated', rated_at = datetime('now'), "
                        "seen_at = COALESCE(seen_at, datetime('now')) WHERE party_id = ? AND user_id = ? AND film_id = ? AND round = ?",
                        (self.party_id, user_id, film_id, round),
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
            "SELECT id, comment FROM ratings WHERE party_id = ? AND user_id = ? AND film_id = ? AND round = ?",
            (self.party_id, user_id, film_id, round)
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
            WHERE r.party_id = ? AND r.user_id = ? AND r.round = ?
              AND (r.round = 'reviewers' OR EXISTS(SELECT 1 FROM finalists fin WHERE fin.party_id = r.party_id AND fin.film_id = r.film_id))
            """,
            (self.party_id, int(user_id), round),
        )
        scores: dict[int, dict[str, int]] = {}
        for s in self.db.fetchall(
            "SELECT s.rating_id, s.category, s.score FROM rating_scores s JOIN ratings r ON r.id = s.rating_id "
            "WHERE r.party_id = ? AND r.user_id = ?",
            (self.party_id, int(user_id)),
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
            WHERE r.party_id = ? AND r.round = 'reviewers'
            GROUP BY r.film_id
            """,
            (self.party_id,),
        )
        return {int(r["film_id"]): (int(r["n"]), int(r["total"])) for r in rows}

    def _category_sums(self, round: str) -> dict[int, tuple[int, dict[str, int]]]:
        # The judging round only counts pool films and people who still hold the judge role (as judge_totals does).
        extra = ("JOIN memberships m ON m.party_id = r.party_id AND m.user_id = r.user_id AND m.role = 'judge' "
                 "JOIN finalists fin ON fin.party_id = r.party_id AND fin.film_id = r.film_id") if round == "judges" else ""
        rows = self.db.fetchall(
            f"""
            SELECT r.film_id AS film_id, s.category AS category, COUNT(DISTINCT r.id) AS n, SUM(s.score) AS total
            FROM ratings r
            {extra}
            JOIN rating_scores s ON s.rating_id = r.id
            WHERE r.party_id = ? AND r.round = ?
            GROUP BY r.film_id, s.category
            """,
            (self.party_id, round),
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
            JOIN finalists fin ON fin.party_id = r.party_id AND fin.film_id = r.film_id
            JOIN memberships m ON m.party_id = r.party_id AND m.user_id = r.user_id AND m.role = 'judge'
            JOIN rating_scores s ON s.rating_id = r.id
            WHERE r.party_id = ? AND r.round = 'judges'
            GROUP BY r.film_id
            """,
            (self.party_id,),
        )
        return {int(r["film_id"]): (int(r["n"]), int(r["total"])) for r in rows}

    # Columns the ratings table can be sorted by (the value is the SQL used, on the inner query's columns).
    # Sorting by round: inside a round the highest total comes first, then the film title.
    _TIE_BREAK = {"round": "total DESC, LOWER(title), "}
    SORTS = {"updated": "updated_at", "created": "created_at", "person": "LOWER(email)", "round": "round",
             "film": "LOWER(title)", "total": "total", "aesthetic": "aesthetic", "sound": "sound", "appeal": "appeal"}

    def search(self, person: Optional[int] = None, round: Optional[str] = None, q: str = "", has_comment: bool = False,
               sort: str = "updated", direction: str = "desc", limit: Optional[int] = 50, offset: int = 0) -> tuple[list[dict], int]:
        """Every rating, filtered, sorted and paged, for the admin's Results table. Returns (rows, how many match
        before paging). `q` matches the film's title or identifier, the person's email or the comment, ignoring case.
        `sort` must be a key of SORTS and `direction` asc or desc (ValueError otherwise); `limit` None means all."""
        if sort not in self.SORTS:
            raise ValueError(f"sort must be one of: {', '.join(self.SORTS)}")
        if direction not in ("asc", "desc"):
            raise ValueError("dir must be asc or desc")
        where, params = ["r.party_id = ?"], [self.party_id]
        if person is not None:
            where.append("r.user_id = ?"); params.append(int(person))
        if round is not None:
            where.append("r.round = ?"); params.append(round)
        if has_comment:
            where.append("r.comment != ''")
        q = (q or "").strip().lower()
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where.append("(LOWER(f.title) LIKE ? ESCAPE '\\' OR LOWER(f.ia_identifier) LIKE ? ESCAPE '\\' "
                         "OR LOWER(u.email) LIKE ? ESCAPE '\\' OR LOWER(r.comment) LIKE ? ESCAPE '\\')")
            params += [like] * 4
        base = f"""
            FROM ratings r JOIN users u ON u.id = r.user_id JOIN films f ON f.id = r.film_id
            WHERE {' AND '.join(where)}
        """
        total = int(self.db.fetchone("SELECT COUNT(*) AS n " + base, params)["n"])
        score = "(SELECT score FROM rating_scores s WHERE s.rating_id = r.id AND s.category = '{}')"
        inner = f"""
            SELECT r.id AS id, r.user_id AS user_id, u.email AS email, r.round AS round, r.comment AS comment,
                   r.created_at AS created_at, r.updated_at AS updated_at,
                   f.ia_identifier AS identifier, COALESCE(NULLIF(f.title, ''), f.ia_identifier) AS title,
                   {score.format('aesthetic')} AS aesthetic, {score.format('sound')} AS sound, {score.format('appeal')} AS appeal
            {base}
        """
        sql = (f"SELECT *, COALESCE(aesthetic, 0) + COALESCE(sound, 0) + COALESCE(appeal, 0) AS total FROM ({inner}) "
               f"ORDER BY {self.SORTS[sort]} {direction.upper()}, {self._TIE_BREAK.get(sort, '')}id DESC")
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params = params + [int(limit), int(offset)]
        rows = [{**{k: r[k] for k in r.keys()}, "edited": r["updated_at"] != r["created_at"]} for r in self.db.fetchall(sql, params)]
        return rows, total

    def people_with_ratings(self) -> list[dict]:
        """Everyone who has submitted a rating (id and email), for the Results table's person filter."""
        return [{"id": int(r["id"]), "email": r["email"]} for r in self.db.fetchall(
            "SELECT DISTINCT u.id AS id, u.email AS email FROM ratings r JOIN users u ON u.id = r.user_id "
            "WHERE r.party_id = ? ORDER BY LOWER(u.email)", (self.party_id,))]

    def list_for_export(self) -> list[dict]:
        """Every submitted rating, newest first: who, which film, scores by category, comment."""
        rows = self.db.fetchall(
            """
            SELECT r.id AS rating_id, r.created_at, r.updated_at, r.round, r.comment, u.email AS user_email,
                   f.ia_identifier AS identifier, f.title AS title
            FROM ratings r
            JOIN users u ON u.id = r.user_id
            JOIN films f ON f.id = r.film_id
            WHERE r.party_id = ?
            ORDER BY r.created_at DESC, r.id DESC
            """,
            (self.party_id,),
        )
        scores: dict[int, dict[str, int]] = {}
        for s in self.db.fetchall("SELECT s.rating_id, s.category, s.score FROM rating_scores s "
                                  "JOIN ratings r ON r.id = s.rating_id WHERE r.party_id = ?", (self.party_id,)):
            scores.setdefault(int(s["rating_id"]), {})[s["category"]] = int(s["score"])
        return [{**{k: r[k] for k in r.keys()}, "scores": scores.get(int(r["rating_id"]), {})} for r in rows]
