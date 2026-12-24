import sqlite3
from typing import Iterable

from ..db import Database

# Roles a person can hold *in a place* (the main contest or one watch party). They are independent: holding one never
# implies another. `host` runs a watch party (the main contest has no hosts: site admins run it).
PLACE_ROLES = ("host", "reviewer", "participant", "judge")
# Who is handed films in the reviewing round. A participant (a watch party's guest who scores what is on the big screen) is a
# reviewer with a different screen: films, ratings, rankings and "reviews per film" treat them exactly like a reviewer.
REVIEWING_ROLES = ("reviewer", "participant")
RATING_ROLES = ("reviewer", "participant", "judge")


class MembershipRepository:
    """Who holds which role in which place. Every method names the party: there is no default."""

    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def check_roles(roles: Iterable[str]) -> list[str]:
        roles = list(dict.fromkeys(roles))
        unknown = [r for r in roles if r not in PLACE_ROLES]
        if unknown:
            raise ValueError(f"Unknown role: {unknown[0]}")
        return roles

    def roles(self, party_id: int, user_id: int) -> list[str]:
        """The person's roles in this place, in PLACE_ROLES order."""
        have = {r["role"] for r in self.db.fetchall(
            "SELECT role FROM memberships WHERE party_id = ? AND user_id = ?", (int(party_id), int(user_id)))}
        return [r for r in PLACE_ROLES if r in have]

    def set_roles(self, party_id: int, user_id: int, roles: Iterable[str]) -> None:
        """Make the person's roles in this place exactly `roles` (ValueError for an unknown one). Removing a role
        keeps their ratings, as it always did."""
        roles = self.check_roles(roles)
        conn = self.db.connect()
        try:
            with conn:
                conn.execute("DELETE FROM memberships WHERE party_id = ? AND user_id = ?", (int(party_id), int(user_id)))
                conn.executemany("INSERT INTO memberships (party_id, user_id, role) VALUES (?, ?, ?)",
                                 [(int(party_id), int(user_id), r) for r in roles])
        finally:
            conn.close()

    def add_roles(self, party_id: int, user_id: int, roles: Iterable[str]) -> None:
        roles = self.check_roles(roles)
        conn = self.db.connect()
        try:
            with conn:
                conn.executemany("INSERT OR IGNORE INTO memberships (party_id, user_id, role) VALUES (?, ?, ?)",
                                 [(int(party_id), int(user_id), r) for r in roles])
        finally:
            conn.close()

    def remove_all(self, party_id: int, user_id: int) -> int:
        conn = self.db.connect()
        try:
            with conn:
                return conn.execute("DELETE FROM memberships WHERE party_id = ? AND user_id = ?",
                                    (int(party_id), int(user_id))).rowcount
        finally:
            conn.close()

    def user_ids_with_role(self, party_id: int, *roles: str) -> list[int]:
        """Everyone holding at least one of these roles in this place, oldest account first."""
        roles = self.check_roles(roles)
        if not roles:
            return []
        marks = ",".join("?" * len(roles))
        return [int(r["user_id"]) for r in self.db.fetchall(
            f"SELECT DISTINCT m.user_id AS user_id FROM memberships m WHERE m.party_id = ? AND m.role IN ({marks}) "
            "ORDER BY m.user_id", (int(party_id), *roles))]

    def users_with_role(self, party_id: int, *roles: str) -> list[sqlite3.Row]:
        """The users rows (id, email, is_admin, ...) of everyone holding one of these roles in this place."""
        roles = self.check_roles(roles)
        if not roles:
            return []
        marks = ",".join("?" * len(roles))
        return self.db.fetchall(
            f"SELECT u.id, u.email, u.is_admin, u.created_at FROM users u WHERE u.id IN "
            f"(SELECT user_id FROM memberships WHERE party_id = ? AND role IN ({marks})) ORDER BY u.id",
            (int(party_id), *roles))

    def members(self, party_id: int) -> list[dict]:
        """Everyone with any role in this place: {id, email, roles}, oldest account first."""
        out: dict[int, dict] = {}
        for r in self.db.fetchall(
                "SELECT u.id AS id, u.email AS email, m.role AS role FROM memberships m JOIN users u ON u.id = m.user_id "
                "WHERE m.party_id = ? ORDER BY u.id", (int(party_id),)):
            out.setdefault(int(r["id"]), {"id": int(r["id"]), "email": r["email"], "roles": []})["roles"].append(r["role"])
        for m in out.values():
            m["roles"] = [r for r in PLACE_ROLES if r in m["roles"]]
        return list(out.values())

    def count_people(self, party_id: int) -> int:
        """How many different people hold any role in this place (hosts count)."""
        return int(self.db.fetchone("SELECT COUNT(DISTINCT user_id) AS n FROM memberships WHERE party_id = ?",
                                    (int(party_id),))["n"])

    def places_for_user(self, user_id: int) -> list[dict]:
        """Every place where the person holds a role: [{party_id, roles}], the main contest first."""
        out: dict[int, list[str]] = {}
        for r in self.db.fetchall("SELECT party_id, role FROM memberships WHERE user_id = ? ORDER BY party_id", (int(user_id),)):
            out.setdefault(int(r["party_id"]), []).append(r["role"])
        return [{"party_id": pid, "roles": [r for r in PLACE_ROLES if r in roles]} for pid, roles in out.items()]

    def is_member(self, party_id: int, user_id: int) -> bool:
        return self.db.fetchone("SELECT 1 FROM memberships WHERE party_id = ? AND user_id = ? LIMIT 1",
                                (int(party_id), int(user_id))) is not None


class PartyMembers:
    """A `MembershipRepository` bound to one place, for the services that work inside a single party."""

    def __init__(self, repo: MembershipRepository, party_id: int):
        self.repo = repo
        self.party_id = int(party_id)

    def roles(self, user_id: int) -> list[str]:
        return self.repo.roles(self.party_id, user_id)

    def user_ids_with_role(self, *roles: str) -> list[int]:
        return self.repo.user_ids_with_role(self.party_id, *roles)

    def users_with_role(self, *roles: str) -> list[sqlite3.Row]:
        return self.repo.users_with_role(self.party_id, *roles)

    def members(self) -> list[dict]:
        return self.repo.members(self.party_id)

    def count_people(self) -> int:
        return self.repo.count_people(self.party_id)

    def can_rate(self, user_id: int) -> bool:
        return bool(set(self.roles(user_id)) & set(RATING_ROLES))
