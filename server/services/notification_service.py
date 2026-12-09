"""The automatic emails (films ready, all films reviewed, ...): who gets which, and a background sender.

Each email is one row in `notifications` per (kind, person), so it is sent once. Rows start `waiting`;
a single background thread sends them one at a time (paced, so a hundred of them stay under Resend's
requests-per-second limit) and marks each `sent` or `failed` with the reason, so the admin can see what
went out and send the failed ones again. A person's one-time sign-in link is made for each message."""
import json
import logging
import threading
import time
from typing import Callable, Optional

from ..repositories.assignment_repo import AssignmentRepository
from ..repositories.film_repo import FilmRepository
from ..repositories.notification_repo import NotificationRepository
from ..repositories.user_repo import UserRepository
from .distribution_service import REVIEWS_PER_FILM
from .email_link_service import EmailLinkService, EmailNotConfigured, EmailThrottled
from .login_link_service import to_iso
from .mailer import MailError

logger = logging.getLogger(__name__)

KINDS = ("reviewers_ready", "all_reviewed", "judges_ready", "judges_done", "restored")
PAYLOAD_KINDS = ("restored",)   # kinds whose email has content of its own for each person (stored with the row)
MODES = ("unsent", "failed", "all")
MAX_SEND_ATTEMPTS = 3          # a 429 from Resend is waited out and retried this many times

# builder(user_row, link, expires_at_iso[, payload]) -> (subject, text, html); payload only for PAYLOAD_KINDS
Builder = Callable[[object, str, str], tuple]


