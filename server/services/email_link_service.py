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

LINK_DAYS = 7                 # how long an emailed link stays usable when nothing else is set (the site setting chooses 1 to 7)
MIN_SECONDS_BETWEEN = 60      # per person: at most one email a minute ...
MAX_PER_HOUR = 5              # ... and five an hour
_DB_FORMAT = "%Y-%m-%d %H:%M:%S"
SUBJECT = "Your sign-in link for IA Film Rater"
logger = logging.getLogger(__name__)


def _works(reusable: bool, day: str) -> str:
    """The sentence in an email that says how long the link works (one-time or reusable)."""
    if reusable:
        return f"The link can be used as many times as you like until {day} (UTC), so you can come back to it."
    return f"The link works once and expires on {day} (UTC)."


def _dont_forward(reusable: bool) -> str:
    return ("Don't forward it: anyone who has it can sign in as you." if reusable
            else "Don't forward it: whoever opens it first is signed in as you.")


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

    def __init__(self, users: UserRepository, tokens: EmailTokenRepository, mailer, public_url: str, sender: str = "",
                 site_settings=None):
        self.users = users
        self.site_settings = site_settings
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

    def policy(self, user, override: Optional[dict] = None) -> tuple[bool, int]:
        """(reusable?, days) for a link emailed to this person: the site settings, or what the admin picked for this one
        send (`override`: {"reusable": bool, "days": 1..7}). **Administrators always get one-time links.**"""
        reusable, days = self.site_settings.email_link_policy() if self.site_settings else (False, LINK_DAYS)
        if override:
            if override.get("reusable") is not None:
                reusable = bool(override["reusable"])
            if override.get("days") is not None:
                days = int(override["days"])
        if user is not None and user["is_admin"]:
            reusable = False
        return reusable, days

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
            "link_days": LINK_DAYS if not self.site_settings else self.site_settings.email_link_policy()[1],
            "link_type": "one_time" if not self.site_settings else ("reusable" if self.site_settings.email_link_policy()[0] else "one_time"),
        }

    def ensure_ready(self, fallback_url: Optional[str] = None) -> str:
        """The base address for links; raises EmailNotConfigured if mail or the address is missing."""
        st = self.status(fallback_url)
        if not st["configured"]:
            raise EmailNotConfigured("Email is not set up: " + "; ".join(st["missing"]) + " must be set.")
        return st["public_url"]

    def prepare_link(self, user_id: int, fallback_url: Optional[str] = None, system: bool = False,
                     override: Optional[dict] = None) -> dict:
        """Make the person a fresh link (one-time or reusable, and how many days, from the site settings or `override`;
        administrators always get a one-time one) and return it with the person's row:
        `{"user", "link", "token", "expires_at", "reusable"}`. The throttle (1 a minute, 5 an hour per person) is checked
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
        reusable, days = self.policy(user, override)
        expires = (datetime.now(timezone.utc) + timedelta(days=days)).strftime(_DB_FORMAT)
        with self._issue_lock:                       # (only the database work is under the lock, not the send)
            if not system:
                if self.tokens.recent_count(user_id, MIN_SECONDS_BETWEEN) >= 1:
                    raise EmailThrottled("A link was emailed to this person less than a minute ago. Wait a moment and try again.")
                if self.tokens.recent_count(user_id, 3600) >= MAX_PER_HOUR:
                    raise EmailThrottled("Too many links were emailed to this person in the last hour. Try again later.")
            token = self.tokens.issue(user_id, expires, cancel_earlier=not system, reusable=reusable)
        return {"user": user, "link": f"{base}/signin#{token}", "token": token, "expires_at": to_iso(expires), "reusable": reusable}

    def discard(self, token: str) -> None:
        """Throw away a prepared link that was not sent."""
        self.tokens.discard(token)

    def send_link(self, user_id: int, kind: str, fallback_url: Optional[str] = None, party: Optional[dict] = None,
                  override: Optional[dict] = None) -> dict:
        """Email the person a fresh link (one-time or reusable: see `prepare_link`). kind: "invite" (first time) or "link" (another one). `party`
        ({"name", "roles", "by"}) is for a watch party's host: the message then says which party, and who invited them.
        Raises LookupError (no such user), EmailNotConfigured, EmailThrottled or MailError (not sent:
        the token is then thrown away, so no undelivered link exists)."""
        prepared = self.prepare_link(user_id, fallback_url, override=override)
        user = prepared["user"]
        expires = prepared["expires_at"]
        roles = UserRepository.roles_of(user)
        subject, text, html = self._compose(kind, prepared["link"], datetime.strptime(expires, "%Y-%m-%dT%H:%M:%SZ").strftime(_DB_FORMAT), roles, party,
                                            reusable=prepared["reusable"])
        try:
            self.mailer.send(user["email"], subject, text, html)
        except MailError:
            self.discard(prepared["token"])
            raise
        return {"to": user["email"], "expires_at": expires, "reusable": prepared["reusable"]}

    def request_link(self, email: str, fallback_url: Optional[str] = None) -> None:
        """Self-service: queue a link for whoever owns this address, if anyone does. Never reports
        whether the address is known, throttled or failed (the caller answers the same either way)."""
        fut = self._pool.submit(self._request_link, email, fallback_url)
        self._pending.add(fut)
        fut.add_done_callback(self._pending.discard)

    def _request_link(self, email: str, fallback_url: Optional[str]) -> None:
        try:
            user = self.users.get_by_email(email)
            if user and not user["archived_at"]:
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
        """The user id for an unused, unexpired emailed link (a one-time one is then used up), else None."""
        found = self.redeem_detail(token)
        return found[0] if found else None

    def redeem_detail(self, token) -> Optional[tuple[int, bool]]:
        """`(user id, reusable)` for a link that can be used now (see EmailTokenRepository.redeem_detail), else None."""
        if not isinstance(token, str) or not token or len(token) > 200:
            return None
        return self.tokens.redeem_detail(token)

    @staticmethod
    def _compose(kind: str, link: str, expires: str, roles: list[str], party: Optional[dict] = None,
                 reusable: bool = False) -> tuple[str, str, str]:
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
            f"{_works(reusable, day)} "
            f"{_dont_forward(reusable)}\n\n"
            "If you were not expecting this message, you can ignore it."
        )
        html = (
            f"<p>{escape(intro)}</p>"
            "<p>To sign in, open this link, then press the <strong>Sign in</strong> button:</p>"
            f'<p><a href="{escape(link, quote=True)}">{escape(link)}</a></p>'
            f"<p>{escape(_works(reusable, day))} {escape(_dont_forward(reusable))}</p>"
            "<p>If you were not expecting this message, you can ignore it.</p>"
        )
        return (f"{party['name']}: {SUBJECT[0].lower()}{SUBJECT[1:]}" if party else SUBJECT), text, html
