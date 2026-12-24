import sqlite3
from typing import Optional

from ..db import Database

# Roles of the **main contest** (party 1), which is what the user rows and the old API describe:
#   admin    the site admin (`users.is_admin`): runs the whole site and acts as host in every party
#   reviewer / judge   memberships of the main contest (party 1)
# A person's roles in a watch party live only in `memberships` (see MembershipRepository); they never show here.
# The roles are independent: holding one never implies another.
ROLE_NAMES = ("admin", "reviewer", "judge")
MAIN_PARTY_ID = 1

_MAIN_ROLE = ("EXISTS (SELECT 1 FROM memberships m WHERE m.user_id = u.id AND m.party_id = %d AND m.role = '%%s')" % MAIN_PARTY_ID)
_ROLE_SQL = {"admin": "u.is_admin = 1", "reviewer": _MAIN_ROLE % "reviewer", "judge": _MAIN_ROLE % "judge"}

# A users row as every caller sees it: is_reviewer / is_judge are the main contest's roles.
_COLUMNS = ("u.id AS id, u.email AS email, u.is_admin AS is_admin, "
            f"{_ROLE_SQL['reviewer']} AS is_reviewer, {_ROLE_SQL['judge']} AS is_judge, "
            "u.last_party_id AS last_party_id, u.created_at AS created_at, u.archived_at AS archived_at")


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


