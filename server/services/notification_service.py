"""The automatic emails (films ready, all films reviewed, ...): who gets which, and a background sender.

Each email is one row in `notifications` per (place, kind, person), so it is sent once per place (the main contest is
party 1, a watch party is another). Rows start `waiting`;
a single background thread sends them one at a time (paced, so a hundred of them stay under Resend's
requests-per-second limit) and marks each `sent` or `failed` with the reason, so the admin can see what
went out and send the failed ones again. A person's one-time sign-in link is made for each message."""
import json
import logging
import threading
import time
from typing import Callable, Optional

from ..repositories.membership_repo import REVIEWING_ROLES
from ..repositories.notification_repo import NotificationRepository
from ..repositories.party_repo import MAIN_PARTY_ID
from ..repositories.user_repo import UserRepository
from .email_link_service import EmailLinkService, EmailNotConfigured, EmailThrottled
from .login_link_service import to_iso
from .mailer import MailError

logger = logging.getLogger(__name__)

KINDS = ("reviewers_ready", "all_reviewed", "judges_ready", "judges_done", "restored")
PAYLOAD_KINDS = ("restored",)   # kinds whose email has content of its own for each person (stored with the row)
MODES = ("unsent", "failed", "all")
MAX_SEND_ATTEMPTS = 3          # a 429 from Resend is waited out and retried this many times

# The judging emails exist only where the judging round is switched on.
JUDGING_KINDS = ("judges_ready", "judges_done")

# builder(party_id, user_row, link, expires_at_iso[, payload]) -> (subject, text, html); payload only for PAYLOAD_KINDS
Builder = Callable[..., tuple]


