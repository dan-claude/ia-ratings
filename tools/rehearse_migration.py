#!/usr/bin/env python3
"""Rehearse the watch-parties migration (schema 9 -> 10) on a copy of real data, without touching anything real.

    python tools/rehearse_migration.py ia_ratings_backup_2026-12-21T10-00-00Z.json

Download a Backup from the live admin page (Exports and safety) while the app still runs schema 9, then run this.
It builds a schema-9 database file in a temporary folder from the backup's rows, upgrades it with the current code
(exactly what a deploy does at startup), and compares before and after: every table's rows, every rating (same id,
scores, comment, dates), every assignment, the finalists, the roles, the settings, the foreign keys, and the numbers the
app computes from them (each film's review count and total). Any difference is printed and the exit code is 1.

The backup holds personal data (emails, comments): keep it private. This script reads it and writes only to a temporary
folder that it deletes. It never connects to the live database.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# The tables a schema-9 backup holds, in the order they must be loaded.
ORDER = ["users", "films", "assignments", "ratings", "rating_scores", "settings"]


def build_v9(path: str, tables: dict) -> None:
    from server.db import _MIGRATIONS, _SCHEMA, _split_statements
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = OFF")
    for stmt in _split_statements(_SCHEMA):
        conn.execute(stmt)
    conn.execute("INSERT INTO schema_migrations (version) VALUES (1)")
    for version in range(2, 10):
        for stmt in _split_statements(_MIGRATIONS[version]):
            conn.execute(stmt)
        conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (version,))
    for table in ORDER:
        rows = tables.get(table) or []
        if not rows:
            continue
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        cols = [c for c in rows[0] if c in have]
        unknown = set(rows[0]) - have
        if unknown:
            raise SystemExit(f"The backup has columns the schema-9 table {table!r} doesn't: {sorted(unknown)}. Is this a schema-9 backup?")
        conn.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         [[r.get(c) for c in cols] for r in rows])
    conn.commit()
    conn.close()


def q(conn, sql, params=()):
    return [tuple(r) for r in conn.execute(sql, params)]


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    backup = json.load(open(argv[1], encoding="utf-8"))
    if backup.get("app") != "ia_ratings" or backup.get("format_version") != 2:
        raise SystemExit("That doesn't look like an IA Film Rater backup (format 2).")
    if backup.get("schema_version") != 9:
        raise SystemExit(f"This backup is schema {backup.get('schema_version')}. Download a fresh one from the live app, which still runs schema 9.")
    tables = backup["tables"]

    problems: list[str] = []

    def check(name: str, before, after) -> None:
        if before != after:
            problems.append(f"{name}: before {before!r} / after {after!r}" if len(repr(before)) < 300 else f"{name} differs")

    with tempfile.TemporaryDirectory(prefix="rehearse-") as tmp:
        path = str(Path(tmp) / "app.db")
        build_v9(path, tables)
        old = sqlite3.connect(path)
        before = {
            "users": q(old, "SELECT id, email, is_admin, created_at FROM users ORDER BY id"),
            "roles": sorted(q(old, "SELECT id, 'reviewer' FROM users WHERE is_reviewer = 1 UNION ALL SELECT id, 'judge' FROM users WHERE is_judge = 1")),
            "films": q(old, "SELECT id, ia_identifier, title, creator, description, public_domain_works, ai_disclosure, duration_seconds, updated_at FROM films ORDER BY id"),
            "pool": q(old, "SELECT id, added_by_hand FROM films WHERE in_judges_pool = 1 ORDER BY id"),
            "assignments": q(old, "SELECT user_id, film_id, round, status, assigned_at, seen_at, rated_at FROM assignments ORDER BY user_id, film_id, round"),
            "ratings": q(old, "SELECT id, user_id, film_id, round, comment, created_at, updated_at FROM ratings ORDER BY id"),
            "scores": q(old, "SELECT rating_id, category, score FROM rating_scores ORDER BY rating_id, category"),
            "settings": q(old, "SELECT key, value FROM settings ORDER BY key"),
            "review_totals": q(old, "SELECT r.film_id, COUNT(DISTINCT r.id), SUM(s.score) FROM ratings r JOIN rating_scores s ON s.rating_id = r.id "
                                    "WHERE r.round = 'reviewers' GROUP BY r.film_id ORDER BY r.film_id"),
            "sequences": dict(q(old, "SELECT name, seq FROM sqlite_sequence WHERE name IN ('users', 'films', 'ratings')")),
        }
        fk_before = len(q(old, "PRAGMA foreign_key_check"))
        old.close()

        from server.db import Database
        db = Database(path)                                   # the migration, exactly as a deploy runs it
        new = db.connect()
        from server.db import SCHEMA_VERSION
        check("schema version", SCHEMA_VERSION, q(new, "SELECT MAX(version) FROM schema_migrations")[0][0])
        check("parties", [(1, "Main contest", "open", None)], q(new, "SELECT id, name, status, member_cap FROM parties"))
        check("users", before["users"], q(new, "SELECT id, email, is_admin, created_at FROM users ORDER BY id"))
        check("roles", before["roles"], sorted(q(new, "SELECT user_id, role FROM memberships WHERE party_id = 1")))
        check("films", before["films"], q(new, "SELECT id, ia_identifier, title, creator, description, public_domain_works, ai_disclosure, duration_seconds, updated_at FROM films ORDER BY id"))
        check("finalists", before["pool"], q(new, "SELECT film_id, added_by_hand FROM finalists WHERE party_id = 1 ORDER BY film_id"))
        check("assignments", before["assignments"], q(new, "SELECT user_id, film_id, round, status, assigned_at, seen_at, rated_at FROM assignments WHERE party_id = 1 ORDER BY user_id, film_id, round"))
        check("assignment count", len(before["assignments"]), q(new, "SELECT COUNT(*) FROM assignments")[0][0])
        check("ratings", before["ratings"], q(new, "SELECT id, user_id, film_id, round, comment, created_at, updated_at FROM ratings WHERE party_id = 1 ORDER BY id"))
        check("rating count", len(before["ratings"]), q(new, "SELECT COUNT(*) FROM ratings")[0][0])
        check("scores", before["scores"], q(new, "SELECT rating_id, category, score FROM rating_scores ORDER BY rating_id, category"))
        check("settings", before["settings"], q(new, "SELECT key, value FROM settings WHERE party_id = 1 ORDER BY key"))
        check("review totals per film", before["review_totals"],
              q(new, "SELECT r.film_id, COUNT(DISTINCT r.id), SUM(s.score) FROM ratings r JOIN rating_scores s ON s.rating_id = r.id "
                     "WHERE r.party_id = 1 AND r.round = 'reviewers' GROUP BY r.film_id ORDER BY r.film_id"))
        for name, seq in before["sequences"].items():
            after_seq = q(new, "SELECT seq FROM sqlite_sequence WHERE name = ?", (name,))
            if not after_seq or after_seq[0][0] < seq:
                problems.append(f"the {name} id counter went back: was {seq}, now {after_seq}")
        fk_after = len(q(new, "PRAGMA foreign_key_check"))
        if fk_after > fk_before:
            problems.append(f"{fk_after - fk_before} new broken references (foreign keys)")
        new.close()

        # And the app itself reads the upgraded file: its own numbers must match the raw ones.
        import os
        os.environ["DB_PATH"] = path
        os.environ.setdefault("SESSION_SECRET", "rehearsal")
        os.environ["BACKGROUND_WORKERS"] = "0"
        from server.app import create_app
        app = create_app(dev=True)
        main = app.registry.main
        totals = {fid: (n, total) for fid, (n, total) in main.ratings.review_totals().items()}
        check("review totals as the app reads them", {r[0]: (r[1], r[2]) for r in before["review_totals"]}, totals)
        check("reviewers as the app reads them", sorted(uid for uid, role in before["roles"] if role == "reviewer"), main.members.user_ids_with_role("reviewer"))
        check("judges as the app reads them", sorted(uid for uid, role in before["roles"] if role == "judge"), main.members.user_ids_with_role("judge"))
        check("finalists as the app reads them", [r[0] for r in before["pool"]], sorted(f["id"] for f in main.films.list_all() if f["in_judges_pool"]))

    counts = {k: len(v) for k, v in before.items() if isinstance(v, list)}
    print("Rows before the migration:", ", ".join(f"{k} {n}" for k, n in counts.items()))
    if problems:
        print("\nTHE MIGRATION CHANGED SOMETHING. Do not deploy.\n")
        for p in problems:
            print(" -", p)
        return 1
    print("\nOK: the migration changed nothing visible. Every table, rating, assignment, finalist, role, setting and counter matches, and the app reads the same numbers.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
