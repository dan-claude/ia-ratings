"""Site-wide settings: how sign-in links are emailed, and the starting values that new things copy ("Defaults").

Stored in the main contest's `settings` rows under keys that start with `site_` (no new table). A change affects only
things made afterwards; nothing that already exists is rewritten. Each setting has a default equal to how the app worked
before the setting existed, so deploying changes nothing by itself."""
import json

from ..repositories.settings_repo import SettingsRepository
from .settings_service import EVERYONE, MAX_FINALISTS, MAX_REVIEWS_PER_FILM

MAX_LINK_DAYS = 7               # a sign-in link never lives longer than this (a longer-lived link is a longer-lived risk)
MAX_MEMBER_CAP = 1000

LINK_TYPES = ("one_time", "reusable")
FILM_SCOPES = ("all", "finalists")                       # what a new watch party's films are
ADD_ACTIONS = ("nothing", "email", "show_link")          # what happens when a person is added
MAIN_FIRST_ROLES = ("reviewer", "judge")                 # the role ticked first when adding someone to the main contest
PARTY_FIRST_ROLES = ("reviewer", "participant", "judge", "host")

DEFAULTS = {
    # sign-in links
    "site_email_link_type": "one_time",        # emailed links (including "films are ready" and "Email me a link"): one_time | reusable
    "site_email_link_days": 7,                 # how long an emailed link stays valid, 1 to 7
    "site_reusable_link_days": 7,              # the starting life offered for a link an admin issues by hand, 1 to 7
    # new watch parties
    "site_new_party_reviews_per_film": 2,
    "site_new_party_judging": True,
    "site_new_party_films": "all",
    "site_new_party_member_cap": 100,
    "site_new_party_finalist_count": 20,
    "site_new_party_watch_time": True,
    # adding a person
    "site_first_role_main": "reviewer",
    "site_first_role_party": "reviewer",
    "site_add_action": "nothing",
    # film import
    "site_import_lookup": True,
}


def _whole(value, low: int, high: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be a whole number from {low} to {high}")
    return value


def _choice(value, options: tuple, name: str):
    if value not in options:
        raise ValueError(f"{name} must be one of: {', '.join(options)}")
    return value


def _flag(value, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be true or false")
    return value


def _reviews(value, name: str):
    if value != EVERYONE:
        _whole(value, 1, MAX_REVIEWS_PER_FILM, name)
    return value


_CHECKS = {
    "site_email_link_type": lambda v, n: _choice(v, LINK_TYPES, n),
    "site_email_link_days": lambda v, n: _whole(v, 1, MAX_LINK_DAYS, n),
    "site_reusable_link_days": lambda v, n: _whole(v, 1, MAX_LINK_DAYS, n),
    "site_new_party_reviews_per_film": _reviews,
    "site_new_party_judging": _flag,
    "site_new_party_films": lambda v, n: _choice(v, FILM_SCOPES, n),
    "site_new_party_member_cap": lambda v, n: _whole(v, 1, MAX_MEMBER_CAP, n),
    "site_new_party_finalist_count": lambda v, n: _whole(v, 1, MAX_FINALISTS, n),
    "site_new_party_watch_time": _flag,
    "site_first_role_main": lambda v, n: _choice(v, MAIN_FIRST_ROLES, n),
    "site_first_role_party": lambda v, n: _choice(v, PARTY_FIRST_ROLES, n),
    "site_add_action": lambda v, n: _choice(v, ADD_ACTIONS, n),
    "site_import_lookup": _flag,
}


class SiteSettingsService:
    def __init__(self, repo: SettingsRepository):
        self.repo = repo                    # the main contest's settings rows

    def get(self) -> dict:
        """Every site setting with its value (the default where none was saved or the stored value is unusable)."""
        stored = self.repo.all()
        out = dict(DEFAULTS)
        for key, check in _CHECKS.items():
            if key not in stored:
                continue
            try:
                out[key] = check(json.loads(stored[key]), key)
            except ValueError:
                pass                        # a damaged value falls back to the default
        return out

    def update(self, data) -> dict:
        """Change the given settings (the rest stay). ValueError for an unknown setting or a bad value."""
        if not isinstance(data, dict):
            raise ValueError("Send a JSON object of settings")
        unknown = [k for k in data if k not in _CHECKS]
        if unknown:
            raise ValueError(f"Unknown setting: {unknown[0]}")
        clean = {key: _CHECKS[key](value, key) for key, value in data.items()}
        self.repo.set_many({k: json.dumps(v) for k, v in clean.items()})
        return self.get()

    # -- what the rest of the app asks ---------------------------------------------------------

    def email_link_policy(self) -> tuple[bool, int]:
        """(reusable?, days) for a link that is emailed."""
        s = self.get()
        return s["site_email_link_type"] == "reusable", int(s["site_email_link_days"])

    def reusable_link_days(self) -> int:
        return int(self.get()["site_reusable_link_days"])