class NotificationService:
    def __init__(self, repo: NotificationRepository, users: UserRepository, assignments: AssignmentRepository,
                 email_links: EmailLinkService, mailer, min_interval: float = 0.6, sleep=time.sleep,
                 films: Optional[FilmRepository] = None, ranking=None):
        self.repo = repo
        self.users = users
        self.assignments = assignments
        self.films = films
        self.ranking = ranking
        self.email_links = email_links
        self.mailer = mailer
        self.min_interval = min_interval
        self._sleep = sleep
        self.builders: dict[str, Builder] = {}
        self._fallback_url: Optional[str] = None
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    def register(self, kind: str, builder: Builder) -> None:
        """Say how the email of `kind` is written."""
        if kind not in KINDS:
            raise ValueError(f"Unknown notification kind: {kind}")
        self.builders[kind] = builder

    # -- who ------------------------------------------------------------------------------

    def audience(self, kind: str) -> list[int]:
        """The people who should get an email of this kind: reviewers who were handed films, judges who
        were given the pool, or every admin."""
        if kind == "reviewers_ready":
            with_films = set(self.assignments.user_ids_in_round("reviewers"))
            return [int(u["id"]) for u in self.users.list_with_role("reviewer") if int(u["id"]) in with_films]
        if kind == "judges_ready":
            with_films = set(self.assignments.user_ids_in_round("judges"))
            return [int(u["id"]) for u in self.users.list_with_role("judge") if int(u["id"]) in with_films]
        if kind in ("all_reviewed", "judges_done"):
            return [int(u["id"]) for u in self.users.list_with_role("admin")]
        if kind == "restored":
            return self.repo.user_ids("restored")      # only people the restore wrote notes for (nobody new is added later)
        raise ValueError(f"Unknown notification kind: {kind}")

    # -- queueing -------------------------------------------------------------------------

    def queue(self, kind: str, mode: str = "unsent", user_ids=None, fallback_url: Optional[str] = None) -> int:
        """Queue emails of `kind`. mode "unsent": people with no email of this kind yet; "failed": retry the
        failed ones; "all": everyone again (even those already sent). `user_ids` limits it to those people.
        Returns how many were queued. ValueError for a bad kind, mode or ids; EmailNotConfigured if
        sending can't work (nothing is queued then)."""
        if kind not in KINDS:
            raise ValueError(f"Unknown notification kind: {kind}")
        if mode not in MODES:
            raise ValueError(f"only must be one of: {', '.join(MODES)}")
        if user_ids is not None and (not isinstance(user_ids, list) or not all(isinstance(u, int) and not isinstance(u, bool) for u in user_ids)):
            raise ValueError("user_ids must be a list of numbers")
        self.email_links.ensure_ready(fallback_url)
        if mode == "failed":
            ids = [int(r["user_id"]) for r in self.repo.list_all() if r["kind"] == kind and r["status"] == "failed"]
        else:
            ids = self.audience(kind)
        if user_ids is not None:
            ids = [u for u in ids if u in set(user_ids)]
        queued = self.repo.queue(kind, ids, mode)
        logger.info("notification.queued kind=%s mode=%s queued=%s audience=%s", kind, mode, queued, len(ids))
        if queued:
            self._fallback_url = fallback_url
            self._ensure_worker()
        return queued

    def queue_restored(self, notes: dict[int, dict], fallback_url: Optional[str] = None) -> int:
        """After a restore: queue the "restored" email for these people, each with their own note
        ({user_id: payload}). EmailNotConfigured if sending can't work (nothing is queued)."""
        self.email_links.ensure_ready(fallback_url)
        queued = self.repo.queue("restored", list(notes), "unsent", {u: json.dumps(p) for u, p in notes.items()})
        logger.info("notification.queued kind=restored mode=unsent queued=%s audience=%s", queued, len(notes))
        if queued:
            self._fallback_url = fallback_url
            self._ensure_worker()
        return queued

    def rebuild_after_restore(self, kept: list) -> int:
        """A restore wipes the record of automatic emails. Put back the ones that were sent before the restore (as
        (kind, email, sent_at)) and still describe what the restored data holds, so the pages don't offer to send
        them again. Returns how many were put back."""
        count = 0
        for kind, email, sent_at in kept:
            user = self.users.get_by_email(email)
            if user:
                self.repo.put_sent(kind, int(user["id"]), sent_at)
                count += 1
        return count

    def still_true(self, kind: str, user_id: int) -> bool:
        """Does the data now hold what the email of this kind announced to this person?"""
        if kind in ("reviewers_ready", "judges_ready"):
            return user_id in self.audience(kind)
        if kind == "all_reviewed":
            return user_id in self.audience(kind) and self._all_reviewed()
        if kind == "judges_done":
            return user_id in self.audience(kind) and self._judges_done()
        return False           # "restored" is about that one restore

    # -- what fires the emails to admins -------------------------------------------------------

    def after_rating(self, round: str, fallback_url: Optional[str] = None) -> None:
        """Called after a person's rating was saved for the first time. When the last film gets its last
        review, every admin is emailed the table (once); when the last judge finishes the pool, every admin is
        emailed the judges' table (once). Never raises: a rating must not fail because an email could not be
        queued. (Changing a saved rating does not call this: nothing is sent again for an edit.)"""
        try:
            if round == "reviewers" and not self.repo.exists("all_reviewed") and self._all_reviewed():
                self._fire("all_reviewed", fallback_url)
            elif round == "judges" and not self.repo.exists("judges_done") and self._judges_done():
                self._fire("judges_done", fallback_url)
        except Exception:
            logger.exception("notification.trigger_failed round=%s", round)

    def _all_reviewed(self) -> bool:
        return (self.films is not None and self.films.count() > 0
                and self.assignments.count_films_needing_reviews(REVIEWS_PER_FILM) == 0)

    def _judges_done(self) -> bool:
        from .ranking_service import PoolError
        try:
            return bool(self.ranking is not None and self.ranking.judge_rankings()["complete"])
        except PoolError:
            return False

    def _fire(self, kind: str, fallback_url: Optional[str]) -> None:
        try:
            queued = self.queue(kind, "unsent", None, fallback_url)
        except EmailNotConfigured:
            logger.info("notification.skipped kind=%s reason=email_not_configured", kind)    # the admin can send it later
            return
        logger.info("notification.fired kind=%s queued=%s", kind, queued)

    def reset(self, kinds) -> None:
        """Forget these kinds (so they can be sent again): after the distribution or the pool is reset."""
        self.repo.delete_kinds(kinds)

    # -- what the admin sees ---------------------------------------------------------------

    def status(self) -> dict:
        out = {k: {"waiting": 0, "sent": 0, "failed": 0, "audience": len(self.audience(k)), "people": []} for k in KINDS}
        for r in self.repo.list_all():
            k = out.get(r["kind"])
            if k is None:
                continue
            k[r["status"]] += 1
            k["people"].append({"user_id": int(r["user_id"]), "email": r["email"], "status": r["status"],
                                "error": r["error"], "sent_at": to_iso(r["sent_at"]) if r["sent_at"] else None})
        return out

    def by_user(self) -> dict[int, list[dict]]:
        """Each person's emails, for the People page."""
        out: dict[int, list[dict]] = {}
        for r in self.repo.list_all():
            out.setdefault(int(r["user_id"]), []).append({
                "kind": r["kind"], "status": r["status"], "error": r["error"],
                "sent_at": to_iso(r["sent_at"]) if r["sent_at"] else None})
        return out

    # -- the sender ------------------------------------------------------------------------

    def resume(self) -> None:
        """At startup: carry on with emails that were still waiting when the app last stopped."""
        if self.repo.waiting_count():
            self._ensure_worker()

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="notifications", daemon=True)
                self._thread.start()

    def wait_idle(self, timeout: float = 10) -> bool:
        """Block until nothing is waiting and the sender has stopped (used by tests)."""
        end = time.time() + timeout
        while time.time() < end:
            with self._lock:
                idle = self._thread is None
            if idle and self.repo.waiting_count() == 0:
                return True
            time.sleep(0.005)
        return False

    def _run(self) -> None:
        while True:
            with self._lock:
                row = self.repo.next_waiting()
                if row is None:
                    self._thread = None      # (under the lock, so a queue() that comes right after starts a new one)
                    return
            try:
                self._deliver(row)
            except Exception:                # a bug must not leave the row waiting or stop the others
                logger.exception("notification.crashed id=%s kind=%s user_id=%s", row["id"], row["kind"], row["user_id"])
                self.repo.mark_failed(row["id"], "Unexpected error. See the server log.")
            if self.min_interval:
                self._sleep(self.min_interval)

    def _fail(self, nid: int, kind: str, uid: int, reason: str) -> None:
        """Record why an email was not sent, on the page *and in the log* (the person is identified by id, never by
        address, and the reason never holds a link or a key)."""
        logger.warning("notification.failed kind=%s user_id=%s reason=%s", kind, uid, reason)
        self.repo.mark_failed(nid, reason)

    def _deliver(self, row) -> None:
        nid, kind, uid = int(row["id"]), row["kind"], int(row["user_id"])
        builder = self.builders.get(kind)
        if builder is None:
            return self._fail(nid, kind, uid, "No email is defined for this notification.")
        user = self.users.get_by_id(uid)
        if user is None:
            return self._fail(nid, kind, uid, "This person no longer exists.")
        if self.mailer is None:
            return self._fail(nid, kind, uid, "Email is not set up.")
        try:
            prepared = self.email_links.prepare_link(uid, self._fallback_url, system=True)
        except (EmailNotConfigured, EmailThrottled, LookupError) as exc:
            return self._fail(nid, kind, uid, str(exc))
        try:
            if kind in PAYLOAD_KINDS:
                payload = json.loads(row["payload"]) if row["payload"] else None
                subject, text, html = builder(user, prepared["link"], prepared["expires_at"], payload)
            else:
                subject, text, html = builder(user, prepared["link"], prepared["expires_at"])
        except Exception:
            self.email_links.discard(prepared["token"])
            raise
        for attempt in range(MAX_SEND_ATTEMPTS):
            try:
                self.mailer.send(user["email"], subject, text, html)
            except MailError as exc:
                if exc.status == 429 and attempt < MAX_SEND_ATTEMPTS - 1:
                    self._sleep(min(exc.retry_after or 2.0, 30.0))     # Resend asked us to slow down
                    continue
                self.email_links.discard(prepared["token"])
                return self._fail(nid, kind, uid, str(exc))
            logger.info("notification.sent kind=%s user_id=%s", kind, uid)
            return self.repo.mark_sent(nid)
