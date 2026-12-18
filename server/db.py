import logging
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

# Current schema version. The history restarted at 1 with the "major changes" rewrite (the old
# v1-v9 were deleted): `_SCHEMA` below is version 1 and must never change, because production
# databases were created from it. Every later change is a step in `_MIGRATIONS`, applied in
# order to a database at the previous version (a new database gets the baseline and then all steps).
SCHEMA_VERSION = 9

# Tables the old (pre-rewrite) app created and the new schema does not have.
# Finding one means the file is from the old app.
_LEGACY_TABLES = {"criteria", "film_notes", "app_settings"}


logger = logging.getLogger(__name__)


class LegacyDatabaseError(RuntimeError):
    """The database file was made by an older, incompatible version of the app."""


def move_legacy_aside(path: str) -> str:
    """Rename an old-style database (and its -wal / -shm files) to `<path>.legacy-<UTC time>`
    so a fresh one can be created in its place. Nothing is deleted: the old data stays on the
    volume under the new name. Returns the new main file's path."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    target = f"{path}.legacy-{stamp}"
    n = 1
    while os.path.exists(target):          # two moves within one second
        n += 1
        target = f"{path}.legacy-{stamp}-{n}"
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(path + suffix):
            os.rename(path + suffix, target + suffix)
    logger.warning("db.legacy.moved_aside from=%s to=%s", path, target)
    return target


_SCHEMA = """
CREATE TABLE schema_migrations (
  version INTEGER PRIMARY KEY,
  applied_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- People. `email` is the identity an admin invites (stored lower-case). Roles are
-- independent flags; a user with none sees no films. `password_hash` is unused for
-- now (reserved in case password registration is added later).
CREATE TABLE users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL UNIQUE,
  password_hash TEXT,
  is_admin INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0, 1)),
  is_reviewer INTEGER NOT NULL DEFAULT 0 CHECK (is_reviewer IN (0, 1)),
  is_judge INTEGER NOT NULL DEFAULT 0 CHECK (is_judge IN (0, 1)),
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Magic links. Only the SHA-256 of the link's secret is stored. A link can be used
-- repeatedly until `expires_at` (set by the admin) or until it is revoked; at most
-- one link per user is active (not revoked) at a time.
CREATE TABLE login_links (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  expires_at TEXT NOT NULL,
  revoked_at TEXT,
  FOREIGN KEY(user_id) REFERENCES users(id)
);
CREATE UNIQUE INDEX idx_login_links_active ON login_links(user_id) WHERE revoked_at IS NULL;

-- Server-side login sessions (only the SHA-256 of the random session id is stored).
CREATE TABLE user_sessions (
  sid_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY(user_id) REFERENCES users(id)
);
CREATE INDEX idx_user_sessions_user ON user_sessions(user_id);

