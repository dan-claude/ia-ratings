#!/usr/bin/env python3
"""Fill a database with a small demo of the main contest and two watch parties, and print a sign-in link for each person.

    DB_PATH=/tmp/demo.db python tools/demo_parties.py          # then run the server on that file and open a link

For trying the watch-party pages by hand and for the rehearsal: it uses the app's own services, so what it builds is what
the real routes would build. It refuses to touch a database that already has users (it never adds to real data).
Nothing is emailed; the links are reusable sign-in links valid for a week.
"""
from __future__ import annotations

import os
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    db_path = os.environ.setdefault("DB_PATH", str(Path(tempfile.gettempdir()) / "ia_ratings_demo.db"))
    os.environ.setdefault("SESSION_SECRET", "demo-secret-not-for-production")
    from server.app import create_app
    from server.categories import CATEGORY_KEYS

    app = create_app(dev=True)
    users = app.repos["users"]
    if users.list_all():
        print(f"{db_path} already has people in it; use a new file (DB_PATH=...).", file=sys.stderr)
        return 2

    rng = random.Random(7)
    conn = app.db.connect()
    with conn:
        for i, title in enumerate(["Nosferatu", "Metropolis", "The General", "Safety Last", "Sherlock Jr.", "The Kid"]):
            conn.execute("INSERT INTO films (ia_identifier, title, creator, duration_seconds) VALUES (?, ?, ?, ?)",
                         (f"demo-film-{i}", title, f"Maker {i}", 3600 + 600 * i))
    conn.close()

    def rate_all(party_id, urls_for):
        for uid in urls_for:
            ctx = app.registry.get(party_id)
            for f in ctx.assignments.list_for_user(uid):
                film = app.repos["films"].get_by_identifier(f["ia_identifier"])
                ctx.assignments.mark_seen(uid, film["id"], f["round"])
                ctx.ratings.submit(uid, film["id"], f["round"], {k: rng.randint(3, 10) for k in CATEGORY_KEYS}, "")

    people = {}
    people["site admin"] = users.create_user("admin@example.org", ["admin"])
    main_reviewers = [users.create_user(f"main-reviewer{i}@example.org", ["reviewer"]) for i in range(1, 4)]
    people["main reviewer 1"], people["main reviewer 2"], people["main reviewer 3"] = main_reviewers
    people["main judge"] = users.create_user("main-judge@example.org", ["judge"])
    main = app.registry.main
    main.distribution.distribute()
    rate_all(1, main_reviewers[:2])

    parties = app.services["parties"]
    friday = parties.create("Friday watch party", "2027-01-15", "friday-host@example.org")["party"]["id"]
    sunday = parties.create("Sunday matinee", None, "sunday-host@example.org", judging_enabled=False)["party"]["id"]
    for pid, label in ((friday, "friday"), (sunday, "sunday")):
        host = users.get_by_email(f"{label}-host@example.org")["id"]
        people[f"{label} host"] = host
        for i in range(1, 4):
            r = parties.add_member(pid, f"{label}-reviewer{i}@example.org", ["reviewer"])
            people[f"{label} reviewer {i}"] = r["user_id"]
    people["friday judge"] = parties.add_member(friday, "friday-judge@example.org", ["judge"])["user_id"]
    app.repos["memberships"].add_roles(friday, people["friday host"], ["reviewer"])        # a host who rates in their own party
    # a person in three places: a main reviewer who also reviews on Friday and hosts Sunday
    app.repos["memberships"].add_roles(friday, people["main reviewer 3"], ["reviewer"])
    app.repos["memberships"].add_roles(sunday, people["main reviewer 3"], ["host"])
    for pid in (friday, sunday):
        app.registry.get(pid).distribution.distribute()
    rate_all(friday, [people["friday reviewer 1"], people["friday reviewer 2"]])

    links = app.services["links"]
    print(f"Database: {db_path}\nParties: Friday watch party = {friday}, Sunday matinee (no judging) = {sunday}\n")
    base = os.environ.get("PUBLIC_URL", "http://127.0.0.1:5002").rstrip("/")
    for label, uid in people.items():
        link = links.reissue(uid, None)
        print(f"{label:28} {users.get_by_id(uid)['email']:38} {base}{link['path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
