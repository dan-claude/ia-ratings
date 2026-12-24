# IA Film Rater

A React + Flask + SQLite web app for judging the public-domain films submitted to the
Public Domain Day film contest (the films are played from archive.org).

> **Status.** The app was rebuilt in three rounds (and a fourth, watch parties, which is now live). Round 1: a clean database schema, the three roles
> (admin / reviewer / judge), hard-coded rating categories, per-person film assignments, sign-in by invite
> (magic link), the spreadsheet import, distribution and progress views, the new rating screen, rankings
> and the judges' pool, judge results and dark mode. Round 2: separate ratings per round, editable scores,
> *My ranked films* for everyone, automatic emails, the Results page and emailed backups. Round 3: one set of
> status words, "finalists", the admin menu split into Reviewing and Judging, hand-adding finalists,
> hand-out and email as separate buttons, and watch time remaining. Everything is live: production runs the new
> app and its database is upgraded in place by each deploy (see `CLAUDE.md`).

Reviewers and judges are shown the films assigned to them one at a time (embedded
archive.org player plus the film's details), score it in three categories (Aesthetic,
Sound(track), Appeal; 1–10 each) with an optional comment, and move on. Admins import
films, manage users and roles, browse the database, export ratings as CSV, and back
up / restore the database from an admin panel inside the app.

Production runs on Railway at <https://ia-ratings.org>.

## Features

- **Watch parties.** Besides the main contest, the site admin can create any number of *watch parties* (Admin → Set up → Watch parties): small contests that use the same films, each run by its own **host**, who adds their own reviewers and judges by email, chooses how many reviewers each film gets (or *everyone*), hands the films out, picks finalists (or switches the judging round off) and sees the party's own results and CSVs. A party's people, ratings, finalists and emails are separate from the main contest and from every other party; the same person can be in several places and switches between them from the top bar, and the same film is rated once in each, never combined. A host sees only their own party, emails sign-in links as the site settings say (one-time or reusable for 1 to 7 days; a host can't issue a reusable link by hand), and a closed party is read-only. A party can also have **participants** (guests who score from a phone while the film plays on a big screen) and can rate only the main contest's finalists. See `CLAUDE.md` (Watch parties) for how it is built and `API_CLIENT_SERVER.md` for the routes.

- **Assigned films.** `GET /api/films/next` returns the person's next film: one they
  opened but didn't finish, else a random unopened one from the films assigned to
  them. Each assignment is `assigned`, `seen` or `rated`. A rating (three scores and an
  optional comment of up to 1000 characters) can be changed later: reopen the film from *My films* and press *Update scores*. Reviewing scores lock once the admin confirms the finalists; judging scores stay editable.
- **My ranked films.** Every reviewer and judge has a page (the top-bar *My ranked films* button) with their own scores and comments, one table per round they take part in: *Reviewing* and, for judges, *Judges' pool*. Each round is ranked on its own by their own total, the rounds are never mixed, and each table has a CSV download (and there is one for all rounds together). Rated films have an *Edit* link (reviewing scores show *View* once the judges' pool is chosen). A judge lands here after their last film.
- **Progress per round.** Reviewers and judges see one progress bar per round (*Reviewing*, and *Judging* once the finalists are chosen): "12 of 24 rated". Someone holding both roles also sees a round label on each film and on the rating page. At the end of the bar is the **time left** to watch the films they haven't rated ("about 2 h 40 min left"), unless an admin has switched it off.
- **My films.** Reviewers and judges can open a list of all their films, each a link to that film's rating page, with its status: *not opened*, *opened* or *rated* (a rated film opens with their own scores and comment, ready to change). The back button works.
- **Dark mode.** A Moon / Sun button switches between light and dark; the choice is remembered in the browser, and a first visit follows the device setting.
- **Three roles**, independent checkboxes on the admin People page: *admin*
  (manages everything, doesn't rate), *reviewer* and *judge* (both rate their own
  films). A user with no role sees no films.
