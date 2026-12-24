import csv
from io import StringIO
from typing import Callable, Optional

from ..repositories.assignment_repo import ROUNDS, AssignmentRepository
from ..repositories.film_repo import FilmRepository
from ..repositories.honorable_mention_repo import HonorableMentionRepository
from ..repositories.membership_repo import REVIEWING_ROLES, PartyMembers
from .csv_utils import csv_safe

ROUND_ROLE = {"reviewers": REVIEWING_ROLES, "judges": ("judge",)}


class MentionLocked(Exception):
    """Reviewing is closed (the finalists were chosen), so a reviewing pick can't be changed any more. Same code as the
    reviewing scores. A judging pick is never locked."""

    code = "reviewing_closed"

    def __init__(self):
        super().__init__("Reviewing is closed: the finalists have been chosen, so your reviewing honorable mention can't be changed.")


class HonorableMentionService:
    """Each reviewer or judge may pick one honorable-mention film per round: only a film they hold in that round, and
    the pick is theirs alone (it never touches scores, rankings or finalists). The host and the site admin see everyone's
    picks. **Bound to one place.**"""

    def __init__(self, mentions: HonorableMentionRepository, films: FilmRepository, assignments: AssignmentRepository,
                 members: PartyMembers, reviewing_closed: Callable[[], bool]):
        self.mentions = mentions
        self.films = films
        self.assignments = assignments
        self.members = members
        self.reviewing_closed = reviewing_closed

    def _locked(self, round: str) -> bool:
        return round == "reviewers" and self.reviewing_closed()

    @staticmethod
    def _check_round(round: Optional[str]) -> None:
        if round not in ROUNDS:
            raise ValueError("round must be 'reviewers' or 'judges'")

    def mine(self, user_id: int) -> dict:
        """The person's picks: `{"reviewers": {identifier, title, creator} | None, "judges": ..., "locked": {"reviewers": bool}}`."""
        picks = self.mentions.for_user(user_id)
        brief = lambda r: None if r is None else {"identifier": r["ia_identifier"], "title": r["title"] or r["ia_identifier"], "creator": r["creator"]}
        return {"reviewers": brief(picks.get("reviewers")), "judges": brief(picks.get("judges")),
                "locked": {"reviewers": self._locked("reviewers"), "judges": False}}

    def for_film(self, user_id: int, round: str, identifier: str) -> dict:
        """What the rating screen needs for the copy of a film it shows: is this film the person's pick, what is their pick
        in this round, and is that locked."""
        pick = self.mine(user_id)[round]
        return {"round": round, "is_this": bool(pick and pick["identifier"] == identifier), "current": pick, "locked": self._locked(round)}

    def _held(self, user_id: int, identifier: str, round: Optional[str]):
        """(film row, round) for a film the person holds. With no round: their reviewing copy if they have one, else the
        judging copy. LookupError when they don't hold it."""
        film = self.films.get_by_identifier(identifier)
        rows = self.assignments.rounds_for(user_id, int(film["id"])) if film else []
        if round is not None:
            self._check_round(round)
            rows = [r for r in rows if r["round"] == round]
        if not film or not rows:
            raise LookupError("That film is not one of yours")
        return film, rows[0]["round"]

    def choose(self, user_id: int, identifier: str, round: Optional[str] = None) -> dict:
        """Make a film the person's honorable mention in a round (replacing an earlier one). PermissionError: they hold neither
        role / bad round (ValueError); LookupError: not their film; MentionLocked: reviewing is closed."""
        if not self.members.can_rate(user_id):
            raise PermissionError("Only reviewers and judges can pick an honorable mention")
        film, round = self._held(user_id, identifier, round)
        if self._locked(round):
            raise MentionLocked()
        old = self.mentions.set(user_id, round, int(film["id"]))
        previous = self.films.get_by_id(old) if old is not None else None
        return {"round": round, "identifier": identifier, "replaced": previous["ia_identifier"] if previous else None}

    def remove(self, user_id: int, round: Optional[str]) -> dict:
        """Take the person's honorable mention in a round away. ValueError: bad round; MentionLocked."""
        self._check_round(round)
        if not self.members.can_rate(user_id):
            raise PermissionError("Only reviewers and judges can pick an honorable mention")
        if self._locked(round):
            raise MentionLocked()
        return {"round": round, "removed": self.mentions.clear(user_id, round)}

    # -- the host's list ---------------------------------------------------------------------------

    def report(self, round: Optional[str]) -> dict:
        """Everyone's picks in a round, ranked by how many people picked each film (equal counts share a rank, alphabetical
        within it), plus the people who haven't picked. Only people who hold the role for the round are counted."""
        self._check_round(round)
        people = {int(u["id"]): u["email"] for u in self.members.users_with_role(*ROUND_ROLE[round])}
        films: dict[int, dict] = {}
        picked: set[int] = set()
        for r in self.mentions.list_round(round):
            uid = int(r["user_id"])
            if uid not in people:
                continue                                    # no longer holds the role: not counted
            picked.add(uid)
            f = films.setdefault(int(r["film_id"]), {"identifier": r["ia_identifier"], "title": r["title"] or r["ia_identifier"],
                                                     "creator": r["creator"], "people": []})
            f["people"].append(r["email"])
        rows = sorted(films.values(), key=lambda f: (-len(f["people"]), f["title"].lower(), f["identifier"]))
        prev, rank = None, 0
        for i, f in enumerate(rows, 1):
            f["count"] = len(f["people"])
            f["people"].sort()
            if f["count"] != prev:
                rank, prev = i, f["count"]
            f["rank"] = rank
        return {"round": round, "people_total": len(people), "picked": len(picked), "films": rows,
                "not_picked": sorted(e for uid, e in people.items() if uid not in picked)}

    def report_csv(self, round: Optional[str]) -> str:
        """One row per pick: film, creator, the person, the round."""
        self._check_round(round)
        people = {int(u["id"]) for u in self.members.users_with_role(*ROUND_ROLE[round])}
        out = StringIO()
        w = csv.writer(out)
        w.writerow(["film", "creator", "identifier", "person", "round"])
        for r in self.mentions.list_round(round):
            if int(r["user_id"]) in people:
                w.writerow([csv_safe(r["title"] or r["ia_identifier"]), csv_safe(r["creator"] or ""), r["ia_identifier"], csv_safe(r["email"]), round])
        return out.getvalue()
