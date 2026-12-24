import logging
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

# Current schema version. The history restarted at 1 with the "major changes" rewrite (the old
# v1-v9 were deleted): `_SCHEMA` below is version 1 and must never change, because production
# databases were created from it. Every later change is a step in `_MIGRATIONS`, applied in
# order to a database at the previous version (a new database gets the baseline and then all steps).
SCHEMA_VERSION = 13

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


# Version 10: watch parties. The main contest becomes party 1 and everything that was global is now per party.
#   parties      the main contest (id 1, never closed or deleted) and every watch party
#   memberships  (party, person, role host|reviewer|judge); replaces users.is_reviewer / users.is_judge
#   finalists    (party, film, added_by_hand); replaces films.in_judges_pool / films.added_by_hand
#   assignments, ratings, settings, notifications gain party_id (part of their key)
#   users        gains last_party_id (where the person was last), loses is_reviewer / is_judge; is_admin stays and
#                means "site admin" (acts as host in every party)
# Every existing row moves into party 1, ids are kept (ratings and notifications keep theirs, and so do the
# AUTOINCREMENT counters), so nothing visible changes. SQLite can't change a key or drop a constrained column in
# place, so the tables are rebuilt (create the new table, copy, drop the old one, rename), as version 3 did.
_MIGRATION_10_NEW_TABLES = """
CREATE TABLE parties (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  event_date TEXT,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
  member_cap INTEGER CHECK (member_cap IS NULL OR member_cap >= 1),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  closed_at TEXT
);
INSERT INTO parties (id, name, status, member_cap) VALUES (1, 'Main contest', 'open', NULL);
CREATE TABLE memberships (
  party_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('host', 'reviewer', 'judge')),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (party_id, user_id, role),
  FOREIGN KEY(party_id) REFERENCES parties(id),
  FOREIGN KEY(user_id) REFERENCES users(id)
);
CREATE INDEX idx_memberships_user ON memberships(user_id);
INSERT INTO memberships (party_id, user_id, role) SELECT 1, id, 'reviewer' FROM users WHERE is_reviewer = 1;
INSERT INTO memberships (party_id, user_id, role) SELECT 1, id, 'judge' FROM users WHERE is_judge = 1;
CREATE TABLE finalists (
  party_id INTEGER NOT NULL,
  film_id INTEGER NOT NULL,
  added_by_hand INTEGER NOT NULL DEFAULT 0 CHECK (added_by_hand IN (0, 1)),
  PRIMARY KEY (party_id, film_id),
  FOREIGN KEY(party_id) REFERENCES parties(id),
  FOREIGN KEY(film_id) REFERENCES films(id)
);
INSERT INTO finalists (party_id, film_id, added_by_hand) SELECT 1, id, added_by_hand FROM films WHERE in_judges_pool = 1;
"""

