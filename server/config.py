import os
from dataclasses import dataclass, field

_DEV_SECRET = "dev-secret-change-me"
_DEFAULT_DB_PATH = os.path.join(os.path.dirname(__file__), "app.db")


def _env(name: str, default: str):
    """Field default that reads the env var each time Settings() is created.

    (A plain `= os.environ.get(...)` default is evaluated once, at import time,
    so later env changes such as per-test DB_PATH values would be ignored.)
    """
    return field(default_factory=lambda: os.environ.get(name, default))


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    db_path: str = _env("DB_PATH", _DEFAULT_DB_PATH)
    session_secret: str = _env("SESSION_SECRET", _DEV_SECRET)

    # One-time switch for the move to the new schema. Set to "move-aside" and an old-style
    # database found at DB_PATH is renamed to <DB_PATH>.legacy-<time> (never deleted) and a
    # fresh one is created. Does nothing when the database is already the new kind, so a
    # forgotten setting is harmless. Any other value is ignored (the app then refuses the old file).
    legacy_db: str = _env("LEGACY_DB", "")

    # Public address of the site (e.g. https://ratings.example.org), used by the command-line
    # tool to print magic links. The admin panel builds links from the address in the browser.
    public_url: str = _env("PUBLIC_URL", "")

    # Emailing one-time sign-in links through Resend (https://resend.com). The API key is a
    # secret: keep it in the environment, never in the database. EMAIL_FROM is an address on a
    # domain verified in Resend, e.g. "IA Film Rater <login@example.org>". PUBLIC_URL (above) must
    # also be set, because links in emails are built from it.
    resend_api_key: str = _env("RESEND_API_KEY", "")
    email_from: str = _env("EMAIL_FROM", "")

    # Seconds to wait between two automatic emails (films ready, ...), so a hundred of them don't
    # exceed Resend's requests-per-second limit. Tests set it to 0.
    email_min_interval: float = field(default_factory=lambda: _env_float("EMAIL_MIN_INTERVAL", 0.6))

    # Background threads (the emailed-backup timer). Tests turn them off.
    background_workers: bool = field(default_factory=lambda: os.environ.get("BACKGROUND_WORKERS", "1").strip().lower() not in ("0", "false", "no", "off"))
    # How often (seconds) the timer looks for emailed backups that are due.
    backup_check_seconds: int = field(default_factory=lambda: max(5, _env_int("BACKUP_CHECK_SECONDS", 300)))

    # Administrators sign in with an emailed one-time link, not a reusable one, whenever email is set up (a stolen reusable link
    # would be full control for weeks). "1" turns that rule off: a way back in if email is down (see CLAUDE.md, Auth and roles).
    allow_admin_reusable_links: bool = field(default_factory=lambda: os.environ.get("ALLOW_ADMIN_REUSABLE_LINKS", "0").strip().lower() in ("1", "true", "yes", "on"))
    # Destructive admin actions need a sign-in from the last 15 minutes (when email is set up, so a fresh link can be sent).
    # "0" turns it off.
    require_fresh_login: bool = field(default_factory=lambda: os.environ.get("REQUIRE_FRESH_LOGIN", "1").strip().lower() not in ("0", "false", "no", "off"))

    # How many reverse proxies sit in front of the app (Railway: 1). Only then is the
    # X-Forwarded-For header trusted, so the login rate limit sees each client's own
    # address instead of the proxy's. Leave 0 when clients connect directly: otherwise
    # anyone could spoof the header to dodge the limit.
    trusted_proxy_hops: int = field(default_factory=lambda: _env_int("TRUSTED_PROXY_HOPS", 0))


def load_settings() -> Settings:
    return Settings()