- **Sign-in is by personal magic link only.** An admin invites a person by email address
  (People page → Add person). Adding a person **sends nothing**: reviewers are emailed their own link and film list with a separate button once the films are handed out, and judges with another once they have been given the finalists. The admin can instead email a one-time link right away, or copy a link to pass on (see below). The link opens a
  page with a **Sign in** button (so chat and email apps that preview links can't use it),
  works repeatedly until the expiry date the admin chose, and is replaced or cancelled by
  the admin (which also logs that person out). There are no passwords, archive.org logins
  or GitHub login. When email is set up, the signed-out page also has an **Email me a link**
  box: an invited person types their address and gets a new one-time link (the page answers the
  same for any address, so it doesn't reveal who is registered).
- **Admin pages** (admins only, a separate page from rating, reached with the top-bar **Admin** button; a sidebar grouped in the order things happen):
  - *Overview* — the contest as six stages (films imported, people invited, films handed out, reviews, finalists, judges rate) with done / now / locked badges and progress bars, a "next step" box, and a "needs attention" list (expired sign-in links, people with no role)
  - *Films* — film count and title-lookup progress, and the spreadsheet **import** (see below)
  - *Progress and Pooling* (Reviewing and Judging) also show how the automatic emails are going (see below)
  - *People* — add people (sends nothing unless you choose to), filter by role, tick Admin / Reviewer / Judge, manage sign-in links (new link, change expiry, cancel), and see which automatic emails each person has been sent (with Retry for a failed one)
  - *Progress and Pooling* (Reviewing) — hand the films out to reviewers (every film to 2 different reviewers, at random, once), the "N of M films fully reviewed" counter, a per-person table and a per-film table showing who still owes a review, with hand assign / remove
  - *Results and Rankings* (Reviewing) — tables you can search, sort and download (each **Download CSV** has the filters and order you are looking at): **Films** (the cut-off line is drawn below the number of finalists; rank, average in each category and in total, reviews), **Ratings** (every rating: last saved, person, round, film, three scores, total, comment, with an *edited* mark; filter by person, round and "has a comment"; pages of 50) and **Judges' results** (the pool by the judges' own average, with the reviewers' beside it). Comments are visible to admins only
  - *Progress and Pooling* (Reviewing) — choose the **finalists**: preview the top N, with a check that the cut-off isn't a tie, blocked until every film has both its reviews; confirming gives every judge all the pool films (judges never see scores)
  - *Settings* — the number of finalists (default 20) and whether reviewers and judges see **time left** at the end of their progress bar (on by default). Film running times come from archive.org (looked up after an import, or with *Look up the missing ones* on the Films page)
  - *Progress and Pooling* (Judging) — the judges' progress, giving the finalists to the judges and emailing them
  - *Results and Rankings* (Judging) — the finalists ranked by the judges' average, and every judging rating
  - *Exports and safety* — `ratings.csv` and `rankings.csv`, backup and restore (after a restore, a report shows who lost what and, if you tick the box, everyone with a role is emailed a fresh sign-in link and their own list of what to redo), **emailed backups** (each admin can have a password-protected backup sent to their own inbox daily or weekly, or right now; it arrives as an encrypted web page that opens in any browser, offline, with no extra software), the database browser, and the **danger zone**: empty the film database, reset the distribution, clear the judges' pool (each says what it deletes and needs a typed confirmation)
- Cookie sessions backed by a server-side record (8-hour lifetime, `HttpOnly`,
  `SameSite=Lax`, `Secure`): logging out really ends the session, and restoring a
  backup logs everyone else out.
- **One clean schema.** `server/db.py` creates the whole schema in one go. A database
  file made by the old app is refused at startup with a message to delete it.

## Tech stack

| Part | Stack |
|------|-------|
| Client | React 18 + Vite, single file `client/src/App.jsx`, no UI library |
| Server | Flask 3 app factory; routes → services → repositories |
| Database | SQLite (WAL mode), baseline schema created at startup in `server/db.py` |
| Auth | Flask cookie sessions with a server-side record; magic-link sign-in |
| Hosting | Railway (Dockerfile build); GitHub Actions runs the tests and then deploys on push to `main` |

## Running locally

Requires Python 3.12 (CI and Docker use 3.12) and Node 26 (the client is built with it in CI and Docker; Vite itself needs 20.19+ or 22.12+).

### Server

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r server/requirements.txt
make dev                                   # = PYTHONPATH=. python -m server.app
```

The local server listens on `127.0.0.1` only and, without `SESSION_SECRET`, uses a
random secret per run (you are logged out when you restart it).

Useful flags: `--host`, `--port`, `--debug` / `--no-debug`,
`--with-client` (runs `npm install && npm run build` in `client/` first, so Flask
serves the built UI at `/`).

If the requested port is busy the server picks the next free one and says so.
On macOS port 5000 is usually taken by AirPlay, so the server normally ends up
on **5001** — which is what the Vite dev proxy expects.

### Client (dev server with hot reload)

```bash
cd client
npm install
npm run dev        # http://localhost:5173, proxies /api → http://127.0.0.1:5001
```

To point the dev server at a different API (another port, host, or a deployed server), set the
base URL, protocol and port included, in `API_URL`:

```bash
API_URL=http://127.0.0.1:5002 npm run dev
API_URL=https://ratings.example.org npm run dev
```

or put `API_URL=...` in `client/.env.local`. The browser still only talks to the Vite server, so
sign-in cookies work. (A deployed server sets `Secure` cookies, so use `http://localhost`, not a LAN
address, to open the dev page.)

### First-time setup

1. Start the server once so it creates the database (`server/app.db` by default). If
   the file is from the old app the server refuses to start; delete it (and its
   `-wal` / `-shm` files) and start again.
2. Create the first admin (nobody can sign in without an invite). This prints their link:
   ```bash
   PUBLIC_URL=http://localhost:5173 python tools/print_db.py --invite you@example.com --admin
   ```
   Open the printed link and press **Sign in**.
3. As an admin, open Admin → *Films* and load the spreadsheet. Until you do,
   people see "the film database hasn't been set up yet".

## Configuration

| Variable | Default | Purpose |
|----------|---------|---------|
| `DB_PATH` | `server/app.db` | SQLite file location |
| `SESSION_SECRET` | *(none)* | Session signing key. **Required**: the server refuses to start without it (gunicorn/Railway). Only `python -m server.app` for local development may omit it. |
| `TRUSTED_PROXY_HOPS` | `0` | Reverse proxies in front of the app (Railway: `2`, set by the Dockerfile) so the sign-in rate limit is per real client |
| `LEGACY_DB` | *(unset)* | One-time: `move-aside` renames an old-style database to `<DB_PATH>.legacy-<time>` (nothing is deleted) and starts a fresh one; see `CLAUDE.md` "Resetting production" |
| `PUBLIC_URL` | *(unset)* | Site address (`https://…`), used by `tools/print_db.py --invite` to print full links and **required to email links** |
| `RESEND_API_KEY` / `EMAIL_FROM` | *(unset)* | Turn on emailed one-time sign-in links ([Resend](https://resend.com)): the API key (a secret) and a sender address on a domain verified in Resend, e.g. `IA Film Rater <login@example.org>`. In Resend, turn **click tracking off** for the domain. Without them the People page says email is not set up and invites give the admin a link as before. Locally (`python -m server.app`) with no key, the email is printed in the server log |
| `EMAIL_MIN_INTERVAL` | `0.6` | Seconds to pause between two automatic emails, so many of them stay under Resend's requests-per-second limit |
| `BACKGROUND_WORKERS` / `BACKUP_CHECK_SECONDS` | `1` / `300` | `0` turns off the emailed-backup timer; how often (seconds) it looks for backups that are due |
| `LOG_LEVEL` | `INFO` | Server log level |
| `FLASK_RUN_HOST` / `FLASK_RUN_PORT` | `127.0.0.1` / `5000` | Defaults for `--host` / `--port` (local only by default) |
| `FLASK_DEBUG` | `0` | `1` enables the Werkzeug debugger (dev only) |
| `PORT` | `5000` | Port gunicorn listens on in the Docker image (Railway sets it) |
| `VITE_LOG_LEVEL` | `info` | Client console logging: `debug`, `info`, `warn`, `error`, `silent` |

## Importing films from a spreadsheet

Films come only from a spreadsheet: export it as **CSV** (Google Sheets: *File → Download →
Comma-separated values*), then open Admin → **Films**.

1. Choose the file. The page guesses which column holds the archive.org link, the title, the
   creator (the "by" credit), the description, the public-domain works used, the AI disclosure and
   the **Eligible (yes/no)** flag (from the cell contents and header names); change any guess with
   the dropdowns. When the Eligible column is mapped, **yes** and a **blank** cell are imported and **no** is
   skipped; any other answer (for example "maybe") is skipped and listed, so nothing doubtful reaches the reviewers.
2. Check the summary. Only rows whose link is an `archive.org/details/<id>` item are imported;
   rows with YouTube links, free text or no link are skipped and listed with the reason.
3. If some films are already in the database you must choose: **skip** them or **update** them
   from the spreadsheet (blank cells never erase stored data). This is how you re-import after the
   spreadsheet changed. An import never removes films: a film already loaded whose row now says
   "no" stays (the page warns you).
4. Leave "Look up missing titles" ticked if the sheet has no title column: titles are fetched from
   archive.org in the background (progress is shown); otherwise the identifier is the title.

## Testing

```bash
pip install -r server/requirements-dev.txt
make test          # = PYTHONPATH=. pytest -q
```

Each test runs against its own temporary SQLite file; users are created directly with the helpers in `server/tests/helpers.py` (there is no password login).

## Command-line tools

| Tool | What it does |
|------|--------------|
| `tools/print_db.py` | Inspect the local DB (`--tables`, `--table`, `--where`, `--order-by`, `--limit`, `--json`, `--schema`), `--make-admin` / `--revoke-admin EMAIL`, and `--invite EMAIL [--admin] [--roles a,b] [--days N]` (create a user / re-issue their link and print it) |

The tool is also in the production image: run them on Railway with `railway ssh`
(they use the service's `DB_PATH`). Otherwise use the admin panel or the admin API
(see `API_CLIENT_SERVER.md`).

## Deployment

GitHub Actions (`.github/workflows/ci.yml`) runs the Python tests and a client
build on pushes and pull requests. A push to `main` that passes both is then deployed
to Railway by the `deploy` job (it needs the secret `RAILWAY_TOKEN`, a Railway project token, stored in the GitHub environment `production`, which
also asks a reviewer to approve each deploy); a failing test run blocks the deploy. `main` is protected: changes go in
through a pull request with the checks passing.
The multi-stage `Dockerfile` builds the client with Node 26 and runs the server on
Python 3.12 under gunicorn (one worker, eight threads); `railway.toml` sets the `/api/health` health check. The production DB
lives on a Railway volume at `/data/app.db` (`DB_PATH=/data/app.db`). The new schema can't
reuse the old production database: set `LEGACY_DB=move-aside` once and the old file is renamed aside
(not deleted) when the new version starts; then create the first admin with `--invite` and import.
The one-time switch from the old app is in `CLAUDE.md`, "Resetting production for the new schema" (already done for production).
See `CLAUDE.md` for the full deployment notes.

## Documentation map

| File | Contents |
|------|----------|
| `README.md` | This overview |
| `API_CLIENT_SERVER.md` | Every API endpoint with request/response shapes |
| `CLAUDE.md` | Working notes for Claude: architecture, env vars, deployment, admin API |
| `CHANGELOG.md` | Version history |
