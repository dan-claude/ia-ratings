# Client–Server API Contract (Binding)

This document defines the **binding API contract** between the client (React/Vite)
and the server (Flask). A change is invalid if the implementation diverges from
this contract without updating this file.

Last verified against the code: 2026-12-23 (every route in `server/routes/`, up to and including honorable mentions;
database schema version 12).

## Conventions (Binding)

- All endpoints are rooted at `/api`. Every other path serves the built React app
  (`client/dist`), falling back to `index.html` for client-side routes (`/signin` has its own explicit route, because
  the static route at `/` answers 404 for unknown paths).
- Authentication uses a **session cookie**; the client sends
  `fetch(url, { credentials: "include" })`.
- All JSON is UTF-8.
- Error responses are JSON `{ "error": "message" }` with an appropriate HTTP status.
- Unhandled server errors return 500
  `{ "ok": false, "error": "Internal Server Error", "request_id": "<id>" }`.
- Every response carries an `X-Request-Id` header matching the server log line.
- Every response carries the browser security headers (a minimal `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, and HSTS outside local dev). They don't change any request or response.
- Request bodies are limited to **1 MB** (admin CSV import 16 MB, backup restore
  64 MB). Larger ones get 413 `{ "error": "Request body is too large" }`.
- Film text fields (`description`, `publicDomainWorks`, `aiDisclosure`, `creator`)
  are **plain text** (or `null`). The client MUST NOT render them as HTML. It may
  turn bare URLs into links.

Auth requirement legend: **public**, **user** (any logged-in user; otherwise
401 `{ "error": "Not logged in" }`), **admin** (`users.is_admin = 1`, the *site admin*; 401 if not
logged in, 403 `{ "error": "Forbidden" }` if not an admin). Routes that belong to one place (the main contest or a
watch party, see *Places* below) are **member** or **host** instead of user / admin.

**Names.** What people read calls the films that go on to the judges **finalists** and the judges' round **Judging**. The API keeps its older names: the judges' pool is `/api/admin/judges-pool`, a film's flag is `in_judges_pool`, the round is `judges`. Status words people read are *not opened* / *opened* / *rated* for the stored (and API) values `assigned` / `seen` / `rated`.

**Roles.** In the main contest a user holds any combination of `admin` (the *site admin*), `reviewer` and `judge`
(independent). Only reviewers and judges rate films; an admin alone does
not. A user with no role sees no films. In a watch party a person holds any combination of `host`, `reviewer` and
`judge` (independent, in that party only). `/api/me`'s `roles`, `is_reviewer` and `is_judge` describe the **main
contest** only (as they always did); `places` lists the rest.

**Sessions.** A login lasts 8 hours and is recorded on the server: a request is
logged in only while that record exists, so `POST /api/auth/logout` invalidates
the session even if the cookie was copied, and a successful
`POST /api/admin/db/restore` ends every session except the restoring admin's own
(kept only if their account, same id and email, is still present afterwards).

---

## Places: the main contest and watch parties

The app has one **main contest** (party 1) and any number of **watch parties**. Each place has its own people, films
handed out, ratings, finalists, settings and automatic emails; the films are one shared set. A person may belong to
several places and holds separate roles in each; the same film is rated once per place and the ratings are never
combined.

**Addresses.** Everything that belongs to one place is served twice, by the same handlers: `/api/<path>` is the **main
contest** (every address in this document that doesn't say otherwise), and `/api/parties/<id>/<path>` is watch party
`<id>`. So `GET /api/films/next` is the main contest's and `GET /api/parties/3/films/next` is party 3's;
`GET /api/admin/progress` and `GET /api/parties/3/admin/progress`. `/api/parties/1/...` is the main contest too. The
routes that belong to one place are: `films/next`, `films/<identifier>`, `films/<identifier>/ratings`, `me/films`,
`me/results`, `me/results.csv`, and under `admin/`: `progress`, `distribute`, `distribute/reset`, `assignments`,
`rankings(.csv)`, `judges-pool` (all), `results/*`, `ratings.csv`, `notifications` (+ `/<kind>/send`) and `settings`.
Everything else (`/api/me`, `/api/categories`, the film import, accounts and sign-in links, the database, backups, email
setup) is site-wide and has no party version.

**Who may call what** (every `/api/` route has exactly one class; a test fails if one doesn't):

| class | who |
|-------|-----|
| public | anyone |
| user | any signed-in person |
| member | someone who belongs to the place (any role) or a site admin; in the main contest any signed-in person (the rating service answers "no role" as it always did) |
| host | the place's host, or a site admin (who acts as host in every place); in the main contest only a site admin, because it has no hosts |
| admin | a site admin only |

A person who doesn't belong to a watch party gets **404 `{ "error": "Not found" }`** for everything under its address
(so they can't tell which parties exist); a member who isn't its host gets 403 on host routes. A **closed** party refuses
every change with **409 `{ "code": "party_closed" }`** (it can still be read and downloaded, and opening a film marks
nothing seen), including from a site admin, until it is reopened. A host never gets a reusable sign-in link or ends
anyone's sessions (those routes are admin only) and never sees the main contest or another party.

**Judging on or off.** A watch party can have the judging round switched off (`judging_enabled`, a setting). Then every
`judges-pool` route answers **409 `judging_off`**, `results/films` has `judging_enabled: false` and `finalist_count: null`, the
judges' emails are never queued (`POST .../notifications/judges_ready|judges_done/send` is a 400) and
`GET .../admin/notifications` leaves those kinds out. The main contest always has judging on.

### PUT /api/me/place — user
`{ "party_id": 3 }`: remember the place the person is using now; they land there after signing in. 404 for a place they
can't be in, 400 if `party_id` isn't a number.

### GET /api/parties — admin
The response also has `defaults`: what the Create form starts with, `{ "film_scope": "finalists" | "all", "main_has_finalists": true,
"member_cap": 100, "judging_enabled": false }` (the site Defaults; the films default to the main contest's finalists once it
has chosen them, with no judging round of its own).
```json
{ "parties": [ { "id": 1, "name": "Main contest", "is_main": true, "status": "open", "event_date": null, "member_cap": null,
                 "hosts": [], "people": 12, "assignments": 40, "ratings": 40 },
               { "id": 2, "name": "Friday watch party", "is_main": false, "status": "open", "event_date": "2027-01-15",
                 "member_cap": 100, "hosts": ["host@example.org"], "people": 6, "assignments": 12, "ratings": 5 } ] }
```

### POST /api/parties — admin
`{ "name", "event_date"?, "host_email"?, "member_cap"?, "judging_enabled"?, "film_scope"? }` → 201
`{ "ok": true, "party": {…as above}, "host_user_id": 7 | null }`. The name is 1 to 80 characters, unique ignoring case, and
can't be "Main contest"; `event_date` is a label of up to 40 characters; `member_cap` is 1 to 1000 (default 100);
`film_scope` is `"all"` or `"finalists"` (only the main contest's finalists, as they are when the films are handed out); what is not given
comes from the Defaults in the site settings (`GET /api/admin/site-settings`), and a party made after the main contest chose its
finalists rates only those, with judging off, unless asked otherwise. 400 for any other `film_scope`. The host's account is created if there is none; **nothing is emailed.** 400 bad input,
409 `name_taken`.

### GET /api/parties/<id> — member
`{ "party": {…}, "roles": ["reviewer"] }`: the caller's roles there. A host or site admin also gets `hosts`, `people` and the
counts; a member gets only `id`, `name`, `event_date`, `status`, `is_main`.

### PATCH /api/parties/<id> — admin
`{ "name"?, "event_date"?, "member_cap"? }` (an empty `event_date` clears it). 400 bad input, 409 `name_taken`,
`cap_below_members`, `main_contest` (party 1 can't be changed).

### POST /api/parties/<id>/close, POST /api/parties/<id>/reopen — admin
Make the party read-only, and back. 404 unknown, 409 `main_contest`.

### DELETE /api/parties/<id> — admin, destructive
Body `{ "confirm": "<the party's exact name>" }`. Deletes the party with its roles, handed-out films, ratings and scores,
finalists, settings and email records (accounts stay). 200 `{ "ok": true, "deleted": { "ratings": 5, … } }`; 400 without
the name; 409 `main_contest`.

### GET /api/parties/<id>/members — host
```json
{ "party": { "id": 2, "name": "Friday watch party", "status": "open" }, "member_cap": 100, "count": 2,
  "members": [ { "id": 7, "email": "host@example.org", "roles": ["host", "reviewer"],
                 "email_link": { "state": "pending", "sent_at": "2026-12-21T10:00:00Z" } | null,
                 "emails": [ { "kind": "reviewers_ready", "status": "sent", "error": null, "sent_at": "…" } ] } ] }
```
Also `defaults: { "first_role": "reviewer" }` (the role the Add person form ticks first, from the site Defaults). Only this party's people, and nothing about any other place (no admin flag, no other roles). 409 `main_contest` for party 1
(its people are on the admin People page).

### POST /api/parties/<id>/members — host
`{ "email", "roles": ["host" | "reviewer" | "participant" | "judge", …], "send_email"? }` → 201 (200 if they were already in the party)
`{ "ok": true, "member": { "id", "email", "roles" } }`, with `email: { "sent", … }` when `send_email` is true (a
one-time link, 7 days, naming the party and the host). An account is created if there is none; **the answer is the same
whether or not the person already had one.** Nothing is emailed unless `send_email` is true. 400 bad input (no role,
an unknown role, `admin`, `judge` while the party has no judging round, the address of a person who was removed from the site), 409 `party_full` (the cap counts everyone, hosts included), `email_not_configured`,
`main_contest`.

### PUT /api/parties/<id>/members/<user_id> — host
`{ "roles": [...] }` (at least one) sets the person's roles here exactly. 404 if they aren't in the party, 409 `last_host`
(a party always keeps a host; only a site admin can remove the last one).

### DELETE /api/parties/<id>/members/<user_id> — host
Takes the person out of the party; their ratings stay. 404 if they aren't in it, 409 `last_host`.

### POST /api/parties/<id>/members/<user_id>/email-link — host
Emails a member a fresh link, **one-time or reusable and 1 to 7 days as the site settings say** (a host cannot choose; the
person's earlier unused ones stop working). It goes to the person's own inbox. 404 if they aren't in the party, 409 `email_not_configured`, 429 too soon (1 a minute, 5 an hour per
person), 502 not sent.

---

## Health

### GET /api/health — public
Used by the Railway health check.
```json
{ "ok": true }
```

---

## Sign-in and session

Sign-in is by **magic link** only. An admin adds a person (`POST /api/admin/users`), which by itself sends nothing;
the person gets a link when the admin emails the reviewers or judges their films (an automatic email, see *Automatic emails*), or when the admin
chooses `show_link` / `send_email`. A link looks like `https://<site>/signin#<secret>`. The secret is in the URL
fragment (never sent to the server on page load). The `/signin` page shows a **Sign in**
button, and only pressing it calls `POST /api/auth/signin`. There are two kinds of link:
- **Emailed one-time link** (what the automatic emails, *Email link*, "Email me a link" and `send_email` send): works
  **once** and for 7 days. Opening it only shows the Sign in page, so mail scanners don't use it up.
- **Admin-issued reusable link** (only with `show_link`, or the People page's new-link button, or
  `tools/print_db.py --invite`): shown to the admin once to pass on, usable repeatedly until it expires (default 30 days)
  or is cancelled. Each person has at most one; a new one cancels the old one.

### POST /api/auth/signin — public
Rate-limited per client address to **10 per minute and 50 per hour** (over the limit:
429, Flask-Limiter's default response, which is not the JSON error shape).
```json
{ "token": "<the secret from the link>" }
```
200 `{ "ok": true }` — a fresh session (8 hours) is started, replacing any existing one.

401 `{ "error": "This sign-in link is not valid any more. Ask an administrator for a new one." }`
— the same answer for a missing, unknown, cancelled or expired token (expiry is checked on every use), and
for an **emailed one-time link that has already been used** (or was replaced by a newer one). The token may be
an admin-issued reusable link or an emailed one-time link: the server tries the first kind, then the second;
a one-time link is used up by the request that succeeds.

401 `{ "error": "Administrators sign in with a one-time link sent by email. ...", "code": "admin_needs_email_link" }`
— a **reusable** link that belongs to an administrator, while email is set up (the app's `ALLOW_ADMIN_REUSABLE_LINKS=1` lifts this). The
person asks for an emailed link instead (`POST /api/auth/request-link`). Every sign-in, refused sign-in and failure is recorded in the
audit trail (see `GET /api/admin/activity`); a reusable link's `last_used_at` and `use_count` are updated.

### GET /api/auth/options — public
What the signed-out page may offer. `{ "email_link": true }` when emailing a sign-in link can work
(mail and a site address are configured), otherwise `false`; the client shows the "email me a link"
form only when it is `true`.

### POST /api/auth/request-link — public
Self-service: a person who lost their link (or whose link expired) asks for a new one-time link by
email. Rate-limited per client address to **5 per minute and 20 per hour** (429, Flask-Limiter's
default response, not the JSON error shape).
```json
{ "email": "person@example.org" }
```
202 `{ "ok": true, "message": "If that address belongs to an invited person, a sign-in link is on its way. ..." }`
— **the same answer for every address**: a registered one, an unknown one, one throttled by the per-person
limit (1 a minute, 5 an hour), and one where sending then fails. The request never waits for the send (it
runs in a background thread), so the response time doesn't tell either. Only people who already exist get
mail; this never creates an account. The link is the same kind as an admin-sent one (works once, 7 days).

400 `{ "error": "Enter your email address." }` — missing, empty, not a string, or over 254 characters.
409 `{ "error": "Emailing sign-in links is not set up. ..." }` — mail or `PUBLIC_URL` not configured.

### POST /api/auth/logout — public
Clears the session (and its server-side record).
```json
{ "ok": true }
```

### POST /api/csp-report — public
Where browsers report what the **report-only** Content-Security-Policy would have blocked (the `report-uri` of the
`Content-Security-Policy-Report-Only` header; nothing is blocked by it). The body is the browser's own
`{ "csp-report": { "effective-directive", "blocked-uri", "document-uri", ... } }`, sent as `application/csp-report`.
Always 204 with no body. Nothing is stored: a report of 8 KB or less is written to the server log as one line
(`csp.report directive=... blocked=... page=...`, text only, cut short, with no query string or fragment); bigger or malformed
bodies are ignored. Rate limited to 30 a minute per client (429 after that).

### GET /api/me — user
```json
{
  "id": 1,
  "email": "judge1@example.com",
  "created_at": "2026-01-01 00:00:00",
  "is_admin": false,
  "is_reviewer": true,
  "is_judge": false,
  "roles": ["reviewer"],
  "places": [ { "party_id": 1, "name": "Main contest", "status": "open", "is_main": true, "roles": ["reviewer"], "acting_as_admin": false },
              { "party_id": 2, "name": "Friday watch party", "status": "open", "is_main": false, "roles": ["host"], "acting_as_admin": false } ],
  "last_party_id": 2
}
```
`roles` lists the **main contest** roles the user holds, in the order `admin`, `reviewer`,
`judge`; the `is_*` fields are the same information as booleans. `places` lists every place where they hold a role
(for a site admin, every place; `acting_as_admin` is true where they hold no host role but may act as host), main contest first;
`last_party_id` is the place they used last (`null` if none, or if they no longer belong to it).
`created_at` is SQLite `datetime('now')` format (UTC, space-separated).

(There is no password, GitHub or archive.org login, and no `/api/config`.)

---

## Categories

### GET /api/categories — user
The three rating categories, fixed in the code (`server/categories.py`), in display order.
```json
[
  {
    "key": "aesthetic",
    "label": "Aesthetic",
    "description": "Well-executed use of archival material",
    "anchors": { "1": "Mash-Up", "5": "Unique and Well Executed", "10": "Unexpected and Surprising" },
    "min": 1,
    "max": 10
  }
]
```
Keys: `aesthetic`, `sound`, `appeal`. Every score is a whole number `min`–`max`.

---

## Films and ratings

People only ever see films **assigned to them** (by the admin's distribution button or by hand). Each assignment has a
status: `assigned` (handed out, not opened), `seen` (opened) or `rated` (submitted).

Assignments and ratings are **per round**: `reviewers` (the large pool) or `judges` (the judges' pool). A person who is both
a reviewer and a judge holds a pool film **twice**, once in each round, and rates each copy separately; the two ratings are
never added or averaged together. Where a route takes a `round` and it is omitted, it means the person's reviewing copy if
they have one, otherwise their judging copy. A `round` other than `reviewers` / `judges` is a 400; a round the person
doesn't hold is a 404.

Film object:
```json
{
  "identifier": "example_film_1923",
  "title": "Example Public Domain Film",
  "creator": "Sam B",
  "description": "Line one.\n\nLine two.",
  "publicDomainWorks": "Nosferatu (1922)",
  "aiDisclosure": "Suno for the music",
  "archiveUrl": "https://archive.org/details/example_film_1923",
  "embedUrl": "https://archive.org/embed/example_film_1923",
  "status": "seen",
  "round": "reviewers",
  "locked": false
}
```
`round` says which copy this is (see below). `locked` is true for a reviewing-round copy once the judges' pool exists:
it can still be looked at but not rated or changed (see the ratings route).

Also in every film payload (change set 5): `archiveStatus` (null when the film was never checked against archive.org, else
`ok`, `missing`, `dark`, `restricted`, `no_video` or `unreachable`) and `archiveProblem` (a sentence saying why the player will
not show the film, or null): the client shows it instead of an empty player; scoring stays allowed. `screen` is
`{"kind": "standard"}`, or `{"kind": "participant", "showFilm": false}` for a watch-party participant's reviewing copy
(the rating-first screen; `showFilm` is the host's starting state for the "Show the film" switch). `honorable_mention` is as described below.
`title` falls back to the identifier. A film whose status is `rated` also has
`"rating": { "scores": { "aesthetic": 10, "sound": 5, "appeal": 1 }, "comment": "…" }`
(the caller's own submitted rating).

### GET /api/films/next — member
`?skip=<identifier>&round=reviewers|judges` (optional) names a film the person has just moved past without rating (the
**Skip this film for now** button on a film that can't be played): another film is chosen if there is one, otherwise the same
one comes back. The skipped film stays opened.

The film to rate next, from the caller's own assignments with status `assigned` or
`seen`. The **reviewing round comes before the judging round**; within a round, a film they opened but did not
submit comes back first (oldest first), otherwise a **random** unopened one. Returning a film marks that copy
`seen` (first time only). The response carries the copy's `round`.

Errors (all 404, with a machine-readable `code`; they are not failures as such and
the client shows them as notices):
- `no_role` — the user holds neither the reviewer nor the judge role
- `no_films` — there are no films in the database at all
- `no_assignments` — films exist but none is assigned to this user
- `all_rated` — every film assigned to this user has been rated
- `reviewing_closed` — the judges' pool has been chosen, and the only films left unrated are reviewing-round ones,
  which can no longer be rated (films whose reviewing copy is locked are skipped by this route)

```json
{ "error": "No films have been assigned to you yet.", "code": "no_assignments" }
```

### GET /api/me/films — member (reviewers and judges)
Every assignment of the caller with its status, alphabetical by title (case-insensitive; one row per assignment, so a pool
film held in both rounds is listed twice, reviewing first; each row has `locked`, true for a reviewing-round
copy once the judges' pool exists). 403
`{ "error": "Forbidden" }` if the caller holds neither the reviewer nor the judge role. Listing does
**not** mark anything as seen.
```json
{ "films": [ { "identifier": "film-a", "title": "A Film", "creator": "Sam B", "status": "assigned",
               "round": "reviewers", "in_judges_pool": false } ],
  "watch_time": { "enabled": true, "seconds_left": 9600, "unknown_films": 1 },
  "honorable_mention": { "reviewers": { "identifier": "film-a", "title": "A Film", "creator": "Sam B" }, "judges": null,
                         "locked": { "reviewers": false, "judges": false } } }
```
`honorable_mention` is the caller's own pick in each round (see **Honorable mentions** below); the client marks that film's
card in My films.
`status` is `assigned`, `seen` or `rated` (the client labels them *not opened*, *opened*, *rated*).
`watch_time` is the time left to watch: `seconds_left` adds up the running times (from archive.org) of the caller's films
that are not yet rated (one per assignment; a reviewing copy that has been closed by the finalists no longer counts), and
`unknown_films` is how many of those have no known running time. `{ "enabled": false }` when the admin has switched the
figure off (the setting `watch_time_enabled`). The client shows it at the end of the "rated" progress bar, to the nearest
five minutes ("about 2 h 40 min left").
`round` is `reviewers` or `judges` (the assignment's round) and `in_judges_pool` says whether the film is in the
judges' pool; the client uses `round` for the per-round progress bars, round labels and the link to each copy.

### GET /api/films/<identifier> — member
One of the caller's own films (marks an unopened one `seen`). Optional `?round=reviewers|judges` picks the copy
(default: the reviewing copy if they have one, else the judging copy).

Errors: 400 for a bad `round`; 404 `{ "error": "Film not found" }` — no such film, not assigned to the
caller (in that round), or the caller has no reviewer/judge role.

This route and `GET /api/films/next` also carry `honorable_mention`: `{ "round", "is_this", "current", "locked" }` — the
copy's round, whether this film is the caller's honorable mention in that round, their pick in that round
(`{identifier, title, creator}` or null) and whether it is locked (below). The rating screen's star button uses it.

### POST /api/films/<identifier>/ratings — member
Saves the caller's rating of one of their films. The first save **creates** the rating and moves the assignment to
`rated`; every later save of the same copy **replaces** it (all three scores and the comment) and sets its
`updated_at`. It is one transaction, and two saves at once leave one whole rating (the last one wins). Saving exactly
what is already stored changes nothing. A reviewing-round copy **can't be saved at all once the judges' pool exists**
(the pool was chosen from those scores; clearing the pool reopens it); judging-round copies are always editable.

Request:
```json
{ "scores": { "aesthetic": 10, "sound": 5, "appeal": 1 }, "comment": "Optional text", "round": "judges" }
```
`round` is optional (see above); it says which copy is being rated.
Every category must be present, each a whole number (JSON integer, not a string,
float or boolean) from 1 to 10; unknown category keys are rejected. `comment` is
optional plain text (trimmed, at most 1000 characters; never shown to other
reviewers or judges; the admin sees it on the Results page and in the CSV exports, and the person sees their own in
`GET /api/me/results`).

Response 200 — `total` is the sum of the three scores (3–30); `saved` is `created`, `updated` or `unchanged`:
```json
{ "ok": true, "total": 16, "saved": "created", "round": "reviewers" }
```

Errors:
- 400 — `"scores object required"`, `"Unknown category: <key>"`,
  `"Missing score for: <key>"`, `"Score for <key> must be a whole number"`,
  `"Score for <key> must be 1-10"`, `"comment must be text"`,
  `"comment is too long (maximum 1000 characters)"`
- 400 — also `"round must be 'reviewers' or 'judges'"`
- 404 — `"Film not found"` (no such film, not assigned to the caller in that round, or no role)
- 409 — `{ "error": "Reviewing is closed: the finalists have been chosen, so reviewing scores can't be changed.", "code": "reviewing_closed" }`
  (a reviewing copy once the pool exists; nothing is changed, and the person's judging copy is unaffected)

---

### Honorable mentions

Every reviewer and judge may pick **one film they hold** as an honorable mention, **per place and per round**: a person who
reviews and judges can have one reviewing pick and one judging pick (like their scores, the two are never combined), and
the same person's picks in different places are separate. A pick never changes a score, a ranking or the finalists, and it
needs no rating (it saves on its own). Choosing another film in the same round **replaces** the pick. A **reviewing pick locks
when the finalists are chosen** (409 `reviewing_closed`, the same code as reviewing scores; clearing the finalists reopens
it); a judging pick is never locked. In a closed watch party every change is 409 `party_closed`. A pick is dropped when the
film is taken off the person's list, when the hand-out is reset or the films are emptied, and when the party is deleted.

#### GET /api/me/honorable-mention — member (reviewers and judges)
The caller's picks: `{ "reviewers": {identifier, title, creator} | null, "judges": ... | null, "locked": { "reviewers": bool, "judges": false } }`.
403 `{ "error": "Forbidden" }` without the reviewer or judge role.

#### PUT /api/me/honorable-mention — member (reviewers and judges)
`{ "identifier": "film-a", "round"?: "reviewers" | "judges" }`: make that film the caller's pick in that round (no `round`: their
reviewing copy if they hold one, else the judging copy). 200 `{ "ok": true, "round", "identifier", "replaced": <identifier of the
pick it replaced, or null>, "honorable_mention": { round, is_this, current, locked } }`. Errors: 400 for a missing identifier or a
bad round; 403 without the reviewer or judge role; 404 `{ "error": "That film is not one of yours" }` when they don't hold the film
in that round; 409 `reviewing_closed` for a locked reviewing pick.

#### DELETE /api/me/honorable-mention?round=reviewers|judges — member (reviewers and judges)
Remove the caller's pick in that round. 200 `{ "ok": true, "round", "removed": bool }`. 400 for a missing or bad `round`;
403 and 409 as above.

#### Activity (the audit trail)
Who did what and when. Written by the server for sign-ins and every privileged action; never writable through the API. Never holds a link,
token, password or comment.

#### GET /api/admin/activity — host
`?q=` (person, action, target or detail; `%` and `_` literal), `?action=` (exact), `?limit=` 1 to 200 (default 50), `?offset=`. Newest first.
On the main contest's address (a site admin) it covers **the whole site**; on `/api/parties/<id>/admin/activity` (that party's host, or a
site admin) it covers **that party's rows**. Opening it deletes rows older than the retention period.
```json
{ "total": 41, "retention_days": 400, "actions": ["member_added", "signin", "user_invited"],
  "entries": [ { "id": 41, "at": "2026-12-23T20:26:01Z", "actor": "admin@example.org", "party_id": null,
                 "action": "user_invited", "target": "new@example.org",
                 "detail": { "roles": ["reviewer"], "email_sent": false, "reusable_link": true },
                 "ip": "203.0.113.7", "agent": "Mozilla/5.0 ..." } ] }
```

#### GET /api/admin/activity.csv — host
Every matching row (same filters): `when_utc, who, action, target, detail, place, address, browser`, text cells made safe for spreadsheets.

### GET /api/admin/honorable-mentions?round=reviewers|judges — host
Everyone's picks in one round (required), for the **Honorable mentions** tab of Reviewing → Results and Rankings
(`reviewers`) and Judging → Results and Rankings (`judges`). Only people who hold that role in the place are counted.
```json
{ "round": "reviewers", "people_total": 5, "picked": 4,
  "films": [ { "rank": 1, "identifier": "film-a", "title": "A Film", "creator": "Sam B", "count": 2,
               "people": ["ann@example.org", "bob@example.org"] } ],
  "not_picked": ["ed@example.org"] }
```
`films` are ranked by how many people picked each (equal counts share a rank; alphabetical within it). 400 for a missing or bad
`round`.

#### GET /api/admin/honorable-mentions.csv?round=reviewers|judges — host
Download `honorable_mentions_<round>.csv`: `film, creator, identifier, person, round`, one row per pick (text cells are made
safe for spreadsheets).

### My ranked films (reviewers and judges)

The caller's own ranked films, one block per round they hold films in. Requires the reviewer or judge role (401 if
not logged in, 403 `{ "error": "Forbidden" }` otherwise). Each round is ranked on its own and the rounds are never
mixed or added together (a pool film a person both reviewed and judged appears in both blocks with its two separate
sets of scores). Only the caller's own scores and comments are returned: nothing about other people's ratings or
any averages.

#### GET /api/me/results — member
```json
{ "rounds": [
  { "round": "reviewers", "label": "Reviewing", "assigned": 25, "rated": 11, "complete": false, "locked": true,
    "films": [ { "rank": 1, "identifier": "film-a", "title": "A Film", "creator": "Sam B",
                 "archiveUrl": "https://archive.org/details/film-a",
                 "scores": { "aesthetic": 10, "sound": 9, "appeal": 8 }, "total": 27,
                 "comment": "Lovely work.", "round": "reviewers" } ] },
  { "round": "judges", "label": "Judging", "assigned": 20, "rated": 0, "complete": false, "locked": false, "films": [] } ] }
```
A block exists only for a round the person holds at least one film in (`rounds` is empty for someone with no films;
a judge has no `judges` block until the pool is confirmed). `assigned` is how many films they hold in that round and
`rated` how many they have rated (`films` lists only the rated ones, highest `total` first; equal totals share a rank
(1, 2, 2, 4) and are listed alphabetically by title). `complete` is true when `rated` equals `assigned`. `locked` is
true for the reviewing round once the judges' pool exists (those scores can be viewed, not changed). The judging
round lists pool films only.

#### GET /api/me/results.csv — member
The same lists as a download (`my_ratings.csv`): `round, rank, title, creator, aesthetic, sound, appeal, total,
comment`, reviewing rows first (cells starting with `=`, `+`, `-` or `@` are prefixed with `'`). `?round=reviewers`
or `?round=judges` limits it to one round (400 for another value). 403 as above.

## Admin

Film data only arrives through the admin's spreadsheet import (never at server
startup, never from archive.org's collection listing). The film database starts empty.

### GET /api/admin/jobs/status — admin
The single background job slot, used by the lookups of film titles and film running times (started by an import or
by `POST /api/admin/films/lengths`).
```json
{
  "state": "running",
  "kind": "titles",
  "phase": "titles",
  "done": 120,
  "total": 268,
  "processed": null,
  "error": null,
  "started_at": 1763401300.5,
  "finished_at": null,
  "film_count": 268,
  "lengths_known": 240
}
```
- `state`: `idle` (no job since the server started), `running`, `done`, or `error`.
- `kind`: `titles` (title lookup, which is followed by a lookup of the running times of the films the import brought in),
  `lengths` (running times only) or `null` when idle. `phase` (only while running): `titles` or `lengths`,
  with `done`/`total` items looked up.
- `processed`: items processed by the last finished job (titles found, or lengths found for `lengths`); `error`: failure
  message. `started_at` / `finished_at` are Unix seconds.
- `film_count`: films currently in the database (live count); `lengths_known`: how many of them have a known running time.

The status is held in server memory, so it resets to `idle` on restart.

### POST /api/admin/import/preview — admin
Reads a spreadsheet exported as CSV and suggests which column is which. Saves nothing.
Request: `{ "csv_text": "<the CSV file's text>" }` (max 2 MB, 5000 data rows; first row = headers).
```json
{
  "headers": ["Timestamp", "…", "URL/Link to your film at archive.org", "…"],
  "row_count": 5,
  "sample_rows": [["11/11/2026 …", "…"]],
  "suggested_mapping": { "link": 3, "title": null, "creator": 1, "description": 6,
                         "public_domain_works": 8, "ai_disclosure": 7, "eligible": 9 }
}
```
`suggested_mapping` indexes are 0-based positions in `headers`; `link` is the column whose cells
most often are archive.org item links; the others are guessed from header names (each column
at most once; `null` when nothing matched). 400 `{ "error" }` for an empty/unreadable/oversized file.

### POST /api/admin/films/check — admin
Asks archive.org about every film (`{ "only_unchecked": true }` for just the ones never checked or last unreachable), in the
background; follow it on `GET /api/admin/jobs/status` (`kind: "check"`). The verdict is kept on each film
(`films.archive_status`). 200 `{ "ok": true, "started": true, "films": 12 }`; 409 while another background job runs.

### GET /api/admin/films/check — admin
`{ "counts": { "ok": 10, "dark": 1, "unchecked": 1 }, "problems": [ { "identifier", "title", "status", "checked_at" } ],
"last_checked_at": "2026-12-24 12:53:26" | null }`. `problems` lists every film whose verdict is not `ok`.

### POST /api/admin/films/lengths — admin
Looks up the running time of every film that has none, from archive.org (its longest video file's length, else the
item's `runtime`), in the background; follow it on `GET /api/admin/jobs/status` (`kind: "lengths"`). Films archive.org
lists no length for stay without one. 200 `{ "ok": true, "started": true, "films": 12 }` (`films`: how many are being looked up;
`started: false, films: 0` when every film already has a length); 409 while another background job runs.

### POST /api/admin/import — admin
Imports films from a CSV using a column mapping.
```json
{
  "csv_text": "…",
  "mapping": { "link": 3, "title": null, "creator": 1, "description": 6,
               "public_domain_works": 8, "ai_disclosure": 7, "eligible": 9 },
  "dry_run": false,
  "on_existing": "skip",
  "lookup_titles": true
}
```
- `mapping.link` (required) — 0-based column of the archive.org link. The rest are optional
  (`null` or missing = none): `title`, `creator` (the "by" credit), `description`,
  `public_domain_works`, `ai_disclosure` (all plain text, stored on the film and shown to
  reviewers) and `eligible`.
- **Only archive.org items are imported.** A link must be `archive.org/details/<id>` (also
  `/embed/<id>`, `/download/<id>`; host exactly `archive.org` or `www.archive.org`). Rows with no
  link, a non-archive.org link (e.g. YouTube) or free text are skipped; a repeated item in the file
  is skipped as a duplicate of its first row.
- **Eligibility.** When `eligible` is mapped, only rows whose cell says **yes** (`yes`, `y`, `true`,
  `1`, any case) are imported. `no` rows are skipped (`"Not eligible (Eligible is no)"`); blank or
  unclear cells are skipped too (`"Eligible is blank or not yes/no"`), never guessed. Without an
  `eligible` mapping every row counts as eligible. An import never deletes films: one already in
  the database whose row now says no is left in place and counted in `ineligible_in_database`.
- `dry_run: true` — reports without writing: `{ "ok": true, "dry_run": true, "summary":
  { "rows", "new", "existing", "skipped", "ineligible", "ineligible_in_database" }, "skipped": [{ "row", "reason" }], "samples": [...] }`
  (`row` is the spreadsheet row number, header = 1; `skipped` lists at most 100).
- Real import requires `on_existing`: `"skip"` leaves films already in the database untouched,
  `"update"` overwrites the fields the sheet provides (blank cells never erase stored data;
  this is how a re-import after the spreadsheet changed works).
  New films get the identifier as title when no title is given. A film is identified by its
  archive.org identifier alone (unique).
- `lookup_titles: true` — for rows without a title, starts a background job that fetches titles
  from archive.org (never overwriting a real title), then looks up the running time of every film the import brought
  in or updated that has none; follow it via `GET /api/admin/jobs/status` (`kind: "titles"`, `phase` `titles` then
  `lengths`). The job also starts when every row has a title (for the running times); `title_lookup_started` says a job
  was started.

200: `{ "ok": true, "result": { "added", "updated", "skipped_existing", "skipped_invalid",
"title_lookup_started" }, "summary": {...}, "skipped": [...] }`

Errors: 400 (bad mapping/file, missing or invalid `on_existing`, or no importable rows);
409 while the background job is running.

### Handing films out, and progress

Every film is given to **2 different reviewers** (users with the `reviewer` role) by one admin
button. It runs once; a separate reset (with confirmation) clears everything so it can run
again. Each assignment has a status (`assigned` → `seen` → `rated`, set by the reviewer's own
actions) that these views read. A film is **fully reviewed** when at least 2 people have
`rated` it in the reviewers' round.

#### POST /api/admin/distribute — host
Gives every film in the database to the place's number of different reviewers at random (`reviews_per_film`: always 2 in the
main contest; a watch party's host chooses a number or *everyone*). Only that place's reviewers get films. **Sends nothing**: the reviewers' emails are
a separate step (see *Automatic emails*). A request body is ignored (an older client's `email` flag changes nothing). Each film goes to the reviewers who currently have the fewest films (ties broken at random),
so everyone's share is within one film of everyone else's. 200:
```json
{ "ok": true, "films": 300, "reviewers": 25, "assignments": 600, "per_reviewer": { "min": 24, "max": 24 } }
```
409 with a `code` (nothing is changed): `already_distributed` (any assignment exists; reset first),
`no_films`, `too_few_reviewers` (fewer reviewers than the number needed, or none), `no_finalists_yet` (a party that rates only the
main contest's finalists, before the main contest has any). A party that rates only the finalists keeps exactly the finalists
as they were at this moment (a snapshot; the reset forgets it).

#### POST /api/admin/distribute/more — host
Gives every film to more reviewers, until the finalists are chosen: `{ "reviews_per_film": 3 }` (a number higher than the
films now need) or `"everyone"`. Participants count as reviewers. Each film goes to the reviewers who don't hold it and have the
fewest films (ties at random); nobody loses a film and **nothing is emailed**; the number becomes what every film needs (and
the `reviews_per_film` setting), and the "all films reviewed" email is forgotten so it is news again. 200
`{ "ok": true, "reviews_per_film": 3, "added": 12, "films": 300, "reviewers": 25 }`. 400 a bad number; 409 `not_distributed`,
`finalists_exist`, `not_more` (not higher than now), `too_few_reviewers`.

#### POST /api/admin/distribute/reset — host
**Destructive.** Deletes **every assignment and every rating and score** (a rating without its
assignment would block handing the film out again) and empties the judges' pool, in one
transaction. Users and films are kept. The record of the automatic emails is cleared too, so they can go out again. Body must be `{ "confirm": "RESET" }` (else 400).
200: `{ "ok": true, "deleted": { "rating_scores": 3, "ratings": 1, "assignments": 8, "judges_pool_cleared": 0 } }`

#### GET /api/admin/progress — host
```json
{
  "overall": { "films": 300, "fully_reviewed": 212, "needing_reviews": 88, "reviews_per_film": 2,
               "distributed": true, "assignments": { "assigned": 40, "seen": 12, "rated": 548 } },
  "people": [ { "id": 2, "email": "alice@example.com", "roles": ["reviewer"],
                "assigned": 3, "seen": 1, "rated": 20, "total": 24 } ],
  "films": [ { "identifier": "film-a", "title": "A Film", "creator": "Sam B", "in_judges_pool": false,
               "rated": 1, "fully_reviewed": false,
               "assignees": [ { "user_id": 2, "email": "alice@example.com", "status": "rated", "round": "reviewers" },
                              { "user_id": 3, "email": "bob@example.com", "status": "seen", "round": "reviewers" } ] } ]
}
```
`people` lists everyone with the reviewer or judge role, plus anyone who still has films;
`films` is in database order. A person's films are the `films` entries that list them as an assignee.

#### POST /api/admin/assignments — host
Hands one film to one person by hand: `{ "user_id": 3, "identifier": "film-a" }`. The person must
hold the reviewer or judge role. 201 `{ "ok": true, "added": true }`; 200 with `"added": false` if
they already had it (in that round). Errors: 400 (bad body, or the user holds neither role), 404 (unknown user or film).
The copy goes in the **judges' round** when the film is in the judges' pool and the person is a judge, otherwise in the
reviewers' round. Hand-assigned films count as extra reviews; they don't change the "2 per film" rule.

#### DELETE /api/admin/assignments/<user_id>/<identifier> — host
Takes a film off a person's list. 200 `{ "ok": true }`. A person who holds the film in **both rounds** needs
`?round=reviewers` or `?round=judges`. Errors: 400 (bad `round`, or `round` missing when they hold both), 404
(unknown film, or not assigned to them), 409 (they have already rated it: rated films stay on the person's list).

### Results

The admin's tables. Every table has a CSV that applies **the same filters and order**. Comments are visible to admins
only (these routes are 401 without a login and 403 for anyone who isn't an admin). A bad parameter is a 400 with
`{ "error": "..." }`.

#### GET /api/admin/results/films — host
Every film with the reviewers' averages. `?q=` (title, creator or identifier, ignoring case), `?sort=` one of `rank`
(default), `title`, `creator`, `reviews`, `aesthetic`, `sound`, `appeal`, `total`, `?dir=asc|desc` (default: ascending for
`rank`, `title`, `creator`, descending for the numbers). Equal values are alphabetical by title whichever way; films
with no value for the sort come last.
```json
{ "total_films": 300, "shown": 1, "finalist_count": 20,
  "rows": [ { "rank": 1, "identifier": "film-a", "title": "A Film", "creator": "Sam B", "reviews": 2, "average": 27.0,
              "category_averages": { "aesthetic": 9.5, "sound": 9.0, "appeal": 8.5 }, "in_judges_pool": true, "added_by_hand": false } ] }
```
#### GET /api/admin/results/films.csv — host
Download `results_films.csv`: `rank, title, creator, reviews, aesthetic_average, sound_average, appeal_average,
total_average, identifier` (formula-like cells are prefixed with `'`), same `q`, `sort`, `dir`.

#### GET /api/admin/results/ratings — host
Every rating, one page at a time. Filters: `?person=<user id>`, `?round=reviewers|judges`, `?q=` (the film's title or
identifier, the person's email, or the comment; ignoring case; `%` and `_` match themselves), `?has_comment=1`.
`?sort=` one of `updated` (default), `created`, `person`, `round`, `film`, `total`, `aesthetic`, `sound`, `appeal`;
`?dir=asc|desc` (default `desc`); `?limit=` 1 to 200 (default 50); `?offset=`. Sorting by `round` orders the rows inside each round by
`total`, highest first, then by film title (the other sorts break ties newest first).
```json
{ "total": 600, "limit": 50, "offset": 0,
  "people": [ { "id": 2, "email": "ann@example.org" } ],
  "rows": [ { "id": 41, "user_id": 2, "email": "ann@example.org", "round": "reviewers",
              "identifier": "film-a", "title": "A Film", "scores": { "aesthetic": 10, "sound": 9, "appeal": 8 },
              "total": 27, "comment": "Lovely.", "created_at": "2026-12-01T10:00:00Z",
              "updated_at": "2026-12-02T09:30:00Z", "edited": true } ] }
```
`total` is how many ratings match the filters (before paging); `people` is everyone who has rated, for a person filter.
`edited` is true when the rating was changed after it was first saved. A person who is both reviewer and judge has a
separate row per round.

#### GET /api/admin/results/ratings.csv — host
Download `results_ratings.csv` with **every** rating that matches the filters (paging parameters are ignored), in the
order shown: `last_saved, first_saved, edited (yes/no), person, round, identifier, title, aesthetic, sound, appeal, total, comment`.

### Rankings and the judges' pool

A film's score is the **average** of its reviewers' scores (a person's score is the sum of their
three categories, so 3–30). Only reviewers'-round ratings count, so judges' ratings never change
the ranking. Averages are compared **exactly** (as fractions of the integer `total` and `reviews`),
never as rounded decimals. Equal averages share a rank (1, 2, 2, 4) and are listed alphabetically.
Judges never see other people's scores or any averages (no judge-facing route returns them; a person only ever gets
their own ratings back, from the film routes and `GET /api/me/results`).

Assignments carry a `round`: `reviewers` (distribution, hand-assigned) or `judges` (the pool).
A person has one assignment per film **per round**, so a **judge who also reviewed a pool film gets a separate
judging copy and rates it again**; their reviewing rating is untouched and never counted as a judging rating.

#### GET /api/admin/rankings — host
```json
{ "overall": { "films": 300, "fully_reviewed": 212, "needing_reviews": 88, "...": "as in /progress" },
  "films": [ { "rank": 1, "identifier": "film-a", "title": "A Film", "creator": "Sam B",
               "description": "…", "public_domain_works": "…", "ai_disclosure": "…",
               "in_judges_pool": false, "added_by_hand": false, "reviews": 2, "total": 48, "average": 24.0,
               "category_averages": { "aesthetic": 9.5, "sound": 8.0, "appeal": 6.5 } } ] }
```
Every film, highest average first (`added_by_hand` marks a finalist the admin added by hand; the admin's film rows here, on the Results films table and in `GET /api/admin/judges-pool` carry it, no judge-facing route does). `average` is `total / reviews` rounded to 2 places, for display
only; `category_averages` are the average in each category the same way (all `null` when nobody has rated).
Films nobody has rated come last with `rank`, `average` `null`.

#### GET /api/admin/rankings.csv — host
Download `rankings.csv`: `rank, title, creator, average, aesthetic_average, sound_average, appeal_average, reviews,
total, identifier, description, public_domain_works, ai_disclosure, finalist` (formula-like cells are prefixed with `'`).

#### GET /api/admin/judges-pool/results — host
The pool films ranked by the **judges'** average score, with the reviewers' average beside it. Admin
only (judges never see averages). 409 `no_pool` before a pool is set.
```json
{ "judges": 18, "pool_size": 20, "ratings": 311, "complete": false,
  "films": [ { "rank": 1, "identifier": "film-a", "title": "A Film", "creator": "Sam B",
               "description": "…", "public_domain_works": "…", "ai_disclosure": "…",
               "reviews": 17, "total": 459, "average": 27.0,
               "category_averages": { "aesthetic": 9.1, "sound": 9.0, "appeal": 8.9 },
               "reviewers_average": 25.5 } ] }
```
Only ratings submitted so far count, so `reviews` is how many judges have rated the film (`average` is
`total / reviews` for display; `category_averages` are the judges' average in each category; ranking compares the
exact fraction; films no judge has rated come last with `rank` and `average` null). Only **judging-round** ratings count (a judge's reviewing rating of the same
film is separate) and only people who currently hold the judge role count.
`ratings` is the number of judge ratings in, `complete` is true when every judge has rated every pool film.

#### GET /api/admin/judges-pool/results.csv — host
Download `judges_results.csv`: `rank, title, creator, judges_average, judges_aesthetic_average,
judges_sound_average, judges_appeal_average, judges_rated, reviewers_average, identifier, description,
public_domain_works, ai_disclosure`. 409 `no_pool` as above.

#### GET /api/admin/judges-pool/preview?count=N — host
The ranked list a pool of `N` films would be (default `min(finalist count, number of films)`; the finalist count is a setting, default 20). Changes nothing.
200:
```json
{ "count": 20, "valid": true, "tie": null, "pool_exists": false, "total_films": 300,
  "films": [ { "rank": 1, "identifier": "…", "average": 27.5, "reviews": 2, "...": "as above" } ] }
```
**No tie at the cut-off:** the film at rank `N` must score strictly higher than the next one (always
true when `N` is every film). If not, `valid` is `false` and
`"tie": { "message": "…", "nearest_valid_counts": { "lower": 19, "higher": 23 } }` (either may be `null`);
the films listed are still the top `N`.
Errors: 400 (`count` not a whole number from 1 to the number of films); **409 `reviews_missing`** until
every film has both of its reviews (D17):
```json
{ "error": "212 of 300 films fully reviewed; 88 still need at least one review. …", "code": "reviews_missing",
  "overall": { "...": "..." }, "missing": [ { "identifier": "f9", "title": "…", "rated": 1, "needed": 2 } ] }
```
(also 409 `no_films`).

#### POST /api/admin/judges-pool — host
Confirms the finalists: `{ "count": 20, "add": ["film-x"], "remove": ["film-y"] }` (`add` and `remove` optional lists of
film identifiers). Same checks as the preview (so it waits until every film has both its reviews), plus **409
`tie_at_cutoff`** and **409 `pool_already_set`**. The finalists are the top `count` films, **less** those in `remove`
(each must be one of those top films) **and plus** those in `add` (any film; one already in the top films is ignored).
The tie rule applies to the top `count`: hand-adding the tied films is the way out of a tie. Films that were added
get `in_judges_pool = true` and are marked **added by hand** (`added_by_hand: true` on the admin's film rows).
**Confirming closes the reviewing round**: reviewing scores can't be added or changed any more. It gives the films to
**no judge** and **sends no email**: use `.../assign` and the notifications routes.
201 `{ "ok": true, "count": 21, "automatic": 20, "added": ["film-x"], "removed": ["film-y"] }` (`count` is the finalists
in all; `automatic` the top films kept). 400: `add` / `remove` not a list of identifiers, an unknown film, a `remove`
that is not one of the top `count` films, a film in both, or no finalists left.

#### PATCH /api/admin/judges-pool — host
Changes the confirmed finalists: `{ "add": ["film-x"], "remove": ["film-y"] }` (each an optional list of film identifiers).
Added films get `in_judges_pool = true` and are marked **added by hand**; a film that is a finalist already is ignored by
`add`; removing a film also forgets that mark. It is allowed **only until the finalists are given to the judges**
(`POST .../assign`): after that 409 `finalists_given`; 409 `no_pool` when there are no finalists. It does not run the tie
rule again and does not touch reviewing (which stays closed while any finalist exists). 200
`{ "ok": true, "count": 21, "added": ["film-x"], "removed": ["film-y"] }`. 400: not a list of identifiers, an unknown film,
`remove` of a film that isn't a finalist, a film both added and removed, or no finalists left.

#### GET /api/admin/judges-pool — host
`{ "exists": true, "films": [ranked pool films as above], "judges": [ { "id", "email", "films",
"assigned", "seen", "rated" } ] }`.

#### POST /api/admin/judges-pool/assign — host
Gives every finalist to every judge (users with the judge role) in the judging round, **including films they
reviewed** (their judging copy is separate). Idempotent: run it again for judges added later. Sends nothing.
200 `{ "ok": true, "judges": 18, "films": 20, "assigned": 360 }` (`assigned` counts new assignments); 409 `no_pool` when there are no finalists.

#### DELETE /api/admin/judges-pool — host
Clears the pool and the judges' pool assignments, so it can be chosen again, and **reopens the reviewing round**
(reviewing scores can be changed again). 200
`{ "ok": true, "removed_assignments": 20 }`; 409 `judges_have_rated` once any judge has rated a pool
film (use the distribution reset to start over). The judges' "films to judge" emails are forgotten too.

**A recent sign-in is needed** for `POST /api/admin/db/reset-all`, `POST /api/admin/db/empty`, `POST /api/admin/db/restore`,
`DELETE /api/parties/<id>`, `PUT /api/admin/users/<id>/roles` and `POST /api/admin/users/<id>/login-link`: when email is set up and the person
signed in more than 15 minutes ago the answer is 401 `{ "code": "reauth_required" }` and nothing is done (ask for a new sign-in link, open it,
repeat). `POST /api/admin/users/<id>/login-link` and `POST /api/admin/users` with `show_link` for an administrator answer 409
`admin_needs_email_link` while email is set up.

### POST /api/admin/db/reset-all — admin
**Destructive.** Step 1 of emptying the films. Deletes every assignment, rating (with its scores and comment), finalist and
honorable mention in **every** place (the main contest and all watch parties, closed ones too) and forgets the automatic
emails that announced them, so the films can be handed out again. The films, the people and their roles and the settings
stay. The body must contain the confirmation word:
```json
{ "confirm": "RESET ALL" }
```
200: `{ "ok": true, "deleted": { "rating_scores": 12, "ratings": 4, "assignments": 8, "judges_pool_cleared": 2, "honorable_mentions": 3 },
"places": [ { "party_id": 1, "name": "Main contest", "deleted": { ... } }, ... ] }` (the totals, then the same per place).
Errors: 400 if `confirm` is missing or not exactly `"RESET ALL"`; 403 for anyone but a site admin (a host can only reset their own
party with `POST /api/parties/<id>/admin/distribute/reset`).

### POST /api/admin/db/empty — admin
**Destructive.** Deletes every film (user accounts, roles, settings and migrations are kept). It **only works when nothing is
handed out anywhere**: ratings can't exist without their film, so delete the assignments and ratings first with
`POST /api/admin/db/reset-all`. The body must contain the confirmation word:
```json
{ "confirm": "EMPTY" }
```
200: `{ "ok": true, "deleted": { "rating_scores": 0, "ratings": 0, "assignments": 0, "finalists": 0, "honorable_mentions": 0, "films": 268 } }`

The films are one shared set, so every place loses them. The record of the automatic emails is cleared too.
Errors: 400 if `confirm` is missing or not exactly `"EMPTY"`; 409 `{ "code": "still_handed_out", "assignments": n, "ratings": n,
"error": ... }` while any assignment or rating exists in any place (nothing is deleted); 409 while the background job is running.
After this, `GET /api/films/next` returns `no_films` until the next import. Download a backup first if the data may be needed.

### GET /api/admin/ratings.csv — host
CSV download (`Content-Disposition: attachment; filename="ratings.csv"`), one row per
submitted rating, newest first. Text cells (`user_email`, `identifier`, `title`, `comment`)
that start with `=`, `+`, `-` or `@` are prefixed with `'` so spreadsheet apps don't
evaluate them. Columns:

`created_at, user_email, round, identifier, title, aesthetic, sound, appeal, total, comment`

(`round` is `reviewers` or `judges`: a person who is both has one row per round for a pool film; `total` is the sum
of the three scores.)

### User management

#### GET /api/admin/users — admin
Every user, oldest first, with the state of their sign-in link:
```json
[{ "id": 2, "email": "rev@example.com", "created_at": "2026-11-25 23:30:52",
   "is_admin": false, "is_reviewer": true, "is_judge": false, "roles": ["reviewer"],
   "link": { "state": "active", "expires_at": "2026-12-25T23:59:59Z" } }]
```
`link` is `null` when the person has no link; `state` is `active` or `expired`. The link's
secret is never included. Each row also has `email_link`: `null`, or `{ "state": "pending" | "used" |
"expired" | "cancelled", "sent_at": "2026-12-01T10:00:00Z", "reusable": false, "use_count": 0, "expires_at": "…" }` for the most
recent link emailed to them (`reusable` links can be used many times until `expires_at`; `cancelled` means a newer link replaced it).
People who were removed (below) are left out; **`?removed=1`** lists only them, each with `archived_at`.

#### POST /api/admin/users — admin
Adds a person: creates the account. **By default nothing else happens**: no link is made and nothing is
emailed (`link` is `null`). Two separate opt-ins: `"show_link": true` makes a first (reusable) link, returned
once for the admin to pass on; `"send_email": true` emails the person a **one-time** link instead (see below).
Both may be given.
```json
{ "email": "rev@example.com", "roles": ["reviewer"], "show_link": true, "expires_at": "2026-12-25" }
```
`email` is required (stored lower-case). `roles` (default none) are from `admin`, `reviewer`,
`judge`. `expires_at` is optional: a date `YYYY-MM-DD` (end of that day, UTC) or an ISO-8601
date-time; it must be in the future; the default is the site setting `site_reusable_link_days` (7 unless changed) from now (only used with `show_link`).
With `"send_email": true`, `"link_type": "one_time" | "reusable"` and `"link_days": 1-7` choose this person's emailed link (else the
site settings; administrators always get one-time links); 400 for a bad choice.
If the address belongs to a person who was **removed** (their ratings were kept), the answer is 409
`{ "code": "archived_person", "email", "archived_at" }` and nothing changes; repeat the request with `"restore": true` to bring the same
account back with its ratings and exactly the roles given (`"restored": true` in the 201).

201 with `show_link: true` — the secret appears **only here**:
```json
{ "ok": true, "user": { "id": 2, "email": "rev@example.com", "roles": ["reviewer"] },
  "link": { "token": "<secret>", "path": "/signin#<secret>", "expires_at": "2026-12-25T23:59:59Z" } }
```
The client builds the address as its own origin plus `path`.
Errors: 400 (invalid email, unknown role, bad `expires_at`, `send_email` or `show_link` not a boolean), 409 (the email
already has an account, or `send_email` is true and email is not set up: `code` `email_not_configured`).

**With `"send_email": true`** (and no `show_link`) the account is created, `link` is `null`, and the
response has the outcome of the email:
```json
{ "ok": true, "user": { "id": 3, "email": "new@example.com", "roles": ["reviewer"] }, "link": null,
  "email": { "sent": true, "to": "new@example.com", "expires_at": "2026-12-08T10:00:00Z" } }
```
If Resend refuses the message or can't be reached the account still exists and the status is still 201, with
`"email": { "sent": false, "error": "Resend refused the message (403): ..." }`; use `email-link` below to try again.
The emailed link is `<PUBLIC_URL>/signin#<secret>`; by default it works **once** and for 7 days (the site settings can make emailed links
reusable and shorten them to 1 to 7 days; a reusable one is used again and again until it expires and the email says so). Opening it only shows the
Sign in page; pressing the button (`POST /api/auth/signin`) uses it up. The address in it is always the
configured `PUBLIC_URL`, never taken from the request.

#### DELETE /api/admin/users/<id> — admin, destructive (recent sign-in)
Removes a person completely. Body `{ "confirm": "<their email address>" }` (400 otherwise). Their sign-ins, links (reusable and
emailed), roles in **every** place, automatic-email records and emailed-backup settings go. If they never held, rated or picked an
honorable mention for a film, the account is deleted: `{ "ok": true, "user_id": 5, "result": "deleted" }`; otherwise it is kept,
hidden and unable to sign in so the results do not change: `"result": "archived"`. An archived person is never emailed and
`POST /api/auth/request-link` treats the address as unknown. 404 no such (or already removed) person, 409
`cannot_remove_self`, 401 `reauth_required`. Audited as `person_removed`.

#### GET /api/admin/site-settings, PUT /api/admin/site-settings — admin
Site-wide settings. `GET` returns every key with its value:
`{ "site_email_link_type": "one_time" | "reusable", "site_email_link_days": 7, "site_reusable_link_days": 7,
"site_new_party_reviews_per_film": 2, "site_new_party_judging": true, "site_new_party_films": "all" | "finalists",
"site_new_party_member_cap": 100, "site_new_party_finalist_count": 20, "site_new_party_watch_time": true,
"site_first_role_main": "reviewer" | "judge", "site_first_role_party": "reviewer" | "participant" | "judge" | "host",
"site_add_action": "nothing" | "email" | "show_link", "site_import_lookup": true }`. The first three decide how emailed sign-in
links work (administrators always get one-time links; no link lives longer than 7 days); the rest are the Defaults new parties,
new people and imports start from. `PUT` takes any of them (200 returns all; 400 for an unknown key or a bad value: the days are
whole numbers 1 to 7, the cap and finalist count 1 to 1000, reviewers per film 1 to 100 or `"everyone"`). A change affects only
what is made or sent afterwards. Audited as `site_settings_changed`.

#### GET /api/admin/users — the `emails` field
Each user also has `emails`: the automatic emails sent or queued for them, `[ { "kind": "reviewers_ready",
"status": "sent", "error": null, "sent_at": "2026-12-02T10:02:00Z" } ]` (`status` is `waiting`, `sent` or `failed`).

### Automatic emails

Some emails are sent by the app itself: *films are ready* (to each reviewer), *all films reviewed* (to each admin),
*films to judge* (to each judge), *judges are done* (to each admin). Each is one row per person in a record, so it
is sent **once**. They are queued and sent in the background, one at a time with a short pause (Resend limits
requests per second; a 429 is waited out and retried), each with that person's **own** one-time sign-in link. Unlike the
admin's *Email link* button and the public "Email me a link" box, they are **not** limited to one a minute per person
and don't cancel the person's earlier links (one person can get several: an admin who is also a judge).
Kinds: `reviewers_ready`, `all_reviewed`, `judges_ready`, `judges_done`.

**Per place.** The record, the audiences and the buttons are per place: `POST /api/parties/<id>/admin/notifications/<kind>/send`
emails that party's people (its reviewers, its judges) and `all_reviewed` / `judges_done` go to **that party's hosts** (the
main contest's still go to every site admin). Each email says which party it is about (subject prefixed with the party's
name, first line naming it and its host) and its links go straight into it (`#/p/<id>/...`); sending one sets the person's
"last place" to that party, so signing in with its link lands there. Without judging, the judges' two kinds don't exist for
that party (see *Places*). Resetting a place's distribution or finalists forgets only that place's emails; emptying the film
database forgets them everywhere.

- `reviewers_ready`: **only when the admin asks** (`POST .../reviewers_ready/send`), to each reviewer who holds films. Handing
  the films out (`POST /api/admin/distribute`) sends nothing.
- `judges_ready`: **only when the admin asks** (`POST .../judges_ready/send`), to each judge who holds finalists (alphabetical, no
  scores). Confirming the finalists and giving them to the judges (`POST /api/admin/judges-pool`, `.../assign`) send nothing.
- `all_reviewed`: when a reviewing rating is **saved for the first time** and every film then has all its reviews
  (`POST /api/films/<id>/ratings`), to **every admin**: the ranked table with the average in each category, in the
  message itself (HTML table plus a plain-text copy; **nothing is attached**). If the table would pass about 90 KB
  (Gmail cuts messages off at about 102 KB) it shows the top rows and points to the Results page. Sent once: a later
  edit or a late-added film does not send it again.
- `judges_done`: when a judging rating is saved for the first time and every judge has then rated every pool film,
  to every admin: the pool ranked by the judges' average with the reviewers' average beside it (in the message).

#### GET /api/admin/notifications — host
```json
{ "configured": true,
  "kinds": { "reviewers_ready": { "waiting": 0, "sent": 22, "failed": 2, "audience": 24,
      "people": [ { "user_id": 5, "email": "bob@example.org", "status": "failed",
                    "error": "Resend refused the message (422): the address is not valid.", "sent_at": null } ] },
    "all_reviewed": { "waiting": 0, "sent": 0, "failed": 0, "audience": 3, "people": [] }, "...": "..." } }
```
Every kind (`reviewers_ready`, `all_reviewed`, `judges_ready`, `judges_done` and the post-restore `restored`) has the
same shape. `audience` is how many people should get that kind (the people who hold films, or every admin; for `restored`,
the people the last restore wrote a note for), so a client can offer "send the ones that are missing".

#### POST /api/admin/notifications/<kind>/send — host
Send, or send again: `{ "only": "unsent" | "failed" | "all", "user_ids": [5] }` (both optional; the default
`only` is `unsent`: people who have none of this kind yet). 200 `{ "ok": true, "kind": "...", "queued": 2 }`.
`failed` retries failed ones; `all` redoes everyone, even those already sent (each gets a fresh link; their earlier link still works until it is used or expires). Errors:
400 (unknown kind, `only` or `user_ids`), 409 `email_not_configured`.

#### POST /api/admin/users/<id>/email-link — admin
Emails the person a fresh one-time link (no body; the person need not be in any place). A host uses
`POST /api/parties/<id>/members/<user_id>/email-link` instead, for members of their party only. Their existing reusable link and logins are left alone;
any earlier *unused* emailed link stops working. 200 `{ "ok": true, "user_id": 3, "sent": true, "to": "...",
"expires_at": "..." }`. Errors: 404 (unknown user), 409 (email not set up), 429 (more than one email a minute
or five an hour to this person), 502 (Resend refused or couldn't be reached; `error` says why and no link
exists afterwards).

#### GET /api/admin/email — admin
```json
{ "configured": true, "from": "IA Film Rater <login@example.org>", "public_url": "https://ratings.example.org",
  "missing": [], "link_days": 7 }
```
`configured` is false (and `missing` says what to set: `RESEND_API_KEY` and `EMAIL_FROM`, `PUBLIC_URL`) when sending
isn't set up. The API key is never returned.

#### POST /api/admin/email/test — admin
Sends a short test message (no link) to the calling admin's own address. 200 `{ "ok": true, "to": "..." }`;
409 `code` `email_not_configured`; 502 with Resend's reason.

#### POST /api/admin/users/<id>/login-link — admin
Issues a new link (optional body `{ "expires_at": ... }`, same rules). The previous link stops
working and the person's current logins end (except the admin's own current one when they
issue a link for themselves). 201 `{ "ok": true, "user_id": 2, "link": { ...as above } }`.
Errors: 400 (bad `expires_at`), 404 (unknown user).

#### PUT /api/admin/users/<id>/login-link — admin
Changes the expiry of the user's active (not cancelled) link; this can revive an expired one.
Body `{ "expires_at": ... }` (required). 200 `{ "ok": true, "user_id": 2, "expires_at": "…Z" }`.
Errors: 400 (missing/bad `expires_at`), 404 (unknown user, or no active link).

#### DELETE /api/admin/users/<id>/login-link — admin
Cancels the user's link and ends their current logins (the admin's own, if it is their own link).
200 `{ "ok": true, "user_id": 2 }`, also when there was no link. Errors: 404 (unknown user).

#### PUT /api/admin/users/<id>/roles — admin
Sets the user's roles to **exactly** the list given (a role not listed is removed).
Known roles: `admin`, `reviewer`, `judge`.
```json
{ "roles": ["reviewer", "judge"] }
```
Response 200 `{ "ok": true, "user_id": 7, "roles": ["reviewer", "judge"] }`.
Errors: 400 (`roles` not a list of strings, unknown role, or an admin removing
their *own* admin role), 404 (unknown user).

### Settings

#### GET /api/admin/settings — host
`{ "finalist_count": 20, "watch_time_enabled": true, "reviews_per_film": 2, "judging_enabled": true,
"participants_start_with_film": false, "film_scope": "all" }` (**per place**: this is the
main contest's, `GET /api/parties/<id>/admin/settings` a party's). `reviews_per_film` is how many different reviewers each film
is given when the films are handed out: a whole number from 1 to 100, or `"everyone"` (every reviewer rates every film; the
number is worked out and fixed at the moment of handing out). `judging_enabled` says whether the place has the judging round.
In the main contest `judging_enabled` is fixed at true and `film_scope` at `"all"`; `reviews_per_film` is a setting like anywhere (2 by default), fixed once the films are handed out (409 `handed_out`: use `distribute/more`). `film_scope` (`"all"` or `"finalists"`, parties only) says whether the party rates every film or only the main contest's finalists, fixed once the films are handed out. `participants_start_with_film` is the starting state of the participants' "Show the film" switch. `finalist_count` is how many films go on to the judges: the default
count of `GET /api/admin/judges-pool/preview`, and where the finalist cut-off line is drawn on the Results films table (the
films response carries it as `finalist_count`). `watch_time_enabled` switches the "time left" figure
(`watch_time` on `GET /api/me/films`) on or off for everyone.

#### PUT /api/admin/settings — host
`{ "finalist_count": 20, "watch_time_enabled": true, "reviews_per_film": 3, "judging_enabled": false }`, each setting optional. 200
returns all settings. 400 for an unknown setting, a `finalist_count` that is not a whole number from 1 to 1000, a
`watch_time_enabled`, `judging_enabled` or `participants_start_with_film` that is not true or false, a bad `reviews_per_film` or `film_scope`, or an attempt to
change the main contest's `judging_enabled` or `film_scope`. A party's judging round can't be switched off once it has
finalists (409 `finalists_exist`: clear them first); switching it on is always allowed. **Switching a party's judging off removes the
judge role from everyone who holds it** (someone whose only role was judge leaves the party; ratings stay): the first request
answers 409 `{ "code": "judges_would_leave", "leaving": [emails], "keeping": [emails] }` and changes nothing; repeat it with
`"confirm_remove_judges": true` to go ahead. Nobody can be given the judge role while judging is off. Settings are part of the backup.

### Database inspection

`user_sessions`, `login_links`, `email_login_tokens`, `notifications` and `admin_backup_settings` are internal and
never listed, dumped or backed up.

#### GET /api/admin/db/tables — admin
Row counts per table:
```json
{ "assignments": 0, "films": 140, "rating_scores": 0, "ratings": 0,
  "schema_migrations": 9, "settings": 1, "users": 3 }
```

#### GET /api/admin/db/schema — admin
`CREATE TABLE` SQL per table: `{ "users": "CREATE TABLE users (...)", ... }`

#### GET /api/admin/db/<table> — admin
Rows of one table as a JSON array.

Query parameters:
- `order_by` — a column name with optional `ASC`/`DESC` (e.g. `id DESC`); anything else is rejected with 400
- `limit`, `offset` — integers

Special cases: `films` rows include a computed `rating_count`; `users` rows
omit `password_hash` (columns: `id, email, is_admin, is_reviewer, is_judge, created_at`).

Errors: 400 (bad `order_by`), 404 `{ "error": "Unknown table: <name>" }`.

### Emailed backups

Each admin can have a backup of the whole database emailed to **their own address**, on a schedule and on demand. The
attachment is a single `.html` file holding the same data as the Backup download, compressed and encrypted
(AES-256-GCM, key from the password by PBKDF2-SHA256 with 600,000 rounds); a person opens it in any browser, types the
password, and downloads the JSON (then uses Restore). The password is never stored: the server keeps only a key made
from it, and never returns it. It is the only email with an attachment. All three routes are admin-only and about the
**calling admin's own** settings.

#### GET /api/admin/backup-email — admin
```json
{ "email_configured": true, "enabled": true, "frequency": "weekly", "password_set": true,
  "next_due_at": "2026-12-07T03:00:00Z", "last_sent_at": "2026-11-30T03:00:00Z",
  "last_status": "sent", "last_error": null, "last_bytes": 41200 }
```
`last_status` is `sent` or `failed` (with `last_error`, Resend's reason), `null` before the first.

#### PUT /api/admin/backup-email — admin
`{ "enabled": true, "frequency": "daily" | "weekly", "password": "..." }`, each optional (leave `password` out to keep
the old one; a new one replaces the key, clears a leftover failure message (such as the one a restore leaves), and backups
already sent stay under the old password). The password must be
12 to 200 characters. Turning it on sets `next_due_at` to the next 03:00 UTC (weekly: the next Monday 03:00 UTC); changing
`frequency` recomputes it; turning it off clears it. 200 returns the settings as above. Errors: 400 (bad value, password
length), 409 `no_password` (turning it on with no password saved).

#### POST /api/admin/backup-email/send — admin
Emails the caller a backup now. 200 `{ "ok": true, "sent": true, "to": "...", "bytes": 5000, "settings": { ... } }`.
Errors: 409 `no_password` / `email_not_configured`, 502 (Resend refused or couldn't be reached, or the backup is too big
to email, over 30 MB; `error` says why and the failure is shown in the settings).

**Schedule.** One in-process timer checks every few minutes (`BACKUP_CHECK_SECONDS`). A backup missed while the app was
down is sent once when it is next running; a failed one is recorded and tried again in an hour; a person who is no
longer an admin has theirs switched off.

### Backup and restore

#### GET /api/admin/db/backup — admin
Downloads the whole database as JSON
(`ia_ratings_backup_<YYYY-MM-DDTHH-MM-SSZ>.json`):
```json
{
  "app": "ia_ratings",
  "format_version": 2,
  "schema_version": 10,
  "exported_at": "2026-11-03T19:00:00Z",
  "tables": { "users": [ { "id": 1, "...": "..." } ], "films": [] }
}
```
It holds every place: the tables include `parties`, `memberships` (who holds which role in which place), `finalists`, and a
`party_id` on `assignments`, `ratings` and `settings`. Restore also accepts backups from earlier schema versions (1 to 9): a
backup from before watch parties holds roles and finalists in columns (`users.is_reviewer` / `is_judge`,
`films.in_judges_pool` / `added_by_hand`) and no `party_id`, and is read in today's layout with everything in the main
contest (party 1). A backup older than version 3 has no `round` on
its ratings: each rating takes the round of its assignment. Backups of the old app (`format_version` 1) cannot be restored (400 with an explanatory message). Login sessions and
magic links are never included.

#### POST /api/admin/db/restore — admin, destructive
The request body is a backup file as produced above. In a single transaction,
for each of `parties, users, films, memberships, finalists, assignments, ratings, rating_scores, settings`
that is present in the backup, all existing rows are deleted and replaced with the
backup's rows (`schema_migrations` is never restored: the schema version belongs to the running code). Tables missing
from the backup are left alone, **except** that if the
backup replaces `users` or `films`, any of `memberships, finalists, assignments, ratings, rating_scores`
that it lacks is emptied (those rows would point at the wrong people or films).
All login sessions, magic links and emailed one-time links are deleted, and so are the record of automatic emails and the emailed-backup
settings (the record is rebuilt where it still holds, see below; the admins who had emailed backups on get a row that
is off and says a restore did it).

Query `email` (default `true`; `false`, `0`, `no` or `off` turn it off): email everyone who has a role a fresh one-time
sign-in link and the part of the report that concerns them (kind `restored`). Not set up → no emails and `emails.skipped`
says so; the restore still happens.

After a restore the main contest always exists, rows of a party that isn't in the restored data are dropped, and a person's
"last place" that no longer exists is cleared.

Before the restore the server snapshots who has rated what; afterwards it compares, matching people by **email**, films by
**identifier** and places by **id**.

Response 200:
```json
{ "ok": true, "exported_at": "2026-12-09T01:24:09Z", "schema_version": 9,
  "restored": { "users": 3, "films": 140 },
  "emails": { "queued": 11 },
  "report_error": null,
  "report": {
    "exported_at": "2026-12-09T01:24:09Z",
    "counts": { "before": { "people": 12, "films": 12, "assignments": 40, "ratings": 40, "pool": 4 },
                "after":  { "people": 12, "films": 12, "assignments": 24, "ratings": 10, "pool": 0, "parties": 1 } },
    "need_new_link": 11,
    "lost":    [ { "email": "a@example.org", "films": [ { "identifier": "f1", "title": "Film One", "round": "reviewers" } ] } ],
    "changed": [ { "email": "b@example.org", "films": [ { "identifier": "f0", "title": "Film Zero", "round": "reviewers",
                   "before": 20, "after": 18, "comment_changed": false } ] } ],
    "missing_people": [ { "email": "late@example.org", "ratings": 1 } ],
    "locked_lost": 0, "films_gone": 0, "ratings_back": 9,
    "pool": "gone",
    "backup_off": [ "admin@example.org" ],
    "places": [ { "party_id": 2, "name": "Friday watch party", "gone": false, "pool": "none", "locked_lost": 0, "films_gone": 0,
                  "ratings_back": 0, "lost": [ { "email": "p@example.org", "films": [ { "identifier": "f1", "title": "Film One",
                  "round": "reviewers", "party_id": 2, "party": "Friday watch party" } ] } ], "changed": [] } ],
    "notifications_kept": 2,
    "emails": { "queued": 11 },
    "message": "The Film Rater was restored from a backup made on 9 December 2026, 01:24 UTC. ..." } }
```
- The numbers at the top (`lost`, `changed`, `locked_lost`, `films_gone`, `ratings_back`, `pool`) are the **main contest's**;
  `places` has one entry per watch party with the same fields (`gone: true` for a party the restored data doesn't have; its
  people are told it is gone). Each item names its party, and the emailed note groups by place and links into it.
- `lost`: ratings in the old data but not in the backup, for people who still hold that film and can still rate it
  (a reviewing rating can't be redone once the judges' pool exists: counted in `locked_lost` instead).
- `changed`: the rating exists in both but the scores or comment differ; `before`/`after` are the totals.
- `missing_people`: had an account (and `ratings` ratings) before the restore, none after (added after the backup).
- `pool`: `none`, `same`, `gone`, `new` or `changed`. `emails.skipped` is `not_requested` or `not_configured`.
- `report` is `null` and `report_error` says why if the comparison failed (the restore itself is committed).
- `notifications_kept`: how many earlier automatic emails are still marked sent (the data still holds what they said).

`GET /api/admin/notifications` has a fifth kind, `restored`, whose `audience` is the people the restore wrote notes
for; `POST .../restored/send` with `only: failed` or `all` sends again with the same content, `unsent` queues nobody.
The email's per-person content is never returned by the API.
Errors: 400 (not a JSON object, wrong `app`, unsupported `format_version` or `schema_version`,
`tables` not an object, a table that is not a list of row objects, a column that doesn't exist in the current schema,
or rows that don't fit the schema, such as a wrong type or a failed CHECK; nothing is changed). On
error nothing is changed.

---

## Client usage (informative)

The client (`client/src/App.jsx`, with `AdminResults.jsx`, `AdminExtras.jsx`, `AdminFinalists.jsx`, `PartyAdmin.jsx` and
`place.js`) calls the place-scoped routes under `/api/parties/<id>/...` when the address says `#/p/<id>/...`, and the
plain `/api/...` addresses (the main contest) otherwise (`apiFor` in `place.js`), plus `/api/parties` (admin),
`/api/parties/<id>/members...` (hosts) and `PUT /api/me/place`:
- `/api/me`, `/api/auth/signin`, `/api/auth/options`, `/api/auth/request-link`, `/api/auth/logout`
- `/api/me/films`, `/api/films/<identifier>` (the list's links, with `?round=`), `/api/me/results` and `/api/me/results.csv` (reviewers and judges), `/api/categories`, `/api/films/next`, `/api/films/<identifier>/ratings`
- Admin panel: `/api/admin/jobs/status`, `/api/admin/import/preview`, `/api/admin/import`,
  `/api/admin/db/empty`, `/api/admin/progress`, `/api/admin/distribute`, `/api/admin/distribute/reset`,
  `/api/admin/assignments` (POST) and `/api/admin/assignments/<user_id>/<identifier>` (DELETE),
  `/api/admin/rankings`, `/api/admin/rankings.csv`, `/api/admin/judges-pool` (GET, POST, DELETE),
  `/api/admin/judges-pool/preview`, `/api/admin/judges-pool/assign`, `/api/admin/judges-pool/results` (+ `.csv`),
  `/api/admin/results/films` and `/api/admin/results/ratings` (+ `.csv` each),
  `/api/admin/ratings.csv`, `/api/admin/users`, `/api/admin/users/<id>/roles`,
  `/api/admin/users/<id>/login-link` (POST, PUT, DELETE), `/api/admin/users/<id>/email-link`,
  `/api/admin/email`, `/api/admin/email/test`, `/api/admin/notifications` and `/api/admin/notifications/<kind>/send`,
  `/api/admin/backup-email` (GET, PUT) and `/api/admin/backup-email/send`,
  `/api/admin/db/tables`, `/api/admin/db/<table>` (the Users tab
  uses `/api/admin/users`), `/api/admin/db/backup`, `/api/admin/db/restore` (with `?email=`)

The client does not call `/api/admin/db/schema` or `/api/health`.
