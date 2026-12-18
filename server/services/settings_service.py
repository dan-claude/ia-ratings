"""Site-wide settings the admin can change. Each has a default, so a fresh database needs no rows."""
import json

from ..repositories.settings_repo import SettingsRepository

MAX_FINALISTS = 1000

DEFAULTS = {
    "finalist_count": 20,           # how many films go on to the judges (the cut-off line is drawn below this many)
    "watch_time_enabled": True,     # show reviewers and judges how much film time they have left
}


class SettingsService:
    def __init__(self, repo: SettingsRepository):
        self.repo = repo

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
        return out

    def finalist_count(self) -> int:
        value = self.get()["finalist_count"]
        return value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_FINALISTS else DEFAULTS["finalist_count"]

    def watch_time_enabled(self) -> bool:
        value = self.get()["watch_time_enabled"]
        return value if isinstance(value, bool) else DEFAULTS["watch_time_enabled"]

    def update(self, data) -> dict:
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
        self.repo.set_many({k: json.dumps(v) for k, v in clean.items()})
        return self.get()
