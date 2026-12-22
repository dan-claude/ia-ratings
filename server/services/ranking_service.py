import csv
from fractions import Fraction
from io import StringIO
from typing import Optional

from ..repositories.assignment_repo import AssignmentRepository
from ..repositories.film_repo import FilmRepository
from ..repositories.membership_repo import PartyMembers
from ..repositories.rating_repo import RatingRepository
from ..repositories.user_repo import UserRepository
from .csv_utils import csv_safe
from ..categories import CATEGORY_KEYS
from .distribution_service import DistributionService

DEFAULT_POOL_SIZE = 20


class PoolError(Exception):
    """The judges' pool can't be changed right now; `code` and `extra` go to the client."""

    def __init__(self, code: str, message: str, extra: Optional[dict] = None):
        super().__init__(message)
        self.code = code
        self.extra = extra or {}


def _category_averages(sums: dict[str, int], n: int) -> dict:
    """{category: average} for display (two decimals), or None for each when nobody has rated."""
    return {k: (round(sums.get(k, 0) / n, 2) if n else None) for k in CATEGORY_KEYS}


def _ranked(rows: list[dict]) -> list[dict]:
    """Sort highest average first and give each film a rank (equal averages share a rank: 1, 2, 2, 4).
    Averages are compared exactly (as fractions), never as rounded decimals. Ties are listed
    alphabetically by title so the order is stable. Films nobody has rated come last, unranked."""
    rated = [r for r in rows if r["reviews"] > 0]
    unrated = [r for r in rows if r["reviews"] == 0]
    rated.sort(key=lambda r: (-Fraction(r["total"], r["reviews"]), r["title"].lower(), r["identifier"]))
    unrated.sort(key=lambda r: (r["title"].lower(), r["identifier"]))
    prev, rank = None, 0
    for i, r in enumerate(rated, 1):
        avg = Fraction(r["total"], r["reviews"])
        if avg != prev:
            rank, prev = i, avg
        r["rank"] = rank
    for r in unrated:
        r["rank"] = None
    return rated + unrated


