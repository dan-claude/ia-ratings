"""Watch parties: creating, closing and deleting them (the site admin), and their people (their hosts).

The rules a host must never be able to get around live here, not in the routes:
  * a host adds people by email only: it creates an account if there is none and gives a role **in this party only**.
    What comes back never says whether the account already existed or which other places the person is in;
  * a host can't touch the site admin role, another party, or the main contest, and can't issue a reusable sign-in
    link or end anyone's sessions (those routes are site-admin only, see routes/admin.py);
  * a party holds at most `member_cap` different people (hosts included).
"""
import re
import sqlite3
from typing import Optional

from ..repositories.membership_repo import PLACE_ROLES, MembershipRepository
from ..repositories.party_repo import DEFAULT_MEMBER_CAP, MAIN_PARTY_ID, PartyRepository
from ..repositories.user_repo import UserRepository, normalize_email
from .login_link_service import _EMAIL_RE
from .party_context import PartyRegistry

MAX_NAME = 80
MAX_DATE_LABEL = 40
MAX_CAP = 1000


class PartyError(Exception):
    """Something about a party can't be done; `code` goes to the client with HTTP status `status`."""

    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code = code
        self.status = status


class PartyService:
    def __init__(self, parties: PartyRepository, memberships: MembershipRepository, users: UserRepository,
                 registry: PartyRegistry, site_settings=None):
        self.site_settings = site_settings
        self.parties = parties
        self.memberships = memberships
        self.users = users
        self.registry = registry

    # -- validation ------------------------------------------------------------------------

    @staticmethod
    def _name(value) -> str:
        if not isinstance(value, str):
            raise ValueError("name is required")
        name = " ".join(value.split())
        if not name or len(name) > MAX_NAME:
            raise ValueError(f"The name must be 1 to {MAX_NAME} characters")
        if re.search(r"[\x00-\x1f\x7f]", name):
            raise ValueError("The name can't hold control characters")
        if name.lower() == "main contest":
            raise ValueError("That name is taken")
        return name

    @staticmethod
    def _date(value) -> Optional[str]:
        if value is None or value == "":
            return None
        if not isinstance(value, str) or len(value.strip()) > MAX_DATE_LABEL:
            raise ValueError(f"event_date must be text of at most {MAX_DATE_LABEL} characters")
        return value.strip()

    @staticmethod
    def _cap(value) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_CAP:
            raise ValueError(f"member_cap must be a whole number from 1 to {MAX_CAP}")
        return value

    @staticmethod
    def _email(value) -> str:
        email = normalize_email(value) if isinstance(value, str) else ""
        if len(email) > 254 or not _EMAIL_RE.match(email):
            raise ValueError("Enter a valid email address")
        return email

    def _party(self, party_id: int):
        row = self.parties.get(party_id)
        if row is None:
            raise PartyError("not_found", "Not found", 404)
        return row

    def _watch_party(self, party_id: int):
        row = self._party(party_id)
        if int(party_id) == MAIN_PARTY_ID:
            raise PartyError("main_contest", "The main contest can't be changed this way: its people are on the People page.")
        return row

    # -- the site admin's side ----------------------------------------------------------------

    def describe(self, row, counts: Optional[dict] = None) -> dict:
        pid = int(row["id"])
        c = (counts or self.parties.counts()).get(pid, {"people": 0, "assignments": 0, "ratings": 0})
        hosts = [u["email"] for u in self.memberships.users_with_role(pid, "host")]
        return {"id": pid, "name": row["name"], "event_date": row["event_date"], "status": row["status"],
                "member_cap": row["member_cap"], "is_main": pid == MAIN_PARTY_ID, "hosts": hosts, **c}

    def list_all(self) -> list[dict]:
        counts = self.parties.counts()
        return [self.describe(r, counts) for r in self.parties.list_all()]

    def create(self, name, event_date=None, host_email=None, member_cap=None, judging_enabled=None, film_scope=None) -> dict:
        """Add a watch party (open), optionally with its first host. ValueError for bad input; PartyError
        `name_taken`. Nothing is emailed here."""
        name = self._name(name)
        date = self._date(event_date)
        defaults = self.site_settings.get() if self.site_settings else {}
        cap = defaults.get("site_new_party_member_cap", DEFAULT_MEMBER_CAP) if member_cap is None else self._cap(member_cap)
        email = None if host_email in (None, "") else self._email(host_email)
        if judging_enabled is not None and not isinstance(judging_enabled, bool):
            raise ValueError("judging_enabled must be true or false")
        if film_scope is not None and film_scope not in ("all", "finalists"):
            raise ValueError('film_scope must be "all" or "finalists"')
        if self.parties.get_by_name(name):
            raise PartyError("name_taken", "There is a watch party with that name already.")
        try:
            pid = self.parties.create(name, date, cap)
        except sqlite3.IntegrityError:
            raise PartyError("name_taken", "There is a watch party with that name already.") from None
        # a new party starts from the Defaults in the site settings (what is asked for here wins)
        starting = {}
        if defaults:
            starting = {"reviews_per_film": defaults["site_new_party_reviews_per_film"], "finalist_count": defaults["site_new_party_finalist_count"],
                        "watch_time_enabled": defaults["site_new_party_watch_time"], "judging_enabled": defaults["site_new_party_judging"]}
        # Films: asked for, else only the main contest's finalists when it has chosen them already, else the site default.
        scope = film_scope or ("finalists" if self.registry.main.films.count_in_judges_pool() > 0 else defaults.get("site_new_party_films", "all"))
        starting["film_scope"] = scope
        if scope == "finalists" and judging_enabled is None:
            starting["judging_enabled"] = False             # the films were already chosen: no judging round of its own unless asked for
        if judging_enabled is not None:
            starting["judging_enabled"] = judging_enabled
        if starting:
            self.registry.get(pid).settings.update(starting)
        host = None
        if email:
            host = self._ensure_account(email)
            self.memberships.add_roles(pid, host, ["host"])
        return {"party": self.describe(self.parties.get(pid)), "host_user_id": host}

    def new_party_defaults(self) -> dict:
        """What the Create form starts with: the site Defaults, with the films set to the main contest's finalists when it has
        already chosen them (and judging off for such a party)."""
        d = self.site_settings.get() if self.site_settings else {}
        has_finalists = self.registry.main.films.count_in_judges_pool() > 0
        scope = "finalists" if has_finalists else d.get("site_new_party_films", "all")
        return {"film_scope": scope, "main_has_finalists": has_finalists, "member_cap": d.get("site_new_party_member_cap", DEFAULT_MEMBER_CAP),
                "judging_enabled": False if scope == "finalists" else d.get("site_new_party_judging", True)}

    def update(self, party_id: int, data: dict) -> dict:
        """Rename, change the date label or the member cap (site admin). ValueError for bad input."""
        row = self._watch_party(party_id)
        unknown = [k for k in data if k not in ("name", "event_date", "member_cap")]
        if unknown:
            raise ValueError(f"Unknown field: {unknown[0]}")
        name = self._name(data["name"]) if "name" in data else None
        if name and name.lower() != row["name"].lower() and self.parties.get_by_name(name):
            raise PartyError("name_taken", "There is a watch party with that name already.")
        clear = "event_date" in data and data["event_date"] in (None, "")
        date = None if clear else (self._date(data["event_date"]) if "event_date" in data else None)
        cap = self._cap(data["member_cap"]) if "member_cap" in data else None
        if cap is not None and cap < self.memberships.count_people(party_id):
            raise PartyError("cap_below_members", "The cap can't be lower than the number of people already in the party.")
        self.parties.update(party_id, name=name, event_date=date, member_cap=cap, clear_date=clear)
        return self.describe(self.parties.get(party_id))

    def close(self, party_id: int) -> dict:
        self._watch_party(party_id)
        self.parties.set_status(party_id, "closed")
        return self.describe(self.parties.get(party_id))

    def reopen(self, party_id: int) -> dict:
        self._watch_party(party_id)
        self.parties.set_status(party_id, "open")
        return self.describe(self.parties.get(party_id))

    def delete(self, party_id: int, confirm) -> dict:
        """Delete the party and everything in it (people's accounts stay). `confirm` must be the party's name."""
        row = self._watch_party(party_id)
        if confirm != row["name"]:
            raise ValueError("Send the party's name as \"confirm\" to delete it")
        deleted = self.parties.delete(party_id)
        self.registry.forget(party_id)
        return deleted

    # -- people ------------------------------------------------------------------------------

    def _ensure_account(self, email: str) -> int:
        """The id of the person with this address, creating an account (no roles anywhere, no link, no email) if there
        isn't one."""
        row = self.users.get_by_email(email)
        if row:
            if row["archived_at"]:
                raise ValueError("That address can't be added here. Ask the site admin.")      # (a removed person: only the site admin brings them back)
            return int(row["id"])
        try:
            return self.users.create_user(email, [])
        except sqlite3.IntegrityError:                       # two requests at once: somebody else just made it
            return int(self.users.get_by_email(email)["id"])

    @staticmethod
    def _roles(value) -> list[str]:
        if not isinstance(value, list) or not all(isinstance(r, str) for r in value):
            raise ValueError("roles must be a list of role names")
        roles = MembershipRepository.check_roles(value)
        if not roles:
            raise ValueError("Give at least one role (host, reviewer, participant or judge)")
        return roles

    def judging_on(self, party_id: int) -> bool:
        return bool(self.registry.get(party_id).settings.get()["judging_enabled"])

    def _no_judges_without_judging(self, party_id: int, roles: list[str]) -> None:
        if "judge" in roles and not self.judging_on(party_id):
            raise ValueError("This party has no judging round, so nobody can be a judge in it. Switch judging on in Settings first.")

    def judges_who_would_go(self, party_id: int) -> dict:
        """Who holds the judge role here: `leaving` (it is their only role, so they would leave the party) and `keeping` (they
        keep another role and only lose this one), as email addresses."""
        leaving, keeping = [], []
        for m in self.memberships.members(party_id):
            if "judge" not in m["roles"]:
                continue
            (keeping if set(m["roles"]) - {"judge"} else leaving).append(m["email"])
        return {"leaving": leaving, "keeping": keeping}

    def drop_judge_role(self, party_id: int) -> dict:
        """Judging has been switched off: take the judge role from everyone here (someone with no other role leaves the party).
        Their ratings stay. Returns what judges_who_would_go reported."""
        gone = self.judges_who_would_go(party_id)
        for m in self.memberships.members(party_id):
            if "judge" in m["roles"]:
                rest = [r for r in m["roles"] if r != "judge"]
                if rest:
                    self.memberships.set_roles(party_id, m["id"], rest)
                else:
                    self.memberships.remove_all(party_id, m["id"])
        return gone

    def members(self, party_id: int) -> dict:
        row = self._watch_party(party_id)
        people = self.memberships.members(party_id)
        return {"party": {"id": int(row["id"]), "name": row["name"], "status": row["status"]},
                "member_cap": row["member_cap"], "count": len(people), "members": people}

    def add_member(self, party_id: int, email, roles) -> dict:
        """Give a person roles in this party, creating their account if needed. The answer never says whether the
        account existed. ValueError for bad input; PartyError `party_full`."""
        row = self._watch_party(party_id)
        email = self._email(email)
        roles = self._roles(roles)
        self._no_judges_without_judging(party_id, roles)
        existing = self.users.get_by_email(email)
        already = bool(existing) and self.memberships.is_member(party_id, int(existing["id"]))
        if not already and self.memberships.count_people(party_id) >= row["member_cap"]:
            raise PartyError("party_full", f"This party is full ({row['member_cap']} people). The site admin can raise the limit.")
        uid = self._ensure_account(email)
        before = set(self.memberships.roles(party_id, uid))
        self.memberships.add_roles(party_id, uid, roles)
        after = self.memberships.roles(party_id, uid)
        return {"user_id": uid, "email": email, "roles": after, "added": not already, "changed": set(after) != before}

    def _member(self, party_id: int, user_id: int) -> list[str]:
        self._watch_party(party_id)
        roles = self.memberships.roles(party_id, user_id)
        if not roles:
            raise PartyError("not_found", "That person is not in this party.", 404)
        return roles

    def _keep_a_host(self, party_id: int, user_id: int, new_roles: list[str], by_site_admin: bool) -> None:
        """A host can't leave a party with nobody running it (the site admin always can)."""
        if by_site_admin or "host" not in self.memberships.roles(party_id, user_id) or "host" in new_roles:
            return
        others = [h for h in self.memberships.user_ids_with_role(party_id, "host") if h != user_id]
        if not others:
            raise PartyError("last_host", "A party needs a host. Add another host first.")

    def set_member_roles(self, party_id: int, user_id: int, roles, by_site_admin: bool) -> dict:
        self._member(party_id, user_id)
        roles = self._roles(roles)
        if "judge" not in self.memberships.roles(party_id, user_id):       # (keeping a role someone already holds is not new)
            self._no_judges_without_judging(party_id, roles)
        self._keep_a_host(party_id, user_id, roles, by_site_admin)
        self.memberships.set_roles(party_id, user_id, roles)
        return {"user_id": user_id, "roles": self.memberships.roles(party_id, user_id)}

    def remove_member(self, party_id: int, user_id: int, by_site_admin: bool) -> None:
        """Take a person out of the party. Their ratings stay (as removing a role always kept them)."""
        self._member(party_id, user_id)
        self._keep_a_host(party_id, user_id, [], by_site_admin)
        self.memberships.remove_all(party_id, user_id)

    def require_member(self, party_id: int, user_id: int) -> None:
        self._member(party_id, user_id)
