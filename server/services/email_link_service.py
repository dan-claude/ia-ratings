"""Emailing one-time sign-in links (and a test message) to people the admin has invited."""
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Optional
from urllib.parse import urlsplit

from ..repositories.email_token_repo import EmailTokenRepository
from ..repositories.user_repo import UserRepository
from .login_link_service import to_iso
from .mailer import MailError

LINK_DAYS = 7                 # how long an emailed link stays usable (it can be used once)
MIN_SECONDS_BETWEEN = 60      # per person: at most one email a minute ...
MAX_PER_HOUR = 5              # ... and five an hour
_DB_FORMAT = "%Y-%m-%d %H:%M:%S"
SUBJECT = "Your sign-in link for IA Film Rater"


class EmailNotConfigured(RuntimeError):
    """No mailer, or no usable public address to build links from."""


class EmailThrottled(RuntimeError):
    """Too many emails to this person (the message says when to try again)."""


def clean_public_url(value: str) -> Optional[str]:
    """The site address without a trailing slash, or None if it is missing or unsafe to use in an
    email: it must be https (http only for localhost) and have no path, query or fragment."""
    value = (value or "").strip().rstrip("/")
    parts = urlsplit(value)
    if not parts.hostname or parts.path or parts.query or parts.fragment or parts.username:
        return None
    local = parts.hostname in ("localhost", "127.0.0.1", "::1") or parts.hostname.endswith(".localhost")
    if parts.scheme == "https" or (parts.scheme == "http" and local):
        return value
    return None


class EmailLinkService:
    """Sends one-time links. The address in a link always comes from the configured PUBLIC_URL,
    never from the request (a forged Host header must not be able to point a link elsewhere).
    In local development with no PUBLIC_URL the caller may pass the browser's own address."""

    def __init__(self, users: UserRepository, tokens: EmailTokenRepository, mailer, public_url: str, sender: str = ""):
        self.users = users
        self.tokens = tokens
        self.mailer = mailer
        self.public_url = clean_public_url(public_url)
        self.sender = sender

    def _base(self, fallback_url: Optional[str]) -> Optional[str]:
        return self.public_url or (clean_public_url(fallback_url) if fallback_url else None)

    def status(self, fallback_url: Optional[str] = None) -> dict:
        missing = []
        if self.mailer is None:
            missing.append("RESEND_API_KEY and EMAIL_FROM")
        if self._base(fallback_url) is None:
            missing.append("PUBLIC_URL (https address of this site)")
        return {
            "configured": not missing,
            "from": self.sender or None,
            "public_url": self._base(fallback_url),
            "missing": missing,
            "link_days": LINK_DAYS,
        }

    def ensure_ready(self, fallback_url: Optional[str] = None) -> str:
        """The base address for links; raises EmailNotConfigured if mail or the address is missing."""
        st = self.status(fallback_url)
        if not st["configured"]:
            raise EmailNotConfigured("Email is not set up: " + "; ".join(st["missing"]) + " must be set.")
        return st["public_url"]

    def send_link(self, user_id: int, kind: str, fallback_url: Optional[str] = None) -> dict:
        """Email the person a fresh one-time link. kind: "invite" (first time) or "link" (another one).
        Raises LookupError (no such user), EmailNotConfigured, EmailThrottled or MailError (not sent:
        the token is then thrown away, so no undelivered link exists)."""
        base = self.ensure_ready(fallback_url)
        user = self.users.get_by_id(user_id)
        if not user:
            raise LookupError("User not found")
        if self.tokens.recent_count(user_id, MIN_SECONDS_BETWEEN) >= 1:
            raise EmailThrottled("A link was emailed to this person less than a minute ago. Wait a moment and try again.")
        if self.tokens.recent_count(user_id, 3600) >= MAX_PER_HOUR:
            raise EmailThrottled("Too many links were emailed to this person in the last hour. Try again later.")
        expires = (datetime.now(timezone.utc) + timedelta(days=LINK_DAYS)).strftime(_DB_FORMAT)
        token = self.tokens.issue(user_id, expires)
        link = f"{base}/signin#{token}"
        roles = UserRepository.roles_of(user)
        subject, text, html = self._compose(kind, link, expires, roles)
        try:
            self.mailer.send(user["email"], subject, text, html)
        except MailError:
            self.tokens.discard(token)
            raise
        return {"to": user["email"], "expires_at": to_iso(expires)}

    def send_test(self, to: str) -> dict:
        """A harmless message (no link) to check that sending works."""
        if self.mailer is None:
            raise EmailNotConfigured("Email is not set up: " + "; ".join(self.status()["missing"]) + " must be set.")
        text = "This is a test message from IA Film Rater. If you can read it, email sending works. No action is needed."
        html = f"<p>{escape(text)}</p>"
        self.mailer.send(to, "Test message from IA Film Rater", text, html)
        return {"to": to}

    def redeem(self, token) -> Optional[int]:
        """The user id for an unused, unexpired emailed link (which is then used up), else None."""
        if not isinstance(token, str) or not token or len(token) > 200:
            return None
        return self.tokens.redeem(token)

    @staticmethod
    def _compose(kind: str, link: str, expires: str, roles: list[str]) -> tuple[str, str, str]:
        day = datetime.strptime(expires, _DB_FORMAT).strftime("%d %B %Y")
        if kind == "invite":
            intro = "An administrator has invited you to rate films on IA Film Rater"
            intro += f" (as {' and '.join(roles)})." if roles else "."
        else:
            intro = "An administrator has sent you a new sign-in link for IA Film Rater."
        text = (
            f"{intro}\n\n"
            "To sign in, open this link, then press the Sign in button:\n"
            f"{link}\n\n"
            f"The link works once and expires on {day} (UTC). "
            "Don't forward it: whoever opens it first is signed in as you.\n\n"
            "If you were not expecting this message, you can ignore it."
        )
        html = (
            f"<p>{escape(intro)}</p>"
            "<p>To sign in, open this link, then press the <strong>Sign in</strong> button:</p>"
            f'<p><a href="{escape(link, quote=True)}">{escape(link)}</a></p>'
            f"<p>The link works once and expires on {escape(day)} (UTC). "
            "Don't forward it: whoever opens it first is signed in as you.</p>"
            "<p>If you were not expecting this message, you can ignore it.</p>"
        )
        return SUBJECT, text, html
