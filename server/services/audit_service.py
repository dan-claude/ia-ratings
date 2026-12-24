"""The audit trail: who did what, when, from where.

`AuditService.record` writes one row. It never raises (an action must not fail because its log line could not be written)
and it never takes a secret: callers pass a short, hand-picked `detail` (counts, role names, setting names), never a link,
password, token or comment. `audited(...)` is the decorator the privileged routes use; it records after the route succeeded
(status below 400) with the person from the request."""
import csv
import json
import logging
from functools import wraps
from io import StringIO
from typing import Callable, Optional

from flask import current_app, g, request

from ..repositories.audit_repo import AuditRepository
from .csv_utils import csv_safe

logger = logging.getLogger(__name__)

RETENTION_DAYS = 400              # about 13 months; older rows are deleted at start-up and when the Activity page is opened
MAX_FAILED_SIGNINS_PER_HOUR = 200  # failed sign-ins are only counted, not stored, once this many are already in the last hour


class AuditService:
    def __init__(self, repo: AuditRepository):
        self.repo = repo

    def record(self, action: str, *, actor_id: Optional[int] = None, actor_email: Optional[str] = None, party_id: Optional[int] = None,
               target: Optional[str] = None, detail: Optional[dict] = None) -> None:
        try:
            user = getattr(g, "user", None) if g else None
            if actor_id is None and user is not None:
                actor_id, actor_email = int(user["id"]), user["email"]
            ip = agent = None
            try:
                ip = request.remote_addr
                agent = (request.headers.get("User-Agent") or "")[:200] or None
            except RuntimeError:
                pass                                              # no request (a command-line tool)
            text = json.dumps(detail, ensure_ascii=False, sort_keys=True)[:600] if detail else None
            self.repo.add(action[:60], actor_id, actor_email, party_id, (target or None) and target[:200], text, ip, agent)
        except Exception:
            logger.exception("audit.record_failed action=%s", action)

    def record_failed_signin(self) -> None:
        """A refused sign-in (no address or token is stored, only where it came from). Capped per hour so a flood can't fill the table."""
        try:
            if self.repo.recent_count("signin_failed", 3600) < MAX_FAILED_SIGNINS_PER_HOUR:
                self.record("signin_failed")
        except Exception:
            logger.exception("audit.record_failed action=signin_failed")

    def page(self, party_id: Optional[int], include_site_wide: bool, q: str, action: str, limit: int, offset: int) -> dict:
        self.repo.purge(RETENTION_DAYS)
        rows, total = self.repo.search(party_id, include_site_wide, q, action, limit, offset)
        return {"total": total, "entries": [self._row(r) for r in rows], "actions": self.repo.actions(party_id, include_site_wide),
                "retention_days": RETENTION_DAYS}

    @staticmethod
    def _row(r) -> dict:
        try:
            detail = json.loads(r["detail"]) if r["detail"] else None
        except ValueError:
            detail = None
        return {"id": int(r["id"]), "at": r["at"].replace(" ", "T") + "Z", "actor": r["actor_email"], "party_id": r["party_id"],
                "action": r["action"], "target": r["target"], "detail": detail, "ip": r["ip"], "agent": r["agent"]}

    def csv(self, party_id: Optional[int], include_site_wide: bool, q: str, action: str) -> str:
        rows, _ = self.repo.search(party_id, include_site_wide, q, action, None, 0)
        out = StringIO()
        w = csv.writer(out)
        w.writerow(["when_utc", "who", "action", "target", "detail", "place", "address", "browser"])
        for r in rows:
            w.writerow([r["at"], csv_safe(r["actor_email"] or ""), r["action"], csv_safe(r["target"] or ""), csv_safe(r["detail"] or ""),
                        r["party_id"] if r["party_id"] is not None else "", r["ip"] or "", csv_safe(r["agent"] or "")])
        return out.getvalue()


def who(user_id) -> Optional[str]:
    """A person's email for an audit target ('user 7' if they are gone)."""
    if user_id is None:
        return None
    row = current_app.repos["users"].get_by_id(int(user_id))
    return row["email"] if row else f"user {user_id}"


def audited(action: str, target: Optional[Callable] = None, detail: Optional[Callable] = None, party: bool = False,
            when: Optional[Callable] = None):
    """Record `action` after a route succeeded (status below 400). `target(kw, body, out)` and `detail(kw, body, out)` get the
    route's URL values, the JSON body that was sent and the JSON of the answer (any may be None); `when(kw, body, out)` can
    say not to record (for example a dry run). Put it directly under the access decorator, so the person is known."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            result = fn(*args, **kwargs)
            try:
                resp = current_app.make_response(result)
                if resp.status_code < 400:
                    body = request.get_json(silent=True) if request.is_json else None
                    out = resp.get_json(silent=True) if resp.is_json else None
                    if when is None or when(kwargs, body, out):
                        from ..access import place_id
                        current_app.services["audit"].record(
                            action, party_id=place_id() if party else None,
                            target=target(kwargs, body, out) if target else None,
                            detail=detail(kwargs, body, out) if detail else None)
                return resp
            except Exception:
                logger.exception("audit.decorator_failed action=%s", action)
                return result
        return wrapper
    return decorator