# (table, the CREATE for its replacement, the copy)
_MIGRATION_10_REBUILDS = [
    ("assignments", """
CREATE TABLE assignments_new (
  party_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  film_id INTEGER NOT NULL,
  round TEXT NOT NULL DEFAULT 'reviewers' CHECK (round IN ('reviewers', 'judges')),
  status TEXT NOT NULL DEFAULT 'assigned' CHECK (status IN ('assigned', 'seen', 'rated')),
  assigned_at TEXT NOT NULL DEFAULT (datetime('now')),
  seen_at TEXT,
  rated_at TEXT,
  PRIMARY KEY (party_id, user_id, film_id, round),
  FOREIGN KEY(party_id) REFERENCES parties(id),
  FOREIGN KEY(user_id) REFERENCES users(id),
  FOREIGN KEY(film_id) REFERENCES films(id)
)""", """
INSERT INTO assignments_new (party_id, user_id, film_id, round, status, assigned_at, seen_at, rated_at)
  SELECT 1, user_id, film_id, round, status, assigned_at, seen_at, rated_at FROM assignments""",
     ["CREATE INDEX idx_assignments_film ON assignments(film_id)",
      "CREATE INDEX idx_assignments_user ON assignments(party_id, user_id)"]),
    ("ratings", """
CREATE TABLE ratings_new (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  party_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  film_id INTEGER NOT NULL,
  round TEXT NOT NULL DEFAULT 'reviewers' CHECK (round IN ('reviewers', 'judges')),
  comment TEXT NOT NULL DEFAULT '' CHECK (length(comment) <= 1000),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (party_id, user_id, film_id, round),
  FOREIGN KEY(party_id) REFERENCES parties(id),
  FOREIGN KEY(user_id) REFERENCES users(id),
  FOREIGN KEY(film_id) REFERENCES films(id)
)""", """
INSERT INTO ratings_new (id, party_id, user_id, film_id, round, comment, created_at, updated_at)
  SELECT id, 1, user_id, film_id, round, comment, created_at, updated_at FROM ratings""",
     ["CREATE INDEX idx_ratings_film ON ratings(film_id)"]),
    ("settings", """
CREATE TABLE settings_new (
  party_id INTEGER NOT NULL,
  key TEXT NOT NULL,
  value TEXT NOT NULL,
  PRIMARY KEY (party_id, key),
  FOREIGN KEY(party_id) REFERENCES parties(id)
)""", "INSERT INTO settings_new (party_id, key, value) SELECT 1, key, value FROM settings", []),
    ("notifications", """
CREATE TABLE notifications_new (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  party_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  user_id INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'sent', 'failed')),
  error TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  sent_at TEXT,
  payload TEXT,
  UNIQUE (party_id, kind, user_id),
  FOREIGN KEY(party_id) REFERENCES parties(id),
  FOREIGN KEY(user_id) REFERENCES users(id)
)""", """
INSERT INTO notifications_new (id, party_id, kind, user_id, status, error, created_at, sent_at, payload)
  SELECT id, 1, kind, user_id, status, error, created_at, sent_at, payload FROM notifications""",
     ["CREATE INDEX idx_notifications_status ON notifications(status, id)"]),
    ("users", """
CREATE TABLE users_new (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL UNIQUE,
  password_hash TEXT,
  is_admin INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0, 1)),
  last_party_id INTEGER,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY(last_party_id) REFERENCES parties(id)
)""", """
INSERT INTO users_new (id, email, password_hash, is_admin, created_at)
  SELECT id, email, password_hash, is_admin, created_at FROM users""", []),
    ("films", """
CREATE TABLE films_new (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ia_identifier TEXT NOT NULL UNIQUE,
  title TEXT,
  creator TEXT,
  description TEXT,
  public_domain_works TEXT,
  ai_disclosure TEXT,
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  duration_seconds INTEGER CHECK (duration_seconds IS NULL OR duration_seconds > 0)
)""", """
INSERT INTO films_new (id, ia_identifier, title, creator, description, public_domain_works, ai_disclosure, updated_at, duration_seconds)
  SELECT id, ia_identifier, title, creator, description, public_domain_works, ai_disclosure, updated_at, duration_seconds FROM films""", []),
]


def _migration_10(conn: sqlite3.Connection) -> None:
    """Schema 10 (see above). Runs inside the migration's transaction, with foreign keys off."""
    for stmt in _split_statements(_MIGRATION_10_NEW_TABLES):
        conn.execute(stmt)
    for table, create, copy, indexes in _MIGRATION_10_REBUILDS:
        seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (table,)).fetchone()
        conn.execute(create)
        conn.execute(copy)
        conn.execute(f"DROP TABLE {table}")
        conn.execute(f"ALTER TABLE {table}_new RENAME TO {table}")
        for stmt in indexes:
            conn.execute(stmt)
        if seq is not None:
            # Keep the AUTOINCREMENT counter where it was, so an id that was used before is never handed out again.
            if conn.execute("SELECT 1 FROM sqlite_sequence WHERE name = ?", (table,)).fetchone():
                conn.execute("UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = ?", (seq["seq"], table))
            else:
                conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, seq["seq"]))


