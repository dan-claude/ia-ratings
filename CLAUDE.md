# IA Film Rater

## Instructions for Claude

Before finishing any task that touches any of the following, check whether `CLAUDE.md` needs updating and update it if so:
- API routes (any file under `server/routes/`)
- Configuration or environment variables (`server/config.py`)
- Auth scheme or login flow (`server/services/auth_service.py`, `server/routes/auth.py`)
- Deployment config (`Dockerfile`, `railway.toml`, `.github/workflows/`)
- Database schema or migrations (`server/db.py`)
- Admin tooling (`tools/`, `server/routes/admin.py`)

When an API route changes, also update `API_CLIENT_SERVER.md` (the binding API contract) and add a `CHANGELOG.md` entry.



React + Flask + SQLite app for rating the public-domain films submitted to the contest (spreadsheet import; the films are played from archive.org).

> **Status.** The app was rebuilt in three rounds: round 1 (clean baseline, login by invite / magic link, import, distribution, the new rating screen, rankings and the judges' pool, judge results, dark mode) and round 2 (separate ratings per round, editable scores, My ranked films for everyone, automatic emails, the Results page, emailed backups) and round 3 (one set of status words, "finalists" instead of "judges' pool", the admin menu split into Reviewing and Judging, finalists chosen as a draft with hand-added and removed films, hand-out and email as separate buttons, the number of finalists as a setting, watch time remaining). **All of it is live**: production already ran the new app on a new-style database (schema 6) and the round-3 deploy of 2026-12-18 upgraded it in place to schema 9 (`db.migrated version=7, 8, 9` in the log), so **no reset is pending**. Each round was planned in a temporary, untracked draft (`CHANGES_DRAFT.md`, `CHANGES_DRAFT_2.md`, `CHANGES_DRAFT_3.md`) that is never committed.
>
> **Watch parties (round 4) are live.** Schema version 10 adds watch parties: the main contest becomes party 1 and any number of parties run the same way beside it (see **Watch parties** below). It was merged to `main` on 2026-12-21 and upgraded the live database in place on the first start (`db.migrated version=10` in the log, 2026-12-22), after `tools/rehearse_migration.py` printed OK on a real schema-9 backup. The migration rebuilt `users`, `films`, `assignments`, `ratings`, `settings` and `notifications`; the same care applies to any later schema step (rehearse on a copy of a real backup, take a fresh Backup right before the deploy). The plan was a temporary, untracked draft (`CHANGES_DRAFT_4.md`).

## Architecture

- **Client:** `client/src/App.jsx` (the app, the rating screens and the admin panel) with `AdminExtras.jsx`, `AdminFinalists.jsx`, `AdminResults.jsx`, `PartyAdmin.jsx` (watch parties, the switcher, a host's People page) and `place.js` (the place context: `hashFor`, `apiFor`); React + Vite, no component library; colours and fonts live in `client/src/theme.css` as CSS variables for light and dark mode (never hard-code a colour in `App.jsx`: use `var(--…)`), and the shared look ("Reel": element defaults plus the classes the screens use: `.rate`, `.poster`, `.rank`, `.admin-shell`, ...) is in `client/src/reel.css`. The fonts (Bebas Neue, DM Sans) come from the `@fontsource` packages, so they are served by the app itself; keep it that way (a font service would see every visitor's address). The three category colours (`--cat-aesthetic`, `--cat-sound`, `--cat-appeal`) are keyed by the category key, so a new category needs a variable of the same name
- **Server:** Flask app-factory (`server/app.py`), organized as routes → services → repositories
- **DB:** SQLite at `server/app.db` (path overridable via `DB_PATH` env var)
- **Auth:** Cookie-based, server-side sessions (see below); `users.is_admin` is the **site admin**; every other role (`host`, `reviewer`, `judge`) is a row of `memberships` **in one place** (the main contest = party 1, or a watch party)

### Server layout

```
server/
  app.py              # app factory + CLI entrypoint
  config.py           # Settings dataclass (reads env vars)
  db.py               # thin SQLite wrapper + schema migrations
  categories.py       # the three rating categories (hard-coded), score range, comment limit
  auth_session.py     # server-side login sessions
  access.py           # who may call what, in which place: the @public/@signed_in/@member/@host/@site decorators
  routes/             # Flask blueprints (auth, user, admin [site-wide], party [one place], parties)
  services/           # business logic (RatingService, SummaryService, ImportService, JobService, InternetArchiveService, PartyContext/PartyRegistry, PartyService)
  repositories/       # DB access per entity (users, parties, memberships, films, assignments, ratings, settings, sessions)
  models/             # data model classes
```

## Auth and roles

**Login is by magic link only.** An admin adds a person by email (Admin → People → Add person, `POST /api/admin/users` with email and roles): **the account is created and nothing else happens** (no link, no email). Reviewers are emailed their own one-time link with a **separate button** once the films are handed out, and judges with another once they have been given the finalists (**Automatic emails** below); handing out, confirming and giving send nothing by themselves. Two opt-ins on the form: `show_link: true` gives the admin a personal reusable link **once** to pass on (with an optional expiry), `send_email: true` emails the person a **one-time** link through Resend — see **Emailed one-time links** below. The old logins (archive.org username/password, local email/password, GitHub OAuth) and the `AUTH_SCHEME` / `GITHUB_*` settings have been **removed**. `users.password_hash` is nullable and unused (reserved in case password registration is added later).

Magic-link details (`server/services/login_link_service.py`, `server/repositories/login_link_repo.py`, `login_links` table): the link is `<origin>/signin#<secret>`. The secret is in the URL **fragment** so it never reaches server logs or Referer headers; opening the page signs nobody in: the client (`/signin` is served by an explicit route in `app.py`, because the static route at `/` 404s unknown paths) shows a **Sign in** button, and only pressing it POSTs `{token}` to `POST /api/auth/signin` (10/min and 50/hour per client, see `TRUSTED_PROXY_HOPS`), then removes the secret from the address bar. Only the SHA-256 of the secret is stored. A link is **reusable** until its `expires_at` (chosen by the admin, default 30 days, a date means end of that day UTC; checked on every use) or until cancelled; each user has at most one non-cancelled link (partial unique index). A **new link cancels the old one**, and issuing or cancelling a link **ends that person's sessions** (except the admin's own current one when acting on themselves). Admin routes: `GET /api/admin/users`, `POST /api/admin/users`, `POST|PUT|DELETE /api/admin/users/<id>/login-link`. A lost link can't be recovered: issue a new one. Unknown, cancelled and expired links all get the same 401 message.

