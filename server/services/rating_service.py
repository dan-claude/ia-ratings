import csv
from io import StringIO
from typing import Optional

from ..categories import CATEGORIES, CATEGORY_KEYS, MAX_COMMENT_LENGTH, MAX_SCORE, MIN_SCORE
from ..repositories.assignment_repo import ROUNDS, AssignmentRepository
from ..repositories.film_repo import FilmRepository
from ..repositories.membership_repo import PartyMembers
from ..repositories.rating_repo import RatingRepository
from .csv_utils import csv_safe
from .ia_service import ARCHIVE_PROBLEMS


class NothingToRate(Exception):
    """There is no film to show; `code` says why (the API sends it to the client)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class RatingLocked(Exception):
    """The reviewing round is closed: the judges' pool has been chosen from the reviewers' scores, so
    reviewing ratings can't be added or changed any more. `code` goes to the client."""

    code = "reviewing_closed"

    def __init__(self):
        super().__init__("Reviewing is closed: the finalists have been chosen, so reviewing scores can't be changed.")


class RatingService:
    """What a reviewer or judge sees and does: open their next film, submit scores and a comment.

    Only people holding the reviewer or judge role **in this place** take part (admin or host alone does not
    rate), and only on films assigned to them. **Bound to one place** (the main contest or a watch party).
    """

    def __init__(self, films: FilmRepository, assignments: AssignmentRepository, ratings: RatingRepository,
                 members: PartyMembers, settings=None, read_only=None):
        self.films = films
        self.assignments = assignments
        self.ratings = ratings
        self.members = members
        self.settings = settings        # SettingsService (the watch-time switch); optional
        self.read_only = read_only or (lambda: False)     # True while the place is closed: looking at a film marks nothing

    @staticmethod
    def list_categories() -> list[dict]:
        return [{**c, "min": MIN_SCORE, "max": MAX_SCORE} for c in CATEGORIES]

    def _can_rate(self, user_id: int) -> bool:
        return self.members.can_rate(user_id)

    def _reviewing_closed(self) -> bool:
        """The judges' pool exists, so the reviewing round is closed (clearing the pool reopens it)."""
        return self.films.count_in_judges_pool() > 0

    def _locked(self, round: str) -> bool:
        return round == "reviewers" and self._reviewing_closed()

    def _resolve(self, user_id: int, film_id: int, round: Optional[str]):
        """The person's assignment of a film in `round`, or None if they don't have it. With no round
        given: their reviewing-round copy if they have one, otherwise their judging-round copy.
        ValueError if `round` isn't a round."""
        if round is not None and round not in ROUNDS:
            raise ValueError("round must be 'reviewers' or 'judges'")
        rows = self.assignments.rounds_for(user_id, film_id)      # reviewers' round first
        if round is None:
            return rows[0] if rows else None
        return next((r for r in rows if r["round"] == round), None)

    def _film_payload(self, film, user_id: int, status: str, round: str) -> dict:
        payload = {
            "identifier": film["ia_identifier"],
            "title": film["title"] or film["ia_identifier"],
            "creator": film["creator"],
            "description": film["description"],
            "publicDomainWorks": film["public_domain_works"],
            "aiDisclosure": film["ai_disclosure"],
            "archiveUrl": f"https://archive.org/details/{film['ia_identifier']}",
            "embedUrl": f"https://archive.org/embed/{film['ia_identifier']}",
            "status": status,
            "round": round,
            "locked": self._locked(round),     # true: shown but can't be rated or changed (reviewing is closed)
            # What archive.org said when the admin last checked the film: null (never checked) or "ok" mean nothing is known to
            # be wrong; otherwise `archiveProblem` says in words why the player will not show it (scoring stays allowed).
            "archiveStatus": film["archive_status"],
            "archiveProblem": ARCHIVE_PROBLEMS.get(film["archive_status"]),
        }
        if status == "rated":
            payload["rating"] = self.ratings.get_for_user_film(user_id, int(film["id"]), round)
        return payload

    def my_films(self, user_id: int) -> Optional[list[dict]]:
        """Every film assigned to the person with its status (assigned / seen / rated), or None if
        they hold neither the reviewer nor the judge role. Listing a film does not mark it seen."""
        if not self._can_rate(user_id):
            return None
        closed = self._reviewing_closed()
        return [{
            "identifier": r["ia_identifier"],
            "title": r["title"] or r["ia_identifier"],
            "creator": r["creator"],
            "status": r["status"],
            "round": r["round"],
            "in_judges_pool": bool(r["in_judges_pool"]),
            "locked": closed and r["round"] == "reviewers",
        } for r in self.assignments.list_for_user(user_id)]

    def watch_time(self, user_id: int) -> dict:
        """What is left to watch: `{"enabled": False}` when the admin switched the figure off, else
        `{"enabled": True, "seconds_left": n, "unknown_films": k}`: the known running time of every film the person
        hasn't rated yet (a reviewing copy that has been closed no longer counts) and how many of them have no
        known length. Only the person's own films."""
        if self.settings is not None and not self.settings.watch_time_enabled():
            return {"enabled": False}
        lengths = self.assignments.unrated_lengths(user_id, reviewing_open=not self._reviewing_closed())
        return {"enabled": True, "seconds_left": sum(n for n in lengths if n), "unknown_films": sum(1 for n in lengths if not n)}

    def get_next_film(self, user_id: int, skip: Optional[str] = None, skip_round: Optional[str] = None) -> dict:
        """The film to rate next (opening it marks it `seen`). Raises NothingToRate when none. `skip` (an identifier, with its
        round) is a film the person just moved past without rating: it is not chosen again right away unless it is all
        they have left."""
        if not self._can_rate(user_id):
            raise NothingToRate("no_role", "Your account doesn't have a reviewing role yet. Ask an admin to give you one.")
        if self.films.count() == 0:
            raise NothingToRate("no_films", "The film database hasn't been set up yet. An admin needs to import the films.")
        if self.assignments.count_for_user(user_id) == 0:
            raise NothingToRate("no_assignments", "No films have been assigned to you yet.")
        closed = self._reviewing_closed()
        skipped = self.films.get_by_identifier(skip) if skip else None
        nxt = self.assignments.next_for_user(user_id, reviewing_open=not closed,
                                             skip=(int(skipped["id"]), skip_round) if skipped and skip_round in ROUNDS else None)
        if not nxt:
            if closed and self.assignments.count_unrated_reviewing(user_id) > 0:
                raise NothingToRate("reviewing_closed", "Reviewing is closed: the finalists have been chosen, so the "
                                                        "films you hadn't rated can't be rated any more.")
            raise NothingToRate("all_rated", "You've rated every film assigned to you — thank you!")
        film = self.films.get_by_id(int(nxt["film_id"]))
        if not self.read_only():
            self.assignments.mark_seen(user_id, int(film["id"]), nxt["round"])
        return self._film_payload(film, user_id, "seen", nxt["round"])

    def get_film(self, user_id: int, identifier: str, round: Optional[str] = None) -> Optional[dict]:
        """One of the person's own films in one round (opening an unopened one marks it `seen`), else
        None. Without `round`: the reviewing copy if they have one, otherwise the judging copy.
        ValueError for a bad round."""
        if not self._can_rate(user_id):
            return None
        film = self.films.get_by_identifier(identifier)
        a = self._resolve(user_id, int(film["id"]), round) if film else None
        if not a:
            return None
        locked = self._locked(a["round"]) or self.read_only()
        if a["status"] == "assigned" and not locked:        # (a closed film is only looked at, not "opened")
            self.assignments.mark_seen(user_id, int(film["id"]), a["round"])
        status = "seen" if a["status"] == "assigned" and not locked else a["status"]
        return self._film_payload(film, user_id, status, a["round"])

    ROUND_LABELS = {"reviewers": "Reviewing", "judges": "Judging"}

    def _ranked_rows(self, user_id: int, round: str) -> list[dict]:
        """The person's own rated films in one round, highest total first. Equal totals share a rank
        (1, 2, 2, 4) and are listed alphabetically by title."""
        rows = []
        for r in self.ratings.list_for_user_round(user_id, round):
            scores = [r["scores"].get(k) for k in CATEGORY_KEYS]
            rows.append({
                "identifier": r["identifier"],
                "title": r["title"] or r["identifier"],
                "creator": r["creator"],
                "archiveUrl": f"https://archive.org/details/{r['identifier']}",
                "scores": {k: r["scores"].get(k) for k in CATEGORY_KEYS},
                "total": sum(s for s in scores if s is not None),
                "comment": r["comment"],
                "round": round,
            })
        rows.sort(key=lambda r: (-r["total"], r["title"].lower(), r["identifier"]))
        prev, rank = None, 0
        for i, r in enumerate(rows, 1):
            if r["total"] != prev:
                rank, prev = i, r["total"]
            r["rank"] = rank
        return rows

    def my_results(self, user_id: int) -> Optional[dict]:
        """The person's own ranked films, one block per round they hold films in (reviewing first). Each
        round is ranked on its own and the rounds are never mixed or added together. None if they hold
        neither the reviewer nor the judge role. Only the caller's own scores and comments are returned."""
        if not self._can_rate(user_id):
            return None
        held = self.assignments.count_by_round(user_id)
        closed = self._reviewing_closed()
        blocks = []
        for rnd in ROUNDS:
            assigned = held.get(rnd, 0)
            if not assigned:
                continue
            rows = self._ranked_rows(user_id, rnd)
            blocks.append({
                "round": rnd, "label": self.ROUND_LABELS[rnd],
                "assigned": assigned, "rated": len(rows), "complete": len(rows) == assigned,
                "locked": rnd == "reviewers" and closed,       # reviewing scores can't be changed any more
                "films": rows,
            })
        return {"rounds": blocks}

    def my_results_csv(self, user_id: int, round: Optional[str] = None) -> Optional[str]:
        """The same lists as a CSV (every round, or just `round`), with a `round` column. None if the
        person can't rate; ValueError for a bad round."""
        if round is not None and round not in ROUNDS:
            raise ValueError("round must be 'reviewers' or 'judges'")
        data = self.my_results(user_id)
        if data is None:
            return None
        out = StringIO()
        w = csv.writer(out)
        w.writerow(["round", "rank", "title", "creator", *CATEGORY_KEYS, "total", "comment"])
        for block in data["rounds"]:
            if round is not None and block["round"] != round:
                continue
            for r in block["films"]:
                w.writerow([block["round"], r["rank"], csv_safe(r["title"]), csv_safe(r["creator"] or ""),
                            *[r["scores"][k] for k in CATEGORY_KEYS], r["total"], csv_safe(r["comment"])])
        return out.getvalue()

    def submit_rating(self, user_id: int, identifier: str, scores, comment=None, round: Optional[str] = None) -> dict:
        """Save the person's rating of a film in one round: the first time it is created, after that it
        is replaced (scores can be changed). Returns `{"total": <sum of the categories>, "saved":
        "created" | "updated" | "unchanged"}`. Without `round` it is the reviewing copy if they have one,
        else the judging copy. Reviewing ratings can't be added or changed once the judges' pool exists.

        ValueError: bad input (400). LookupError: not your film (404). RatingLocked: (409).
        """
        if not isinstance(scores, dict):
            raise ValueError("scores object required")
        unknown = [k for k in scores if k not in CATEGORY_KEYS]
        if unknown:
            raise ValueError(f"Unknown category: {unknown[0]}")
        validated: dict[str, int] = {}
        for key in CATEGORY_KEYS:
            if key not in scores:
                raise ValueError(f"Missing score for: {key}")
            n = scores[key]
            if isinstance(n, bool) or not isinstance(n, int):
                raise ValueError(f"Score for {key} must be a whole number")
            if not MIN_SCORE <= n <= MAX_SCORE:
                raise ValueError(f"Score for {key} must be {MIN_SCORE}-{MAX_SCORE}")
            validated[key] = n

        if comment is None:
            comment = ""
        if not isinstance(comment, str):
            raise ValueError("comment must be text")
        comment = comment.strip()
        if len(comment) > MAX_COMMENT_LENGTH:
            raise ValueError(f"comment is too long (maximum {MAX_COMMENT_LENGTH} characters)")

        film = self.films.get_by_identifier(identifier) if self._can_rate(user_id) else None
        a = self._resolve(user_id, int(film["id"]), round) if film else None
        if not a:
            raise LookupError("Film not found")
        if self._locked(a["round"]):
            raise RatingLocked()
        result = self.ratings.submit(user_id, int(film["id"]), a["round"], validated, comment)
        return {"total": sum(validated.values()), "saved": result["saved"], "round": a["round"]}


__all__ = ["RatingService", "NothingToRate", "RatingLocked"]
