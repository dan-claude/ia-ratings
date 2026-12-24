import sqlite3
from typing import Optional

from ..db import Database


class AuditRepository:
    """The audit trail: one row per sign-in and per privileged action (who, when, what, where from). Append-only as far as the
    app goes: there is no update, and rows are only removed by `purge` after the retention period. Internal table: it is never
    in a backup or the DB browser and a restore leaves it alone."""

    COLUMNS = "id, at, actor_id, actor_email, party_id, action, target, detail, ip, agent"

    def __init__(self, db: Database):
        self.db = db

    def add(self, action: str, actor_id: Optional[int], actor_email: Optional[str], party_id: Optional[int],
            target: Optional[str], detail: Optional[str], ip: Optional[str], agent: Optional[str]) -> None:
        conn = self.db.connect()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO audit_log (actor_id, actor_email, party_id, action, target, detail, ip, agent) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (actor_id, actor_email, party_id, action, target, detail, ip, agent))
        finally:
            conn.close()

    def recent_count(self, action: str, seconds: int) -> int:
        row = self.db.fetchone("SELECT COUNT(*) AS n FROM audit_log WHERE action = ? AND at >= datetime('now', ?)", (action, f"-{int(seconds)} seconds"))
        return int(row["n"])

    def search(self, party_id: Optional[int] = None, include_site_wide: bool = False, q: str = "", action: str = "",
               limit: Optional[int] = 50, offset: int = 0) -> tuple[list[sqlite3.Row], int]:
        """Newest first. `party_id` None: every row (the site admin's whole-site view). A number: that place's rows, plus the
        site-wide ones (no place) when `include_site_wide` (the main contest's view). `q` looks in who, what, target and detail
        (with `%` and `_` taken literally); `action` is an exact action name."""
        where, params = [], []
        if party_id is not None:
            if include_site_wide:
                where.append("(party_id = ? OR party_id IS NULL)")
            else:
                where.append("party_id = ?")
            params.append(int(party_id))
        if action:
            where.append("action = ?"); params.append(action)
        q = (q or "").strip().lower()
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where.append("(LOWER(COALESCE(actor_email, '')) LIKE ? ESCAPE '\\' OR LOWER(action) LIKE ? ESCAPE '\\' "
                         "OR LOWER(COALESCE(target, '')) LIKE ? ESCAPE '\\' OR LOWER(COALESCE(detail, '')) LIKE ? ESCAPE '\\')")
            params += [like] * 4
        cond = (" WHERE " + " AND ".join(where)) if where else ""
        total = int(self.db.fetchone("SELECT COUNT(*) AS n FROM audit_log" + cond, params)["n"])
        sql = f"SELECT {self.COLUMNS} FROM audit_log{cond} ORDER BY id DESC"
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params = params + [int(limit), int(offset)]
        return self.db.fetchall(sql, params), total

    def actions(self, party_id: Optional[int] = None, include_site_wide: bool = False) -> list[str]:
        """The distinct action names present (for the page's filter)."""
        cond, params = "", []
        if party_id is not None:
            cond = " WHERE (party_id = ? OR party_id IS NULL)" if include_site_wide else " WHERE party_id = ?"
            params = [int(party_id)]
        return [r["action"] for r in self.db.fetchall(f"SELECT DISTINCT action FROM audit_log{cond} ORDER BY action", params)]

    def purge(self, days: int) -> int:
        """Delete rows older than `days` days. Returns how many."""
        conn = self.db.connect()
        try:
            with conn:
                return conn.execute("DELETE FROM audit_log WHERE at < datetime('now', ?)", (f"-{int(days)} days",)).rowcount
        finally:
            conn.close()