class UserRepository:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _check(roles) -> set[str]:
        unknown = [r for r in roles if r not in ROLE_NAMES]
        if unknown:
            raise ValueError(f"Unknown role: {unknown[0]}")
        return set(roles)

    def create_user(self, email: str, roles: list[str] | tuple[str, ...] = ()) -> int:
        """Create a user (email is stored lower-case) holding exactly `roles` in the main contest (`admin` is the site
        admin). Raises ValueError for an unknown role and sqlite3.IntegrityError if the email is taken."""
        wanted = self._check(roles)
        conn = self.db.connect()
        try:
            with conn:
                cur = conn.execute("INSERT INTO users (email, is_admin) VALUES (?, ?)",
                                   (normalize_email(email), 1 if "admin" in wanted else 0))
                uid = int(cur.lastrowid)
                conn.executemany("INSERT INTO memberships (party_id, user_id, role) VALUES (?, ?, ?)",
                                 [(MAIN_PARTY_ID, uid, r) for r in ("reviewer", "judge") if r in wanted])
            return uid
        finally:
            conn.close()

    def get_by_email(self, email: str) -> Optional[sqlite3.Row]:
        return self.db.fetchone(f"SELECT {_COLUMNS} FROM users u WHERE u.email = ?", (normalize_email(email),))

    def get_by_id(self, user_id: int) -> Optional[sqlite3.Row]:
        return self.db.fetchone(f"SELECT {_COLUMNS} FROM users u WHERE u.id = ?", (user_id,))

    def list_all(self, include_archived: bool = False) -> list[sqlite3.Row]:
        """Everyone, oldest first. People who were removed but kept because they have ratings ("archived") are left out
        unless `include_archived`."""
        where = "" if include_archived else " WHERE u.archived_at IS NULL"
        return self.db.fetchall(f"SELECT {_COLUMNS} FROM users u{where} ORDER BY u.id")

    def list_archived(self) -> list[sqlite3.Row]:
        return self.db.fetchall(f"SELECT {_COLUMNS} FROM users u WHERE u.archived_at IS NOT NULL ORDER BY u.archived_at DESC, u.id")

    def has_activity(self, user_id: int) -> bool:
        """Does the person hold or have rated any film, or have an honorable mention, in any place? Then they can't simply be
        deleted: their ratings are part of the results."""
        return bool(self.db.fetchone(
            "SELECT 1 FROM assignments WHERE user_id = ? UNION ALL SELECT 1 FROM ratings WHERE user_id = ? "
            "UNION ALL SELECT 1 FROM honorable_mentions WHERE user_id = ? LIMIT 1", (int(user_id), int(user_id), int(user_id))))

    def remove_everywhere(self, user_id: int) -> str:
        """Take a person out of everything: sign-ins, links, roles in every place, emails. If they never held or rated a film
        the account is deleted ("deleted"); otherwise it is kept, hidden and unable to sign in, so the results do not change
        ("archived"). One transaction."""
        uid = int(user_id)
        conn = self.db.connect()
        try:
            with conn:
                for table in ("user_sessions", "login_links", "email_login_tokens", "notifications", "admin_backup_settings", "memberships"):
                    conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
                busy = conn.execute(
                    "SELECT 1 FROM assignments WHERE user_id = ? UNION ALL SELECT 1 FROM ratings WHERE user_id = ? "
                    "UNION ALL SELECT 1 FROM honorable_mentions WHERE user_id = ? LIMIT 1", (uid, uid, uid)).fetchone()
                if busy:
                    conn.execute("UPDATE users SET archived_at = datetime('now'), is_admin = 0, last_party_id = NULL WHERE id = ?", (uid,))
                    return "archived"
                conn.execute("DELETE FROM users WHERE id = ?", (uid,))
                return "deleted"
        finally:
            conn.close()

    def unarchive(self, user_id: int) -> None:
        """Bring a removed (archived) person back: the same account, with its ratings. They hold no role until given one."""
        conn = self.db.connect()
        try:
            with conn:
                conn.execute("UPDATE users SET archived_at = NULL WHERE id = ?", (int(user_id),))
        finally:
            conn.close()

    def list_with_main_role(self, *roles: str) -> list[sqlite3.Row]:
        """Users holding at least one of `roles` in the **main contest** (or the site admin role), oldest first."""
        self._check(roles)
        cond = " OR ".join(f"({_ROLE_SQL[r]})" for r in roles) or "0"
        return self.db.fetchall(f"SELECT {_COLUMNS} FROM users u WHERE {cond} ORDER BY u.id")

    @staticmethod
    def roles_of(row) -> list[str]:
        """The main-contest role names held by a users row (admin, reviewer, judge, in that order)."""
        keys = row.keys()
        return [role for role in ROLE_NAMES if f"is_{role}" in keys and bool(row[f"is_{role}"])]

    def set_roles(self, user_id: int, roles: list[str]) -> None:
        """Set the user's main-contest roles to exactly `roles` (unknown names raise ValueError). Their roles in
        watch parties are not touched."""
        wanted = self._check(roles)
        conn = self.db.connect()
        try:
            with conn:
                conn.execute("UPDATE users SET is_admin = ? WHERE id = ?", (1 if "admin" in wanted else 0, int(user_id)))
                conn.execute("DELETE FROM memberships WHERE party_id = ? AND user_id = ? AND role IN ('reviewer', 'judge')",
                             (MAIN_PARTY_ID, int(user_id)))
                conn.executemany("INSERT INTO memberships (party_id, user_id, role) VALUES (?, ?, ?)",
                                 [(MAIN_PARTY_ID, int(user_id), r) for r in ("reviewer", "judge") if r in wanted])
        finally:
            conn.close()

    def watch_party_counts(self) -> dict[int, int]:
        """user_id -> in how many watch parties (not the main contest) they hold a role, for the People page."""
        return {int(r["user_id"]): int(r["n"]) for r in self.db.fetchall(
            "SELECT user_id, COUNT(DISTINCT party_id) AS n FROM memberships WHERE party_id != ? GROUP BY user_id", (MAIN_PARTY_ID,))}

    def set_last_party(self, user_id: int, party_id: Optional[int]) -> None:
        """Remember the place the person used last (they land there after signing in)."""
        conn = self.db.connect()
        try:
            with conn:
                conn.execute("UPDATE users SET last_party_id = ? WHERE id = ?",
                             (None if party_id is None else int(party_id), int(user_id)))
        finally:
            conn.close()