class RankingService:
    """Films ranked by their reviewers' average score, and the judges' pool chosen from the top. **Bound to one place**."""

    def __init__(self, users: UserRepository, films: FilmRepository, assignments: AssignmentRepository,
                 ratings: RatingRepository, distribution: DistributionService, members: PartyMembers, settings=None):
        self.users = users
        self.films = films
        self.assignments = assignments
        self.ratings = ratings
        self.distribution = distribution
        self.members = members
        self.settings = settings        # SettingsService: the number of finalists (default 20), judging on or off

    def finalist_count(self) -> int:
        return self.settings.finalist_count() if self.settings else DEFAULT_POOL_SIZE

    def judging_enabled(self) -> bool:
        return self.settings.judging_enabled() if self.settings else True

    def _need_judging(self) -> None:
        """The finalists and the judging round only exist where the host has them switched on."""
        if not self.judging_enabled():
            raise PoolError("judging_off", "This place has no judging round (the host switched it off).")

    # -- rankings ------------------------------------------------------------

    def rankings(self) -> list[dict]:
        """Every film with its reviewers' average (highest first) and all its details."""
        totals = self.ratings.review_totals()
        by_category = self.ratings.review_category_sums()
        rows = []
        for f in self.films.list_all():
            n, total = totals.get(int(f["id"]), (0, 0))
            cats = by_category.get(int(f["id"]), (0, {}))[1]
            rows.append({
                "id": int(f["id"]),
                "identifier": f["ia_identifier"],
                "title": f["title"] or f["ia_identifier"],
                "creator": f["creator"],
                "description": f["description"],
                "public_domain_works": f["public_domain_works"],
                "ai_disclosure": f["ai_disclosure"],
                "in_judges_pool": bool(f["in_judges_pool"]),
                "added_by_hand": bool(f["added_by_hand"]),
                "reviews": n,
                "total": total,
                # For display only; compare with total / reviews (exact), never with this.
                "average": round(total / n, 2) if n else None,
                "category_averages": _category_averages(cats, n),
            })
        return _ranked(rows)

    def rankings_csv(self) -> str:
        out = StringIO()
        w = csv.writer(out)
        w.writerow(["rank", "title", "creator", "average", *[f"{k}_average" for k in CATEGORY_KEYS], "reviews", "total",
                    "identifier", "description", "public_domain_works", "ai_disclosure", "finalist"])
        for r in self.rankings():
            w.writerow([
                "" if r["rank"] is None else r["rank"], csv_safe(r["title"]), csv_safe(r["creator"] or ""),
                "" if r["average"] is None else r["average"],
                *["" if r["category_averages"][k] is None else r["category_averages"][k] for k in CATEGORY_KEYS],
                r["reviews"], r["total"], csv_safe(r["identifier"]),
                csv_safe(r["description"] or ""), csv_safe(r["public_domain_works"] or ""),
                csv_safe(r["ai_disclosure"] or ""), "yes" if r["in_judges_pool"] else "no",
            ])
        return out.getvalue()

    # -- the Results page: the films table ---------------------------------------------------------

    FILM_SORTS = ("rank", "title", "creator", "reviews", "aesthetic", "sound", "appeal", "total")

    def results_films(self, q: str = "", sort: str = "rank", direction: Optional[str] = None) -> dict:
        """Every film with its reviewers' averages, for the Results table: filtered by `q` (title, creator or
        identifier, ignoring case) and sorted by `sort` (a key of FILM_SORTS). `direction` asc/desc defaults to
        ascending for rank, title and creator and descending for the numbers. Films with no value sort last."""
        if sort not in self.FILM_SORTS:
            raise ValueError(f"sort must be one of: {', '.join(self.FILM_SORTS)}")
        if direction not in (None, "asc", "desc"):
            raise ValueError("dir must be asc or desc")
        direction = direction or ("asc" if sort in ("rank", "title", "creator") else "desc")
        everything = self.rankings()
        q = (q or "").strip().lower()
        rows = [r for r in everything if not q or q in (r["title"] or "").lower() or q in (r["creator"] or "").lower()
                or q in r["identifier"].lower()]

        def value(r):
            return {"rank": r["rank"], "title": (r["title"] or "").lower(), "creator": (r["creator"] or "").lower(),
                    "reviews": r["reviews"], "total": r["average"], **{k: r["category_averages"][k] for k in CATEGORY_KEYS}}[sort]

        present = [r for r in rows if value(r) is not None]
        missing = [r for r in rows if value(r) is None]
        present.sort(key=lambda r: (r["title"].lower(), r["identifier"]))        # equal values stay alphabetical, whichever way
        present.sort(key=value, reverse=direction == "desc")                     # (a stable sort keeps that order for ties)
        rows = present + missing
        return {"total_films": len(everything), "shown": len(rows), "judging_enabled": self.judging_enabled(),
                "finalist_count": self.finalist_count() if self.judging_enabled() else None, "rows": [
            {"rank": r["rank"], "identifier": r["identifier"], "title": r["title"], "creator": r["creator"],
             "reviews": r["reviews"], "average": r["average"], "category_averages": r["category_averages"],
             "in_judges_pool": r["in_judges_pool"], "added_by_hand": r["added_by_hand"]} for r in rows]}

    def results_films_csv(self, q: str = "", sort: str = "rank", direction: Optional[str] = None) -> str:
        out = StringIO()
        w = csv.writer(out)
        w.writerow(["rank", "title", "creator", "reviews", *[f"{k}_average" for k in CATEGORY_KEYS], "total_average", "identifier"])
        for r in self.results_films(q, sort, direction)["rows"]:
            w.writerow(["" if r["rank"] is None else r["rank"], csv_safe(r["title"]), csv_safe(r["creator"] or ""), r["reviews"],
                        *["" if r["category_averages"][k] is None else r["category_averages"][k] for k in CATEGORY_KEYS],
                        "" if r["average"] is None else r["average"], csv_safe(r["identifier"])])
        return out.getvalue()

    # -- the judges' own ranking of the pool ------------------------------------

    def judge_rankings(self) -> dict:
        """The pool films ranked by the judges' average score (so far: only submitted ratings count),
        each with the reviewers' average for comparison. PoolError if there is no pool."""
        self._need_judging()
        reviewers = {r["id"]: r for r in self.rankings()}
        pool = [r for r in reviewers.values() if r["in_judges_pool"]]
        if not pool:
            raise PoolError("no_pool", "There are no finalists yet.")
        totals = self.ratings.judge_totals()
        by_category = self.ratings.judge_category_sums()
        judges = len(self.members.user_ids_with_role("judge"))
        rows = []
        for r in pool:
            n, total = totals.get(r["id"], (0, 0))
            cats = by_category.get(r["id"], (0, {}))[1]
            rows.append({
                "id": r["id"], "identifier": r["identifier"], "title": r["title"], "creator": r["creator"],
                "description": r["description"], "public_domain_works": r["public_domain_works"],
                "ai_disclosure": r["ai_disclosure"],
                "reviews": n, "total": total,                       # the judges' ratings: count and sum
                "average": round(total / n, 2) if n else None,      # display only; compare total / reviews
                "category_averages": _category_averages(cats, n),   # the judges' average in each category
                "reviewers_average": r["average"],
            })
        ranked = _ranked(rows)
        rated = sum(totals.get(r["id"], (0, 0))[0] for r in pool)
        return {
            "judges": judges, "pool_size": len(pool), "ratings": rated,
            "complete": judges > 0 and rated == judges * len(pool),
            "films": ranked,
        }

    def judge_rankings_csv(self) -> str:
        out = StringIO()
        w = csv.writer(out)
        w.writerow(["rank", "title", "creator", "judges_average", *[f"judges_{k}_average" for k in CATEGORY_KEYS],
                    "judges_rated", "reviewers_average", "identifier", "description", "public_domain_works", "ai_disclosure"])
        data = self.judge_rankings()
        for r in data["films"]:
            w.writerow([
                "" if r["rank"] is None else r["rank"], csv_safe(r["title"]), csv_safe(r["creator"] or ""),
                "" if r["average"] is None else r["average"],
                *["" if r["category_averages"][k] is None else r["category_averages"][k] for k in CATEGORY_KEYS],
                r["reviews"],
                "" if r["reviewers_average"] is None else r["reviewers_average"], csv_safe(r["identifier"]),
                csv_safe(r["description"] or ""), csv_safe(r["public_domain_works"] or ""), csv_safe(r["ai_disclosure"] or ""),
            ])
        return out.getvalue()

    # -- judges' pool ----------------------------------------------------------

    def _blocked_by_missing_reviews(self, ranked: list[dict]) -> Optional[PoolError]:
        """D17: nothing can be previewed or confirmed until every film has both its reviews."""
        progress = self.distribution.progress()
        if not ranked:
            return PoolError("no_films", "There are no films yet.")
        needed = progress["overall"]["reviews_per_film"]
        missing = [{"identifier": f["identifier"], "title": f["title"], "rated": f["rated"], "needed": needed}
                   for f in progress["films"] if not f["fully_reviewed"]]
        if not missing:
            return None
        o = progress["overall"]
        return PoolError(
            "reviews_missing",
            f"{o['fully_reviewed']} of {o['films']} films fully reviewed; {o['needing_reviews']} still "
            f"{'needs' if o['needing_reviews'] == 1 else 'need'} at least one review. "
            f"The finalists can be previewed once every film has {'both its reviews' if needed == 2 else f'all {needed} of its reviews'}.",
            {"overall": o, "missing": missing},
        )

    @staticmethod
    def _valid_cut(ranked: list[dict], n: int) -> bool:
        """The film at rank n must score strictly higher than the film after it."""
        if n >= len(ranked):
            return True
        a, b = ranked[n - 1], ranked[n]
        return Fraction(a["total"], a["reviews"]) > Fraction(b["total"], b["reviews"])

    def preview(self, count) -> dict:
        """The films a pool of `count` would hold. Nothing is changed. PoolError if blocked."""
        self._need_judging()
        ranked = self.rankings()
        blocked = self._blocked_by_missing_reviews(ranked)
        if blocked:
            raise blocked
        n = self._parse_count(count, len(ranked))
        valid = self._valid_cut(ranked, n)
        valid_counts = [k for k in range(1, len(ranked) + 1) if self._valid_cut(ranked, k)]
        lower = max((k for k in valid_counts if k < n), default=None)
        higher = min((k for k in valid_counts if k > n), default=None)
        return {
            "count": n,
            "valid": valid,
            "films": ranked[:n],
            "tie": None if valid else {
                "message": f"Film {n} and film {n + 1} have exactly the same average score, so the cut-off would be unfair.",
                "nearest_valid_counts": {"lower": lower, "higher": higher},
            },
            "pool_exists": any(r["in_judges_pool"] for r in ranked),
            "total_films": len(ranked),
        }

    def _parse_count(self, count, total: int) -> int:
        if count is None:
            return min(self.finalist_count(), total)
        if isinstance(count, bool) or not isinstance(count, int):
            raise ValueError("count must be a whole number")
        if not 1 <= count <= total:
            raise ValueError(f"count must be between 1 and {total}")
        return count

    def confirm(self, count, add=None, remove=None) -> dict:
        """Make the top `count` films the finalists, less any in `remove` and plus any in `add` (film
        identifiers; an added film is marked "added by hand"). This closes the reviewing round but gives the
        films to nobody: `assign_pool` does that, and the judges' email is sent separately. The tie rule
        applies to the automatic top `count`; adding the tied films by hand is the way out of a tie.
        ValueError for a bad `add` / `remove` (unknown film, a film that isn't in the top `count`)."""
        pv = self.preview(count)          # same checks as the preview: blocked (reviews missing), bad count
        if pv["pool_exists"]:
            raise PoolError("pool_already_set", "The finalists are already set. Clear them first to choose again.")
        if not pv["valid"]:
            raise PoolError("tie_at_cutoff", pv["tie"]["message"], {"tie": pv["tie"]})
        add = self._identifiers(add, "add")
        remove = self._identifiers(remove, "remove")
        top = {f["identifier"]: f for f in pv["films"]}
        for ident in remove:
            if ident not in top:
                raise ValueError(f"Can't remove {ident}: it is not one of the top {pv['count']} films")
        clash = [i for i in add if i in remove]
        if clash:
            raise ValueError(f"{clash[0]} can't be both added and removed")
        everything = {f["identifier"]: f for f in self.rankings()}
        unknown = [i for i in add if i not in everything]
        if unknown:
            raise ValueError(f"Unknown film: {unknown[0]}")
        added = [i for i in add if i not in top]             # one already in the top films needs no adding
        chosen = [f["id"] for i, f in top.items() if i not in remove] + [everything[i]["id"] for i in added]
        if not chosen:
            raise ValueError("The finalists need at least one film")
        self.films.set_judges_pool(chosen, [everything[i]["id"] for i in added])
        return {"count": len(chosen), "automatic": len(top) - len(remove), "added": added, "removed": remove}

    def edit_finalists(self, add=None, remove=None) -> dict:
        """Add films (marked "added by hand") to the confirmed finalists and take films out, as long as no judge has
        been given the finalists yet (after that the judges' lists would change under them). A film that is a
        finalist already is ignored by `add`; `remove` must name current finalists and can't take them all.
        PoolError `no_pool` / `finalists_given`; ValueError for a bad list or an unknown film."""
        self._need_judging()
        add = self._identifiers(add, "add")
        remove = self._identifiers(remove, "remove")
        everything = {f["identifier"]: f for f in self.rankings()}
        current = {i for i, f in everything.items() if f["in_judges_pool"]}
        if not current:
            raise PoolError("no_pool", "There are no finalists yet.")
        if self.assignments.count_in_round("judges") > 0:
            raise PoolError("finalists_given", "The judges already have the finalists, so they can't be changed any more.")
        unknown = [i for i in add if i not in everything]
        if unknown:
            raise ValueError(f"Unknown film: {unknown[0]}")
        not_finalists = [i for i in remove if i not in current]
        if not_finalists:
            raise ValueError(f"Can't remove {not_finalists[0]}: it is not a finalist")
        clash = [i for i in add if i in remove]
        if clash:
            raise ValueError(f"{clash[0]} can't be both added and removed")
        added = [i for i in add if i not in current]
        if len(current) - len(remove) + len(added) < 1:
            raise ValueError("The finalists need at least one film")
        self.films.remove_from_judges_pool([everything[i]["id"] for i in remove])
        self.films.add_to_judges_pool([everything[i]["id"] for i in added])
        return {"count": len(current) - len(remove) + len(added), "added": added, "removed": remove}

    @staticmethod
    def _identifiers(value, name: str) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError(f"{name} must be a list of film identifiers")
        return list(dict.fromkeys(value))

    def assign_pool(self) -> dict:
        """Give every pool film to every judge in the judges' round (idempotent). A judge who also
        reviewed a pool film still gets it here and rates it again, separately: their reviewing rating
        stays as it is and is never added to their judging rating."""
        self._need_judging()
        pool = [f for f in self.films.list_all() if f["in_judges_pool"]]
        if not pool:
            raise PoolError("no_pool", "There are no finalists yet.")
        judges = self.members.user_ids_with_role("judge")
        pairs = [(j, int(f["id"])) for j in judges for f in pool]
        return {"judges": len(judges), "films": len(pool), "assigned": self.assignments.add_many(pairs, "judges")}

    def clear_pool(self) -> dict:
        self._need_judging()
        removed = self.assignments.clear_judges_round()
        if removed is None:
            raise PoolError("judges_have_rated", "Judges have already rated finalist films, so the finalists can't be cleared. "
                                                 "Use the full distribution reset to start over.")
        self.films.set_judges_pool([])
        return {"removed_assignments": removed}

    def pool_status(self) -> dict:
        self._need_judging()
        ranked = self.rankings()
        pool = [r for r in ranked if r["in_judges_pool"]]
        progress = self.distribution.progress()
        per_judge: dict[int, dict] = {}
        pool_ids = {r["identifier"] for r in pool}
        for f in progress["films"]:
            if f["identifier"] in pool_ids:
                for a in f["assignees"]:
                    if a["round"] == "judges":      # a judge's reviewing-round copy is a different assignment
                        per_judge.setdefault(a["user_id"], {})[f["identifier"]] = a["status"]
        judges = []
        for u in self.members.users_with_role("judge"):
            statuses = per_judge.get(int(u["id"]), {})
            counts = {s: sum(1 for v in statuses.values() if v == s) for s in ("assigned", "seen", "rated")}
            judges.append({"id": int(u["id"]), "email": u["email"], "films": len(statuses), **counts})
        return {"exists": bool(pool), "films": pool, "judges": judges}
