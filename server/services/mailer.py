"""Sending email. Two senders with the same interface: `ResendMailer` (the real one, through
Resend's HTTP API) and `ConsoleMailer` (local development: prints the message instead)."""
import base64
import logging
import re
import uuid

import requests

logger = logging.getLogger(__name__)

RESEND_URL = "https://api.resend.com/emails"
_ADDRESS_RE = re.compile(r"[^<>\r\n]{1,150}<[^<>@\s]+@[^<>@\s]+\.[^<>@\s]+>|[^<>@\s]+@[^<>@\s]+\.[^<>@\s]+")


class MailError(RuntimeError):
    """The message could not be sent. `str(exc)` is safe to show an admin (never holds the API key).
    `status` is Resend's HTTP status when it answered, and `retry_after` the seconds it asked us to
    wait (a 429), so a sender that has many messages to send can slow down and try again."""

    def __init__(self, message: str, status: "int | None" = None, retry_after: "float | None" = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def valid_sender(value: str) -> bool:
    """`login@example.org` or `Name <login@example.org>`; no line breaks."""
    return isinstance(value, str) and len(value) <= 200 and bool(_ADDRESS_RE.fullmatch(value.strip()))


class ResendMailer:
    def __init__(self, api_key: str, sender: str, http=requests, timeout: float = 10.0):
        self.api_key = api_key
        self.sender = sender.strip()
        self.http = http
        self.timeout = timeout

    def send(self, to: str, subject: str, text: str, html: str, attachments=None) -> str:
        """Send one message and return Resend's id for it. Raises MailError. `attachments` is a list of
        `{"filename": str, "content": bytes}` (only the emailed backup has one)."""
        body = {"from": self.sender, "to": [to], "subject": subject, "text": text, "html": html}
        if attachments:
            body["attachments"] = [{"filename": a["filename"], "content": base64.b64encode(a["content"]).decode("ascii")}
                                   for a in attachments]
        try:
            r = self.http.post(
                RESEND_URL,
                json=body,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "ia-film-rater/1.0",
                    # A repeated request (e.g. a retry after a timeout) never sends twice.
                    "Idempotency-Key": uuid.uuid4().hex,
                },
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            logger.warning("mail.failed reason=%s", type(exc).__name__)
            raise MailError("Could not reach Resend. Try again in a moment.") from None
        if 200 <= r.status_code < 300:
            try:
                return str(r.json().get("id", ""))
            except ValueError:
                return ""
        detail = ""
        try:
            body = r.json()
            detail = str(body.get("message") or "")[:200] if isinstance(body, dict) else ""
        except ValueError:
            pass
        logger.warning("mail.failed status=%s detail=%s", r.status_code, detail)
        if r.status_code in (401, 403) and not detail:
            detail = "the API key was refused"
        retry_after = None
        try:
            retry_after = float(getattr(r, "headers", {}).get("retry-after"))
        except (TypeError, ValueError):
            pass
        raise MailError(f"Resend refused the message ({r.status_code}): {detail}" if detail else f"Resend refused the message ({r.status_code})",
                        status=r.status_code, retry_after=retry_after)


class ConsoleMailer:
    """Local development: log the message instead of sending it (so the link can be copied)."""

    def send(self, to: str, subject: str, text: str, html: str, attachments=None) -> str:
        files = "".join(f"\n[attachment {a['filename']}, {len(a['content'])} bytes]" for a in (attachments or []))
        logger.info("mail.dev (not sent) to=%s subject=%r\n%s%s", to, subject, text, files)
        return "dev"
