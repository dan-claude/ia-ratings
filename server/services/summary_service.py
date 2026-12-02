import csv
from io import StringIO

from ..categories import CATEGORIES, CATEGORY_KEYS
from ..repositories.assignment_repo import ROUNDS
from ..repositories.rating_repo import RatingRepository
from .csv_utils import csv_safe
from .login_link_service import to_iso

MAX_PAGE = 200


class SummaryService:
    def __init__(self, ratings: RatingRepository):
        self.ratings = ratings

    def admin_ratings_csv(self) -> str:
        """Every submitted rating, one row each, with its round and the person's comment."""
        output = StringIO()
        writer = csv.writer(output)
        writer.writerow([
            "created_at", "user_email", "round", "identifier", "title",
            *[c["key"] for c in CATEGORIES], "total", "comment",
        ])
        for r in self.ratings.list_for_export():
            scores = [r["scores"].get(c["key"]) for c in CATEGORIES]
            writer.writerow([
                r["created_at"], csv_safe(r["user_email"]), r["round"], csv_safe(r["identifier"]), csv_safe(r["title"]),
                *["" if s is None else s for s in scores],
                sum(s for s in scores if s is not None),
                csv_safe(r["comment"]),
            ])
        return output.getvalue()

    # -- the Results page: every rating as a table ----------------------------------------------------

    @staticmethod
    def _check_filters(round, limit, offset):
        if round is not None and round not in ROUNDS:
            raise ValueError("round must be reviewers or judges")
        if limit is not None and not 1 <= limit <= MAX_PAGE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE}")
        if offset < 0:
            raise ValueError("offset can't be negative")

    @staticmethod
    def _row(r: dict) -> dict:
        return {
            "id": r["id"], "user_id": r["user_id"], "email": r["email"], "round": r["round"],
            "identifier": r["identifier"], "title": r["title"],
            "scores": {k: r[k] for k in CATEGORY_KEYS}, "total": r["total"], "comment": r["comment"],
            "created_at": to_iso(r["created_at"]), "updated_at": to_iso(r["updated_at"]), "edited": r["edited"],
        }

    def ratings_table(self, person=None, round=None, q="", has_comment=False, sort="updated", direction="desc",
                      limit=50, offset=0) -> dict:
        """A page of every rating with the filters applied, how many match in all, and the people who have rated
        (for the person filter). ValueError for a bad filter, sort, limit or offset."""
        self._check_filters(round, limit, offset)
        rows, total = self.ratings.search(person, round, q, has_comment, sort, direction, limit, offset)
        return {"rows": [self._row(r) for r in rows], "total": total, "limit": limit, "offset": offset,
                "people": self.ratings.people_with_ratings()}

    def ratings_table_csv(self, person=None, round=None, q="", has_comment=False, sort="updated", direction="desc") -> str:
        """Every rating that matches the filters (not just one page), in the order shown."""
        self._check_filters(round, None, 0)
        rows, _ = self.ratings.search(person, round, q, has_comment, sort, direction, None, 0)
        out = StringIO()
        w = csv.writer(out)
        w.writerow(["last_saved", "first_saved", "edited", "person", "round", "identifier", "title",
                    *CATEGORY_KEYS, "total", "comment"])
        for r in rows:
            w.writerow([r["updated_at"], r["created_at"], "yes" if r["edited"] else "no", csv_safe(r["email"]), r["round"],
                        csv_safe(r["identifier"]), csv_safe(r["title"]), *[r[k] for k in CATEGORY_KEYS], r["total"],
                        csv_safe(r["comment"])])
        return out.getvalue()
