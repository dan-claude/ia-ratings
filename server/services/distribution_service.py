import random
from typing import Optional

from ..repositories.assignment_repo import ROUNDS, AssignmentRepository
from ..repositories.film_repo import FilmRepository
from ..repositories.membership_repo import PartyMembers
from ..repositories.party_repo import MAIN_PARTY_ID
from ..repositories.user_repo import UserRepository
from .settings_service import EVERYONE, SettingsService

# The main contest gives every film to this many different reviewers (a watch party's host chooses its own number,
# or "everyone": see SettingsService.reviews_per_film).
REVIEWS_PER_FILM = 2


class DistributionError(Exception):
    """A precondition isn't met; `code` is sent to the client."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class DistributionService:
    """Hands the films out to reviewers, and reports how far reviewing has got. **Bound to one place**: it uses that
    place's reviewers, assignments, finalists and settings."""

    def __init__(self, users: UserRepository, films: FilmRepository, assignments: AssignmentRepository,
                 members: PartyMembers, settings: SettingsService, rng: Optional[random.Random] = None):
        self.users = users
        self.films = films
        self.assignments = assignments
        self.members = members
        self.settings = settings
        self.rng = rng or random.Random()

    # -- how many reviews every film needs --------------------------------------------------

    def reviews_needed(self) -> int:
        """How many reviews make a film "fully reviewed" here: the number fixed when the films were handed out; before
        that, the setting (and for "everyone", how many reviewers there are now, at least 1)."""
        fixed = self.settings.reviews_needed()
        if fixed is not None and self.assignments.count() > 0:
            return fixed
        wanted = self.settings.reviews_per_film()
        if wanted == EVERYONE:
            return max(1, len(self.members.user_ids_with_role("reviewer")))
        return int(wanted)

    # -- distribute / reset --------------------------------------------------

    def distribute(self) -> dict:
        """Give every film to REVIEWS_PER_FILM different reviewers, chosen at random.

        Runs once: refuses while any assignment exists (reset first). Each film goes to the
        reviewers who currently have the fewest films (ties broken at random), so everyone
        ends up with a share within one film of everyone else's.
        """
        if self.assignments.count() > 0:
            raise DistributionError("already_distributed",
                                    "Films have already been handed out. Reset the distribution first to run it again.")
        films = self.films.list_all()
        if not films:
            raise DistributionError("no_films", "There are no films to hand out. Import the spreadsheet first.")
        reviewers = self.members.user_ids_with_role("reviewer")
        wanted = self.settings.reviews_per_film()
        needed = len(reviewers) if wanted == EVERYONE else int(wanted)
        if not reviewers or len(reviewers) < needed:
            raise DistributionError(
                "too_few_reviewers",
                f"Every film needs {max(needed, 1)} different reviewers, but only {len(reviewers)} "
                f"{'has' if len(reviewers) == 1 else 'have'} the reviewer role.")

        load = {uid: 0 for uid in reviewers}
        pairs: list[tuple[int, int]] = []
        order = list(films)
        self.rng.shuffle(order)
        for film in order:
            # Fewest films first; a random number breaks ties so nobody is favoured by id order.
            ranked = sorted(reviewers, key=lambda uid: (load[uid], self.rng.random()))
            for uid in ranked[:needed]:
                pairs.append((uid, int(film["id"])))
                load[uid] += 1
        self.assignments.add_many(pairs)
        self.settings.set_reviews_needed(needed)       # what "fully reviewed" means for this place from now on
        return {
            "films": len(films),
            "reviewers": len(reviewers),
            "assignments": len(pairs),
            "per_reviewer": {"min": min(load.values()), "max": max(load.values())},
        }

    def reset(self) -> dict:
        deleted = self.assignments.reset_all()
        self.settings.set_reviews_needed(None)
        return deleted

    # -- hand assignment -----------------------------------------------------

    def assign(self, user_id: int, identifier: str) -> bool:
        """Hand one film to one person (reviewer or judge). False if they already had it.
        ValueError: they hold neither role. LookupError: unknown user or film."""
        user = self.users.get_by_id(user_id)
        film = self.films.get_by_identifier(identifier)
        if not user:
            raise LookupError("User not found")
        if not film:
            raise LookupError("Film not found")
        roles = set(self.members.roles(user_id))
        if not roles & {"reviewer", "judge"}:
            raise ValueError("Only reviewers and judges can be given films")
        # A pool film given to a judge belongs to the judges' round; anything else to the reviewers'.
        round_ = "judges" if film["in_judges_pool"] and "judge" in roles else "reviewers"
        return self.assignments.add(user_id, int(film["id"]), round_)

    def unassign(self, user_id: int, identifier: str, round: Optional[str] = None) -> str:
        """Take an unrated film off a person's list: "removed", "missing", "rated" or "ambiguous" (no
        round given but they hold it in both). ValueError for a bad round; LookupError: no such film."""
        if round is not None and round not in ROUNDS:
            raise ValueError("round must be 'reviewers' or 'judges'")
        film = self.films.get_by_identifier(identifier)
        if not film:
            raise LookupError("Film not found")
        return self.assignments.remove_unrated(user_id, int(film["id"]), round)

    # -- progress ------------------------------------------------------------

    def progress(self) -> dict:
        """How far reviewing has got: overall counter, one row per person, one row per film."""
        films = self.films.list_all()
        rows = self.assignments.list_with_people()
        needed = self.reviews_needed()

        by_film: dict[str, list[dict]] = {}
        per_user: dict[int, dict] = {}
        totals = {"assigned": 0, "seen": 0, "rated": 0}
        for r in rows:
            status = r["status"]
            by_film.setdefault(r["ia_identifier"], []).append(
                {"user_id": int(r["user_id"]), "email": r["email"], "status": status, "round": r["round"]})
            counts = per_user.setdefault(int(r["user_id"]), {"assigned": 0, "seen": 0, "rated": 0})
            counts[status] += 1
            totals[status] += 1

        film_rows = []
        for f in films:
            assignees = by_film.get(f["ia_identifier"], [])
            # Fully reviewed counts the reviewers' round only (judges rate later, on top of it).
            rated = sum(1 for a in assignees if a["status"] == "rated" and a["round"] == "reviewers")
            film_rows.append({
                "identifier": f["ia_identifier"],
                "title": f["title"] or f["ia_identifier"],
                "creator": f["creator"],
                "in_judges_pool": bool(f["in_judges_pool"]),
                "assignees": assignees,
                "rated": rated,
                "fully_reviewed": rated >= needed,
            })
        fully = sum(1 for f in film_rows if f["fully_reviewed"])

        people = []
        role_names = {m["id"]: m["roles"] for m in self.members.members()}
        for u in self.users.list_all():
            roles = role_names.get(int(u["id"]), [])
            if self.members.party_id == MAIN_PARTY_ID and u["is_admin"]:
                roles = ["admin", *roles]           # (the main contest is run by the site admins)
            counts = per_user.get(int(u["id"]))
            if not (set(roles) & {"reviewer", "judge"}) and not counts:
                continue
            c = counts or {"assigned": 0, "seen": 0, "rated": 0}
            people.append({"id": int(u["id"]), "email": u["email"], "roles": roles, **c, "total": sum(c.values())})

        return {
            "overall": {
                "films": len(film_rows),
                "fully_reviewed": fully,
                "needing_reviews": len(film_rows) - fully,
                "reviews_per_film": needed,
                "distributed": len(rows) > 0,
                "assignments": totals,
            },
            "people": people,
            "films": film_rows,
        }
