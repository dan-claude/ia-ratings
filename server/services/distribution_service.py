import random
from typing import Optional

from ..repositories.assignment_repo import ROUNDS, AssignmentRepository
from ..repositories.film_repo import FilmRepository
from ..repositories.membership_repo import RATING_ROLES, REVIEWING_ROLES, PartyMembers
from ..repositories.party_repo import MAIN_PARTY_ID
from ..repositories.user_repo import UserRepository
from .settings_service import EVERYONE, MAX_REVIEWS_PER_FILM, SettingsService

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
        if self.assignments.count() > 0:
            # (films handed out before this number was stored were handed to 2 reviewers each, the only way it used to be done)
            return fixed if fixed is not None else REVIEWS_PER_FILM
        wanted = self.settings.reviews_per_film()
        if wanted == EVERYONE:
            return max(1, len(self.members.user_ids_with_role(*REVIEWING_ROLES)))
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
        if self.settings.film_scope() == "finalists":
            # Only the main contest's finalists, as they are right now: remember exactly which films, so the place keeps them
            # even if the main contest's finalists change later.
            chosen = self.films.main_finalist_ids()
            if not chosen:
                raise DistributionError("no_finalists_yet", "This party rates only the main contest's finalists, and the main contest has not "
                                                            "chosen its finalists yet. Wait for them, or change the party's films to all films.")
            self.settings.set_scope_film_ids(chosen)
        films = self.films.list_all()
        if not films:
            raise DistributionError("no_films", "There are no films to hand out. Import the spreadsheet first.")
        reviewers = self.members.user_ids_with_role(*REVIEWING_ROLES)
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

    def top_up(self, wanted) -> dict:
        """Give every film to more reviewers (a number higher than now, or "everyone"), until the finalists are chosen.
        Each film goes to the reviewers who don't hold it yet and have the fewest films, ties broken at random. Nothing is
        taken away and nobody is emailed. Afterwards `wanted` is what every film needs and what the setting says."""
        if self.assignments.count() == 0:
            raise DistributionError("not_distributed", "The films haven't been handed out yet. Hand them out first.")
        if self.films.count_in_judges_pool() > 0:
            raise DistributionError("finalists_exist", "The finalists have been chosen, so reviewing is closed and no more "
                                                       "reviewers can be added. Clear the finalists first.")
        reviewers = self.members.user_ids_with_role(*REVIEWING_ROLES)
        if wanted != EVERYONE and (isinstance(wanted, bool) or not isinstance(wanted, int) or not 1 <= wanted <= MAX_REVIEWS_PER_FILM):
            raise ValueError(f'The number of reviewers must be a whole number from 1 to {MAX_REVIEWS_PER_FILM}, or "{EVERYONE}"')
        needed = len(reviewers) if wanted == EVERYONE else int(wanted)
        current = self.reviews_needed()
        if needed < len(reviewers) and needed <= current:
            raise DistributionError("not_more", f"Every film already goes to {current} reviewers. Choose a higher number.")
        if needed > len(reviewers):
            raise DistributionError("too_few_reviewers", f"Every film would need {needed} different reviewers, but only "
                                                         f"{len(reviewers)} {'has' if len(reviewers) == 1 else 'have'} the reviewer role.")
        holders: dict[int, set[int]] = {}
        load = {uid: 0 for uid in reviewers}
        for r in self.assignments.list_with_people():
            if r["round"] != "reviewers":
                continue
            holders.setdefault(int(r["film_id"]), set()).add(int(r["user_id"]))
            if int(r["user_id"]) in load:
                load[int(r["user_id"])] += 1
        pairs: list[tuple[int, int]] = []
        order = list(self.films.list_all())
        self.rng.shuffle(order)
        for film in order:
            fid = int(film["id"])
            missing = needed - len(holders.get(fid, set()))
            if missing <= 0:
                continue
            candidates = sorted((u for u in reviewers if u not in holders.get(fid, set())), key=lambda u: (load[u], self.rng.random()))
            for uid in candidates[:missing]:
                pairs.append((uid, fid))
                load[uid] += 1
        added = self.assignments.add_many(pairs)
        self.settings.set_reviews_needed(max(needed, current))
        self.settings.update({"reviews_per_film": wanted})
        return {"reviews_per_film": needed, "added": added, "films": len(order), "reviewers": len(reviewers)}

    def reset(self) -> dict:
        deleted = self.assignments.reset_all()
        self.settings.set_reviews_needed(None)
        self.settings.set_scope_film_ids(None)          # a place that rates the finalists follows the main contest's list again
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
        if not roles & set(RATING_ROLES):
            raise ValueError("Only reviewers, participants and judges can be given films")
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
        for u in self.users.list_all(include_archived=True):             # (a removed person's ratings are still part of the totals)
            roles = role_names.get(int(u["id"]), [])
            if self.members.party_id == MAIN_PARTY_ID and u["is_admin"]:
                roles = ["admin", *roles]           # (the main contest is run by the site admins)
            counts = per_user.get(int(u["id"]))
            if not (set(roles) & set(RATING_ROLES)) and not counts:
                continue
            c = counts or {"assigned": 0, "seen": 0, "rated": 0}
            people.append({"id": int(u["id"]), "email": u["email"], "roles": roles, **c, "total": sum(c.values()),
                           **({"removed": True} if u["archived_at"] else {})})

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