class NotificationService:
    def __init__(self, repo: NotificationRepository, users: UserRepository, registry, email_links: EmailLinkService,
                 mailer, min_interval: float = 0.6, sleep=time.sleep):
        self.repo = repo
        self.users = users
        self.registry = registry        # PartyRegistry: each place's own services
        self.email_links = email_links
        self.mailer = mailer
        self.min_interval = min_interval
        self._sleep = sleep
        self.builders: dict[str, Builder] = {}
        self._fallback_url: Optional[str] = None
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    def for_party(self, party_id: int) -> "PartyNotifications":
        return PartyNotifications(self, party_id)

    def register(self, kind: str, builder: Builder) -> None:
        """Say how the email of `kind` is written."""
        if kind not in KINDS:
            raise ValueError(f"Unknown notification kind: {kind}")
        self.builders[kind] = builder

    # -- who ------------------------------------------------------------------------------

    def audience(self, party_id: int, kind: str) -> list[int]:
        """The people in this place who should get an email of this kind: reviewers who were handed films, judges who
        were given the pool, or (for the two "everything is done" emails) the place's hosts: every site admin for the
        main contest, which has no hosts."""
        ctx = self.registry.get(party_id)
        if kind == "reviewers_ready":
            with_films = set(ctx.assignments.user_ids_in_round("reviewers"))
            return [u for u in ctx.members.user_ids_with_role(*REVIEWING_ROLES) if u in with_films]
        if kind == "judges_ready":
            if not ctx.settings.judging_enabled():
                return []
            with_films = set(ctx.assignments.user_ids_in_round("judges"))
            return [u for u in ctx.members.user_ids_with_role("judge") if u in with_films]
        if kind in ("all_reviewed", "judges_done"):
            if kind == "judges_done" and not ctx.settings.judging_enabled():
                return []
            if int(party_id) == MAIN_PARTY_ID:
                return [int(u["id"]) for u in self.users.list_with_main_role("admin")]
            return ctx.members.user_ids_with_role("host")
        if kind == "restored":
            return self.repo.user_ids(party_id, "restored")      # only people the restore wrote notes for (nobody new is added later)
        raise ValueError(f"Unknown notification kind: {kind}")

    # -- queueing -------------------------------------------------------------------------

    def queue(self, party_id: int, kind: str, mode: str = "unsent", user_ids=None, fallback_url: Optional[str] = None) -> int:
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
        if kind in JUDGING_KINDS and not self.registry.get(party_id).settings.judging_enabled():
            raise ValueError("This place has no judging round, so there is nothing to send")
        self.email_links.ensure_ready(fallback_url)
        if mode == "failed":
            ids = [int(r["user_id"]) for r in self.repo.list_all(party_id) if r["kind"] == kind and r["status"] == "failed"]
        else:
            ids = self.audience(party_id, kind)
        if user_ids is not None:
            ids = [u for u in ids if u in set(user_ids)]
        queued = self.repo.queue(party_id, kind, ids, mode)
        logger.info("notification.queued kind=%s mode=%s queued=%s audience=%s party_id=%s", kind, mode, queued, len(ids), party_id)
        if queued:
            self._fallback_url = fallback_url
            self._ensure_worker()
        return queued

    def queue_restored(self, notes: dict[int, dict], fallback_url: Optional[str] = None) -> int:
        """After a restore: queue the "restored" email for these people, each with their own note
        ({user_id: payload}; one email per person, recorded under the main contest). EmailNotConfigured if sending
        can't work (nothing is queued)."""
        self.email_links.ensure_ready(fallback_url)
        queued = self.repo.queue(MAIN_PARTY_ID, "restored", list(notes), "unsent", {u: json.dumps(p) for u, p in notes.items()})
        logger.info("notification.queued kind=restored mode=unsent queued=%s audience=%s", queued, len(notes))
        if queued:
            self._fallback_url = fallback_url
            self._ensure_worker()
        return queued

    def rebuild_after_restore(self, kept: list) -> int:
        """A restore wipes the record of automatic emails. Put back the ones that were sent before the restore (as
        (party_id, kind, email, sent_at)) and still describe what the restored data holds, so the pages don't offer to
        send them again. Returns how many were put back."""
        count = 0
        for party_id, kind, email, sent_at in kept:
            user = self.users.get_by_email(email)
            if user:
                self.repo.put_sent(party_id, kind, int(user["id"]), sent_at)
                count += 1
        return count

    def still_true(self, party_id: int, kind: str, user_id: int) -> bool:
        """Does the data now hold what the email of this kind announced to this person in this place?"""
        if kind in ("reviewers_ready", "judges_ready"):
            return user_id in self.audience(party_id, kind)
        if kind == "all_reviewed":
            return user_id in self.audience(party_id, kind) and self._all_reviewed(party_id)
        if kind == "judges_done":
            return user_id in self.audience(party_id, kind) and self._judges_done(party_id)
        return False           # "restored" is about that one restore

    # -- what fires the emails to admins -------------------------------------------------------

    def after_rating(self, party_id: int, round: str, fallback_url: Optional[str] = None) -> None:
        """Called after a person's rating was saved for the first time. When the last film gets its last
        review, the place's admins (hosts) are emailed the table (once); when the last judge finishes the pool, they
        are emailed the judges' table (once). Never raises: a rating must not fail because an email could not be
        queued. (Changing a saved rating does not call this: nothing is sent again for an edit.)"""
        try:
            if round == "reviewers" and not self.repo.exists(party_id, "all_reviewed") and self._all_reviewed(party_id):
                self._fire(party_id, "all_reviewed", fallback_url)
            elif round == "judges" and not self.repo.exists(party_id, "judges_done") and self._judges_done(party_id):
                self._fire(party_id, "judges_done", fallback_url)
        except Exception:
            logger.exception("notification.trigger_failed party_id=%s round=%s", party_id, round)

    def _all_reviewed(self, party_id: int) -> bool:
        ctx = self.registry.get(party_id)
        return ctx.films.count() > 0 and ctx.assignments.count_films_needing_reviews(ctx.distribution.reviews_needed()) == 0

    def _judges_done(self, party_id: int) -> bool:
        from .ranking_service import PoolError
        try:
            return bool(self.registry.get(party_id).ranking.judge_rankings()["complete"])
        except PoolError:
            return False

    def _fire(self, party_id: int, kind: str, fallback_url: Optional[str]) -> None:
        try:
            queued = self.queue(party_id, kind, "unsent", None, fallback_url)
        except EmailNotConfigured:
            logger.info("notification.skipped party_id=%s kind=%s reason=email_not_configured", party_id, kind)    # the admin can send it later
            return
        logger.info("notification.fired party_id=%s kind=%s queued=%s", party_id, kind, queued)

    def reset(self, party_id: int, kinds) -> None:
        """Forget these kinds in one place (so they can be sent again): after its distribution or pool is reset."""
        self.repo.delete_kinds(party_id, kinds)

    def reset_everywhere(self, kinds) -> None:
        """Forget these kinds in every place: after the database is emptied."""
        self.repo.delete_kinds_everywhere(kinds)

    # -- what the admin sees ---------------------------------------------------------------

    def status(self, party_id: int) -> dict:
        kinds = [k for k in KINDS if not (k in JUDGING_KINDS and not self.registry.get(party_id).settings.judging_enabled())]
        out = {k: {"waiting": 0, "sent": 0, "failed": 0, "audience": len(self.audience(party_id, k)), "people": []} for k in kinds}
        for r in self.repo.list_all(party_id):
            k = out.get(r["kind"])
            if k is None:
                continue
            k[r["status"]] += 1
            k["people"].append({"user_id": int(r["user_id"]), "email": r["email"], "status": r["status"],
                                "error": r["error"], "sent_at": to_iso(r["sent_at"]) if r["sent_at"] else None})
        return out

    def by_user(self, party_id: int) -> dict[int, list[dict]]:
        """Each person's emails in this place, for the People page."""
        out: dict[int, list[dict]] = {}
        for r in self.repo.list_all(party_id):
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
                logger.exception("notification.crashed id=%s party_id=%s kind=%s user_id=%s", row["id"], row["party_id"], row["kind"], row["user_id"])
                self.repo.mark_failed(row["id"], "Unexpected error. See the server log.")
            if self.min_interval:
                self._sleep(self.min_interval)

    def _fail(self, nid: int, kind: str, uid: int, reason: str) -> None:
        """Record why an email was not sent, on the page *and in the log* (the person is identified by id, never by
        address, and the reason never holds a link or a key)."""
        logger.warning("notification.failed kind=%s user_id=%s reason=%s", kind, uid, reason)
        self.repo.mark_failed(nid, reason)

    def _deliver(self, row) -> None:
        nid, kind, uid, party_id = int(row["id"]), row["kind"], int(row["user_id"]), int(row["party_id"])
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
            extra = {"reusable": True} if prepared["reusable"] else {}        # (a builder says "works once" unless told otherwise)
            if kind in PAYLOAD_KINDS:
                payload = json.loads(row["payload"]) if row["payload"] else None
                subject, text, html = builder(party_id, user, prepared["link"], prepared["expires_at"], payload, **extra)
            else:
                subject, text, html = builder(party_id, user, prepared["link"], prepared["expires_at"], **extra)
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
            logger.info("notification.sent kind=%s user_id=%s party_id=%s", kind, uid, party_id)
            self.users.set_last_party(uid, party_id)      # signing in with this link lands in the place the email is about
            return self.repo.mark_sent(nid)