# Version 11: honorable mentions. Each reviewer or judge can pick one film they hold, per place and per round, as an
# honorable mention (a reviewing pick locks when the finalists are chosen, like reviewing scores; a judging pick never
# does). Only adds a table: nothing existing is touched.
_MIGRATION_11 = """
CREATE TABLE honorable_mentions (
  party_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  round TEXT NOT NULL CHECK (round IN ('reviewers', 'judges')),
  film_id INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (party_id, user_id, round),
  FOREIGN KEY(party_id) REFERENCES parties(id),
  FOREIGN KEY(user_id) REFERENCES users(id),
  FOREIGN KEY(film_id) REFERENCES films(id)
);
CREATE INDEX idx_honorable_mentions_film ON honorable_mentions(party_id, round, film_id);
"""

# Version 12: an audit trail and the use of sign-in links (security audit M5 and M2). Only adds things: nothing existing is touched.
#   audit_log   who did what and when, for sign-ins and every privileged action (internal: never in backups or the DB browser,
#               and a restore leaves it alone; `actor_email` is kept next to `actor_id` because a restore replaces user ids)
#   login_links gains last_used_at and use_count, so an admin can see whether a reusable link is being used
_MIGRATION_12 = """
CREATE TABLE audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL DEFAULT (datetime('now')),
  actor_id INTEGER,
  actor_email TEXT,
  party_id INTEGER,
  action TEXT NOT NULL,
  target TEXT,
  detail TEXT,
  ip TEXT,
  agent TEXT
);
CREATE INDEX idx_audit_log_at ON audit_log(at);
CREATE INDEX idx_audit_log_party ON audit_log(party_id, at);
ALTER TABLE login_links ADD COLUMN last_used_at TEXT;
ALTER TABLE login_links ADD COLUMN use_count INTEGER NOT NULL DEFAULT 0;
"""

# Version 13 (change set 5): several small additions in one step.
#   films.archive_status / archive_checked_at   what the "check the films with archive.org" button found: ok, missing, dark,
#                                               restricted or unreachable (NULL = never checked); the rating screen uses it
#   email_login_tokens.reusable / use_count / last_used_at   an emailed link can be reusable for N days instead of one-time
#   users.archived_at   a removed person who has ratings is archived (hidden, no sign-in, never emailed), not deleted
#   memberships.role    gains 'participant' (watch parties: rates like a reviewer, rating-first screen). SQLite can't change
#                       a CHECK in place, so the table is rebuilt, as schema 10 did.
# Nothing existing changes meaning; every row is kept.
def _migration_13(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE films ADD COLUMN archive_status TEXT")
    conn.execute("ALTER TABLE films ADD COLUMN archive_checked_at TEXT")
    conn.execute("ALTER TABLE email_login_tokens ADD COLUMN reusable INTEGER NOT NULL DEFAULT 0")
    conn.execute("ALTER TABLE email_login_tokens ADD COLUMN use_count INTEGER NOT NULL DEFAULT 0")
    conn.execute("ALTER TABLE email_login_tokens ADD COLUMN last_used_at TEXT")
    conn.execute("ALTER TABLE users ADD COLUMN archived_at TEXT")
    conn.execute("""
CREATE TABLE memberships_new (
  party_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('host', 'reviewer', 'participant', 'judge')),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (party_id, user_id, role),
  FOREIGN KEY(party_id) REFERENCES parties(id),
  FOREIGN KEY(user_id) REFERENCES users(id)
)""")
    conn.execute("INSERT INTO memberships_new (party_id, user_id, role, created_at) SELECT party_id, user_id, role, created_at FROM memberships")
    conn.execute("DROP TABLE memberships")
    conn.execute("ALTER TABLE memberships_new RENAME TO memberships")
    conn.execute("CREATE INDEX idx_memberships_user ON memberships(user_id)")


_MIGRATIONS = {2: _MIGRATION_2, 3: _MIGRATION_3, 4: _MIGRATION_4, 5: _MIGRATION_5, 6: _MIGRATION_6, 7: _MIGRATION_7, 8: _MIGRATION_8, 9: _MIGRATION_9, 10: _migration_10, 11: _MIGRATION_11, 12: _MIGRATION_12, 13: _migration_13}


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
            step = _MIGRATIONS[version]
            if callable(step):
                step(conn)
            else:
                for stmt in _split_statements(step):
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
            elif ("last_party_id" if version >= 10 else "is_reviewer") not in {r["name"] for r in conn.execute("PRAGMA table_info(users)")}:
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
