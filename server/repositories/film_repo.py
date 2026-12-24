import json
import sqlite3
from typing import Optional
from ..db import Database

# Film fields the spreadsheet import can fill in.
_IMPORT_FIELDS = ["title", "creator", "description", "public_domain_works", "ai_disclosure"]
_BASE_COLUMNS = "f.id, f.ia_identifier, f.title, f.creator, f.description, f.public_domain_works, f.ai_disclosure, f.archive_status, f.archive_checked_at"


class FilmRepository:
    @staticmethod
    def _html_to_text(s: str) -> str:
        """Convert IA HTML description to plain text preserving line structure."""
        import re
        # Block-level and list tags → newline
        s = re.sub(r'<br\s*/?>', '\n', s, flags=re.IGNORECASE)
        s = re.sub(r'</div>', '\n', s, flags=re.IGNORECASE)
        s = re.sub(r'<div[^>]*>', '', s, flags=re.IGNORECASE)
        s = re.sub(r'<li[^>]*>', '\n', s, flags=re.IGNORECASE)
        s = re.sub(r'</li>', '', s, flags=re.IGNORECASE)
        s = re.sub(r'</?ul[^>]*>', '\n', s, flags=re.IGNORECASE)
        s = re.sub(r'</?ol[^>]*>', '\n', s, flags=re.IGNORECASE)
        s = re.sub(r'</?p[^>]*>', '\n', s, flags=re.IGNORECASE)
        # Strip all remaining tags (keep text content, e.g. URLs inside <a>)
        s = re.sub(r'<[^>]+>', '', s)
        # Decode common HTML entities
        entities = [('&amp;', '&'), ('&lt;', '<'), ('&gt;', '>'),
                    ('&quot;', '"'), ('&#39;', "'"), ('&nbsp;', ' ')]
        for ent, char in entities:
            s = s.replace(ent, char)
        # Replace residual non-breaking spaces with regular spaces
        s = s.replace('\xa0', ' ')
        # Lines that are now only whitespace become empty (blank lines)
        s = '\n'.join(line if line.strip() else '' for line in s.split('\n'))
        # Collapse 3+ newlines to a single blank line
        s = re.sub(r'\n{3,}', '\n\n', s)
        return s.strip()

    @staticmethod
    def _looks_like_html(s: str) -> bool:
        import re
        return bool(re.search(r'<(br|div|p|b|i|a|span)\b', s, flags=re.IGNORECASE))

    def _clean_plain_text(self, s: str) -> str:
        """Clean plain-text descriptions that use \xa0 as line-break surrogates."""
        import re
        # \xa0 \xa0 (two or more nbsp) = paragraph break
        s = re.sub(r'[ \xa0]*\xa0[ \xa0]*\xa0[ \xa0]*', '\n\n', s)
        # single \xa0 = line break
        s = re.sub(r'[ ]*\xa0[ ]*', '\n', s)
        s = re.sub(r'\n{3,}', '\n\n', s)
        return s.strip()

    def _normalize_description(self, v):
        # IA may return description as str or list; store a single text blob.
        if v is None:
            return None
        if isinstance(v, list):
            parts = [str(x) for x in v if x is not None and str(x).strip()]
            if not parts:
                return None
            joined = "\n\n".join(parts)
            v = joined
        s = str(v).strip()
        if not s:
            return None
        if self._looks_like_html(s):
            return self._html_to_text(s)
        return self._clean_plain_text(s)

    def __init__(self, db: Database, party_id: Optional[int] = None):
        """Films are one shared set. A repository built with a `party_id` also knows that place's finalists (the
        `in_judges_pool` / `added_by_hand` fields of its rows and the finalist methods); one without can't, and its
        rows carry no such fields."""
        self.db = db
        self.party_id = None if party_id is None else int(party_id)

    def for_party(self, party_id: int) -> "FilmRepository":
        return FilmRepository(self.db, party_id)

    def scope_ids(self):
        """The films this place is limited to, or None for every film. A watch party can be set to rate only the main
        contest's finalists ("film_scope": "finalists"): the ids it was handed out with, or (until then) the finalists as they
        are now. Everything a place shows about films (hand-out, progress, results, its films) reads through this."""
        if self.party_id is None or self.party_id == 1:
            return None
        stored = {r["key"]: r["value"] for r in self.db.fetchall(
            "SELECT key, value FROM settings WHERE party_id = ? AND key IN ('film_scope', 'scope_film_ids')", (self.party_id,))}
        if stored.get("film_scope") != '"finalists"':
            return None
        if "scope_film_ids" in stored:
            try:
                return [int(i) for i in json.loads(stored["scope_film_ids"])]
            except (ValueError, TypeError):
                pass
        return self.main_finalist_ids()

    def main_finalist_ids(self) -> list[int]:
        """The main contest's finalists right now (film ids)."""
        return [int(r["film_id"]) for r in self.db.fetchall("SELECT film_id FROM finalists WHERE party_id = 1 ORDER BY film_id")]

    def _select(self) -> tuple[str, list]:
        """The SELECT ... FROM part (and its parameters): with the finalist fields when bound to a party."""
        if self.party_id is None:
            return f"SELECT {_BASE_COLUMNS} FROM films f", []
        return (f"SELECT {_BASE_COLUMNS}, (fin.film_id IS NOT NULL) AS in_judges_pool, COALESCE(fin.added_by_hand, 0) AS added_by_hand "
                "FROM films f LEFT JOIN finalists fin ON fin.film_id = f.id AND fin.party_id = ?", [self.party_id])

    def _scoped(self, sql: str, params: list, where: str = "", where_params: tuple = ()) -> tuple[str, list]:
        """`sql` (a _select) with this place's film limit and an optional extra WHERE condition (and its values)."""
        ids = self.scope_ids()
        conds, values = ([where] if where else []), [*params, *where_params]
        if ids is not None:
            conds.append(f"f.id IN ({','.join('?' * len(ids)) or 'NULL'})")
            values += ids
        return (f"{sql} WHERE {' AND '.join(conds)}" if conds else sql), values

    def _party(self) -> int:
        if self.party_id is None:
            raise RuntimeError("This film repository isn't bound to a party: use .for_party(id) for finalists")
        return self.party_id

    def get_by_identifier(self, identifier: str) -> Optional[sqlite3.Row]:
        sql, params = self._scoped(*self._select(), where="f.ia_identifier = ?", where_params=(identifier,))
        return self.db.fetchone(sql, params)

    def get_by_id(self, film_id: int) -> Optional[sqlite3.Row]:
        sql, params = self._scoped(*self._select(), where="f.id = ?", where_params=(film_id,))
        return self.db.fetchone(sql, params)

    def count(self) -> int:
        row = self.db.fetchone("SELECT COUNT(1) AS n FROM films")
        return int(row["n"]) if row else 0

    def count_in_judges_pool(self) -> int:
        party = self._party()
        row = self.db.fetchone("SELECT COUNT(1) AS n FROM finalists WHERE party_id = ?", (party,))
        return int(row["n"]) if row else 0

    def list_all(self) -> list[sqlite3.Row]:
        sql, params = self._scoped(*self._select())
        return self.db.fetchall(f"{sql} ORDER BY f.id", params)

    def set_judges_pool(self, film_ids: list[int], by_hand_ids=()) -> None:
        """Make exactly these films this place's finalists; `by_hand_ids` are the ones added by hand rather than
        taken from the top of the ranking. An empty list clears the finalists."""
        party, by_hand = self._party(), {int(i) for i in by_hand_ids}
        conn = self.db.connect()
        try:
            with conn:
                conn.execute("DELETE FROM finalists WHERE party_id = ?", (party,))
                conn.executemany("INSERT OR IGNORE INTO finalists (party_id, film_id, added_by_hand) VALUES (?, ?, ?)",
                                 [(party, int(i), 1 if int(i) in by_hand else 0) for i in film_ids])
        finally:
            conn.close()

    def add_to_judges_pool(self, film_ids: list[int]) -> None:
        """Add films to the finalists, marked as added by hand (films that are finalists already are left as they are)."""
        party = self._party()
        conn = self.db.connect()
        try:
            with conn:
                conn.executemany("INSERT OR IGNORE INTO finalists (party_id, film_id, added_by_hand) VALUES (?, ?, 1)",
                                 [(party, int(i)) for i in film_ids])
        finally:
            conn.close()

    def remove_from_judges_pool(self, film_ids: list[int]) -> None:
        """Take films out of the finalists (and forget that they were added by hand)."""
        party = self._party()
        conn = self.db.connect()
        try:
            with conn:
                conn.executemany("DELETE FROM finalists WHERE party_id = ? AND film_id = ?", [(party, int(i)) for i in film_ids])
        finally:
            conn.close()

    def handed_out(self) -> dict:
        """How many assignments and ratings exist in every place together (what must be deleted before the films can be emptied)."""
        return {"assignments": int(self.db.fetchone("SELECT COUNT(*) AS n FROM assignments")["n"]),
                "ratings": int(self.db.fetchone("SELECT COUNT(*) AS n FROM ratings")["n"])}

    def delete_all_with_ratings(self) -> dict:
        """Delete every film plus all assignments, ratings, scores and finalists (which reference films) in **every**
        place: the films are one shared set.

        One transaction, so a failure leaves the data untouched. Users and memberships are kept.
        Returns the number of rows deleted per table.
        """
        conn = self.db.connect()
        try:
            deleted = {}
            with conn:
                for table in ("rating_scores", "ratings", "assignments", "finalists", "honorable_mentions", "films"):  # children first
                    deleted[table] = conn.execute(f"DELETE FROM {table}").rowcount
                # Restart the AUTOINCREMENT counters so a fresh import starts at id 1.
                conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('ratings', 'films')")
            return deleted
        finally:
            conn.close()

    def existing_identifiers(self, identifiers: list[str]) -> set[str]:
        """Subset of identifiers that already have a film."""
        found: set[str] = set()
        ids = list(identifiers)
        conn = self.db.connect()
        try:
            for i in range(0, len(ids), 500):  # stay under SQLite's bound-variable limit
                chunk = ids[i:i + 500]
                q = ",".join("?" * len(chunk))
                rows = conn.execute(
                    f"SELECT ia_identifier FROM films WHERE ia_identifier IN ({q})",
                    chunk,
                ).fetchall()
                found.update(r["ia_identifier"] for r in rows)
        finally:
            conn.close()
        return found

    def import_rows(self, rows: list[dict], on_existing: str) -> dict:
        """Insert (or update) films from a spreadsheet import in one transaction.

        Each row: {identifier, title|None, creator|None, description|None,
        public_domain_works|None, ai_disclosure|None}.
        on_existing: "skip" leaves films that already exist untouched; "update"
        overwrites the fields the row provides (a missing value never blanks out what
        is stored). New films get title = identifier when the row has no title.
        Returns {"added", "updated", "skipped_existing"}.
        """
        if on_existing not in ("skip", "update"):
            raise ValueError('on_existing must be "skip" or "update"')
        counts = {"added": 0, "updated": 0, "skipped_existing": 0}
        existing = self.existing_identifiers([r["identifier"] for r in rows])
        conn = self.db.connect()
        try:
            with conn:
                for r in rows:
                    ident = r["identifier"]
                    values = [r.get(f) for f in _IMPORT_FIELDS]
                    if ident in existing:
                        if on_existing == "skip":
                            counts["skipped_existing"] += 1
                            continue
                        sets = ", ".join(f"{f} = COALESCE(?, {f})" for f in _IMPORT_FIELDS)
                        conn.execute(
                            f"UPDATE films SET {sets}, updated_at = datetime('now') WHERE ia_identifier = ?",
                            [*values, ident],
                        )
                        counts["updated"] += 1
                    else:
                        values[_IMPORT_FIELDS.index("title")] = r.get("title") or ident
                        cols = ", ".join(_IMPORT_FIELDS)
                        marks = ", ".join("?" * len(_IMPORT_FIELDS))
                        conn.execute(
                            f"INSERT INTO films (ia_identifier, {cols}) VALUES (?, {marks})",
                            [ident, *values],
                        )
                        counts["added"] += 1
        finally:
            conn.close()
        return counts

    def identifiers_without_length(self) -> list[str]:
        """Identifiers of the films whose running time isn't known."""
        return [r["ia_identifier"] for r in self.db.fetchall(
            "SELECT ia_identifier FROM films WHERE duration_seconds IS NULL ORDER BY id")]

    def identifiers_for_check(self, only_unchecked: bool = False) -> list[str]:
        """Identifiers of the films to check against archive.org: all of them, or only those never checked or last
        unreachable."""
        where = " WHERE archive_status IS NULL OR archive_status = 'unreachable'" if only_unchecked else ""
        return [r["ia_identifier"] for r in self.db.fetchall(f"SELECT ia_identifier FROM films{where} ORDER BY id")]

    def set_archive_status(self, verdicts: dict[str, str]) -> int:
        """Store the verdicts of a check (by identifier) with the time; returns how many films were updated."""
        n = 0
        conn = self.db.connect()
        try:
            with conn:
                for ident, status in verdicts.items():
                    n += conn.execute("UPDATE films SET archive_status = ?, archive_checked_at = datetime('now') WHERE ia_identifier = ?",
                                      (status, ident)).rowcount
        finally:
            conn.close()
        return n

    def archive_summary(self) -> dict:
        """How the last check went: counts per verdict, how many films were never checked, and the films with a problem."""
        counts = {r["s"] or "unchecked": int(r["n"]) for r in self.db.fetchall(
            "SELECT archive_status AS s, COUNT(1) AS n FROM films GROUP BY archive_status")}
        problems = [dict(r) for r in self.db.fetchall(
            "SELECT ia_identifier AS identifier, title, archive_status AS status, archive_checked_at AS checked_at FROM films "
            "WHERE archive_status IS NOT NULL AND archive_status != 'ok' ORDER BY archive_status, title, id")]
        last = self.db.fetchone("SELECT MAX(archive_checked_at) AS t FROM films")
        return {"counts": counts, "problems": problems, "last_checked_at": last["t"] if last else None}

    def count_with_length(self) -> int:
        row = self.db.fetchone("SELECT COUNT(1) AS n FROM films WHERE duration_seconds IS NOT NULL")
        return int(row["n"]) if row else 0

    def update_lengths(self, lengths: dict[str, int]) -> int:
        """Set looked-up running times (whole seconds, more than 0) by identifier; returns how many films changed."""
        n = 0
        conn = self.db.connect()
        try:
            with conn:
                for ident, seconds in lengths.items():
                    if isinstance(seconds, int) and not isinstance(seconds, bool) and seconds > 0:
                        n += conn.execute("UPDATE films SET duration_seconds = ? WHERE ia_identifier = ?", (seconds, ident)).rowcount
        finally:
            conn.close()
        return n

    def update_titles(self, titles: dict[str, str]) -> int:
        """Set looked-up titles, but only where the stored title is blank or just the identifier."""
        n = 0
        conn = self.db.connect()
        try:
            with conn:
                for ident, title in titles.items():
                    n += conn.execute(
                        "UPDATE films SET title = ?, updated_at = datetime('now') "
                        "WHERE ia_identifier = ? "
                        "AND (title IS NULL OR title = '' OR title = ia_identifier)",
                        (title, ident),
                    ).rowcount
        finally:
            conn.close()
        return n