**Emailed one-time links** (`server/services/email_link_service.py`, `server/services/mailer.py`, `server/repositories/email_token_repo.py`, `email_login_tokens` table). `POST /api/admin/users` with `send_email: true` creates the account **without** a reusable link and emails a one-time link; `POST /api/admin/users/<id>/email-link` (admin People page → **Email link**) emails another; `POST /api/admin/email/test` mails the admin's own address; `GET /api/admin/email` reports whether sending is set up (never the key). The email holds `<PUBLIC_URL>/signin#<secret>`: built **only from `PUBLIC_URL`** (https, or http for localhost), never from the request's Host header. The token is stored as a SHA-256 only, works **once** (`used_at`, claimed by a single atomic UPDATE, so two requests can't both win) and for 7 days (`LINK_DAYS`); a newer one cancels the person's earlier unused ones; sending a link leaves their reusable link and logins alone. `POST /api/auth/signin` tries the reusable links first, then emailed tokens (same 401 text for every failure). The Sign-in *button* is what consumes a link, so mail scanners that open links don't use it up. Per person: at most 1 email a minute and 5 an hour (429). If Resend refuses or is unreachable the token is deleted and the admin sees the reason (502; for an invite the account still exists and the response has `email.sent: false`). Sending is synchronous (10 s timeout). Setup: `RESEND_API_KEY`, `EMAIL_FROM` (an address on a domain verified in Resend), `PUBLIC_URL`; turn **click tracking off** on the Resend domain (it rewrites links). Not configured → the routes answer 409 `email_not_configured` and the admin page says what is missing. Local dev (`python -m server.app`) with no key prints the email, link included, to the server log instead of sending. The table is internal: hidden from the DB browser and backups, wiped by a restore.

**Asking for a link yourself** (`POST /api/auth/request-link`, `GET /api/auth/options`; `EmailLinkService.request_link`). The signed-out page (and the failed-link page) shows an email box (`RequestLinkForm` in `App.jsx`) **only when `/api/auth/options` says email is set up**. The route is public, limited to 5/min and 20/hour per client, and answers **202 with the same message for every address**: unknown, throttled and failed sends look identical (never reveal who is registered). The send runs in a small thread pool (`_request_link`), so a real address isn't slower than a stranger's; no account is ever created, and unknown addresses send nothing. It reuses `send_link(..., "self")`, so the per-person 1/min and 5/hour limits and the one-time/7-day link rules apply (the limit check and recording the token are one step under `_issue_lock`: requests run concurrently in the pool, and without it a burst for one person all passed the check and all sent), and throttled or failed requests are only logged (`signin.link_requested …`, user id only, never the address or link). Don't change the response to depend on whether the address exists. `dev_url()` (in `routes/auth.py`) is the shared dev-only fallback address for links.

**Automatic emails** (`server/services/notification_service.py`, `server/repositories/notification_repo.py`, `notifications` table, schema v4; routes `GET /api/admin/notifications`, `POST /api/admin/notifications/<kind>/send`). Kinds `reviewers_ready`, `all_reviewed`, `judges_ready`, `judges_done`. One row per `(kind, person)`, unique, so each email is sent **once** (the row is the once-only guard); status `waiting` → `sent` | `failed` (+ Resend's reason). `NotificationService.queue(kind, mode, user_ids)`: `unsent` (people with no row), `failed`, `all`; the audience is `audience(kind)` (reviewers who hold films, judges who hold the pool, or every admin). **A magic link signs in one person, so each person gets their own email with their own one-time link** (`EmailLinkService.prepare_link(..., system=True)`: **no per-person throttle and earlier links stay valid**, because the app sends these itself, paced and once per kind, and one person can legitimately get several close together, e.g. an admin who is also a judge, or someone testing alone; the 1/min and 5/hour limit and the cancelling of earlier links are for the public "Email me a link" box and the admin's *Email link* button only). A single background thread (`_run`) sends the waiting rows one at a time, pausing `EMAIL_MIN_INTERVAL` seconds between emails (default 0.6; Resend limits requests per second), waits out a 429 (`retry-after`) and retries up to 3 times, marks a failure with the reason and throws that person's unsent link away; a bug in one email can't stop the rest. The thread restarts when something is queued and at startup (`resume()`) for rows left `waiting`. Each kind's text comes from a registered builder (`register(kind, builder)`; the words are in `server/services/notification_emails.py`, plain text and HTML, written for one person). **What queues them:** `reviewers_ready` and `judges_ready` are queued **only by the admin's button** (`POST /api/admin/notifications/<kind>/send`, `only: unsent`: "Email the reviewers their films" on Reviewing → Progress and Pooling, "Email the judges their films" on Judging → Progress and Pooling). **Handing out the films, confirming the finalists and giving them to the judges send nothing** (round-3 decision: they used to queue the emails behind a tick-box, which is gone; the routes ignore an old `email` flag); the panel shows once the audience (reviewers who hold films, judges who hold finalists) has people who haven't been emailed. Without email set up the button answers 409 `email_not_configured`. The reviewer email lists that person's reviewing films (links to `#/film/<id>`) and explains how to come back ("Email me a link"); **the judge email lists the pool films alphabetically and shows no scores or ranks** (judges are never told the ratings, and the order would give them away). **`all_reviewed` and `judges_done`** go to **every admin** (each with their own link) and fire from `NotificationService.after_rating(round)`, which `POST /api/films/<id>/ratings` calls only when a rating was **created** (`saved == "created"`), never for an edit: `all_reviewed` when `AssignmentRepository.count_films_needing_reviews(2) == 0` with ≥ 1 film, `judges_done` when `RankingService.judge_rankings()["complete"]`. The row is the once-only guard (two last ratings at the same moment still send one set); without email set up nothing is recorded and the admin can press *Send it now* later; the hook never raises. **The tables are in the message, nothing is attached** (`NotificationEmails.all_reviewed` / `judges_done`: HTML table with lean markup plus a plain-text copy; rows stop at `HTML_TABLE_BUDGET` = 90 KB because Gmail cuts a message off at about 102 KB, and the email then points to the Results page; 300 films come to about 75 KB). Resetting the distribution or emptying the database forgets all four kinds; clearing the pool forgets the judge kinds. The admin pages show a `NotificationPanel` (Progress: reviewers; Rankings and pool: judges) with sent / failed / waiting, each failure's reason, and *Send the lists now* / *Send again to the N failed* / *Send to everyone again*; the hand-out and pool confirmations have a tick-box (on when email is set up). The table is internal (hidden from the DB browser and backups) and is cleared for a kind when what it announced is reset. A restore wipes it, then **rebuilds the `sent` rows that still hold** (see **After a restore**). A fifth kind, `restored`, is the email people get after a restore; it is the only kind with per-person content (`notifications.payload`, schema v6, JSON read by the sender; `PAYLOAD_KINDS`), and its builder takes the payload as a fourth argument.

**Emailed backups** (`server/services/backup_email_service.py`, `backup_file.py`, `backup_service.py`, `server/repositories/backup_settings_repo.py`, `admin_backup_settings` table, schema v5; routes `GET|PUT /api/admin/backup-email`, `POST /api/admin/backup-email/send`; card `BackupEmailCard` on Exports and safety). **Per admin**, and only that admin's own address: an on/off switch, how often (`daily` or `weekly`, due about 03:00 UTC, weekly on Mondays: `next_due`), a **required password** (12 to 200 characters; turning it on, or *Send me one now*, is refused with 409 `no_password` until one is saved) and *Send me one now*. The attachment is **an encrypted web page** (`backup_file.build_page`): the backup JSON (**exactly what the Backup download holds**: `build_backup`, the same function) is gzipped, encrypted with **AES-256-GCM** (library `cryptography`, a fresh random nonce per file) under a key made from the password by **PBKDF2-HMAC-SHA256, 600,000 rounds** (`PRODUCTION_ITERATIONS`; tests turn it down) and a per-password random salt, and written into one self-contained `.html` file with a small script that does the reverse with the browser's own WebCrypto + `DecompressionStream`. The person saves and double-clicks it, types the password, and downloads the JSON (then uses *Restore*). It works offline and has no external resources; a wrong password gives a clear message. **The server never stores the password**, only the derived key (`key_hex`, with `key_salt` and `key_iterations`), which can encrypt a scheduled backup but isn't a password anywhere else; it is never returned by the API or put in a backup, and a forgotten password is replaced by setting a new one (backups already sent stay under the old one). The email never contains the password, and **it is the only email with an attachment** (`ResendMailer.send(..., attachments=[{filename, content}])`, base64 in the Resend payload; the dev `ConsoleMailer` logs the file name and size). Over 30 MB it refuses ("too big to email"). **The timer** (`BackupScheduler`, one in-process thread started by `create_app` unless `BACKGROUND_WORKERS=0`, which is why production keeps one gunicorn worker) wakes every `BACKUP_CHECK_SECONDS` (default 300; first run after 30 s) and calls `BackupEmailService.run_due`: due rows are **claimed** by an atomic UPDATE of `next_due_at` (so two runs send one), a backup missed while the app was down goes out once on the next start, a person who is no longer an admin has theirs switched off, and a failed send is recorded (`last_status`, `last_error`) and retried in an hour. The table is internal (hidden, never in backups). A restore wipes the settings, because they point at user ids, and the admins who had backups on then get a row that is **off, has no key and shows why** (`last_status` failed, `last_error` "A restore switched your emailed backups off…"), so the Overview and the card say so until they set the password again (saving a new password clears that message).

**First admin** (nobody can sign in without an invite): `python tools/print_db.py --invite EMAIL --admin [--roles reviewer,judge] [--days 30]` creates the user (or adds roles to an existing one and re-issues their link) and prints the link; set `PUBLIC_URL` so it prints the full address (otherwise just the `/signin#…` path). It creates the database file if missing.

**Roles.** In the **main contest** a user can hold any combination of `admin` (the site admin: `users.is_admin`), `reviewer` and `judge` (rows of `memberships` in party 1) (checkboxes on the admin People page; `PUT /api/admin/users/<id>/roles` with `{"roles": [...]}`, which sets the list exactly and never touches a person's roles in watch parties; an admin can't remove their own admin role). Roles are independent: admin does not imply the others. Only reviewers and judges rate films (`PartyMembers.can_rate`; admin or host alone does not), and a user with no role sees no films. `/api/me` returns `is_admin`, `is_reviewer`, `is_judge` and `roles` (all **main contest**) plus `places` and `last_party_id`. `UserRepository` still returns rows with `is_reviewer` / `is_judge` (computed from party 1's memberships) and `roles_of(row)`; code that works inside a place uses `MembershipRepository` / `PartyMembers` instead. Emails are stored lower-case.

**Ratings and assignments.** The three categories (`aesthetic`, `sound`, `appeal`, each 1–10, with descriptions and 1/5/10 anchor labels) are constants in `server/categories.py`; `GET /api/categories` serves them. A person only sees films **assigned** to them (`assignments`, status `assigned` → `seen` → `rated`). **Assignments and ratings are per round** (`round` = `reviewers` or `judges`, schema v3): a person who is both a reviewer and a judge holds a pool film twice, once in each round, and rates each copy **separately; the two are never added or averaged together**. `GET /api/films/next` gives the reviewing round's films before the judging round's; within a round, one they opened but didn't submit first, else a random unopened one; the film payload carries its `round`. `GET /api/films/<id>?round=` and `POST …/ratings` (`round` in the body) pick a copy; with no round it is the reviewing copy if they have one, else the judging copy (`RatingService._resolve`); a bad round is 400, a round they don't hold is 404. A rating (3 scores + optional comment ≤ 1000 chars) is one row per person per film per round, **created on the first save and replaced by later saves** (`RatingRepository.submit`, one transaction under `BEGIN IMMEDIATE`: every score and the comment are swapped, `updated_at` is set, the status stays `rated` and `rated_at` keeps the first time; saving exactly what is stored changes nothing, so it is never an "edit"; two saves at once leave one whole rating, the last wins). **The reviewing round closes when the judges' pool exists** (`RatingService._reviewing_closed` = any `films.in_judges_pool`): from then on a reviewing copy can't be added or changed (409 `{code: "reviewing_closed"}`), `GET /api/films/<id>` and `/api/me/films` carry `locked`, `GET /api/films/next` skips closed unrated reviewing films (404 `reviewing_closed` if only those remain), and a closed copy isn't marked seen by looking at it. Judging copies are never locked. Clearing the pool or resetting the distribution reopens reviewing. A person's score for a film is the sum of their category scores (3–30); a film's score will be the average of its reviewers' scores (step 6).

**Rating screen** (`client/src/App.jsx`, `App()`): title linking to the archive.org item with "by <creator>" (no identifier shown) → description → public-domain works → AI disclosure → archive.org player → one block per category (name, bold description, 1–10 buttons only, the 1/5/10 labels) → running total ("10 + 5 + 10 = 25", shown once all three are chosen) → "Comments on Film (May be used in presentation)" box (1000 chars, optional) → **Submit & Next** (no confirmation pop-up: scores can be changed; a line under the button says so and, for reviewing copies, "until the judges' pool is chosen"). The old film and its scores stay on screen (controls disabled) until the next film has loaded, then film, scores and comment change in one render, so scores never flash empty; the next film starts with a "Saved <film> (27) · Change" note for about 12 seconds. The screen is two columns (the film, player and descriptions on the left; a sticky panel on the right with the score ring, one block per category in its own colour, the comment box and the button; one column on phones). A film that is already rated opens **editable** with the person's own saved scores and comment and an **Update scores** button (it stays on the page and says "Saved just now"; a *Next film* link is beside it). A **locked** copy shows a "Reviewing is closed" banner (with a link to the judging copy of a pool film), disabled controls and no button. A 409 on save just reloads the film in its locked state. No usernames or timestamps are shown. Opening `/signin#…` while signed in shows the Sign in button too (to switch accounts).

**Rankings and the judges' pool** (`server/services/ranking_service.py`, admin → Reviewing → Progress and Pooling). A film's score is the average of its reviewers' scores; only `round = 'reviewers'` ratings count (`RatingRepository.review_totals`), so judges never move the ranking. Averages are compared exactly as `Fraction(total, reviews)` (`_ranked`); equal averages share a rank (1, 2, 2, 4), alphabetical within it. Previewing or confirming the pool is blocked (409 `reviews_missing`, with the films and counts missing) until every film has ≥ 2 reviewers'-round ratings. Rule: the film at rank N must score strictly higher than rank N+1 (the preview says so and offers the nearest valid counts); the preview itself can't be edited: removing and adding happen when confirming. **Choosing the finalists is a draft the client builds, then one confirm:** `POST /api/admin/judges-pool {count, add?, remove?}` takes the top `count` films (tie rule as above), less the identifiers in `remove` (must be among those top films) and plus those in `add` (any film; one already in the top films is ignored) and sets `films.in_judges_pool`; added films get `films.added_by_hand = 1` (schema v8; shown as "added by hand" on the admin pages, never to judges; cleared with the finalists). Hand-adding is the way out of a tie: pick a valid count and add the tied films. It waits for every film to have both reviews (as the preview does). Confirming **closes the reviewing round but gives the films to nobody and emails nobody**: `POST /api/admin/judges-pool/assign` then gives **every judge every finalist** (`round = 'judges'`, `INSERT OR IGNORE`; run it again for judges added later) and the judges' email is its own button. **Until the finalists are given to the judges the confirmed list can still be edited** (`PATCH /api/admin/judges-pool {add?, remove?}`, `RankingService.edit_finalists`: same "added by hand" mark, any film including those below the cut-off, no tie rule; 409 `finalists_given` once any judging-round assignment exists, so after `.../assign` the list is fixed until the finalists are cleared). **A judge who also reviewed a pool film gets a separate judging copy and rates it again** (round-2 decision): their reviewing rating stays as it is and is never counted as a judging rating. The pool can be given again to newly added judges, cleared (unless a judge has rated), and is cleared by the distribution reset. The admin's **Judges' results** (`RankingService.judge_rankings`, shown under Judging → Results and Rankings once a pool exists) ranks the pool films by the judges' average: **judging-round** ratings by users holding the judge role on pool films, submitted so far (`RatingRepository.judge_totals`), with the reviewers' average alongside. Judges are never shown scores or averages.

**Pages (hash routes).** Reviewers and judges navigate by URL fragment (`parseRoute` in `App.jsx`): `#/` rate the next film, `#/films` **My films** (a poster grid, posters drawn from the title; every assigned film as a link `#/film/<identifier>` with its status not opened / opened / rated (labels only: the stored values are `assigned` / `seen` / `rated`); "only films I haven't rated" filter), `#/film/<id>` one particular film (the reviewing copy; `#/film/<id>/judges` is the judging copy; opening it marks it seen; a rated film opens editable with the person's own scores and comment, or locked), `#/results` **My ranked films** (everyone who rates). The top bar has Rate / My films / My ranked films buttons. Data for a page is loaded by one effect keyed on person + page (`loadedFor`); after a submit from a listed film the client carries on with the next film and returns to `#/`. The next film on `#/` is still chosen by the server (opened-but-unfinished first, else random); only login/`#/` calls `/api/films/next`, which is what marks a film seen there. `/signin` is the only real path route.

**Results pages** (`client/src/AdminResults.jsx`; `RatingRepository.search`, `RankingService.results_films`, `SummaryService.ratings_table`). **Reviewing → Results and Rankings** (`#/admin/results`) has two tabs, **Films** and **Ratings** (reviewing round only); **Judging → Results and Rankings** (`#/admin/judging-results`) has **Finalists** (the judges' results) and **Ratings** (judging round only). The data behind them: **Films** (`GET /api/admin/results/films`: every film with the reviewers' average per category and in total; `?q=` title/creator/identifier, `?sort=rank|title|creator|reviews|aesthetic|sound|appeal|total`, `?dir=`; ties are alphabetical whichever way, unrated films last), **Ratings** (`GET /api/admin/results/ratings`: every rating; the pages fix `?round=` to `reviewers` or `judges`; `?person=`, `?round=`, `?q=` film/person/comment with `%` and `_` escaped, `?has_comment=1`, `?sort=updated|created|person|round|film|total|aesthetic|sound|appeal`, `?dir=`, `?limit=` 1-200 default 50, `?offset=`; each row has `edited` = `updated_at != created_at`, and the response lists `people` who have rated for the filter) and the **judges' results** (`GET /api/admin/judges-pool/results`). Each table has a **Download CSV** (`/api/admin/results/films.csv`, `/ratings.csv`, `/judges-pool/results.csv`) built from the **same filters and order as the table on screen**; the ratings CSV has every matching rating, not just the visible page. Comments are admin-only. The old `GET /api/admin/rankings` (+ `.csv`) stays for the pool preview and the CSV on Exports and safety. The Films table draws the **finalist cut-off line** below `finalist_count` films (a setting, default 20) when it is sorted by rank and not filtered.

**Admin pages.** Admins have their own page, `#/admin[/<page>]` (top-bar **Admin** button), not stacked above the rating page; admins who don't rate land there. `AdminPanel` renders a sidebar (`.admin-shell`; stacked on narrow screens) grouped Set up (**Films**: count, title-lookup progress, import; **People**: invite, role filter chips, per-person *Manage* for the link; **Settings**: the number of finalists and the watch-time switch) / Reviewing (**Progress and Pooling** (`#/admin/progress`): distribute, counters, per-person/per-film views, hand assign, the *Emails to reviewers* panel, then choosing the finalists (`client/src/AdminFinalists.jsx`, `FinalistsChooser`); **Results and Rankings** (`#/admin/results`): the films and ratings tables below) / Judging (**Progress and Pooling** (`#/admin/judging`, `JudgingProgress`): the judges' progress, giving the finalists to the judges, the judges' email panels; **Results and Rankings** (`#/admin/judging-results`)) / Data (**Exports and safety**: both CSVs, backup/restore (with the post-restore report and emails), DB browser in a `<details>`, and the **danger zone** with empty database, reset distribution and clear the finalists). **Overview** (`client/src/AdminExtras.jsx`, which also holds the three safety controls, the `NotificationPanel` and the `BackupEmailCard`) derives six stages from `/api/admin/progress`, `/users`, `/judges-pool` and `/jobs/status` (films imported, ≥ 2 reviewers, distributed, every film has 2 reviews, pool chosen, judges done) with a next-step box, a needs-attention list (now also failed automatic emails and a failed emailed backup) and an **Emails** box (the four automatic emails and the admin's own emailed backup, each with its state). Destructive actions live only in the danger zone; the other pages link to it.

**Progress per round (reviewers and judges).** `GET /api/me/films` carries `round` and `in_judges_pool`; the client shows one bar per round (`roundsOf` in `App.jsx`): *Reviewing* = assignments with `round = reviewers`, *Judges' pool* = assignments with `round = judges` (`/api/me/films` has one row per assignment, so a pool film is listed twice for a reviewer-and-judge). The end of the last bar shows the **time left** (`watch_time` from `/api/me/films`: "about 2 h 40 min left + 1 film of unknown length", to the nearest 5 minutes, hidden when the admin switched it off in Settings or no length is known; refreshed after every rating). A bar with no films isn't shown; labels are only shown to someone with both roles, who also gets a Round column on My films.

**Dark mode.** A Moon / Sun button (`ThemeToggle`, top bar and the sign-in pages) switches `data-theme` on `<html>`; the choice is kept in `localStorage` (`theme`), and a first visit follows the device (`prefers-color-scheme`). A small script in `client/index.html` sets the theme before the first paint (no flash). All colours are variables in `client/src/theme.css`; `color-scheme` is set so native controls follow the theme. The client also resets all per-person state when the signed-in person changes (opening another person's link in the same browser).

**My ranked films** (`RatingService.my_results`, `GET /api/me/results[.csv]`, open to every reviewer and judge; 403 with neither role). One block per round the person holds films in, reviewing first: `{round, label, assigned, rated, complete, locked, films}`. A block's films are the person's **own rated films in that round only**, highest own total first; equal totals share a rank (1, 2, 2, 4) and are alphabetical by title (D24); the rounds are never mixed or added (the judging block only has pool films). `locked` = the reviewing round is closed (the judges' pool exists), so its rows are viewed, not edited. Only the caller's own scores and comments are returned. The CSV (`my_ratings.csv`) has a `round` column and covers every round, or just `?round=reviewers|judges`; text cells go through `csv_safe`. The client (`ResultsScreen`, `#/results`, top-bar **My ranked films** for anyone who rates) shows a card per round with "N of M rated", a Download CSV link, and an **Edit** link per film (**View** when locked); with no blocks it says "You haven't rated any films yet. Start rating"; a judge is taken there after their last film.

**Distribution and progress** (`server/services/distribution_service.py`, admin → Progress). `POST /api/admin/distribute` gives every film to `REVIEWS_PER_FILM` (2) different users with the reviewer role: films are shuffled and each goes to the reviewers with the fewest films so far (random tie-break), so loads differ by at most one. It runs once (409 if any assignment exists); `POST /api/admin/distribute/reset` (typed `RESET`) deletes all assignments **and ratings** and clears `in_judges_pool`, because a rating without its assignment would block handing the film out again. Admins can also hand-assign / un-assign (`/api/admin/assignments`; not once rated). A film is *fully reviewed* when ≥ 2 assignments are `rated`; `GET /api/admin/progress` returns the overall counter, per-person status counts and per-film assignees (the step 6 pool preview reads the same numbers).

**Sessions.** A login creates a row in `user_sessions` (migration v9; only the SHA-256 of a random session id is stored) and puts `user_id` + `sid` in the signed cookie. A request is logged in only if that server-side session exists and is under 8 hours old (`server/auth_session.py`: `start_session` / `end_session` / `current_user_id`; every route's auth check goes through `current_user_id`). So logout really revokes a copied cookie, and a backup **restore deletes every session and magic link** (it replaces `users`, so ids could point at different people) except the restoring admin's own session when their account (same id and email) survives. Roles are read from the database on every request, never from the cookie. Cookies: `HttpOnly`, `SameSite=Lax`, `Secure` except in the local dev entrypoint. `user_sessions`, `login_links` and `email_login_tokens` are deliberately *not* in `_RESTORE_ORDER`, and are hidden from the DB browser, schema view and backups (`_HIDDEN_TABLES` in `routes/admin.py`).

**Request size limits.** `MAX_CONTENT_LENGTH` is 1 MB (`server/app.py`: `MAX_BODY_BYTES`); bigger bodies get 413 `{"error": "Request body is too large"}` before any parsing, even on `/api/auth/login`. The admin CSV import routes allow 16 MB and restore 64 MB (`_LARGE_BODY_LIMITS`, set per request in a `before_request`).

**Browser security headers** (`SECURITY_HEADERS` and the `after_request` hook in `server/app.py`) go on every response: a deliberately minimal `Content-Security-Policy` (`script-src 'self'`, `object-src 'none'`, `base-uri 'self'`, `frame-src https://archive.org`, `frame-ancestors 'none'`; no style/img/connect rules), `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, and (not in the local dev entrypoint) `Strict-Transport-Security: max-age=15552000` (no includeSubDomains/preload: browsers remember it). Only the Flask-served build gets them, not the Vite dev server. **No inline scripts**: the theme script lives in `client/public/theme-init.js`; a new external resource (script, frame, etc.) needs the CSP edited or it is silently blocked.

**Sign-in attempts** are logged (`signin.attempt remote_addr=… x_forwarded_for=…`, never the token or email) so you can check on Railway that `TRUSTED_PROXY_HOPS` makes `remote_addr` the person's own address; the rate limit counts that address.

**Restore** validates its input before touching the database: the body must be a JSON object, each known table a list of row objects; rows that don't fit the schema give 400 and nothing changes.

**After a restore** (`server/services/restore_report.py`, `_after_restore` in `server/routes/admin.py`, `NotificationService.queue_restored / rebuild_after_restore / still_true`, `RestoreReport` in `client/src/AdminExtras.jsx`). A restore replaces the users, so people could be left not knowing what happened; the app now tells them. Just before the restore it takes a read-only snapshot (`read_state`: users and roles, films, who holds what, every rating with its scores and comment, the pool, the automatic emails sent, who had emailed backups on), and just after it compares (`compare`). **People are matched by email and films by identifier, never by id** (a restore replaces both tables, so an id can belong to someone else afterwards). A person's note lists: ratings that were **lost** (in the snapshot, not in the restored data, and the person still holds that film and can still rate it: a reviewing rating can't be redone once the pool exists, so those are only counted as `locked_lost`); ratings that **went back** (present in both but scores or comment differ, with the old and new totals); what happened to the **pool** (`gone`, `new`, `changed`, worded by role: judges, and reviewers whose round reopened or closed); and, for an admin who had emailed backups on, that they are switched off. The admin's **report** (in the response of `POST /api/admin/db/restore`, shown under the restore box) adds before/after counts, people who **no longer have an account** (added after the backup; their ratings are gone), ratings of films that aren't in the backup (`films_gone`), ratings the backup brought back, and a plain-words message to copy. `?email=false` skips the emails (the client's tick-box, on when email is set up; without email set up the restore still happens and the report says the emails were skipped). **The email** (kind `restored`): one per person with any role (people with no role are skipped; the admin who ran the restore, whose login survives, only gets one if there is news for them), each with their own one-time link, queued after the restore commits and sent by the same paced background sender; it appears as a `NotificationPanel` under the report, resendable (`failed` keeps the stored content), and as an extra row in the Overview's Emails box. Also after the restore, `rebuild_after_restore` puts back the **sent** records of the other four kinds where the restored data still holds what the email announced (`still_true`: films held, pool held, everything reviewed, judges done), so the pages don't offer to resend them; the others are left unsent. The report and the emails never fail the restore: it is already committed, and a bug in them gives `report_error` in the response and a log line (`admin.restore.report_failed`).

**CSV exports** (`ratings.csv`) pass every text cell through `csv_safe` (`server/services/csv_utils.py`): cells whose first non-blank character is `=`, `+`, `-` or `@` (or that start with tab or CR) get a leading `'` so spreadsheet apps don't run them as formulas (film titles and comments come from outside the app).

## Watch parties

The main contest is **party 1** (a row of `parties`, never closed or deleted, no cap, no hosts: site admins run it) and any number of **watch parties** run the same way beside it, with the same films. Each place has its own people (`memberships`: `host` / `reviewer` / `judge`), films handed out, ratings, finalists (`finalists`, replacing the `films.in_judges_pool` / `added_by_hand` flags), settings and automatic emails. A person can be in several places (a main reviewer who hosts a party and reviews in another); the same film is rated once per place and the ratings are **never combined**. Decisions behind it: a host only views (scores stay the person's own); several hosts per party; removing someone keeps their ratings; a stranger gets 404, not 403; a closed party can be read but nobody can change it until the site admin reopens it; deleting a party removes its rows (accounts stay) and asks for its name.

**Structure (this is what keeps a host out of other places).**
- Everything that belongs to one place is **bound to a party when it is built**: `AssignmentRepository(db, party_id)`, `RatingRepository`, `SettingsRepository`, `FilmRepository(db, party_id)` (the party-bound one also knows the finalists and carries `in_judges_pool` / `added_by_hand`; the unbound one is the shared film set), `PartyMembers`, and the services built on them. There is no unbound version and `party_id` has no default. `PartyRegistry.get(id)` (`services/party_context.py`) builds and keeps a `PartyContext` (films, assignments, ratings, settings, members, rating, distribution, ranking, summary); `app.registry` holds it, `app.repos["assignments"]` etc. and `app.services["rating"]` etc. are the **main contest's** (for tests and defaults). **Routes and services never use those directly**: a test greps for `repos["assignments"|"ratings"|"settings"]` and `services["rating"|"ranking"|"distribution"|"summary"]` in `routes/` and `services/` and fails. Routes get a place's services from `ctx()` (`server/access.py`) after the access check. The notification record is cross-place (one sender thread), so its methods take `party_id` explicitly (`NotificationService.for_party(id)` gives the bound `PartyNotifications` the routes use).
- **`server/access.py`** gives every route exactly one access class by decorator: `@public`, `@signed_in`, `@member` (belongs to the place, or a site admin; in the main contest any signed-in person, as before), `@host` (the place's host or a site admin; the main contest only a site admin) and `@site`. `enter()` checks it: not a member of the place → **404** `{"error": "Not found"}`; a member who isn't its host → 403; a closed party → 409 `party_closed` for every write (also from a site admin; the site-class routes close/reopen/rename/delete are not blocked). `server/tests/test_party_access.py` lists every `/api/` route, **fails if one has no class**, requires every place route to be in its request table, and tries each as signed out, a stranger, a member and host of another party, a member of this party, its host and a site admin.
- **Routes** (`routes/party.py`, blueprint `party_bp`): the rating screens and the host's pages are written once with relative paths and registered **twice** (`create_app`): `/api/...` (name `main`, the main contest, exactly as before) and `/api/parties/<id>/...` (name `party`); a `url_value_preprocessor` turns the id into `g.party_id` (1 when absent). Site-wide routes stay in `routes/admin.py` (`@site`): film import, jobs, accounts and reusable links, email setup, emailed backups, database browser, backup/restore, `db/empty`. `routes/parties.py` has the parties (`GET|POST /api/parties`, `GET|PATCH|DELETE /api/parties/<id>`, `close`, `reopen`) and the host's people routes (`/api/parties/<id>/members...`); `routes/user.py` has `/api/me` (with `places`, `last_party_id`) and `PUT /api/me/place`.
- **Host safety** (`PartyService`): a host adds people by email, which creates an account if there is none and gives roles **in this party only**; the answer never says whether the account existed or what else it holds, and a host sees only this party's people. A host can never issue a reusable sign-in link or end sessions (admin-only routes; a test checks no `login-link` / `roles` / `users` route is classified lower or reachable under a party address) and can only email a **one-time** link to a member (the same 1-a-minute, 5-an-hour limit; the email names the party and host). `member_cap` (default 100, site admin raises it) counts everyone with a role, hosts included (409 `party_full`). A party keeps a host (409 `last_host` unless a site admin does it). Hosts can't touch `is_admin` or another party; the main contest's people routes answer 409 `main_contest`.
- **Per-party settings** (`SettingsService`, `settings` is keyed `(party_id, key)`): `finalist_count`, `watch_time_enabled`, `reviews_per_film` (a number 1 to 100 or `"everyone"`, worked out and **stored as `reviews_needed` when the films are handed out**, forgotten by the distribution reset; "fully reviewed", the finalist preview and the `all_reviewed` email use it) and `judging_enabled`. The main contest is fixed at 2 and true (400 if changed). **Judging off**: the finalist and judging routes answer 409 `judging_off` (`RankingService._need_judging`), `results/films` has `finalist_count: null`, no judges' emails exist for the party, the client hides the Judging pages and the cut-off line, and switching it off is refused once a finalist exists (409 `finalists_exist`); judge memberships are kept.
- **Emails**: per place (`notifications` is unique on `(party_id, kind, user_id)`); a party's `all_reviewed` / `judges_done` go to its hosts, the main contest's to site admins. Party emails put the party's name first in the subject and name the party and its hosts in the first line; their links are `#/p/<id>/...`; sending one sets the person's `last_party_id`, so signing in with its link lands there. `NotificationEmails` builders take `party_id` first.
- **Backups and restore**: format 2, schema 10; the backup holds `parties`, `memberships`, `finalists` and the `party_id` columns. Restore upgrades any older backup as it reads it (`services/backup_upgrade.py`: role flags become party-1 memberships, pool flags party-1 finalists, everything lands in party 1), always keeps party 1, drops rows of a party the restored data lacks and clears a vanished `last_party_id`. The report and the "restored" emails are **per place** (`restore_report`: people by email, films by identifier, places by id; the numbers at the top of the report are the main contest's, `places` has one entry per party; a party that isn't in the backup is reported gone and its people are told).
- **Client**: `place.js` (`PlaceContext`, `hashFor`, `apiFor`): `#/p/<id>/...` is a watch party and plain `#/...` the main contest; `apiFor` rewrites the place-scoped API paths so the pages are written once; every internal link goes through `link()`. After signing in with no place in the address the person lands on `last_party_id` (or, with no part in the main contest, the one place they have); the top bar has a place switcher when they have more than one, a banner names the party (and "you are acting as admin" for a site admin), a closed party shows a banner and disables rating. A host's admin is the same sidebar cut down (People, Settings, Reviewing, Judging only when judging is on, Exports) with the party's own People page; the site admin's **Set up → Watch parties** page lists, creates, edits, closes/reopens and deletes parties and opens one as host.
- **Tools and tests**: `tools/demo_parties.py` builds a demo database (a main contest and two parties) and prints a sign-in link for each person (`.claude/launch.json` has a "Demo (watch parties)" server). Tests: `test_party_migration.py` (a populated schema-9 file upgraded, row by row), `test_party_access.py`, `test_parties.py`, `test_party_rules.py`, `test_party_restore.py`; helpers `make_party`, `add_member`, `set_pool`, `pool_idents`, `old_backup` in `server/tests/helpers.py`.

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DB_PATH` | `server/app.db` | Path to SQLite database file |
| `SESSION_SECRET` | *(none)* | Flask session signing key — **required**: `create_app()` raises `RuntimeError` (so gunicorn won't boot) if it is unset or equals the public dev default. Only the local dev entrypoint (`python -m server.app`, `create_app(dev=True)`) may omit it: it uses a random per-process secret, so sessions reset on restart |
| `TRUSTED_PROXY_HOPS` | `0` | Number of reverse proxies in front of the app; that many hops of `X-Forwarded-For`/`-Proto` are trusted (Werkzeug `ProxyFix`) so the sign-in rate limit is per real client. The Dockerfile sets `2` for Railway (two proxies: its sign-in log showed `x_forwarded_for=<client>, <proxy>`; with `1` the limit would have counted a Railway proxy instead of the person). Leave `0` with no proxy, or the header could be spoofed to dodge the limit |
| `FLASK_DEBUG` | `0` | Set to `1` to enable Werkzeug debugger (dev only) |
| `RATELIMIT_STORAGE_URI` | `memory://` | Flask-Limiter storage; set to `redis://...` for multi-instance |
| `PORT` | `5000` | HTTP port gunicorn binds to in the Docker image (Railway sets it) |
| `LEGACY_DB` | *(unset)* | Set to `move-aside` once, when deploying the new schema over the old production database: an old-style `DB_PATH` file is **renamed** to `<DB_PATH>.legacy-<UTC time>` (with its `-wal`/`-shm`; never deleted) and a fresh database is created. Harmless if left set (it only acts on an old-style file); any other value is ignored and the old file is refused |
| `PUBLIC_URL` | *(unset)* | Site address (e.g. `https://ratings.example.org`). Used by `tools/print_db.py --invite` to print full links and **required for emailing links** (links in emails are built from it). The admin panel's copy-and-paste links use the browser's address |
| `RESEND_API_KEY` | *(unset)* | Resend API key (a secret: environment only, never the database). With `EMAIL_FROM` it turns on emailed one-time links |
| `EMAIL_FROM` | *(unset)* | Sender, e.g. `IA Film Rater <login@example.org>`, on a domain verified in Resend. A key without a valid `EMAIL_FROM` leaves email off (warning in the log) |
| `BACKGROUND_WORKERS` | `1` | `0` turns off background threads (the emailed-backup timer); tests set it |
| `BACKUP_CHECK_SECONDS` | `300` | How often the timer looks for emailed backups that are due (minimum 5) |
| `EMAIL_MIN_INTERVAL` | `0.6` | Seconds to pause between two automatic emails (films ready, ...) so many of them stay under Resend's requests-per-second limit |
| `LOG_LEVEL` | `INFO` | Server log level (`server/logging_config.py`) |
| `FLASK_RUN_HOST` / `FLASK_RUN_PORT` | `127.0.0.1` / `5000` | Defaults for `--host` / `--port` when running `python -m server.app`. Local only by default; `--debug` is refused on a non-local host (the Werkzeug debugger runs arbitrary code) |
| `VITE_LOG_LEVEL` | `info` | Client console log level (`client/src/logger.ts`) |

`Settings` in `server/config.py` reads env vars via `default_factory`, i.e. each time `load_settings()` / `Settings()` is called. Don't go back to plain `= os.environ.get(...)` defaults: those are frozen at import time and break per-test DBs.

## Running locally

### Server
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r server/requirements.txt
make dev          # or: PYTHONPATH=. python -m server.app
                  # binds 127.0.0.1 only; no SESSION_SECRET needed locally (random per run)
```

### Client (dev, with proxy to Flask)
```bash
cd client
npm install
npm run dev
```

`client/vite.config.js` proxies `/api` to the `API_URL` environment variable (a base URL such as `http://127.0.0.1:5002` or `https://host`; also readable from `client/.env.local`), default `http://127.0.0.1:5001`. Flask defaults to 5000 but falls back to the next free port (on macOS, 5000 is usually taken by AirPlay, so it lands on 5001). `.claude/launch.json` also starts Flask on 5001.

### Client (production build, served by Flask)
```bash
python -m server.app --with-client
```

## Testing

```bash
pip install -r server/requirements-dev.txt
make test         # or: PYTHONPATH=. pytest -q
```

There is no password login, so tests create users with `server/tests/helpers.py` (`make_user(app, email, roles)` returns a logged-in test client and the user id, with main-contest roles; `seed_film`, `assign`; for watch parties `make_party`, `add_member`, `set_pool`, `pool_idents`, `old_backup`).

Each test gets its own temp DB (`tmp_path/test.db`); `server/tests/test_isolation.py` guards this.

## Deployment

### Hosting: Railway

Deploys come from **GitHub Actions**: a push to `main` runs the tests and the client build, and **only if both pass** the `deploy` job uploads the code to Railway with the Railway CLI (`railway up --ci --service ia-ratings --message "<short sha> <commit subject>"`; the message is what names the deployment in Railway, otherwise it just says "railway up"; the commit message reaches the script through an environment variable, never pasted into it) using the repository secret `RAILWAY_TOKEN`, a Railway **project token** for the production environment. Railway builds the Dockerfile and its own health check (`railway.toml`) decides whether the new deployment replaces the running one. The repository is `internetarchivecanada/ia-ratings` (moved from `dan-claude/ia-ratings` on 2026-12-20; GitHub redirects the old name).

**Why not Railway's GitHub integration.** Until 2026-12-20 the service built from the repository through Railway's GitHub app. After the move to the organization, Railway's repository picker never offered the organization's repository to the project owner's login (the app was installed on the organization by another account), so the service could no longer be pointed at it. The Actions deploy doesn't depend on that, doesn't need the Railway GitHub app installed on the organization, and makes a failing test run block the deploy. **The Railway service should have no GitHub source connected**, or a push could deploy twice (Settings → Source → Disconnect, once the first Actions deploy has worked).

- **Project:** `ia-ratings` on [railway.com](https://railway.com) (Railway account signed in with GitHub as `dan-claude`; set up fresh 2026-11). Only that account can manage it; to give someone else access, add them as a member of the Railway project (it may need a team workspace) or move it to a workspace owned by the organization
- **Production URL:** <https://ia-ratings.org>
- **Builder:** Dockerfile (multi-stage — Node builds client, Python runs server)
- **Volume:** mounted at `/data`; `DB_PATH=/data/app.db` points the app at it. Without the volume the DB is wiped on every deploy.
- **Config file:** `railway.toml` — Dockerfile builder, healthcheck at `/api/health`, restart on failure

Railway service variables:
- `SESSION_SECRET` — **required**; a missing one now stops the app booting (deploy fails its health check and Railway keeps the previous deployment). Random secret: `python3 -c "import secrets; print(secrets.token_hex(32))"`, keep private
- `TRUSTED_PROXY_HOPS` — set to `2` by the Dockerfile; don't override
- `RESEND_API_KEY`, `EMAIL_FROM` — optional, for emailed sign-in links (see **Emailed one-time links**); `PUBLIC_URL` must be set too. Use a Resend key restricted to sending
- `LEGACY_DB` — one-time, only for the move to the new app; see **Resetting production for the new schema** below. Remove it afterwards.
- `DB_PATH` — `/data/app.db`
- `PORT` is provided by Railway; don't set it

**Setting up or replacing the deploy token** (the `deploy` job fails with a clear message if it is missing): in Railway open the project → **Settings → Tokens**, create a token for the `production` environment, and add it to the repository as the Actions secret `RAILWAY_TOKEN` (GitHub → Settings → Secrets and variables → Actions). Only someone with admin on the repository can do that. A leaked token can deploy to production, so create a new one and delete the old one if in doubt. The workflow pins the CLI version (`@railway/cli@5.77.1`); update it deliberately.

**What the Actions deploy does not do:** `railway up --ci` exits when the *build* finishes; it doesn't wait for the health check. A deployment that builds but fails its health check leaves the previous one running, visible in the Railway dashboard (Deployments), not as a red job in GitHub.

### CI: GitHub Actions (`.github/workflows/ci.yml`)

On every push to `main` and on pull requests:

1. **test** — installs Python deps, runs `make test`
2. **build-client** — runs `npm ci && npm run build` in `client/`
3. **deploy** — **only on a push to `main` in `internetarchivecanada/ia-ratings`, and only after 1 and 2 passed**: installs the Railway CLI and runs `railway up` (see **Hosting: Railway**). One deploy at a time (`concurrency`, never cancelled half-way). Pull requests never deploy.

The workflow has `permissions: contents: read`, and each `uses:` is pinned to a full commit SHA (the comment names the tag); the actions are on their Node 24 releases (`checkout` v6, `setup-node` v6, `setup-python` v6), because GitHub warns when an action still runs on Node 20 (that is separate from the Node version the client is built with: Node 26, the current LTS, set by `node-version` in the workflow and `FROM node:26-slim` in the Dockerfile; keep the two in step, and Vite needs Node 20.19+ or 22.12+). To update an action, look up the new tag's commit (`git ls-remote https://github.com/actions/checkout 'refs/tags/v4*'`).

### Dockerfile

Multi-stage build to avoid Python version conflicts:

1. `node:26-slim` stage — builds the React client (`npm run build`)
2. `python:3.12-slim` stage — installs Python deps, copies server code and built client `dist/`

**The container runs as an unprivileged user (`app`, uid 10001).** It has to *start* as root so `docker-entrypoint.sh` can `chown` the Railway volume (mounted at `/data`, `DB_PATH=/data/app.db`) and then drop privileges with `setpriv`; if chown or setpriv isn't possible it logs a warning and keeps running as root rather than failing the deploy. Don't add `USER app` to the Dockerfile (the chown would stop working) or set `RAILWAY_RUN_UID`. The client is built with `npm ci` from the committed lockfile.

`tools/` is copied into the image so `print_db.py` can be run in production via `railway ssh` (they pick up `DB_PATH=/data/app.db` from the service variables).

Production runs under **gunicorn** (pinned in `server/requirements.txt`), not Flask's dev server:

```
gunicorn --workers 1 --threads 8 --timeout 120 --bind 0.0.0.0:${PORT:-5000} "server.app:create_app()"
```

- **Keep `--workers 1`.** SQLite writes and the Flask-Limiter `memory://` store assume a single process; more workers would give each its own rate-limit counters and more lock contention. Scale with `--threads`.
- **`--timeout 120`**: a worker that stops responding for 2 minutes is restarted. The title lookup after an import runs in a background thread, so no request needs longer.
- `python -m server.app` (with its port-fallback and `--with-client` conveniences) is for local development only. Under gunicorn, settings come from env vars only.

### Resetting production for the new schema (one time; already done)

> **Already done for production:** its database was already new-style, so this is kept only for setting up a **fresh instance** or if an old-style database ever turns up. **Every push to `main` deploys to the live app and upgrades the live database in place at startup**, so a schema change (a step in `_MIGRATIONS`) runs against real data: try it on a copy of a real database first.

The new app refuses an old-style database (`LegacyDatabaseError`), and Railway then keeps the previous deployment running. To switch over **without deleting anything**:

1. In the old app's admin panel, download a **Backup** (JSON) while the old version still runs, and keep it safe (it contains old user data).
2. In Railway, set the service variable `LEGACY_DB=move-aside` and `PUBLIC_URL=https://<the site>`.
3. Deploy `main` (after the owner agrees to merge `major-changes`). On first start the app renames `/data/app.db` (+ `-wal`, `-shm`) to `/data/app.db.legacy-<time>` and creates a fresh database. The old data stays on the volume; delete the `.legacy-*` files later with `railway ssh` when it is certain they are not needed (they take volume space).
4. Create the first admin: `railway ssh`, then `setpriv --reuid=app --regid=app --init-groups python tools/print_db.py --invite NAME@example.com --admin` (run as `app`, see below). It prints the sign-in link; open it and press **Sign in**.
5. Remove the `LEGACY_DB` variable (optional; it does nothing once the database is new). Then import the spreadsheet (Admin → Films), invite reviewers and judges (Users tab), and press **Distribute films** (Reviews tab).

### Reading the logs (Railway)

The app writes plain log lines to stdout, which Railway shows under **the service → Deployments → the latest deployment → View logs** (or `railway logs` with the CLI). Set the service variable `LOG_LEVEL=DEBUG` for more detail (default `INFO`). Useful lines to search for (people are identified by user id, never by address; links, keys and passwords are never logged):

| Search for | Meaning |
|------------|---------|
| `notification.queued` | An automatic email was queued: `kind`, `mode`, how many, and the size of the audience |
| `notification.sent` | One went out (`kind`, `user_id`) |
| `notification.failed` | One did not, with the **reason** (the same text the admin sees on the page): Resend's refusal, email not set up, ... |
| `notification.crashed` | A bug while writing or sending one (with the traceback); the page says "Unexpected error" |
| `mail.failed` | Resend itself refused or couldn't be reached (HTTP status and its message) |
| `backup.email.sent` / `backup.email.failed` | An emailed backup, with the reason for a failure |
| `signin.attempt`, `admin.*`, `request.end` | Sign-in attempts, admin actions, and every request with its status |

A failure always appears on the admin page (Progress or Rankings and pool, the People page's Emails column, the Overview's Needs attention) **and** as a `WARNING` line here.

### Redeploy and production shell

Push to `main` → CI → deploy. To redeploy without a code change, re-run the latest **CI** workflow on `main` (GitHub → Actions → the run → **Re-run all jobs**) or use **Redeploy** on the latest deployment in the Railway dashboard.

For one-off production DB work (e.g. creating the first admin), use the Railway CLI's SSH and the bundled tools:

```bash
brew install railway               # or: npm install -g @railway/cli
railway login && railway link      # pick the ia-ratings project and the web service
railway ssh
# inside the container (cwd /app, DB_PATH already set):
python tools/print_db.py --table users
python tools/print_db.py --make-admin NAME@example.com
```

The `railway ssh` shell is root, but the server runs as `app`. Run anything that **writes** the database as `app` too, or SQLite's `-wal`/`-shm` files end up root-owned and the server can't write until the next restart re-chowns them:

```bash
setpriv --reuid=app --regid=app --init-groups python tools/print_db.py --make-admin NAME@example.com
```

## Database

**One clean baseline schema plus migration steps** (`server/db.py`, `SCHEMA_VERSION = 10`). `_SCHEMA` is **version 1 and must never change** (production databases were created from it); every later change is a step in `_MIGRATIONS` (`2` adds `email_login_tokens`; `4` adds `notifications`; `5` adds `admin_backup_settings`; `6` adds `notifications.payload`; `7` adds `settings`; `8` adds `films.added_by_hand`; `9` adds `films.duration_seconds`; `10` is watch parties (below); `3` gives assignments and ratings a round: both tables are **rebuilt**, because SQLite can't change a key in place — foreign keys are switched off around migrations and checked afterwards, and the upgrade is aborted only if it would *add* broken references), applied in order to a database at the previous version (a new file gets the baseline and then all steps; an existing v1 file is upgraded in place at startup, data untouched). The old migrations v1–v9 were deleted. A new database file gets the schema at startup. An **old-style database is refused**: `Database()` raises `LegacyDatabaseError` (the app won't boot; `python -m server.app` prints the message) when the file has `criteria` / `film_notes` / `app_settings`, no `schema_migrations`, a schema version outside 1..`SCHEMA_VERSION` (older ones are upgraded; a newer one was written by newer code and is refused), or an old `users` layout. The message says to delete the file (and `-wal` / `-shm`). To change the schema later, bump `SCHEMA_VERSION` and add the step to `_MIGRATIONS`.

Tables:

| Table | Holds |
|-------|-------|
| `schema_migrations` | `version` rows (1 to 10) |
| `parties` | (schema v10) The main contest (id 1, "Main contest", `member_cap` NULL) and every watch party: `name` (unique), `event_date` (a label), `status` `open`/`closed`, `member_cap`, `created_at`, `closed_at` |
| `memberships` | (v10) `(party_id, user_id, role)` with `role` `host`/`reviewer`/`judge`; replaces `users.is_reviewer` / `is_judge` |
| `finalists` | (v10) `(party_id, film_id, added_by_hand)`; replaces `films.in_judges_pool` / `added_by_hand` |
| `films.duration_seconds` | (schema v9, a column of `films`) the film's running time in seconds, or NULL when not known; looked up from archive.org (`InternetArchiveService.fetch_length`: the longest video file's `length`, else the item's `runtime`) |
| `settings` | Site-wide settings the admin can change (schema v7): `(party_id, key)` / `value` (JSON text), per place. `finalist_count` (default 20), `watch_time_enabled` (default true), `reviews_per_film` (default 2) and `judging_enabled` (default true), plus the internal `reviews_needed`; a missing row means the default (`server/services/settings_service.py`). Travels in backups (`_RESTORE_ORDER`) |
| `users` | `email` (unique, lower-case), nullable `password_hash` (unused), `is_admin` (the site admin), `last_party_id` (v10: the place they used last), `created_at` |
| `login_links` | Magic links: `token_hash` (SHA-256 only), `user_id`, `created_at`, `expires_at`, `revoked_at`; a partial unique index allows one non-revoked link per user |
| `user_sessions` | Server-side login sessions (SHA-256 of the id) |
| `email_login_tokens` | One-time links sent by email (schema v2): `token_hash` (SHA-256 only), `user_id`, `created_at`, `expires_at`, `used_at` |
| `admin_backup_settings` | Each admin's emailed-backup settings (schema v5): `enabled`, `frequency`, the derived key (`key_hex`, `key_salt`, `key_iterations`; never the password), `next_due_at`, and the last result. Internal |
| `notifications` | The automatic emails (schema v4): `party_id` (v10), `kind`, `user_id`, `status` `waiting`/`sent`/`failed`, `error`, `created_at`, `sent_at`, `payload` (v6, per-person JSON for the `restored` kind only); unique on `(party_id, kind, user_id)`. Internal |
| `films` | `ia_identifier` (unique), `title`, `creator`, `description`, `public_domain_works`, `ai_disclosure`, `duration_seconds` (v9), `updated_at` (one shared set; the finalist flags are in `finalists`) |
| `assignments` | Primary key `(party_id, user_id, film_id, round)` (v3: one copy per round; v10: per place); `round` `reviewers`/`judges` (CHECK); `status` `assigned`/`seen`/`rated` (CHECK), `assigned_at`, `seen_at`, `rated_at` |
| `ratings` | One row per `(party_id, user_id, film_id, round)` (v3, v10), created on submit; `round` `reviewers`/`judges`, `comment` (CHECK ≤ 1000 chars), `created_at`, `updated_at` (v3; equal to `created_at` until a later save replaces the rating) |
| `rating_scores` | `(rating_id, category)` → `score` (CHECK 1–10); `category` is a key from `server/categories.py` |

There are **no seed rows**, no collections and no criteria table. When adding a table, add it to `_RESTORE_ORDER` in `routes/admin.py` (and to `_DEPENDENT_TABLES` if it points at users/films) so backups restore it, unless it is internal like `user_sessions`/`login_links`/`email_login_tokens`/`notifications`/`admin_backup_settings` (then add it to `HIDDEN_TABLES` in `services/backup_service.py`, and have restore delete it if it points at users). `schema_migrations` is not restored (the version belongs to the running code). Backups use `BACKUP_FORMAT_VERSION = 2` and restore accepts a backup from any schema version 1..`SCHEMA_VERSION` (a backup older than v3 has no `round` on ratings: restore fills it in from each rating's assignment, as the migration does); a format 1 file (from the old app) gets a plain-language 400 saying it can't be restored.

Films come **only** from the admin's CSV import (`server/services/import_service.py`; admin → Films); there is no archive.org sync and no collection setting. The importer accepts **only** `archive.org/details|embed|download/<id>` links (exact host `archive.org`/`www.archive.org`); rows without one are skipped and reported; a film is identified by its identifier alone. The column mapping (by column *index*; `MAPPING_FIELDS` in the importer) covers link, title, creator, description, public-domain works, AI disclosure and an optional **eligible** column: with it mapped only explicit "yes" rows are imported (no / blank / unclear are skipped and reported, ineligible rows are never loaded); an import never deletes films, so a loaded film whose row now says no stays and is flagged as `ineligible_in_database`. Re-importing uses the usual skip/update choice (blank cells never erase stored data). Missing titles can be looked up from archive.org by a background job (`JobService.start_job("titles", …)`, status at `GET /api/admin/jobs/status`); one background job runs at a time, and `import`/`empty` return 409 while one runs. Film data is **never loaded automatically** (not at startup): with zero films, `GET /api/films/next` answers 404 `code: "no_films"`. The job status is in-process memory, which is why production keeps `--workers 1`.

## Key API endpoints

Full request/response shapes are in `API_CLIENT_SERVER.md`.

**Places.** The routes below that belong to one place (`films/next`, `films/<id>`, `films/<id>/ratings`, `me/films`, `me/results`, `me/results.csv`, and under `admin/`: `progress`, `distribute`, `distribute/reset`, `assignments`, `rankings`, `judges-pool*`, `results/*`, `ratings.csv`, `notifications*`, `settings`) are written once and served **twice**: the addresses shown are the **main contest's**, and `/api/parties/<id>/<same path without /api>` is watch party `<id>` (`/api/parties/3/films/next`, `/api/parties/3/admin/progress`). Their access is *member* (rating routes) or *host* (the `admin/` ones: a place's host or a site admin; the main contest's only a site admin). Everything else is site-wide.

### Watch parties
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/parties` | **Site admin.** Every place with its hosts, people, films handed out and ratings |
| POST | `/api/parties` | **Site admin.** Create a party `{"name", "event_date"?, "host_email"?, "member_cap"?, "judging_enabled"?}`; creates the host's account, **emails nothing**; 400 / 409 `name_taken` |
| GET | `/api/parties/<id>` | A member / site admin: the party and the caller's roles there (404 for anyone else) |
| PATCH | `/api/parties/<id>` | **Site admin.** Rename, change the date label or the cap; 409 `cap_below_members` / `main_contest` |
| POST | `/api/parties/<id>/close`, `/reopen` | **Site admin.** Make it read-only and back (every write answers 409 `party_closed`) |
| DELETE | `/api/parties/<id>` | **Site admin, destructive.** `{"confirm": "<the party's name>"}`; removes the party's rows, keeps accounts |
| GET | `/api/parties/<id>/members` | **Host.** This party's people, their roles here, the emailed-link state and the party's automatic emails to them |
| POST | `/api/parties/<id>/members` | **Host.** Add by email `{"email", "roles", "send_email"?}`; same answer whether or not the account existed; 409 `party_full` |
| PUT / DELETE | `/api/parties/<id>/members/<user_id>` | **Host.** Set a member's roles exactly / take them out (ratings stay); 409 `last_host` |
| POST | `/api/parties/<id>/members/<user_id>/email-link` | **Host.** Email a member a one-time link (never a reusable one); 404 for someone outside the party; 429 / 502 as for the admin's button |
| PUT | `/api/me/place` | Remember the place they are using (`{"party_id"}`); they land there after signing in |

### Public
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/health` | Health check (used by Railway) |
| POST | `/api/auth/signin` | Sign in with a magic link's secret `{"token"}` (rate-limited; 401 if invalid, cancelled or expired) |
| GET | `/api/auth/options` | Whether the signed-out page should offer the "email me a link" form (`{"email_link": bool}`) |
| POST | `/api/auth/request-link` | Email a one-time link to an invited person's address `{"email"}`; always 202 with the same message whether or not the address exists (5/min, 20/hour per client; 409 if email isn't set up) |
| POST | `/api/auth/logout` | Logout |

### Logged-in users
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/me` | Current user info and **main contest** roles, plus `places` (every place they hold a role in, or all of them for a site admin) and `last_party_id` |
| GET | `/api/categories` | The three fixed rating categories |
| GET | `/api/films/next` | The person's next assigned film (opened-but-unfinished first, else random); 404 with `code` `no_role`/`no_films`/`no_assignments`/`all_rated`/`reviewing_closed` |
| GET | `/api/me/results` (+ `.csv`) | **Reviewers and judges** (403 otherwise): the caller's own ranked films, one block per round (`rounds: [{round, label, assigned, rated, complete, locked, films}]`); `my_ratings.csv` export with a `round` column (`?round=` for one) |
| GET | `/api/me/films` | The caller's assigned films with status (`assigned`/`seen`/`rated`), alphabetical, plus `watch_time` (`{enabled, seconds_left, unknown_films}`: the running time of the films not yet rated, from `films.duration_seconds`; `{enabled: false}` when the admin switched it off); 403 without the reviewer/judge role; doesn't mark anything seen |
| GET | `/api/films/<id>` | One of the person's own films by IA identifier; `?round=reviewers\|judges` picks the copy (default: reviewing if they have it, else judging) |
| POST | `/api/films/<id>/ratings` | Save scores and comment (`{"scores": {"aesthetic": int, "sound": int, "appeal": int}, "comment": str, "round"?: "reviewers"|"judges"}`): creates the rating or replaces the existing one (`saved`: `created`/`updated`/`unchanged`); 409 `reviewing_closed` for a reviewing copy once the judges' pool exists |

### Admin only (`is_admin=1` required)
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/admin/jobs/status` | Background job progress (title lookup): `state` idle/running/done/error, `done`/`total`, `film_count` |
| POST | `/api/admin/import/preview` | Read a CSV (`{"csv_text"}`): headers, row count, sample rows, suggested column mapping. Saves nothing |
| POST | `/api/admin/import` | Import films from a CSV with a column `mapping`; `dry_run` reports only; real import needs `on_existing` `"skip"`/`"update"`; optional `lookup_titles`; only archive.org item links are imported |
| GET | `/api/admin/progress` | Overall counter (fully reviewed / still needing reviews), per-person assigned/seen/rated counts, per-film assignees with status |
| POST | `/api/admin/distribute` | Give every film to the place's number of different reviewers at random (even load; 2 in the main contest, a party's `reviews_per_film` or *everyone*); once only: 409 `already_distributed` / `no_films` / `too_few_reviewers`. Sends nothing: the "films are ready" emails are their own button (`POST /api/admin/notifications/reviewers_ready/send`) |
| POST | `/api/admin/distribute/reset` | **Destructive.** Delete all assignments, ratings and scores and clear the judges' pool; body `{"confirm": "RESET"}` |
| POST | `/api/admin/assignments` | Hand one film to a reviewer or judge `{"user_id", "identifier"}` |
| DELETE | `/api/admin/assignments/<user_id>/<identifier>` | Take an unrated film off a person's list (409 if rated); `?round=` is required (400) if they hold it in both rounds |
| GET | `/api/admin/results/films` (+ `.csv`) | The films table: reviewers' average per category and in total; `q`, `sort`, `dir`; the CSV follows the same filter and order |
| GET | `/api/admin/results/ratings` (+ `.csv`) | Every rating, filtered (`person`, `round`, `q`, `has_comment`), sorted (`sort`, `dir`) and paged (`limit` ≤ 200, `offset`); `people` for the filter; the CSV has every match |
| GET | `/api/admin/rankings` | Every film with its reviewers' average (exact `total`/`reviews`, display `average`), rank and all details; `.csv` variant `rankings.csv` |
| GET | `/api/admin/judges-pool/preview?count=N` | Ranked top N for the judges' pool with the tie check; 409 `reviews_missing` (lists films missing reviews) until every film has both reviews |
| POST | `/api/admin/judges-pool` | Confirm the finalists `{"count", "add"?, "remove"?}` (top `count` films, less `remove`, plus `add` by hand): sets `in_judges_pool` (and `added_by_hand`), **closes the reviewing round**, gives the films to no judge and sends nothing; 400 for a bad `add`/`remove`; 409 `tie_at_cutoff` / `pool_already_set` / `reviews_missing` |
| PATCH | `/api/admin/judges-pool` | Add films by hand to / remove films from the confirmed finalists `{"add"?, "remove"?}`; only until the judges have been given them (409 `finalists_given`); 409 `no_pool` |
| GET/DELETE | `/api/admin/judges-pool` | Pool + judges' progress / clear it (409 `judges_have_rated`) |
| GET | `/api/admin/judges-pool/results` (+ `.csv`) | The pool ranked by the judges' own average (submitted **judging-round** ratings of judge-role users on pool films) with the reviewers' average beside it; 409 `no_pool` |
| POST | `/api/admin/judges-pool/assign` | Give every finalist to every judge (idempotent; run again for judges added later); sends nothing; 409 `no_pool` |
| POST | `/api/admin/db/empty` | **Destructive.** Delete all films, assignments, ratings and finalists **in every place** (keeps users and their roles); body `{"confirm": "EMPTY"}`; 409 while a job runs |
| GET | `/api/admin/ratings.csv` | Export all submitted ratings (scores, total, comment) |
| GET | `/api/admin/db/tables` | Table row counts |
| GET | `/api/admin/db/schema` | CREATE TABLE statements |
| GET | `/api/admin/db/<table>` | Dump table rows (`order_by`, `limit`, `offset` params) |
| GET | `/api/admin/db/backup` | Download full DB as versioned JSON |
| GET/PUT | `/api/admin/backup-email` | The calling admin's emailed-backup settings (never the password or key); `PUT {enabled, frequency, password}` each optional; 400 bad value, 409 `no_password` |
| POST | `/api/admin/backup-email/send` | Email the caller an encrypted backup now (attachment); 409 `no_password` / `email_not_configured`, 502 Resend refused |
| POST | `/api/admin/db/restore` | Restore DB from a backup JSON |
| GET | `/api/admin/users` | Users with roles and sign-in link state (none / active / expired) |
| POST | `/api/admin/users` | Add a person `{"email", "roles"}` → 201; **nothing is sent by default**. Opt-ins: `"show_link": true` (+ `expires_at`) returns a reusable link once; `"send_email": true` emails a one-time link (201 with `email: {sent, ...}`) |
| GET | `/api/admin/notifications` | The automatic emails: per kind, waiting / sent / failed counts and each person's status with Resend's reason; `configured` |
| POST | `/api/admin/notifications/<kind>/send` | Send or resend automatic emails `{"only": "unsent"\|"failed"\|"all", "user_ids"?}` (queued, sent in the background); 409 if email isn't set up |
| POST | `/api/admin/users/<id>/email-link` | Email the person a fresh one-time link (7 days, works once); 409 not set up, 429 too soon, 502 not sent |
| GET | `/api/admin/email` | Is emailing set up (`configured`, `from`, `missing`); never the key |
| POST | `/api/admin/email/test` | Send a test message to the admin's own address |
| POST | `/api/admin/users/<id>/login-link` | New link (cancels the old one, ends the person's logins) |
| PUT | `/api/admin/users/<id>/login-link` | Change the active link's expiry `{"expires_at"}` |
| DELETE | `/api/admin/users/<id>/login-link` | Cancel the link and end their logins |
| PUT | `/api/admin/users/<id>/roles` | Set a user's roles exactly (`{"roles": ["admin","reviewer","judge"]}`) |
| POST | `/api/admin/films/lengths` | Look up the running time of every film that has none, in the background (status on `/api/admin/jobs/status`, `kind: lengths`; 409 while a job runs) |
| GET/PUT | `/api/admin/settings` | The place's settings (`watch_time_enabled` true/false; `finalist_count`, 1 to 1000, default 20: the preview's default count and where the cut-off line is drawn on the Results films table; `reviews_per_film`, a number 1 to 100 or `"everyone"`; `judging_enabled`); 400 for an unknown setting or bad value, or a change to the main contest's fixed `reviews_per_film` / `judging_enabled`; a party's judging can't be switched off once it has finalists (409 `finalists_exist`) |

## Admin tools

`tools/print_db.py` — local CLI for inspecting/modifying the SQLite DB directly:

```bash
python tools/print_db.py --table users
python tools/print_db.py --table films --limit 10 --order-by "id DESC"
python tools/print_db.py --make-admin user@example.com   # the user must already exist
```

`--invite EMAIL [--admin] [--roles a,b] [--days N]` — create a user / re-issue their magic link and print it (the way to create the first admin; see Auth and roles).

`tools/rehearse_migration.py BACKUP.json` — rehearses the schema 9 → 10 migration on a copy of real data: builds a schema-9 file from a schema-9 backup (download one from the live admin page first), upgrades it with the current code, and compares every table, rating, assignment, finalist, role, setting and id counter before and after (exit 1 and a list of differences if anything changed). It never touches a real database; the backup holds personal data, keep it private. It was run before the schema 10 deploy; reuse it as a pattern for the next schema step.

`tools/demo_parties.py` — fills a **new** database (`DB_PATH=...`) with a demo main contest and two watch parties and prints a sign-in link per person; it refuses a database that already has people.


> Note: `railway run` executes locally with Railway env vars injected but **cannot** access the Railway volume (`/data/app.db`). Use the admin UI/API, or `railway ssh` + `tools/print_db.py` (see Deployment) for the production database.

## Documentation files

| File | Purpose |
|------|---------|
| `README.md` | Human-facing overview, local setup, config |
| `API_CLIENT_SERVER.md` | Binding API contract — update with any route change |
| `CHANGELOG.md` | Version history |
