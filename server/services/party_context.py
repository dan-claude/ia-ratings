"""One place's worth of repositories and services.

The main contest is party 1 and every watch party is another. Everything that touches assignments, ratings,
finalists, settings or the email record is built **bound to one party** (see `PartyContext`), so code that works
inside a place can't read or change another place's rows: there is no unbound version to reach for. The routes get
a context from `PartyRegistry.get(party_id)` after the access layer has said the caller may be in that place.
"""
import random
import threading
from typing import Optional

from ..repositories.assignment_repo import AssignmentRepository
from ..repositories.film_repo import FilmRepository
from ..repositories.honorable_mention_repo import HonorableMentionRepository
from ..repositories.membership_repo import MembershipRepository, PartyMembers
from ..repositories.party_repo import MAIN_PARTY_ID, PartyRepository
from ..repositories.rating_repo import RatingRepository
from ..repositories.settings_repo import SettingsRepository
from ..repositories.user_repo import UserRepository
from .distribution_service import DistributionService
from .honorable_mention_service import HonorableMentionService
from .ranking_service import RankingService
from .rating_service import RatingService
from .settings_service import SettingsService
from .summary_service import SummaryService


class PartyContext:
    """The services of one place, all bound to `party_id`."""

    def __init__(self, party_id: int, parties: PartyRepository, members_repo: MembershipRepository, users: UserRepository,
                 films: FilmRepository, assignments: AssignmentRepository, ratings: RatingRepository,
                 settings_repo: SettingsRepository, mentions: HonorableMentionRepository, rng: Optional[random.Random] = None):
        self.party_id = int(party_id)
        self.parties = parties
        self.is_main = self.party_id == MAIN_PARTY_ID
        self.films = films.for_party(self.party_id)
        self.assignments = assignments.for_party(self.party_id)
        self.ratings = ratings.for_party(self.party_id)
        self.members = PartyMembers(members_repo, self.party_id)
        self.settings = SettingsService(settings_repo.for_party(self.party_id), main=self.is_main)
        self.distribution = DistributionService(users, self.films, self.assignments, self.members, self.settings, rng)
        self.ranking = RankingService(users, self.films, self.assignments, self.ratings, self.distribution,
                                      self.members, self.settings)
        self.rating = RatingService(self.films, self.assignments, self.ratings, self.members, self.settings,
                                    read_only=lambda: self.closed)
        self.summary = SummaryService(self.ratings)
        self.mentions = HonorableMentionService(mentions.for_party(self.party_id), self.films, self.assignments, self.members,
                                                reviewing_closed=lambda: self.films.count_in_judges_pool() > 0)

    @property
    def party(self):
        """The party's row (name, status, member_cap, ...), or None if it has been deleted."""
        return self.parties.get(self.party_id)

    @property
    def closed(self) -> bool:
        """A closed place can be looked at and downloaded from but not changed (the main contest is never closed)."""
        row = self.party
        return bool(row) and row["status"] == "closed"

    @property
    def name(self) -> str:
        row = self.party
        return row["name"] if row else f"Party {self.party_id}"

    def host_emails(self) -> list[str]:
        return [u["email"] for u in self.members.users_with_role("host")]


class PartyRegistry:
    """Builds (and keeps) a `PartyContext` per place."""

    def __init__(self, parties: PartyRepository, members_repo: MembershipRepository, users: UserRepository,
                 films: FilmRepository, assignments: AssignmentRepository, ratings: RatingRepository,
                 settings_repo: SettingsRepository, mentions: HonorableMentionRepository, rng: Optional[random.Random] = None):
        self._args = (parties, members_repo, users, films, assignments, ratings, settings_repo, mentions)
        self._rng = rng
        self._contexts: dict[int, PartyContext] = {}
        self._lock = threading.Lock()

    def get(self, party_id: int) -> PartyContext:
        """The context of this place. (It doesn't check that the party exists or that anyone may use it: the access
        layer in `server/access.py` does that before a route asks.)"""
        party_id = int(party_id)
        with self._lock:
            ctx = self._contexts.get(party_id)
            if ctx is None:
                ctx = self._contexts[party_id] = PartyContext(party_id, *self._args, rng=self._rng)
            return ctx

    def forget(self, party_id: int) -> None:
        """Drop a deleted party's context."""
        with self._lock:
            self._contexts.pop(int(party_id), None)

    @property
    def main(self) -> PartyContext:
        return self.get(MAIN_PARTY_ID)
