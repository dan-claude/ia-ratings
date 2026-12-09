"""Emailed backups: each admin can ask for a backup of the whole database, protected by a password, in their
inbox on a schedule and whenever they press a button. The file is the backup JSON (exactly what the Backup
download holds) inside an encrypted web page (see backup_file.py). The password is never stored: only a key
derived from it. The only email the app sends with an attachment."""
import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Optional

from ..db import Database
from ..repositories.backup_settings_repo import BackupSettingsRepository
from ..repositories.user_repo import UserRepository
from . import backup_file
from .backup_service import build_backup
from .login_link_service import to_iso
from .mailer import MailError

logger = logging.getLogger(__name__)

FREQUENCIES = ("daily", "weekly")
DUE_HOUR_UTC = 3                      # scheduled backups go out around 03:00 UTC (weekly: on Mondays)
RETRY_AFTER_FAILURE = timedelta(hours=1)
MAX_ATTACHMENT_BYTES = 30 * 1024 * 1024    # (base64 makes it a third bigger; email services cap a message well above this)
_FMT = "%Y-%m-%d %H:%M:%S"


class BackupError(Exception):
    """A backup can't be sent for a reason the admin can fix; `code` goes to the client."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def next_due(frequency: str, now: datetime) -> datetime:
    """The next 03:00 UTC (daily) or the next Monday 03:00 UTC (weekly) after `now`."""
    base = now.replace(hour=DUE_HOUR_UTC, minute=0, second=0, microsecond=0)
    if frequency == "weekly":
        base += timedelta(days=(0 - now.weekday()) % 7)
    return base if base > now else base + timedelta(days=7 if frequency == "weekly" else 1)


class BackupEmailService:
    def __init__(self, db: Database, settings: BackupSettingsRepository, users: UserRepository, mailer, sender: str = ""):
        self.db = db
        self.repo = settings
        self.users = users
        self.mailer = mailer
        self.sender = sender

    # -- the settings -------------------------------------------------------------------------------

    def get(self, user_id: int) -> dict:
        """What the admin sees. Never the password and never the key."""
        row = self.repo.get(user_id)
        return {
            "email_configured": self.mailer is not None,
            "enabled": bool(row and row["enabled"]),
            "frequency": row["frequency"] if row else "weekly",
            "password_set": bool(row and row["key_hex"]),
            "next_due_at": to_iso(row["next_due_at"]) if row and row["next_due_at"] else None,
            "last_sent_at": to_iso(row["last_sent_at"]) if row and row["last_sent_at"] else None,
            "last_status": row["last_status"] if row else None,
            "last_error": row["last_error"] if row else None,
            "last_bytes": row["last_bytes"] if row else None,
        }

    def save(self, user_id: int, enabled=None, frequency=None, password=None, now: Optional[datetime] = None) -> dict:
        """Change the person's settings. ValueError for a bad value; BackupError (`no_password`) if turned on
        without a password. A new password replaces the key; leaving it out keeps the old one."""
        now = now or datetime.now(timezone.utc)
        if enabled is not None and not isinstance(enabled, bool):
            raise ValueError("enabled must be true or false")
        if frequency is not None and frequency not in FREQUENCIES:
            raise ValueError("frequency must be daily or weekly")
        if password is not None:
            if not isinstance(password, str) or not backup_file.MIN_PASSWORD <= len(password) <= backup_file.MAX_PASSWORD:
                raise ValueError(f"The backup password must be {backup_file.MIN_PASSWORD} to {backup_file.MAX_PASSWORD} characters long.")
        row = self.repo.get(user_id)
        fields = {}
        if password is not None:
            d = backup_file.derive(password)
            fields.update(key_salt=d["salt"].hex(), key_iterations=d["iterations"], key_hex=d["key"].hex())
        has_key = password is not None or bool(row and row["key_hex"])
        new_enabled = bool(row and row["enabled"]) if enabled is None else enabled
        new_freq = frequency or (row["frequency"] if row else "weekly")
        if new_enabled and not has_key:
            raise BackupError("no_password", "Set a backup password first: the emailed backups are protected by it.")
        if frequency is not None:
            fields["frequency"] = frequency
        if enabled is not None:
            fields["enabled"] = int(enabled)
        if new_enabled:
            if not (row and row["enabled"]) or frequency is not None:       # just switched on, or the schedule changed
                fields["next_due_at"] = next_due(new_freq, now).strftime(_FMT)
        elif enabled is False:
            fields["next_due_at"] = None
        self.repo.save(user_id, **fields)
        if password is not None:
            self.repo.clear_last(user_id)          # a new password is a fresh start: an old failure no longer applies
        return self.get(user_id)

    # -- sending -------------------------------------------------------------------------------------

    def send_now(self, user_id: int, now: Optional[datetime] = None) -> dict:
        """Email this admin a backup now. BackupError: `email_not_configured` or `no_password`. MailError if the
        message could not be sent (the failure is recorded for the settings page too)."""
        if self.mailer is None:
            raise BackupError("email_not_configured", "Email is not set up (RESEND_API_KEY, EMAIL_FROM and PUBLIC_URL), so a backup can't be emailed.")
        row = self.repo.get(user_id)
        user = self.users.get_by_id(user_id)
        if not user:
            raise LookupError("User not found")
        if not (row and row["key_hex"]):
            raise BackupError("no_password", "Set a backup password first: the emailed backups are protected by it.")
        return self._deliver(user, row, now or datetime.now(timezone.utc))

    def _deliver(self, user, row, now: datetime) -> dict:
        derived = {"salt": bytes.fromhex(row["key_salt"]), "iterations": int(row["key_iterations"]), "key": bytes.fromhex(row["key_hex"])}
        try:
            backup = build_backup(self.db)
            raw = json.dumps(backup, indent=2, ensure_ascii=False).encode("utf-8")
            day = now.strftime("%Y-%m-%d")
            page = backup_file.build_page(raw, derived, now.strftime("%d %B %Y").lstrip("0"), f"ia_ratings_backup_{day}.json")
            content = page.encode("utf-8")
            if len(content) > MAX_ATTACHMENT_BYTES:
                raise MailError(f"The backup is {len(content) // (1024 * 1024)} MB, too big to email. Use the Backup download instead.")
            subject, text, html = self._compose(now)
            self.mailer.send(user["email"], subject, text, html,
                             attachments=[{"filename": f"ia-film-rater-backup-{day}.html", "content": content}])
        except MailError as exc:
            self.repo.record(int(user["id"]), "failed", str(exc), None)
            logger.warning("backup.email.failed user_id=%s reason=%s", user["id"], exc)
            raise
        except Exception:
            self.repo.record(int(user["id"]), "failed", "Unexpected error. See the server log.", None)
            logger.exception("backup.email.failed user_id=%s", user["id"])
            raise
        self.repo.record(int(user["id"]), "sent", None, len(content))
        logger.info("backup.email.sent user_id=%s bytes=%s", user["id"], len(content))
        return {"sent": True, "to": user["email"], "bytes": len(content)}

    @staticmethod
    def _compose(now: datetime) -> tuple[str, str, str]:
        day = now.strftime("%d %B %Y").lstrip("0")
        subject = f"IA Film Rater backup, {day}"
        text = (f"Your backup of IA Film Rater is attached. It is protected with the password you set on Exports and "
                "safety; the password is not in this email.\n\n"
                "To open it, save the file and double-click it: it opens in your web browser. Type your backup password, "
                "then press \"Download the backup file\". To use it, open the site's Exports and safety page and press "
                "Restore.\n\n"
                "It contains every person's email address, score and comment, so keep it private. To stop these emails, "
                "switch them off on Exports and safety.")
        html = ("<p>Your backup of IA Film Rater is attached. It is protected with the password you set on "
                "<strong>Exports and safety</strong>; the password is not in this email.</p>"
                "<p>To open it, save the file and double-click it: it opens in your web browser. Type your backup "
                "password, then press <strong>Download the backup file</strong>. To use it, open the site's "
                "<strong>Exports and safety</strong> page and press <strong>Restore</strong>.</p>"
                "<p>It contains every person's email address, score and comment, so keep it private. To stop these "
                "emails, switch them off on Exports and safety.</p>")
        return subject, text, html

    # -- the timer ----------------------------------------------------------------------------------------

    def run_due(self, now: Optional[datetime] = None) -> int:
        """Send every backup that is due (called every few minutes by the timer, and once at startup so one
        missed while the app was down goes out). Each is claimed first, so two runs at once send it once. A
        person who is no longer an admin has theirs switched off. A failure is recorded and tried again in an
        hour. Returns how many were sent."""
        now = now or datetime.now(timezone.utc)
        sent = 0
        for row in self.repo.due(now.strftime(_FMT)):
            uid = int(row["user_id"])
            user = self.users.get_by_id(uid)
            if not user or not user["is_admin"]:
                self.repo.save(uid, enabled=0, next_due_at=None)
                continue
            if self.mailer is None:
                continue
            if not self.repo.claim(uid, row["next_due_at"], next_due(row["frequency"], now).strftime(_FMT)):
                continue                                   # another run took it
            try:
                self._deliver(user, row, now)
                sent += 1
            except Exception:
                self.repo.save(uid, next_due_at=(now + RETRY_AFTER_FAILURE).strftime(_FMT))     # try again soon
        return sent


class BackupScheduler:
    """One background thread that calls `run_due` every `interval` seconds (the first time after a short delay,
    so a backup missed while the app was down goes out soon after it starts)."""

    def __init__(self, service: BackupEmailService, interval: float = 300, initial_delay: float = 30):
        self.service, self.interval, self.initial_delay = service, interval, initial_delay
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="backup-timer", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        wait = self.initial_delay
        while not self._stop.wait(wait):
            wait = self.interval
            try:
                self.service.run_due()
            except Exception:
                logger.exception("backup.timer.failed")