class PartyNotifications:
    """The notification service seen from one place: the same calls without the party argument, so code working inside a
    place can't send, count or forget another place's emails. Anything else (the mailer, the sender's state) is the
    service's own."""

    def __init__(self, service: NotificationService, party_id: int):
        self._service = service
        self.party_id = int(party_id)

    def audience(self, kind: str) -> list[int]:
        return self._service.audience(self.party_id, kind)

    def queue(self, kind: str, mode: str = "unsent", user_ids=None, fallback_url: Optional[str] = None) -> int:
        return self._service.queue(self.party_id, kind, mode, user_ids, fallback_url)

    def status(self) -> dict:
        return self._service.status(self.party_id)

    def by_user(self) -> dict[int, list[dict]]:
        return self._service.by_user(self.party_id)

    def reset(self, kinds) -> None:
        self._service.reset(self.party_id, kinds)

    def after_rating(self, round: str, fallback_url: Optional[str] = None) -> None:
        self._service.after_rating(self.party_id, round, fallback_url)

    def still_true(self, kind: str, user_id: int) -> bool:
        return self._service.still_true(self.party_id, kind, user_id)

    def __getattr__(self, name):
        return getattr(self._service, name)

    def __setattr__(self, name, value):
        if name in ("_service", "party_id"):
            object.__setattr__(self, name, value)
        else:
            setattr(self._service, name, value)         # (tests pause or speed up the one real sender)
