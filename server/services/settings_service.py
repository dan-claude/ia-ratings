"""The settings of one place (the main contest or a watch party). Each has a default, so a new place needs no rows."""
import json

from ..repositories.settings_repo import SettingsRepository

MAX_FINALISTS = 1000
MAX_REVIEWS_PER_FILM = 100
EVERYONE = "everyone"           # reviews_per_film: every reviewer rates every film

DEFAULTS = {
    "finalist_count": 20,           # how many films go on to the judges (the cut-off line is drawn below this many)
    "watch_time_enabled": True,     # show reviewers and judges how much film time they have left
    "reviews_per_film": 2,          # how many different reviewers get each film: a number, or "everyone"
    "judging_enabled": True,        # does this place have the judging round (finalists) at all
    "participants_start_with_film": False,   # watch parties: do participants' screens start with the film player shown? (they can switch it)
    "film_scope": "all",            # which films the place rates: "all" of them, or only "finalists" (the main contest's, as they are when the films are handed out)
}
FILM_SCOPES = ("all", "finalists")

# The main contest always has the judging round. (Its reviewers per film started out fixed at 2; it is a setting like any
# other now, 2 by default.)
MAIN_FIXED = {"judging_enabled": True, "film_scope": "all"}

# Not a setting anyone edits: the number of reviews every film needs, worked out when the films were handed out
# ("everyone" becomes the number of reviewers then). Removed again when the distribution is reset.
_NEEDED_KEY = "reviews_needed"
# Also internal: for a place whose films are "finalists", the film ids it was handed out with (a snapshot of the main contest's finalists).
_SCOPE_KEY = "scope_film_ids"


class SettingsService:
    def __init__(self, repo: SettingsRepository, main: bool = False):
        self.repo = repo
        self.main = main                # True for the main contest, whose judging round is always on

    def get(self) -> dict:
        """Every setting with its value (the default where none was saved)."""
        stored = self.repo.all()
        out = dict(DEFAULTS)
        for key in DEFAULTS:
            if key in stored:
                try:
                    out[key] = json.loads(stored[key])
                except ValueError:
                    pass                  # a damaged value falls back to the default
        if self.main:
            out.update(MAIN_FIXED)
        return out

    def finalist_count(self) -> int:
        value = self.get()["finalist_count"]
        return value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_FINALISTS else DEFAULTS["finalist_count"]

    def watch_time_enabled(self) -> bool:
        value = self.get()["watch_time_enabled"]
        return value if isinstance(value, bool) else DEFAULTS["watch_time_enabled"]

    def judging_enabled(self) -> bool:
        value = self.get()["judging_enabled"]
        return value if isinstance(value, bool) else DEFAULTS["judging_enabled"]

    def reviews_per_film(self):
        """The setting: a whole number, or "everyone" (resolved when the films are handed out)."""
        value = self.get()["reviews_per_film"]
        if value == EVERYONE:
            return EVERYONE
        return value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_REVIEWS_PER_FILM else DEFAULTS["reviews_per_film"]

    def reviews_needed(self):
        """The number worked out when the films were handed out, or None if they haven't been."""
        raw = self.repo.all().get(_NEEDED_KEY)
        try:
            value = json.loads(raw) if raw is not None else None
        except ValueError:
            return None
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else None

    def film_scope(self) -> str:
        value = self.get()["film_scope"]
        return value if value in FILM_SCOPES else DEFAULTS["film_scope"]

    def scope_film_ids(self):
        """The film ids this place's films were fixed to at hand-out (a list), or None when nothing was fixed."""
        raw = self.repo.all().get(_SCOPE_KEY)
        try:
            value = json.loads(raw) if raw is not None else None
        except ValueError:
            return None
        return [int(i) for i in value] if isinstance(value, list) else None

    def set_scope_film_ids(self, ids) -> None:
        """Fix the place's films to these ids (None forgets them: the place's films follow the main contest's finalists again)."""
        if ids is None:
            self.repo.delete(_SCOPE_KEY)
        else:
            self.repo.set_many({_SCOPE_KEY: json.dumps(sorted(int(i) for i in ids))})

    def set_reviews_needed(self, n) -> None:
        """Remember the number of reviews every film needs (None forgets it)."""
        if n is None:
            self.repo.delete(_NEEDED_KEY)
        else:
            self.repo.set_many({_NEEDED_KEY: json.dumps(int(n))})

    def update(self, data, allow_main_fixed: bool = False) -> dict:
        """Change the given settings (the rest stay). ValueError for an unknown setting or a bad value."""
        if not isinstance(data, dict):
            raise ValueError("Send a JSON object of settings")
        unknown = [k for k in data if k not in DEFAULTS]
        if unknown:
            raise ValueError(f"Unknown setting: {unknown[0]}")
        clean = {}
        if "finalist_count" in data:
            n = data["finalist_count"]
            if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_FINALISTS:
                raise ValueError(f"finalist_count must be a whole number from 1 to {MAX_FINALISTS}")
            clean["finalist_count"] = n
        if "watch_time_enabled" in data:
            if not isinstance(data["watch_time_enabled"], bool):
                raise ValueError("watch_time_enabled must be true or false")
            clean["watch_time_enabled"] = data["watch_time_enabled"]
        if "reviews_per_film" in data:
            n = data["reviews_per_film"]
            if n != EVERYONE and (isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_REVIEWS_PER_FILM):
                raise ValueError(f'reviews_per_film must be a whole number from 1 to {MAX_REVIEWS_PER_FILM}, or "{EVERYONE}"')
            clean["reviews_per_film"] = n
        if "film_scope" in data:
            if data["film_scope"] not in FILM_SCOPES:
                raise ValueError('film_scope must be "all" or "finalists"')
            if self.main and data["film_scope"] != "all":
                raise ValueError("The main contest rates every film")
            clean["film_scope"] = data["film_scope"]
        if "participants_start_with_film" in data:
            if not isinstance(data["participants_start_with_film"], bool):
                raise ValueError("participants_start_with_film must be true or false")
            clean["participants_start_with_film"] = data["participants_start_with_film"]
        if "judging_enabled" in data:
            if not isinstance(data["judging_enabled"], bool):
                raise ValueError("judging_enabled must be true or false")
            if self.main and data["judging_enabled"] is not True:
                raise ValueError("The main contest always has the judging round")
            clean["judging_enabled"] = data["judging_enabled"]
        self.repo.set_many({k: json.dumps(v) for k, v in clean.items()})
        return self.get()