-- Films come only from the spreadsheet import. `in_judges_pool` marks the films
-- the judges rate (set when the admin confirms the pool).
CREATE TABLE films (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ia_identifier TEXT NOT NULL UNIQUE,
  title TEXT,
  creator TEXT,
  description TEXT,
  public_domain_works TEXT,
  ai_disclosure TEXT,
  in_judges_pool INTEGER NOT NULL DEFAULT 0 CHECK (in_judges_pool IN (0, 1)),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Which films a person has to rate, and how far they are: assigned (handed out),
-- seen (opened in the viewer), rated (scores submitted). `round` says which stage the
-- assignment belongs to: 'reviewers' (the large pool) or 'judges' (the judges' pool).
-- A person has one assignment per film: a judge who already reviewed a pool film keeps
-- that assignment (and rating) as is and does not rate it again.
CREATE TABLE assignments (
  user_id INTEGER NOT NULL,
  film_id INTEGER NOT NULL,
  round TEXT NOT NULL DEFAULT 'reviewers' CHECK (round IN ('reviewers', 'judges')),
  status TEXT NOT NULL DEFAULT 'assigned' CHECK (status IN ('assigned', 'seen', 'rated')),
  assigned_at TEXT NOT NULL DEFAULT (datetime('now')),
  seen_at TEXT,
  rated_at TEXT,
  PRIMARY KEY (user_id, film_id),
  FOREIGN KEY(user_id) REFERENCES users(id),
  FOREIGN KEY(film_id) REFERENCES films(id)
);
CREATE INDEX idx_assignments_film ON assignments(film_id);

-- One row per person per film, created when they submit (so it is final).
CREATE TABLE ratings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  film_id INTEGER NOT NULL,
  comment TEXT NOT NULL DEFAULT '' CHECK (length(comment) <= 1000),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (user_id, film_id),
  FOREIGN KEY(user_id) REFERENCES users(id),
  FOREIGN KEY(film_id) REFERENCES films(id)
);
CREATE INDEX idx_ratings_film ON ratings(film_id);

-- One score per category per rating. Category keys are fixed in the code (server/categories.py).
CREATE TABLE rating_scores (
  rating_id INTEGER NOT NULL,
  category TEXT NOT NULL,
  score INTEGER NOT NULL CHECK (score BETWEEN 1 AND 10),
  PRIMARY KEY (rating_id, category),
  FOREIGN KEY(rating_id) REFERENCES ratings(id)
);
"""

# Version 2: one-time sign-in links sent by email. Only the SHA-256 of the secret is stored; a
# token is used once (`used_at`) and before `expires_at`. Internal: never dumped, browsed or
# backed up (see _HIDDEN_TABLES in routes/admin.py).
_MIGRATION_2 = """
CREATE TABLE email_login_tokens (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  expires_at TEXT NOT NULL,
  used_at TEXT,
  FOREIGN KEY(user_id) REFERENCES users(id)
);
CREATE INDEX idx_email_login_tokens_user ON email_login_tokens(user_id, created_at);
"""

# Version 3: separate ratings per round. A person who is both a reviewer and a judge rates a pool
# film twice, once in each round, and the two are never added together. SQLite can't change a
# primary key or a unique constraint in place, so both tables are rebuilt (create the new table,
# copy every row, drop the old one, rename the new one; foreign keys are switched off around the
# whole migration and checked at the end, see Database._init_schema).
#   assignments: the key becomes (user_id, film_id, round)
#   ratings:     gains `round` (copied from the person's assignment, 'reviewers' if there is none)
#                and `updated_at` (= created_at for existing rows); unique on (user_id, film_id, round)
_MIGRATION_3 = """
CREATE TABLE assignments_new (
  user_id INTEGER NOT NULL,
  film_id INTEGER NOT NULL,
  round TEXT NOT NULL DEFAULT 'reviewers' CHECK (round IN ('reviewers', 'judges')),
  status TEXT NOT NULL DEFAULT 'assigned' CHECK (status IN ('assigned', 'seen', 'rated')),
  assigned_at TEXT NOT NULL DEFAULT (datetime('now')),
  seen_at TEXT,
  rated_at TEXT,
  PRIMARY KEY (user_id, film_id, round),
  FOREIGN KEY(user_id) REFERENCES users(id),
  FOREIGN KEY(film_id) REFERENCES films(id)
);
INSERT INTO assignments_new (user_id, film_id, round, status, assigned_at, seen_at, rated_at)
  SELECT user_id, film_id, round, status, assigned_at, seen_at, rated_at FROM assignments;
CREATE TABLE ratings_new (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  film_id INTEGER NOT NULL,
  round TEXT NOT NULL DEFAULT 'reviewers' CHECK (round IN ('reviewers', 'judges')),
  comment TEXT NOT NULL DEFAULT '' CHECK (length(comment) <= 1000),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (user_id, film_id, round),
  FOREIGN KEY(user_id) REFERENCES users(id),
  FOREIGN KEY(film_id) REFERENCES films(id)
);
INSERT INTO ratings_new (id, user_id, film_id, round, comment, created_at, updated_at)
  SELECT r.id, r.user_id, r.film_id,
         COALESCE((SELECT a.round FROM assignments a WHERE a.user_id = r.user_id AND a.film_id = r.film_id), 'reviewers'),
         r.comment, r.created_at, r.created_at
  FROM ratings r;
DROP TABLE assignments;
ALTER TABLE assignments_new RENAME TO assignments;
CREATE INDEX idx_assignments_film ON assignments(film_id);
DROP TABLE ratings;
ALTER TABLE ratings_new RENAME TO ratings;
CREATE INDEX idx_ratings_film ON ratings(film_id);
"""
# Version 4: the record of the automatic emails (films ready, all films reviewed, ...). One row per email
# the app intends to send to one person, so each is sent once: `(kind, user_id)` is unique. Internal:
# never dumped, browsed or backed up (see _HIDDEN_TABLES in routes/admin.py).
_MIGRATION_4 = """
CREATE TABLE notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,
  user_id INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'sent', 'failed')),
  error TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  sent_at TEXT,
  UNIQUE (kind, user_id),
  FOREIGN KEY(user_id) REFERENCES users(id)
);
CREATE INDEX idx_notifications_status ON notifications(status, id);
"""

# Version 5: each admin's emailed-backup settings. The password is never stored: only a key derived from it
# (PBKDF2-SHA256, `key_salt` + `key_iterations`), which is enough to encrypt each scheduled backup the way the
# password would. Internal: never dumped, browsed or backed up (see HIDDEN_TABLES in services/backup_service.py).
_MIGRATION_5 = """
CREATE TABLE admin_backup_settings (
  user_id INTEGER PRIMARY KEY,
  enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
  frequency TEXT NOT NULL DEFAULT 'weekly' CHECK (frequency IN ('daily', 'weekly')),
  key_salt TEXT,
  key_iterations INTEGER,
  key_hex TEXT,
  next_due_at TEXT,
  last_sent_at TEXT,
  last_status TEXT CHECK (last_status IN ('sent', 'failed')),
  last_error TEXT,
  last_bytes INTEGER,
  FOREIGN KEY(user_id) REFERENCES users(id)
);
"""

# Version 6: an automatic email can carry its own per-person content (the "after a restore" email lists what that
# person has to redo). JSON text, only read by the sender; NULL for every other kind.
_MIGRATION_6 = """
ALTER TABLE notifications ADD COLUMN payload TEXT;
"""

# Version 7: site-wide settings the admin can change (the number of finalists, ...): one row per setting.
_MIGRATION_7 = """
CREATE TABLE settings (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""

# Version 8: a finalist can be added by hand (not just taken from the top of the ranking); the admin pages mark those.
_MIGRATION_8 = """
ALTER TABLE films ADD COLUMN added_by_hand INTEGER NOT NULL DEFAULT 0 CHECK (added_by_hand IN (0, 1));
"""

# Version 9: each film's running time in seconds (looked up from archive.org; NULL = not known), for the
# "watch time remaining" figure.
_MIGRATION_9 = """
ALTER TABLE films ADD COLUMN duration_seconds INTEGER CHECK (duration_seconds IS NULL OR duration_seconds > 0);
"""

_MIGRATIONS = {2: _MIGRATION_2, 3: _MIGRATION_3, 4: _MIGRATION_4, 5: _MIGRATION_5, 6: _MIGRATION_6, 7: _MIGRATION_7, 8: _MIGRATION_8, 9: _MIGRATION_9}


class Database:
    def __init__(self, path: str):
        self.path = path
        self._init_schema()

    def connect(self) -> sqlite3.Connection:
        # NOTE: each call returns a fresh connection.
        # SQLite itself is ACID-capable, but application-level atomicity requires
        # grouping related writes in a single transaction on a single connection.
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        # Enforce referential integrity.
        conn.execute("PRAGMA foreign_keys = ON;")

        # Concurrency + durability tuning suitable for a small web app.
        # - WAL improves read/write concurrency.
        # - synchronous=NORMAL is a common durability/performance trade-off.
        #   If you need maximum durability, use FULL.
        # - busy_timeout avoids immediate 'database is locked' errors under load.
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    def _init_schema(self) -> None:
        conn = self.connect()
        try:
            tables = {
                r["name"]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
            }
            if not tables:
                # Foreign keys are off while the schema is built or rebuilt (a table rebuild drops and
                # recreates tables that others point at) and are checked before the commit.
                conn.execute("PRAGMA foreign_keys = OFF")
                with conn:  # one transaction: a half-built schema is never left behind
                    conn.execute("BEGIN")
                    for stmt in _split_statements(_SCHEMA):
                        conn.execute(stmt)
                    conn.execute("INSERT INTO schema_migrations (version) VALUES (1)")
                    self._migrate(conn, from_version=1)
                    self._check_foreign_keys(conn)
                return
            self._check_not_legacy(conn, tables)
            current = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()["v"]
            if current < SCHEMA_VERSION:
                conn.execute("PRAGMA foreign_keys = OFF")
                already_broken = len(conn.execute("PRAGMA foreign_key_check").fetchall())
                with conn:
                    conn.execute("BEGIN")
                    self._migrate(conn, from_version=current)
                    self._check_foreign_keys(conn, already_broken)
        finally:
            conn.close()

    @staticmethod
    def _check_foreign_keys(conn: sqlite3.Connection, already_broken: int = 0) -> None:
        """After a migration: it must not have left more rows pointing at missing data than the
        database already had before it (`already_broken`, so a dangling row that was there all along
        can't stop the app booting). Otherwise the whole migration is rolled back (call inside the
        transaction)."""
        broken = conn.execute("PRAGMA foreign_key_check").fetchall()
        if len(broken) > already_broken:
            raise RuntimeError(f"Schema migration aborted: it would leave {len(broken) - already_broken} row(s) "
                               f"pointing at missing data (first: table {broken[0][0]!r}, row {broken[0][1]}). "
                               "The database was not changed.")

    @staticmethod
    def _migrate(conn: sqlite3.Connection, from_version: int) -> None:
        """Apply every migration after `from_version`, recording each (call inside a transaction)."""
        for version in range(from_version + 1, SCHEMA_VERSION + 1):
            for stmt in _split_statements(_MIGRATIONS[version]):
                conn.execute(stmt)
            conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (version,))
            logger.info("db.migrated version=%s", version)

    def _check_not_legacy(self, conn: sqlite3.Connection, tables: set[str]) -> None:
        """Refuse to run on a database from the old app (or from a newer one)."""
        problem = None
        if "schema_migrations" not in tables:
            problem = "it has no schema_migrations table"
        elif tables & _LEGACY_TABLES:
            problem = f"it still has the old table(s) {sorted(tables & _LEGACY_TABLES)}"
        else:
            row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            version = row["v"] if row else None
            if version is None or not 1 <= version <= SCHEMA_VERSION:
                # Older databases are upgraded; a version above ours was written by newer code.
                problem = f"its schema version is {version}, this app handles 1 to {SCHEMA_VERSION}"
            elif "is_reviewer" not in {r["name"] for r in conn.execute("PRAGMA table_info(users)")}:
                problem = "its users table has the old layout"
        if problem:
            raise LegacyDatabaseError(
                f"The database file {self.path!r} was made by an older version of this app and cannot be used: "
                f"{problem}. Back it up if you need the data, then delete the file (and its -wal and -shm "
                "files) so the app can create a fresh database."
            )

    def fetchone(self, sql: str, params: Iterable[Any] = ()) -> Optional[sqlite3.Row]:
        conn = self.connect()
        try:
            return conn.execute(sql, tuple(params)).fetchone()
        finally:
            conn.close()

    def fetchall(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        conn = self.connect()
        try:
            return conn.execute(sql, tuple(params)).fetchall()
        finally:
            conn.close()


def _split_statements(script: str) -> list[str]:
    """Split the schema script into single statements (there are no ';' inside any of them)."""
    lines = [ln for ln in script.splitlines() if not ln.strip().startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]
