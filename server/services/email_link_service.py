"""Emailing one-time sign-in links (and a test message) to people the admin has invited."""
import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor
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
logger = logging.getLogger(__name__)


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
        # Self-service requests are handled off the request thread so that every answer takes the
        # same time (an unknown address and a real one look alike).
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="email-link")
        self._pending: set[Future] = set()
        # The throttle check and recording the new token must be one step: otherwise two requests
        # for the same person at the same moment both pass the check and both send.
        self._issue_lock = threading.Lock()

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

    def prepare_link(self, user_id: int, fallback_url: Optional[str] = None, system: bool = False) -> dict:
        """Make the person a fresh one-time link (7 days, works once) and return it with the person's row:
        `{"user", "link", "token", "expires_at"}`. The throttle (1 a minute, 5 an hour per person) is checked
        and the token recorded in one step, and their earlier unused one-time links stop working.
        `system=True` is for the automatic emails (films ready, ...): those are sent by the app itself, paced
        and once per kind, and one person can legitimately get several close together (an admin who is also a
        judge), so there is no throttle and earlier links stay valid until used or expired. The throttle is for
        the public "Email me a link" box and the admin's Email link button.
        Raises LookupError (no such user), EmailNotConfigured or EmailThrottled. The caller must send the
        link and call `discard(token)` if it could not be sent, so no undelivered link stays alive."""
        base = self.ensure_ready(fallback_url)
        user = self.users.get_by_id(user_id)
        if not user:
            raise LookupError("User not found")
        expires = (datetime.now(timezone.utc) + timedelta(days=LINK_DAYS)).strftime(_DB_FORMAT)
        with self._issue_lock:                       # (only the database work is under the lock, not the send)
            if not system:
                if self.tokens.recent_count(user_id, MIN_SECONDS_BETWEEN) >= 1:
                    raise EmailThrottled("A link was emailed to this person less than a minute ago. Wait a moment and try again.")
                if self.tokens.recent_count(user_id, 3600) >= MAX_PER_HOUR:
                    raise EmailThrottled("Too many links were emailed to this person in the last hour. Try again later.")
            token = self.tokens.issue(user_id, expires, cancel_earlier=not system)
        return {"user": user, "link": f"{base}/signin#{token}", "token": token, "expires_at": to_iso(expires)}

    def discard(self, token: str) -> None:
        """Throw away a prepared link that was not sent."""
        self.tokens.discard(token)

    def send_link(self, user_id: int, kind: str, fallback_url: Optional[str] = None, party: Optional[dict] = None) -> dict:
        """Email the person a fresh one-time link. kind: "invite" (first time) or "link" (another one). `party`
        ({"name", "roles", "by"}) is for a watch party's host: the message then says which party, and who invited them.
        Raises LookupError (no such user), EmailNotConfigured, EmailThrottled or MailError (not sent:
        the token is then thrown away, so no undelivered link exists)."""
        prepared = self.prepare_link(user_id, fallback_url)
        user = prepared["user"]
        expires = prepared["expires_at"]
        roles = UserRepository.roles_of(user)
        subject, text, html = self._compose(kind, prepared["link"], datetime.strptime(expires, "%Y-%m-%dT%H:%M:%SZ").strftime(_DB_FORMAT), roles, party)
        try:
            self.mailer.send(user["email"], subject, text, html)
        except MailError:
            self.discard(prepared["token"])
            raise
        return {"to": user["email"], "expires_at": expires}

    def request_link(self, email: str, fallback_url: Optional[str] = None) -> None:
        """Self-service: queue a link for whoever owns this address, if anyone does. Never reports
        whether the address is known, throttled or failed (the caller answers the same either way)."""
        fut = self._pool.submit(self._request_link, email, fallback_url)
        self._pending.add(fut)
        fut.add_done_callback(self._pending.discard)

    def _request_link(self, email: str, fallback_url: Optional[str]) -> None:
        try:
            user = self.users.get_by_email(email)
            if user:
                self.send_link(user["id"], "self", fallback_url)
                logger.info("signin.link_requested sent user_id=%s", user["id"])
            else:
                logger.info("signin.link_requested unknown_address")
        except (EmailNotConfigured, EmailThrottled, MailError) as exc:
            logger.info("signin.link_requested not_sent reason=%s", type(exc).__name__)
        except Exception:
            logger.exception("signin.link_requested failed")

    def wait(self, timeout: float = 10) -> None:
        """Block until queued self-service requests are done (used by tests)."""
        for fut in list(self._pending):
            fut.result(timeout)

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
    def _compose(kind: str, link: str, expires: str, roles: list[str], party: Optional[dict] = None) -> tuple[str, str, str]:
        day = datetime.strptime(expires, _DB_FORMAT).strftime("%d %B %Y")
        if party and kind == "invite":
            by = party.get("by") or "An administrator"
            intro = f"{by} has invited you to the watch party \"{party['name']}\" on IA Film Rater"
            intro += f" (as {' and '.join(party['roles'])})." if party.get("roles") else "."
        elif party:
            intro = f"{party.get('by') or 'An administrator'} has sent you a new sign-in link for the watch party \"{party['name']}\" on IA Film Rater."
        elif kind == "invite":
            intro = "An administrator has invited you to rate films on IA Film Rater"
            intro += f" (as {' and '.join(roles)})." if roles else "."
        elif kind == "self":
            intro = "You asked for a sign-in link for IA Film Rater."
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
        return (f"{party['name']}: {SUBJECT[0].lower()}{SUBJECT[1:]}" if party else SUBJECT), text, html
