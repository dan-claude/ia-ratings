## Unreleased (branch `change-set-5`, schema version 13): Sterling's feedback and more, as one release
**Merging this upgrades the live database (schema 13: new columns, and the `memberships` table is rebuilt so a role can be "participant"; every existing row is kept). Take a fresh Backup first and wait for the go.** Starting values of every new setting equal how the app worked before, so nothing changes by itself.
- **Fixed: inside a watch party, three pages were really showing the main contest's data.** The **Activity** page showed the whole site's activity to a site admin (and failed for a host), the **Honorable mentions** results tab showed the main contest's picks, and the honorable-mention star saved to the main contest. All three now use the party's own address (`PLACE_API` in `client/src/place.js`), and a test fails if a place route is ever left out of that list.
- **Fixed: a watch party's Overview** no longer says "Could not load the overview" when the party has no judging round.
- **Films that won't play.** Films, set up: **Check the films with archive.org** looks at every film and lists the ones archive.org can't play (removed, hidden, restricted, no video). Reviewers now see a clear message instead of a blank box, can still score, and can **Skip this film for now**.
- **Import:** a blank Eligible cell now means yes ("yes" and blank are imported, "no" is skipped, anything else such as "maybe" is skipped and listed).
- **Main contest:** reviewers per film is a setting (2 as before, or any number up to 100, or everyone), and **Hand out to more reviewers** raises it after the films are handed out, until the finalists are chosen.
- **People:** **Remove person** takes someone out of everything (sign-ins, links, roles in every place, emails). They are deleted if they never held a film, otherwise kept hidden so the results do not change; adding the same email again brings them back, after a confirmation.
- **Sign-in links:** emailed links can be **one-time or reusable** for 1 to 7 days (Settings → Sign-in links; a choice per person when sending). Administrators always get one-time links. The "films are ready" emails and "Email me a link" follow the setting.
- **Settings → Defaults:** the starting values for new watch parties, for adding people and for imports.
- **Watch parties:** a new **Participant** role (scores a film from a phone while it plays on the big screen; rating-first screen with a **Show the film** switch, whose starting state the host chooses); a party **without judging has no judges** (switching judging off asks first and removes the judge role); a party made after the finalists were chosen **rates just the finalists**; the site admin's Overview has an **All places** list.
- **Watch-party people stay in their party:** someone who only belongs to watch parties can't open the main contest (they are sent to their own place).
- New routes `GET|PUT /api/admin/site-settings`, `DELETE /api/admin/users/<id>`, `GET|POST /api/admin/films/check`, `POST /api/admin/distribute/more`, `GET /api/films/next?skip=`; new setting keys and error codes in `API_CLIENT_SERVER.md`.

## Unreleased (branch `deploy-name-pr-title`)
- **Deploy names in Railway are readable again.** A deploy started by a merged pull request was named "Merge pull request #6 from ..."; it is now named after the pull request's title, with its number ("a7110b2 Add the audit trail and tighten administrator sign-in (schema 12) (#6)"). Other commits are named by their subject as before. No app change.

## Unreleased (branch `security-batch-2`, schema version 12): the audit trail and sign-in rules (security audit M5 and M2)
**Merging this upgrades the live database (schema 12: two additions, nothing existing is changed). Take a fresh Backup first. It also changes how administrators sign in: read "Administrators" below before deploying.**
- **Audit trail.** New table `audit_log` and a **Data → Activity** page (site admin: the whole site; a party's host: that party), searchable, filterable, with a CSV. Every sign-in, refused sign-in and privileged action is recorded: who, when, where from, what and about whom (inviting people, links issued, emailed or cancelled, roles, restore, delete-all, empty, imports, party create/close/delete, members, settings, hand-out, finalists, emails sent). Links, tokens, passwords and comments are never recorded. Rows are kept about 13 months. It is not in backups or the database browser, and a restore leaves it alone.
- **Administrators sign in with emailed one-time links** whenever email is set up (not in local development): an administrator's reusable link is refused at sign-in and none is issued for one. Reviewers and judges are unaffected. To get back in when email is down, set `ALLOW_ADMIN_REUSABLE_LINKS=1` on Railway, use `print_db.py --invite`, then unset it.
- **Reusable links** now default to 7 days (was 30), and each use is counted: the People page shows "used N times (last ...)".
- **A recent sign-in for destructive actions.** Restore, delete-all assignments and ratings, empty the films, delete a party, change someone's roles and issue a reusable link need a sign-in from the last 15 minutes (when email is set up); otherwise a banner offers to email a fresh link. `REQUIRE_FRESH_LOGIN=0` turns it off.
- New environment variables `ALLOW_ADMIN_REUSABLE_LINKS` and `REQUIRE_FRESH_LOGIN`; new routes `GET /api/admin/activity[.csv]`; new error codes `admin_needs_email_link` and `reauth_required`. See `API_CLIENT_SERVER.md`.

## Unreleased (branch `deploy-approval`): deploy approval (security audit M1)
- **A deploy now waits for approval.** The `deploy` job runs in the GitHub environment `production`: it stops until a required reviewer approves it (Actions → the run → Review deployments), only `main` may deploy there, and `RAILWAY_TOKEN` is read from that environment's secrets. Together with the new ruleset on `main` (pull request and the `Python tests` and `Build React client` checks required, no force pushes, no deletion) a single stray push or stolen login can no longer change production on its own. Nothing else changes: the deploy itself is as before.

## Unreleased (branch `security-batch-1`): from the security audit
First batch of `SECURITY_AUDIT_2026-12-23.md` (findings M4, L1, L8 and the audit part of L4). No schema change.
- **Vite 7.3.8** (the development server had a critical advisory; `npm audit` now reports nothing).
- **Headers.** Every `/api/` response is `Cache-Control: no-store`; new `Permissions-Policy` and `Cross-Origin-Opener-Policy: same-origin`; and a **stricter Content-Security-Policy in report-only mode** (nothing blocked) that reports to the new `POST /api/csp-report`, which writes one cleaned log line. After a few days with no `csp.report` lines in the log the strict policy can replace the enforced one.
- **Film player sandbox.** The archive.org `<iframe>` gets a `sandbox` (scripts, same-origin of archive.org, presentation and pop-ups allowed; no navigating the page) and `allow="fullscreen; autoplay; picture-in-picture"`.
- **Link detection** in film descriptions no longer uses a global regular expression with `.test()` (it could skip some links); the text is split once and every second piece is a link.
- **CI.** A new `Dependency audit` job (`pip-audit`, `npm audit --omit=dev --audit-level=high`) on every push and pull request and every Monday. It does not block the deploy.

## Unreleased (branch `danger-zone-split`)
- **Emptying the films is now two separate steps.** New **Delete all assignments and ratings** in the danger zone (`POST /api/admin/db/reset-all`, type `RESET ALL`): in *every* place (the main contest and all watch parties, closed ones too) it deletes every assignment, rating, comment, honorable mention and finalist and forgets the automatic emails, and keeps the films, people, roles and settings. **Empty the film database** (`POST /api/admin/db/empty`) now deletes **only the films** and is refused (409 `still_handed_out`, with the counts) while any assignment or rating exists anywhere, so the two are done in order. **Reset distribution** is unchanged and still resets one place (on the main page it now says "main contest only"). No schema change.

## Unreleased (branch `honorable-star`)
- **The honorable-mention star is beside Submit, not at the bottom.** The star panel under the scores (which needed scrolling) is gone. A gold star button now sits next to the top **Submit** button, in the first screen. Hovering it (or tabbing to it) says what it will do: "Make this my honorable mention", "... (replaces <film>)", "This is your honorable mention. Click to remove it." or, when it can't change, why. After a change a short message says what happened ("Saved · moved from <film>", "Honorable mention removed"). The top button now says **Submit** (it still moves on to the next film; a rated film says **Update scores**) and the bottom button keeps **Submit & Next**. No server or API change.

## Unreleased (branch `honorable-mentions`, schema version 11)
- **Honorable mentions.** Every reviewer and judge, in the main contest or a watch party, can pick one film they hold as an honorable mention (a star panel under the scores on the rating screen; it saves on its own and never changes a score, ranking or finalist). The pick is per place and per round (a person who reviews and judges can have one of each); choosing another film replaces it. A reviewing pick locks when the finalists are chosen (like reviewing scores); a judging pick can always be changed. **My films** marks the picked film with a gold card and a note at the top. Admins and hosts get a third tab, **Honorable mentions**, on Reviewing → Results and Rankings (reviewers' picks) and Judging → Results and Rankings (judges' picks): films ranked by number of picks with who picked each, who hasn't picked yet, and a CSV.
- **Database.** Schema version 11 adds one table, `honorable_mentions` (nothing existing is touched). It is in backups and restores, and is cleared with the hand-out, the films, a taken-off film or a deleted party. **Merging this to `main` runs the migration on the live database**: take a fresh Backup first (a simple additive step, but the rule is the same as for every schema change).
- **API.** New `GET|PUT|DELETE /api/me/honorable-mention`, `GET /api/admin/honorable-mentions[.csv]`; `GET /api/films/<id>` and `/next` gain `honorable_mention`, `GET /api/me/films` gains `honorable_mention`. See `API_CLIENT_SERVER.md`.

## Unreleased (branch `score-submit`)
- **A second Submit button beside the score.** The *Submit & Next* / *Update scores* button also sits under "Your score" at the top of the score panel, so after the last category there is no scrolling down to the bottom to submit; the one at the bottom is still there. Both do the same thing, and "Saved just now" shows by both.

## Unreleased (branch `thumbnails`)
- **Film cards show archive.org's own thumbnail.** My films and My ranked films now use the picture archive.org keeps for each item (a small landscape frame) instead of a card drawn from the title; the cards are landscape to suit it. An item with no thumbnail (archive.org answers with a stock "not found" picture, which the page recognises by its size) or an image that fails to load falls back to the drawn card. The browser fetches the pictures from archive.org directly, as it already does for the player. No server change.

## Unreleased (branch `topbar-account`)
- **The top bar stays on one line.** The signed-in address, the role pills and Logout moved into a small account menu (the round initial at the right of the bar; Escape or a click elsewhere closes it), beside the place switcher and the theme button. Before, they didn't fit next to the page buttons on a normal screen and wrapped onto a second row.

## Unreleased (branch `ci-node24`)
- **CI actions moved to their Node 24 releases.** GitHub warned that `actions/checkout` and `actions/setup-node` (v4) run on the deprecated Node 20 and were being forced onto Node 24. `checkout` is now v6.0.2, `setup-node` v6.3.0 and `setup-python` v6.2.0, still pinned to full commit SHAs.
- **The client is now built with Node 26** (the current LTS; Node 20 reached end of life in April 2026): `node-version: "26"` in the build and deploy jobs and `FROM node:26-slim` in the Dockerfile. `vite build` was run under Node 26.15.1 first and builds the same way.

## Unreleased (branch `reel-style`): the "Reel" look
A film-site look for every page (dark by default on a dark device, with a matching light theme), built from the mockups. No server or API change.

- **Colours and type.** New tokens in `client/src/theme.css` (dark: near-black slate with a green accent; light: cool grey with a deeper green), three category colours (`--cat-aesthetic` orange, `--cat-sound` violet, `--cat-appeal` blue) and two fonts, Bebas Neue for titles and DM Sans for text. The fonts are the `@fontsource` npm packages, so they are served by the app itself and no visitor's address goes to a font service.
- **Shared styles.** New `client/src/reel.css` styles the plain elements (buttons, fields, tables, headings, focus rings) so every page gets the look, plus the classes the screens use. The old `<style>` block inside `App.jsx` is gone.
- **Screens.** A new top bar (wordmark with the three category dots, Rate / My films / My ranked films / Admin, place switcher, theme button as an icon); the rating screen is two columns (the film and player on the left, a sticky score panel on the right with a score ring and a colour per category); **My films** is a poster grid with filter chips (posters are drawn from the title; archive.org thumbnails could replace them); **My ranked films** is a ranked list with big rank numbers; the sign-in pages sit in a centred card; the watch-party banner uses the shared banner style; admin pages keep their layout with the new look and a scrolling menu row on phones.

## 2026-12-21: watch parties, schema version 10
Watch parties: the main contest becomes party 1 and any number of parties run the same way beside it. Plan: `CHANGES_DRAFT_4.md` (temporary, never committed). Deployed on 2026-12-21; the live database was upgraded in place on first start (`db.migrated version=10`) after the migration was rehearsed on a real backup.

- **Watch parties.** The site admin creates a party (Admin → Set up → Watch parties: name, optional date, first host's email, member cap, judging on or off) and can close and reopen it (read-only while closed) or delete it (type its name). A party has its own people, films handed out, ratings, finalists, settings and emails; the films are the same shared set. One person can be in several places with separate roles, and rates the same film once per place (never combined).
- **Hosts.** A host adds reviewers, judges and other hosts by email (People page), hands the films out, chooses the finalists, sends the party's emails and sees the party's results, comments and CSVs, for their party only. A host can never issue a reusable sign-in link or end a session, only email a one-time link to a member (1 a minute, 5 an hour; the email names the party and its host); adding an email that already has an account looks identical to creating one; a party holds at most 100 people (the site admin can raise it); a party always keeps a host.
- **Per-party settings.** Reviewers per film (a number, or *everyone*; fixed when the films are handed out), the number of finalists, watch time, and a **judging round on/off** switch (off: no finalists, no Judging pages, no judges' emails; refused once a finalist exists; judges you added are kept). The main contest stays at 2 reviewers per film with judging on.
- **A new access layer** (`server/access.py`): every `/api/` route has exactly one access class (public, signed-in, member, host, site admin) and a test fails if one doesn't; someone outside a party gets 404 for it; a closed party refuses every write (409 `party_closed`). Everything that belongs to one place is built bound to a party (no default), and a test fails if a route reaches for the main contest's repositories or services directly. `server/tests/test_party_access.py` tries every place route as a stranger, a member and host of another party, a member and host of this party and a site admin.
- **Addresses.** The rating screens and the host's pages are served at the old addresses (`/api/...`, the main contest, unchanged) and at `/api/parties/<id>/...`. `#/p/<id>/...` is a party in the browser; today's `#/...` links (and links in emails already sent) still mean the main contest. `GET /api/me` gains `places` and `last_party_id`; `PUT /api/me/place` remembers the place used last, where the person lands after signing in. New routes: `/api/parties` (list, create), `/api/parties/<id>` (get, rename, delete), `.../close`, `.../reopen`, `.../members` (list, add, set roles, remove, email a link).
- **Emails.** Per place: a party's films-ready and films-to-judge emails go to its people, and its "all films reviewed" and "judges are done" emails to its hosts (the main contest's still go to the site admins). Each names the party and its host, links into the party, and sets the person's last place so their sign-in lands there.
- **Backups and restore.** Format 2, schema 10: backups hold every place (`parties`, `memberships`, `finalists`, a `party_id` on assignments, ratings and settings). Backups from any older schema still restore (everything lands in the main contest). The restore report and the "restored" emails are grouped by place; a party missing from the backup is reported gone and its people are told. *Empty the film database* now empties every place.
- **Database (schema version 10, one migration).** New `parties`, `memberships`, `finalists`; `assignments`, `ratings`, `settings` and `notifications` gain `party_id` (part of their key) and are rebuilt, with every id, date and counter kept; `users` gains `last_party_id` and loses `is_reviewer` / `is_judge` (now memberships of party 1); `films` loses `in_judges_pool` / `added_by_hand` (now finalists of party 1). Everything existing moves into party 1 and nothing visible changes; the whole migration is one transaction with a foreign-key check. `server/tests/test_party_migration.py` upgrades a populated schema-9 file row by row.
- **Tools.** `tools/rehearse_migration.py BACKUP.json` rehearses the schema 9 → 10 migration on a copy of a real (schema-9) backup and compares every table, rating, assignment, finalist, role, setting and id counter before and after; `tools/demo_parties.py` builds a demo database (a main contest and two parties) and prints a sign-in link for each person (`.claude/launch.json` has a "Demo (watch parties)" server).
- **API contract.** `API_CLIENT_SERVER.md` has a new *Places* section, the party and member routes, `places` on `/api/me`, the new settings, `judging_off` / `party_closed`, and the restore report's `places`. `POST /api/admin/db/empty` now also reports `finalists`.

## Unreleased (branch `ci-deploy`)
- **Deploys now come from GitHub Actions, after the tests pass.** A new `deploy` job in `.github/workflows/ci.yml` runs only on a push to `main` in `internetarchivecanada/ia-ratings`, after the Python tests and the client build succeed, and uploads the code to the Railway service with the Railway CLI (`railway up`, pinned to `@railway/cli@5.77.1`) using the repository secret `RAILWAY_TOKEN` (a Railway project token). A failing test run now blocks the deploy. Reason: after the repository moved to the `internetarchivecanada` organization, Railway's own GitHub integration could not be pointed at it from the project owner's login. The Railway service's old GitHub source should be disconnected so a push doesn't deploy twice. Production URL (<https://ia-ratings.org>) recorded in `README.md` and `CLAUDE.md`.

## Unreleased (branch `finalists-findability`)
- **The confirmed finalists can still be edited until the judges are given them.** *Remove* and *search all films to add one by hand* stay available on the finalists list after confirming (any film, including those below the cut-off), via `PATCH /api/admin/judges-pool`; once *Give the finalists to the judges* has been pressed the list is fixed (409 `finalists_given`), as before.
- **Choosing finalists is easier to find.** The draft finalists (the top films for the saved number, or the reason it can't be made yet) now show as soon as Progress and Pooling opens, with the *Remove* buttons and the *search all films to add one by hand* box in view, instead of only after pressing Preview. When every film is reviewed a button at the top of the page jumps to the finalists section, which sits below the long People and Films tables.

## Unreleased (branch `round3-finalists`, round-3 steps 18 and up)
From the note of 2026-12-15 on issue 2 (plan: `CHANGES_DRAFT_3.md`, never committed). One commit per step.

### Step 18: words
- **One set of status words** wherever people read them: *not opened* (grey, was *assigned* / *unseen*), *opened* (was *seen*) and *rated* (was *submitted*). Only the labels changed: the stored values and the API still say `assigned` / `seen` / `rated`.
- **"Finalists" instead of "judges' pool"** on every screen, email and the `rankings.csv` heading (the column is now `finalist`), and the judges' round is called **Judging** (progress bars, My ranked films, the Results filter, `GET /api/me/results` `label`). Internal names (`in_judges_pool`, `/api/admin/judges-pool`, the round `judges`) are unchanged, so the API and old backups keep working.

### Step 19: sorting, the number of finalists and the cut-off line
- **Sorting the Ratings table by Round** now orders the rows inside each round by total, highest first (then film title). Before, rows inside a round were in no useful order.
- **The number of finalists is a setting** (default 20), on a new admin **Settings** page (Set up): `GET|PUT /api/admin/settings`. The finalists preview starts with it.
- **A cut-off line** is drawn below that many films on the Results films table when it is sorted by rank and not filtered.
- Schema version 7 (`settings`); it is part of backups and restored with them.

### Step 20: the admin menu and the Judging section
- **Admin menu:** Reviewing has **Progress and Pooling** (the old Progress page with the finalists chooser below it) and **Results and Rankings** (the old Results page: Films and Ratings, reviewing round only). A new **Judging** section has its own **Progress and Pooling** (the judges' progress, giving the finalists to the judges, their email panels) and **Results and Rankings** (the finalists ranked by the judges' average, and the judging ratings). The old *Rankings and pool* page is gone, split between the two Progress and Pooling pages; the "all films reviewed" email's link to `#/admin/results` still works.

### Step 21: hand-out and email are separate, and finalists can be added and removed by hand
- **Handing out the films no longer emails anyone, and neither does confirming the finalists or giving them to the judges.** The tick-box is gone. The reviewers are emailed with their own button (*Email the reviewers their films*, Reviewing → Progress and Pooling) and the judges with theirs (*Email the judges their films*, Judging → Progress and Pooling). `POST /api/admin/distribute`, `/judges-pool` and `/judges-pool/assign` no longer take `email` or return `emails` (an old flag is ignored); the once-only record and the *send again* buttons are unchanged.
- **Choosing the finalists is a draft you finish.** After previewing the top films the admin can **remove** any of them and **search all films** (title, creator, identifier) to **add one by hand**, then confirm. `POST /api/admin/judges-pool` takes `{count, add?, remove?}`; the tie rule still applies to the top `count` (hand-adding the tied films is the way out of a tie), and it still waits for every film to have both reviews. Added films are marked **added by hand** on the admin pages (never shown to judges).
- **Confirming no longer gives the films to the judges.** It marks the finalists and closes reviewing; *Give the finalists to the judges* (`.../judges-pool/assign`) is its own step on the Judging page, and the Overview says when that is the next thing to do.
- Schema version 8 (`films.added_by_hand`).

### Step 22: watch time remaining
- **Reviewers and judges see how much film time they have left**, at the end of the "X of Y rated" bar (and on My films): for example "about 2 h 40 min left + 1 film of unknown length", rounded to the nearest five minutes. It adds up the running times of the films the person hasn't rated yet (a closed reviewing copy no longer counts) and is hidden when no length is known. It updates after every rating.
- **Running times come from archive.org** (the longest video file's length, else the item's `runtime`), looked up in the background right after an import and on demand with *Look up the missing ones* on the Films page (`POST /api/admin/films/lengths`, which shows how many films have a length). Films archive.org gives no length for are counted, not timed. Schema version 9 (`films.duration_seconds`).
- **An admin switch** on Settings turns the figure off for everyone (`watch_time_enabled`, on at the start); turning it off hides it and loses nothing. `GET /api/me/films` carries `watch_time`.

## Unreleased (branch `restore-notify`)
- **After a restore, people are told what happened.** Before it applies a backup, the app now takes a read-only snapshot of who has rated what; afterwards it compares (people matched by email, films by identifier) and: shows the admin a **report** under the restore box (before/after counts, who has to rate again, whose scores went back and by how much, who no longer has an account, what happened to the judges' pool, a message to copy), and, with a **tick-box on the restore confirmation** (on when email is set up; `?email=false` in the API), **emails everyone who has a role** their own fresh one-time link and only what applies to them. Judges are told the pool is gone/back/different, reviewers that reviewing reopened or closed. A new notification kind `restored` with its own panel, resend buttons and an Overview row. Ratings that can no longer be redone (a reviewing copy once the pool exists) are counted, not asked for.
- **The record of automatic emails survives a restore where it still holds.** The restore used to wipe it, so the pages offered to send "films are ready" and the like again to people who already had them. The `sent` rows are put back where the restored data still has what the email announced; the rest are left unsent.
- **Emailed backups are switched off by a restore, and the admin is told.** The settings point at user ids so they can't survive, and the password is never stored. The admins who had them on get a visible "switched off by a restore, set the password again" note on the card and the Overview and in their email; saving a new password clears it.
- Schema version 6 (`notifications.payload`, per-person content for the restored email). Backups from versions 1 to 6 restore.

## Unreleased (branch `fix-email-throttle`)
- **Fix: "A link was emailed to this person less than a minute ago" on the automatic emails.** The once-a-minute and five-an-hour limit per person is meant for the public "Email me a link" box and the admin's *Email link* button, but it also applied to the automatic emails. So anyone who got two of them close together (an admin who is also a judge, or someone testing alone), or who pressed *Send again* soon after a successful send, had the second one refused. The automatic emails are now exempt (they are sent by the app itself, paced and once per kind), and **they no longer cancel the person's earlier links** (a person with two roles can open either email). The throttle still applies to the button and the box.
- **Every email failure is now logged.** A failure was shown on the admin page but written to the log only when Resend itself refused. Now each is a `WARNING` line (`notification.failed kind=… user_id=… reason=…`), queueing is logged (`notification.queued …`), and a failed emailed backup logs its reason. People are identified by id, never address; links and keys are never logged. A new "Reading the logs (Railway)" section in `CLAUDE.md` says where to look and what to search for.

## Unreleased (branch `round-2-emails`, round-2 steps 12 to 17)
Everything from your list of 2026-12-02: automatic emails, Results tables and emailed backups. One commit per step.

### Step 17: the Overview shows the emails
- The admin **Overview** has an **Emails** box: the four automatic emails (films are ready, all films reviewed, films to judge, judges are done) with how many went out, are waiting or failed, and the admin's own emailed backup (off, or how often and when the last one was sent). **Needs attention** lists failed emails (with who) and a failed backup, with a link to the page that fixes it.
- Documentation: the status notes at the top of `README.md` and `CLAUDE.md` now describe both rounds; this branch's changelog entries cover steps 12 to 17.

### Step 16: emailed backups (item 6)
- **Each admin can have a backup emailed to them** on a schedule (**daily** or **weekly**, about 03:00 UTC, weekly on Mondays) and with a **Send me one now** button, from a new **Emailed backups** card on Exports and safety. A **password is required** (12 to 200 characters): the switch and the button stay off until one is saved. Routes: `GET|PUT /api/admin/backup-email`, `POST /api/admin/backup-email/send`.
- **The file is an encrypted web page** (your choice, option B): the backup JSON, which is exactly what the Backup download holds, is gzipped and encrypted with AES-256-GCM under a key made from the password (PBKDF2-SHA256, 600,000 rounds), inside one `.html` file. A person double-clicks it, types the password, and downloads the JSON, then uses Restore. It works offline in any current browser, with nothing to install, and shows a clear message for a wrong password. Checked in a real browser with the production key strength, and by running the page's own script in Node in the tests.
- **The app never stores the password**, only the key derived from it; it is never returned by the API, never in a backup, never in the email. A forgotten password is replaced by setting a new one. This adds one dependency, `cryptography`.
- **The only email with an attachment** (`ResendMailer.send(..., attachments=...)`); the tables in the other emails stay in their bodies. A backup over 30 MB is refused with a clear message.
- **A timer** (one in-process thread) sends due backups: each is claimed atomically so two runs send one; a backup missed while the app was down is sent once on the next start; a failure is recorded and retried in an hour; someone who is no longer an admin has theirs switched off. New settings: `BACKGROUND_WORKERS` (default on) and `BACKUP_CHECK_SECONDS` (default 300).
- **Schema version 5** (`admin_backup_settings`): internal (hidden from the DB browser and backups, wiped by a restore). The backup code is now shared (`build_backup`) by the download and the emailed copy. (The earlier Google Drive backup branch was dropped, as agreed.)

### Step 15: the Results page (item 8)
- **A new admin page, Results**, with three tables you can search, sort and download: **Films** (rank, average in each category and in total, reviews), **Ratings** (every rating: last saved with an *edited* mark, person, round, film, the three scores, total, comment; filter by person, round and "has a comment"; search film, person or comment; sort by any column; pages of 50) and **Judges' results** (the pool by the judges' average, with the reviewers' total beside it). Comments are visible to admins only.
- **Each table has a Download CSV that follows the filters and order on screen**; the ratings CSV has every matching rating, not only the visible page. New routes: `GET /api/admin/results/films` (+ `.csv`) and `GET /api/admin/results/ratings` (+ `.csv`); the judges' table uses the existing `/api/admin/judges-pool/results`. `%` and `_` in a search match themselves. Equal values in the films table stay alphabetical whichever way it is sorted.
- Rankings and pool no longer shows the long ranking tables (they are on Results); it keeps the pool preview and confirmation and the email panels, and links to Results. The CSV buttons on Exports and safety remain.

### Step 14: the emails to admins (all films reviewed, the judges have finished)
- **All films reviewed (item 3).** When a reviewing rating is saved for the first time and every film now has both reviews, **every admin** is emailed (each with their own one-time link) the ranked table: rank, title, creator, **average in each category**, average total and number of reviews. **The table is in the email itself and nothing is attached** (your decision). HTML table plus a plain-text copy. Gmail cuts a message off at about 102 KB, so the rows stop at 90 KB and the email then points to the Results page; 300 films come to about 75 KB. Sent once: editing a rating afterwards, or adding a film later, doesn't send it again.
- **The judges have finished (item 5).** When the last judge saves the last pool film, every admin is emailed the pool ranked by the **judges'** average (with the average in each category and the reviewers' total beside it), sent to admins only (your answer to Q3).
- A rating never fails because an email couldn't be queued; without email set up nothing is recorded and the admin can send the email later (*Send it now* on Rankings and pool). Resetting the distribution forgets them so they can fire again.
- `GET /api/admin/rankings`, `rankings.csv`, `GET /api/admin/judges-pool/results` and its CSV gain the **average in each category** (`category_averages`; extra CSV columns). `POST /api/films/<id>/ratings` also returns the `round`. `GET /api/admin/notifications` gains `audience` per kind.
- Rankings and pool shows an **Email to admins** panel for each (sent / failed, reasons, send again).

### Step 13: the reviewer and judge emails
- **Handing out the films emails each reviewer** (item 2): a note that the films are ready, their own one-time sign-in link, and the list of their films (links to each; how to come back with "Email me a link"). Each email goes to one person, with their own link, and only to reviewers who were handed films. `POST /api/admin/distribute` takes `{"email": false}` (default true) to hand out silently; the response has `emails: {queued} | {skipped: "not_requested" | "not_configured"}`. Without email set up the films are still handed out.
- **Confirming the judges' pool emails each judge** (item 4) their own link and the films to judge: **alphabetical, with no scores or ranks** (your answer to Q1: judges aren't told the ratings, and the order itself would show them). `POST /api/admin/judges-pool` and `.../judges-pool/assign` take the same `email` flag; a judge added later is emailed when the pool is assigned again, those already emailed are not.
- Resetting the distribution or emptying the database forgets the sent emails (so they can go out again); clearing the pool forgets the judges' emails.
- **Admin pages.** The hand-out and pool confirmations have a tick-box (on when email is set up; the pool one also states that confirming locks the reviewers' scores). Progress and Rankings and pool show an **Emails to reviewers / judges** panel: sent / failed / waiting, the reason for each failure, and *Send the lists now*, *Send again to the N failed*, *Send to everyone again*.

### Step 12: adding a person sends nothing; the record of automatic emails
- **Adding a person sends nothing (item 1).** `POST /api/admin/users` creates the account and stops (`link` is `null`). The two choices are now opt-ins: `show_link: true` (a reusable link, once, with `expires_at`) and `send_email: true` (an emailed one-time link). The People page has an **After adding** choice (default: just add the account) and an **Emails** column showing each person's automatic emails with Retry for a failed one.
- **Schema version 4: `notifications`.** One row per `(kind, person)` for the automatic emails (`reviewers_ready`, `all_reviewed`, `judges_ready`, `judges_done`), unique so each is sent once; status `waiting` / `sent` / `failed` with Resend's reason. Internal: hidden from the DB browser and backups, wiped by a restore.
- **A background sender** (`NotificationService`) sends the waiting emails one at a time with a pause (`EMAIL_MIN_INTERVAL`, default 0.6 s), waits out a Resend 429 and retries, records each outcome, throws away the unsent link of a failure, and carries on with waiting rows at startup. **Each person gets their own email with their own one-time link** (a shared message would share one login). `GET /api/admin/notifications` and `POST /api/admin/notifications/<kind>/send` (`only`: unsent / failed / all, optional `user_ids`) show and drive it. The emails themselves arrive in the next steps.
- `MailError` now carries Resend's HTTP `status` and `retry_after`.

## Unreleased (branch `my-ranked-films`, round-2 step 11)
Sterling's "make sure My ranked films does work", for everyone.
- **What was wrong.** The page only listed *pool films a judge had rated*, so before a pool existed, or for a reviewer (who isn't a judge and got a 403), it said "0 of 0 films", even if they had rated films. The top-bar button was also judge-only.
- **`GET /api/me/results` (+ `.csv`) is open to every reviewer and judge** and now returns `{"rounds": [...]}`: one block per round the person holds films in (reviewing first), each `{round, label, assigned, rated, complete, locked, films}`. Each round is ranked on its own by the person's own total (ties share a rank, alphabetical) and the two are never mixed. This replaces the old shape (`pool_size`, `rated`, `complete`, `films` at the top, judges only). `locked` marks the reviewing round once the judges' pool exists. The CSV has a `round` column (`?round=reviewers|judges` for one).
- **Page.** Every reviewer and judge gets the **My ranked films** button. A card per round shows "N of M rated", a Download CSV link and the table (rank, film, three scores, total, comment) with an **Edit** link per film (**View** when locked); "Download all rounds" appears when there are two. With nothing rated it says "You haven't rated any films yet. Start rating" instead of "0 of 0". The "all rated" and "reviewing closed" notices link to the page. A judge is still taken there after their last film.
- Test file `test_judge_results.py` is now `test_my_results.py`.

## Unreleased (branch `editable-scores`, round-2 step 10)
Scores can be changed after submitting, and the reviewing round closes when the judges' pool is chosen.
- **Create or replace.** `POST /api/films/<id>/ratings` creates the rating the first time and replaces it on later saves (all three scores and the comment, in one transaction; `updated_at` is set; the status stays `rated`, `rated_at` keeps the first time). The response gains `saved`: `created`, `updated` or `unchanged` (saving what is already stored changes nothing, so it is never shown as an edit). Two saves at once leave one whole rating. The old "409 already submitted" is gone.
- **The reviewing round closes when the judges' pool exists.** From then on a reviewing copy can't be added or changed: 409 with `code: "reviewing_closed"`. Films and `GET /api/me/films` rows carry `locked`; `GET /api/films/next` skips closed unrated reviewing films and answers 404 `reviewing_closed` if only those remain. Judging copies are never locked. Clearing the pool or resetting the distribution reopens reviewing.
- **Rating screen.** No more "Are you sure?" pop-up. A line under the button says scores can be changed later from My films (for reviewing copies: "until the judges' pool is chosen"); after a first save the next film starts with "Saved <film> (27) · Change". A rated film opens **editable** with the saved scores and comment and an **Update scores** button (it stays on the page: "Saved just now"). A locked copy shows a "Reviewing is closed" banner with a link to the judging copy, disabled controls and no button. My films marks locked copies.
- Admin: the Results page's "edited" mark (`updated_at`) comes later, with the Results tables.

## Merged to `main` (branch `rounds-in-db`, round-2 step 9)
Separate ratings per round: the database part of "a person who is both a reviewer and a judge needs separate scores for each status". Nothing about scores being editable yet (that is step 10).
- **Schema version 3.** `assignments` is keyed by `(user_id, film_id, round)` and `ratings` gains `round` and `updated_at` and is unique on `(user_id, film_id, round)`. SQLite can't change a key in place, so the migration **rebuilds both tables**, copying every row (ratings take the round of their assignment, `reviewers` if there is none; `updated_at` = `created_at`). An existing version-2 database is upgraded at startup with its data untouched; foreign keys are off during migrations and checked afterwards (the upgrade is aborted only if it would add broken references, so an already-dangling row can't stop the app booting). A restore of a pre-v3 backup fills in the rounds the same way.
- **A judge who also reviewed a pool film now rates it again, separately.** This reverses the earlier rule ("keeps the reviewing rating and does not rate it again"). Confirming the pool gives every judge a judging copy of every pool film; their reviewing rating stays as it is and is never counted as a judging rating. Reviewers' averages and the ranking use reviewing-round ratings only; the judges' results, a judge's own ranked list (`/api/me/results`) and "judges done" use judging-round ratings only.
- **API.** `GET /api/films/next` gives reviewing films before judging films; films carry `round`. `GET /api/films/<id>?round=` and `POST /api/films/<id>/ratings` (`round` in the body) choose a copy (default: the reviewing copy if the person has one, else the judging copy; 400 for a bad round, 404 for a round they don't hold). `GET /api/me/films` has one row per assignment (a pool film appears twice for a reviewer-and-judge). `DELETE /api/admin/assignments/<user>/<id>` needs `?round=` if the person holds the film in both rounds. `ratings.csv` gains a `round` column; `/api/me/results` rows are always `round: "judges"`.
- **Client (only what is needed to keep working).** `#/film/<id>/judges` opens the judging copy; My films lists both copies with their own links, bars and statuses; submitting sends the film's round; the admin's remove button names the round. No redesign yet.

## Merged to `main` (branch `self-service-link`)
- **"Email me a link" on the signed-out page.** A person who lost their link, or whose link expired, enters their email address and gets a new one-time link, without asking an admin. New public routes `GET /api/auth/options` (is email set up) and `POST /api/auth/request-link` `{"email"}` (5/min and 20/hour per client). The answer is the **same 202 message for every address** (registered, unknown, throttled, send failed) and doesn't wait for the send, so it can't be used to find out who is registered; unknown addresses get no mail and no account is ever created. The per-person limits (1/min, 5/hour) and the link rules (once, 7 days, built from `PUBLIC_URL`) are the same as for admin-sent links. The form shows only when email is set up, on the signed-out page and under a failed sign-in. Admin-issued reusable links remain as a fallback.
- Fix (CI failure on the first push of the above): the per-person "1 email a minute / 5 an hour" check and the recording of the new token were two steps, so two simultaneous requests for the same person could both pass the check and both send. They are now one step under a lock (the network send stays outside it); a test fires 8 simultaneous sends and expects exactly one.

## Merged to `main` (branch `email-login`)
- **Emailed one-time sign-in links** through Resend. Admin → People: the Invite form has **Email them a one-time link** (on when email is set up), each person has an **Email link** button, and **Send a test email to me** checks the setup. New routes: `POST /api/admin/users/<id>/email-link`, `GET /api/admin/email`, `POST /api/admin/email/test`; `POST /api/admin/users` accepts `send_email: true`; `GET /api/admin/users` rows gain `email_link` (pending / used / expired). The emailed link (`<PUBLIC_URL>/signin#<secret>`) works **once** and for 7 days; the Sign in button, not opening the link, uses it up, so mail scanners can't. Only the SHA-256 is stored; a newer link cancels the person's earlier unused ones; sending one leaves their reusable link and logins alone. Built only from `PUBLIC_URL` (never the Host header). At most 1 email a minute and 5 an hour per person. A refused or failed send is reported to the admin and leaves no live link. Settings: `RESEND_API_KEY`, `EMAIL_FROM` (+ `PUBLIC_URL`); unset means email is off and invites work as before. Local dev prints the email in the server log.
- **Schema v2** (`email_login_tokens`) and the migration machinery moved onto `main`'s line: `_SCHEMA` stays version 1, later changes are `_MIGRATIONS` steps, an existing version-1 database is upgraded in place at startup. A restore now accepts a backup from any schema version 1..current and no longer restores `schema_migrations`. `email_login_tokens` is internal (hidden from the DB browser and backups; a restore deletes it). **`scheduled-backups` still uses version 2 for its backup tables and must be rebased: its migration becomes version 3.**
- Fix: People page status messages (roles updated, link cancelled, ...) disappeared immediately because reloading the list cleared them.

## Unreleased (branch `security-hardening`, proxy hops)
- `TRUSTED_PROXY_HOPS` is now `2` in the Dockerfile. Railway's sign-in log showed `X-Forwarded-For: <client>, <proxy>`, so there are two proxies in front of the app; with `1` the sign-in rate limit counted a Railway proxy's address, so everyone would have shared one 10/minute, 50/hour limit. With `2` it counts the person's own address.

## Unreleased (branch `security-hardening`)
From the security audit (the sign-in link lifetime is deliberately left for later).
- **Browser security headers** on every response: a minimal Content-Security-Policy (`script-src 'self'`, `object-src 'none'`, `base-uri 'self'`, `frame-src https://archive.org`, `frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Strict-Transport-Security: max-age=15552000` (not in the local dev entrypoint). Another site can no longer frame the admin panel. The inline theme script moved to `client/public/theme-init.js` so the CSP can forbid inline scripts.
- **Removed** `POST /api/admin/users/<id>/make-admin` and `/revoke-admin`: the latter let an admin remove their own admin role and lock themselves out. `PUT /api/admin/users/<id>/roles` (which refuses that) does the job; the CLI `--make-admin` / `--revoke-admin` are unchanged. The client never used them.
- `POST /api/admin/db/restore` answers 400 (not 500) for a malformed backup: a body that isn't an object, a table that isn't a list of row objects, or rows that don't fit the schema. Nothing is changed.
- CSV exports: `csv_safe` now looks at the first non-blank character, so `" =HYPERLINK(...)"` or a leading line break can't slip a formula past it.
- Each sign-in attempt logs `signin.attempt remote_addr=... x_forwarded_for=...` (no token, no email) so `TRUSTED_PROXY_HOPS` can be checked on Railway.
- gunicorn `--timeout 0` is now `--timeout 120` (the title lookup no longer runs inside a request). Dev dependency pytest 8.3.2 → 9.0.3.

## Unreleased (branch `major-changes`, restore message)
- Restoring a backup from the old app (`format_version` 1) now says so in plain words ("made by the old version of the app and can't be restored into the new one") instead of "Unsupported format_version: 1". Still a 400; nothing is changed.

## Unreleased (branch `major-changes`, judges' results)
- New admin routes `GET /api/admin/judges-pool/results` and `.../results.csv`: the judges' pool films ranked by the **judges'** average score (ratings submitted so far, by people holding the judge role, whichever round they were made in), with each film's number of judge ratings and the reviewers' average beside it; `complete` says whether every judge has rated every pool film. 409 `no_pool` before a pool exists. Admin only.
- Admin → Rankings and pool shows a **Judges' results** section once a pool exists (above the all-films ranking, which is now labelled "by the reviewers' average score"); Exports and safety lists `judges_results.csv`.
- Fix: a judge's automatic redirect to their ranked list could rewrite the URL away from an open sign-in link, so opening another person's link showed the app instead of the Sign in page. `navigate()` now refuses to replace the URL while `/signin` is open.

## Unreleased (branch `major-changes`, admin pages and per-round progress)
- **Admin is its own page** (`#/admin`, top-bar **Admin** button) with a sidebar in workflow order instead of seven tabs stacked above the rating page: **Overview** (six contest stages with done / now / locked, progress bars, a next-step box and a needs-attention list), **Films** (count, title lookup, import), **People** (invite, role filter chips, per-person Manage panel for the sign-in link), **Progress** (distribution, counters, per-person and per-film views), **Rankings and pool**, **Exports and safety** (both CSVs, backup/restore, database browser, danger zone). The destructive actions (empty the film database, reset distribution, clear the judges' pool) now live together in the danger zone. Admins who don't rate land on the Overview. No API change for the admin pages.
- Reviewers and judges: **one progress bar per round** (Reviewing; Judges' pool once it exists) on the rating page and My films, so the two rounds are never mixed. Someone with both roles also gets round labels on each film and a Round column on My films. API: `GET /api/me/films` rows gain `round` and `in_judges_pool`; `GET /api/me/results` rows gain `round` (a pool film rated in the reviewing round is tagged "rated as reviewer" for people who are also reviewers).
- Fix: the admin redirect must not rewrite the URL while a sign-in link is open (it dismissed the Sign in page for an already-signed-in admin).

## Unreleased (branch `major-changes`, role badges)
- Client: the top bar of every page now shows the signed-in person's roles as small badges next to their email (admin / reviewer / judge, or "no role yet"), using the roles `GET /api/me` already returns.

## Unreleased (branch `major-changes`, My films list)
- New `GET /api/me/films` (reviewers and judges; 403 otherwise): the caller's assigned films with `status` (`assigned` / `seen` / `rated`), alphabetical by title. Listing doesn't mark films seen.
- Client: **My films** page listing every assigned film as a link to that film's rating page, with a status column (unseen / seen / rated) and an "only films I haven't rated" filter. Any film can be opened and rated in any order; opening one marks it seen; a rated film opens read-only with the person's own scores and comment. Submitting from a listed film carries on with the next film. Pages are now URL-fragment routes (`#/`, `#/films`, `#/film/<id>`, `#/results`), so every film has a real link and the browser's Back button works; the top bar gains Rate / My films / My ranked films.

## Unreleased (branch `major-changes`, dev proxy target)
- The Vite dev server's `/api` proxy target is now configurable with `API_URL` (base URL: protocol, host, port; default `http://127.0.0.1:5001`), from the environment or `client/.env.local`, instead of being hard-coded in `client/vite.config.js`.

## Unreleased (branch `major-changes`, legacy database switch)
- New one-time setting `LEGACY_DB=move-aside`: when the app finds an old-style database at `DB_PATH` it renames it (and its `-wal` / `-shm`) to `<DB_PATH>.legacy-<UTC time>` instead of refusing to start, and creates a fresh database. **Nothing is deleted.** It only acts on an old-style file, so a forgotten setting does nothing on later deploys; any other value leaves the old behaviour (refuse to boot). The production reset steps are in `CLAUDE.md`.

## Unreleased (branch `major-changes`, step 8: dark mode)
Not deployed. Client only (no API change).
- Dark mode with a Moon / Sun toggle (top bar and the sign-in pages). The choice is remembered in the browser (`localStorage`); the first visit follows the device's light/dark setting; the theme is set before the first paint so there is no flash. All colours moved from inline literals to CSS variables in the new `client/src/theme.css`, and native controls follow the theme (`color-scheme`).
- Fix: opening another person's sign-in link in a browser that was already signed in left the previous person's ranked list / film on screen. The client now resets all per-person state when the signed-in person changes.

## Unreleased (branch `major-changes`, step 7: judge export and final screen)
Not deployed.
- New judge-only routes `GET /api/me/results` and `GET /api/me/results.csv` (403 for anyone without the judge role, admin alone and reviewers included): the judge's own ranked list of the judges' pool films they have rated: rank, title, creator, the three scores, total, comment. Highest total first; equal totals share a rank and are listed alphabetically by title. A film a judge rated earlier as a reviewer is included (they don't rate it twice). Only the caller's own data: no averages or other people's scores. The CSV is `my_ratings.csv`, with formula-like cells prefixed with `'`.
- Client: after a judge's last film they are taken to their ranked list (when a pool exists); judges also get a "My ranked films" button in the top bar and a CSV download. Reviewers get neither.

## Unreleased (branch `major-changes`, step 6: rankings and the judges' pool)
Not deployed.
- **Rankings.** `GET /api/admin/rankings` (and `rankings.csv`): every film with its reviewers' average (highest first), rank (ties share a rank) and all its details (title, creator, description, public-domain works, AI disclosure). Averages are exact (`total` and `reviews` integers); the `average` field is a rounded display value. Only reviewers'-round ratings count, so judges can't change the ranking.
- **Judges' pool.** `GET /api/admin/judges-pool/preview?count=N` shows the top N with a tie check (the film at rank N must score strictly higher than the next; otherwise `valid: false` with the nearest valid counts) and is blocked (409 `reviews_missing`, listing the films and counts missing) until every film has both reviews. `POST /api/admin/judges-pool` confirms: sets `films.in_judges_pool` and gives every judge every pool film. Also `GET` (pool and judges' progress), `POST .../assign` (give the pool to judges added later; idempotent) and `DELETE` (clear it; 409 once a judge has rated). Admins can't remove or swap single films. Judges never see scores.
- **A judge who already reviewed a pool film keeps that rating and does not rate it again** (owner's decision). New column `assignments.round` (`reviewers` / `judges`; baseline schema edited, still version 1) keeps the two rounds apart: the reviewers' average and the "fully reviewed" count use the reviewers' round only; progress assignees now include `round`; a pool film hand-assigned to a judge is a `judges` assignment.
- Admin panel: new **Rankings** tab (pool chooser with preview, tie warning with one-click valid numbers, confirm; pool status per judge; the full ranking with expandable details and the CSV link).
- Client: pasting a sign-in link into a tab already showing `/signin` now picks it up (hashchange).

## Unreleased (branch `major-changes`, step 5: rating screen)
Not deployed. Client only (no API change).
- New rating screen layout: film title as a link to the archive.org item with "by <creator>" (the identifier is gone), then description, list of public domain works used, AI disclosure, the film player, and the three categories underneath, each with its name, a bold description and a **1–10 list of buttons only** (no number box, no separate range) with the 1 / 5 / 10 labels. Once all three are chosen the person's total is shown ("10 + 5 + 10 = 25").
- Comments: one box below the scores headed "Comments on Film" with a smaller "(May be used in presentation)", 1000 characters, optional; no username or timestamp. Submit & Next sits below it and asks "Are you sure? Scores cannot be changed" before sending.
- The next film no longer flashes empty scores: the old film and scores stay (controls disabled, "Loading next film…") until the next film has loaded; then everything changes together and the page scrolls to the top. If the server says the film was already submitted (409, e.g. from a second tab) the person is moved on with a notice.
- Opening a sign-in link while already signed in now shows the Sign in button (to switch accounts) instead of the app.

## Unreleased (branch `major-changes`, step 4: distribution and progress)
Not deployed.
- **Distribute films.** `POST /api/admin/distribute` gives every film to 2 different reviewers at random, spread evenly (each reviewer's count within one film of the others). Runs once: 409 `already_distributed` if any assignment exists, plus `no_films` and `too_few_reviewers`. `POST /api/admin/distribute/reset` (body `{"confirm": "RESET"}`) deletes all assignments **and ratings** and empties the judges' pool so it can be run again (deleting ratings too is a decision of mine: a rating without its assignment would block re-distribution).
- **Progress views.** `GET /api/admin/progress`: overall counter (films fully reviewed = at least 2 submitted reviews; still needing reviews), per-person counts of `assigned` / `seen` / `rated`, per-film assignees with their status. Admin panel → new **Reviews** tab: the counter, distribute and reset buttons, a People table (Show films lists a person's films with status) and a Films table with an "only films that still need reviews" filter.
- **Hand assignment** (admin duty from the plan): `POST /api/admin/assignments {user_id, identifier}` and `DELETE /api/admin/assignments/<user_id>/<identifier>` (not once rated). Only reviewers and judges can be given films. Available per film in the Films table.

## Unreleased (branch `major-changes`, step 3: import)
Not deployed.
- The CSV import now maps the form's other columns: `creator` (the "by" credit), `public_domain_works`, `ai_disclosure`, plus the existing `link`, `title`, `description`, and a new optional `eligible` (yes/no). They are stored on the film (the columns already existed) and reach reviewers through the film object. `suggested_mapping` guesses all of them from header names (each column used once). **API:** the `mapping` of `POST /api/admin/import` and `suggested_mapping` of the preview gain these keys; dry-run samples gain `creator`; the summary gains `ineligible` and `ineligible_in_database`.
- Eligibility: with `eligible` mapped only rows saying yes are imported; `no`, blank and unclear cells are skipped and listed with the reason (decided with the owner: nothing ambiguous is guessed). Ineligible films are never loaded. An import never deletes a film: one already loaded whose row now says no stays, and the dry run counts it as `ineligible_in_database` (the Import tab warns). Re-importing works as before (skip, or update with blank cells never erasing stored text).
- Cell text is normalised (CRLF to LF, non-breaking spaces, trimmed); empty cells store nothing.
- Import tab: a dropdown per field, "not eligible" count and the new warning, creator shown in the samples.

## Unreleased (branch `major-changes`, step 2: login by invite)
Not deployed. **Magic-link login is now the only way in.**
- New `POST /api/auth/signin` `{"token"}` (rate-limited 10/min, 50/hour per client address; the rate-limit and body-size tests moved here). 401 with one message for unknown, cancelled and expired links. The client route `/signin` shows a **Sign in** button and nothing happens until it is pressed; the secret lives in the URL fragment (`/signin#<secret>`), so it isn't sent to the server on page load, and is removed from the address bar once read. `/signin` is served by an explicit route (the static route at `/` would otherwise 404 it).
- Links are reusable until their expiry (admin-chosen; default 30 days; checked on every use) or until cancelled. Only the SHA-256 is stored, so a link is shown once, when created. One active link per user; a new link cancels the old one, and issuing or cancelling a link ends that person's sessions (not the admin's own when acting on themselves).
- New admin routes: `GET /api/admin/users` (users with roles and link state), `POST /api/admin/users` (invite: email + roles + optional expiry → 201 with the link), `POST` / `PUT` / `DELETE /api/admin/users/<id>/login-link` (new link / change expiry / cancel). Admin panel → Users has an invite form, a copy-once link box, and per-user New link / Set expiry / Cancel link.
- First admin: `python tools/print_db.py --invite EMAIL --admin [--roles ...] [--days N]` creates the user (or adds roles and re-issues the link for an existing one) and prints the link; new setting `PUBLIC_URL` (CLI only) prints the full address. It creates the database if missing.

## Unreleased (branch `major-changes`, step 1: clean baseline)
Work in progress toward the rebuild described in `CHANGES_DRAFT.md` (kept out of git). **Not deployed.** Breaking by design: no data is carried over.
- **New baseline schema.** `server/db.py` is rewritten as one clean schema (`SCHEMA_VERSION = 1`); the old migrations v1–v9 (including the `films` table rebuild) are gone. An old-style database (old tables, an old `users` layout, or another schema version) is **refused at startup** with a message to delete the file, locally and on Railway; the dev entrypoint prints it, gunicorn fails to boot. Tables: `users` (email, nullable `password_hash`, `is_admin`/`is_reviewer`/`is_judge`), `login_links` (hashed magic links; routes come in step 2), `user_sessions`, `films` (`creator`, `description`, `public_domain_works`, `ai_disclosure`, `in_judges_pool`; `ia_identifier` unique on its own), `assignments` (user, film, status `assigned`/`seen`/`rated`), `ratings` (one per person per film, with the comment), `rating_scores` (by category key, 1–10). Dropped: `criteria`, `film_notes`, `app_settings`, and `films.collection`/`mediatype`/`metadata_json`.
- **Three roles.** `reviewer` joins `admin` and `judge` (independent). `GET /api/me` gains `is_reviewer`; `PUT /api/admin/users/<id>/roles` accepts `reviewer`; the users dump has `is_reviewer`. Only reviewers and judges rate (admin alone does not); a user with no role sees no films.
- **Hard-coded categories.** Aesthetic, Sound(track) and Appeal (1–10, with descriptions and 1/5/10 labels) live in `server/categories.py`. **Breaking:** `GET /api/criteria` is replaced by `GET /api/categories`; the `/api/admin/criteria` routes and the Criteria tab are removed.
- **Assigned films, final ratings.** `GET /api/films/next` and `GET /api/films/<id>` only serve films assigned to the caller; opening a film marks it `seen`; an opened-but-unfinished film comes back first, else a random unopened one. New 404 codes `no_role` and `no_assignments` (plus `no_films`, `all_rated`). Film objects gain `creator`, `publicDomainWorks`, `aiDisclosure`, `archiveUrl`, `status`. `POST /api/films/<id>/ratings` takes `{"scores": {aesthetic, sound, appeal}, "comment"}` (whole numbers 1–10; optional comment ≤ 1000 chars), is **final** (409 if repeated) and answers `{"ok": true, "total": n}`.
- **Removed:** the archive.org collection sync (`POST /api/admin/sync`, `GET /api/admin/sync/status`, `tools/sync.py`, the `aiohttp` dependency) and the collection setting (`/api/admin/settings*`, and the `collection`/`activate_collection` fields of the import); judges' notes (`/api/films/<id>/notes`, `notes.csv`; replaced by the comment on each rating); archive.org, local email/password and GitHub login (`/api/auth/login`, `/api/auth/register`, `/api/auth/github/*`, `/api/config`, `AUTH_SCHEME`, `GITHUB_*`, `docs/GITHUB_LOGIN.md`, `--auth-scheme`). **Until step 2 (magic-link login) lands nobody can sign in.**
- Title lookup after an import is unchanged, but its status moved: `GET /api/admin/jobs/status` (was `/api/admin/sync/status`; `kind` is always `titles`, the count field is `processed`). The import mapping no longer has `extra` columns.
- Backup/restore: `format_version` is now 2 and `schema_version` must match (old backups are refused); restoring also deletes magic links; if the backup replaces `users` or `films` but lacks `assignments`/`ratings`/`rating_scores`, those are emptied. `login_links` and `user_sessions` are hidden from the DB browser and backups.
- `POST /api/admin/db/empty` now also deletes assignments. `ratings.csv` columns: `created_at, user_email, identifier, title, aesthetic, sound, appeal, total, comment`.
- Client: the login form is replaced by a "sign-in is by invitation" message; the admin panel loses the collection, sync and Criteria screens and gains a Reviewer checkbox; the rating screen uses the new API (title links to archive.org with "by creator", description / public-domain works / AI disclosure, 1–10 buttons, comment box). The full new rating screen is step 5.

## Unreleased
- Security hardening from an audit (details below). **Deploy notes:** `SESSION_SECRET` must be set in Railway or the app now refuses to boot (the deploy fails its health check and the previous deployment keeps running); everyone is logged out once (sessions are now server-side, migration v9); run `pip install -r server/requirements.txt` locally for the new pinned versions.
- Fix: the server no longer starts with the public default `SESSION_SECRET` (anyone could have forged an admin session). `create_app()` raises unless a real secret is set; the local dev entrypoint (`python -m server.app`) uses a random per-run secret instead. Session cookies are `Secure` everywhere except that dev entrypoint.
- Fix: the local dev server now binds `127.0.0.1` by default (was `0.0.0.0`), and refuses `--debug` on a non-local host.
- Fix: the login rate limit was keyed on the proxy's address behind Railway, so every user shared one bucket (10 logins/min site-wide, easy to lock everyone out). New `TRUSTED_PROXY_HOPS` setting (Dockerfile sets 1) makes it per client address.
- Fix: no limit on request body size (an unauthenticated 30 MB login body was accepted). Bodies are capped at 1 MB (admin import 16 MB, restore 64 MB); larger get 413 JSON.
- Fix: one archive.org person could get several accounts (and several ratings per film) by typing their username in a different case or their email. Accounts are now keyed on the canonical name archive.org reports, case-insensitively; older email-keyed accounts are adopted on next login. The login logs the key names of archive.org's response so the field names can be confirmed in production.
- Fix: logout didn't invalidate a copied cookie and a backup restore could hand old sessions to different people. Sessions now have a server-side record (`user_sessions`, DB migration v9, SHA-256 of the id only): logout revokes, restore ends all sessions except the restoring admin's, and cookies from before the upgrade stop working. The table is hidden from the DB browser and backups.
- Fix: note authors could expose an email address (an archive.org account keyed on a typed email) to every judge; authors are now shown without the `@domain`.
- Fix: `ratings.csv` wrote film titles (uploader-controlled) and emails unescaped, so `=HYPERLINK(...)` in a title would run in Excel. It now uses the same `csv_safe` helper as `notes.csv` (moved to `server/services/csv_utils.py`).
- Dependencies: Flask 3.1.3 (CVE-2026-27205), requests 2.33.0 (CVE-2024-47081, CVE-2026-25645), aiohttp pinned to 3.14.5. Docker builds use `npm ci` with the committed lockfile.
- Docker: the server now runs as an unprivileged user (`docker-entrypoint.sh` chowns the volume, then drops privileges; falls back to root with a warning if it can't). Via `railway ssh`, write to the DB as `app` (see CLAUDE.md).
- CI: `permissions: contents: read`, actions pinned to commit SHAs, `npm ci`.
- Removed `RECREATE_WITH_CLAUDE.txt`, the from-scratch rebuild spec that embedded a copy of the server source. It duplicated the code and the other docs, had to be regenerated by hand on every change and drifted out of date. Git history holds every version of the code; `README.md`, `CLAUDE.md` and `API_CLIENT_SERVER.md` document the app.

## 1.3.0 (2026-11-19)
- User roles and judges' notes. A user can now hold any of the roles `admin` and `judge` (independent of each other). Admin panel → Users shows Admin / Judge checkboxes per user (replacing the Make/Revoke admin buttons; an admin can't untick their own Admin box). New route `PUT /api/admin/users/<id>/roles` sets the list exactly; `make-admin` / `revoke-admin` still work and leave the judge role alone. `GET /api/me` gains `is_judge` and `roles`; the admin users dump gains `is_judge`.
- Judges can write notes about a film: **Add note** opens a popup; every note on the film is listed at the bottom of the film page in a table (who wrote it, when, the text). New judge-only routes `GET` and `POST /api/films/<id>/notes` (403 for everyone else, admins included; max 5000 characters; plain text). Notes are kept when a film is re-synced, deleted by "empty database", and included in backup/restore (restoring a backup that has films but no notes clears notes, since they would point at the wrong films).
- New admin download `GET /api/admin/notes.csv` (Actions → Download notes.csv): one row per judge's note on the active collection — `created_at, author, identifier, title, text` — grouped by film. Cells starting with `=`, `+`, `-` or `@` are prefixed with `'` so spreadsheet apps don't run judges' text as formulas. `ratings.csv` is unchanged.
- DB migration v8: `users.is_judge` and the new `film_notes` table. Existing admins stay admins.
- Fix: importing into a different collection still counted films from other collections as "already there". A film is now unique per (archive.org identifier, collection) (DB migration v7, which rebuilds the `films` table in place keeping every id and rating; all-or-nothing). "Already there" in an import means already in the target collection; the same item in another collection is new and gets its own row and ratings. `update` no longer moves films between collections. Lookups by identifier, sync upserts and title lookups are scoped to a collection.
- CSV import: the admin now sets the **collection name** the films are filed under (the Import tab field starts as the active collection and explains it must match the name of an archive.org collection). If it differs from the active collection the page warns that raters won't see the films, and offers "also make it the active collection". API: `POST /api/admin/import` accepts `collection` and `activate_collection`; the dry run reports `collection` and `active_collection`; the result reports `collection` and `activated`.
- Populate films from a spreadsheet: admin panel → **Import** takes a CSV export, lets the admin map columns (link / title / description / optional admin-only extras), shows a dry-run summary, and imports. New routes `POST /api/admin/import/preview` and `POST /api/admin/import`. Only `archive.org` item links are imported (YouTube links, free text and blanks are skipped and listed); the admin chooses skip vs update for films that already exist; missing titles can be looked up from archive.org in the background.
- The active film collection is now an admin setting (admin panel → Actions → Film collection) instead of being hard-coded: raters only see films in it, and sync/import tag films with it. Stored in a new `app_settings` table (DB migration v6, included in backup/restore); changes apply immediately without a restart. New routes `GET /api/admin/settings` and `PUT /api/admin/settings/collection` (409 while a sync/title lookup runs). The built-in default stays `2026-public-domain-day-film-contest`; `tools/sync.py` now defaults to the collection stored in the target DB.
- `GET /api/admin/sync/status` now also reports `kind` (`sync` / `titles`) and a `titles` phase; the background job slot is shared, so import/sync/empty return 409 while one is running.
- Admin sync now runs in the background: `POST /api/admin/sync` returns 202 immediately (409 if already running) and the new `GET /api/admin/sync/status` reports `state`, `phase`, `done`/`total` and the live `film_count`. The admin panel shows a progress bar and survives page reloads. Nothing syncs at server startup (the film DB starts empty). **Breaking:** the old blocking response `{ok, added, synced}` is gone.
- New admin command `POST /api/admin/db/empty` (body `{"confirm": "EMPTY"}`) deletes all films and ratings, keeping users and criteria; refused with 409 during a sync. Admin panel: Actions → Danger zone.
- `GET /api/films/next` 404s now carry `code`: `no_films` ("film database hasn't been set up yet") vs `all_rated`; the client shows these as notices instead of errors.
- Fix: sync silently dropped films (a 268-film collection often yielded ~214–232) because archive.org's unsorted paging returns overlapping pages; the search is now sorted by identifier and results are de-duplicated.
- Fix: a first sync on an empty database never fetched full descriptions (films not yet in the DB were skipped), so the "descriptions" step only ran on re-syncs.
- GitHub OAuth login, offered alongside the existing archive.org / local login when `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET` are set. New routes `GET /api/auth/github/login` and `/api/auth/github/callback`; `GET /api/config` gains `oauth_providers`; the login screen shows "Continue with GitHub".
- DB migration v5: `users.github_id`, `users.github_username` (+ unique index on `github_id`). The admin Users tab shows `github_username`.
- New setup guide: `docs/GITHUB_LOGIN.md`.

## 1.2.0
- Documentation refresh to match the code as of 2026-11-03 (no code changes):
  - README.md rewritten: IA vs local auth, admin panel, config table, first-time admin setup, CLI tools, deployment, doc map; fixed the requirements path and the dev proxy port (5001).
  - API_CLIENT_SERVER.md now covers every route: `/api/config`, IA login body, rate limits, `/api/films/<identifier>`, admin criteria, user admin, DB browser, backup/restore, error/500 shapes. `description` is documented as string or `null`, which is what the server returns.
  - CLAUDE.md: corrected password hashing (werkzeug, not bcrypt); added the DB migration table, `LOG_LEVEL` / `FLASK_RUN_*` / `VITE_LOG_LEVEL`, the Vite proxy port, `tools/sync.py`, the test DB-sharing quirk, and a docs map.
  - RECREATE_WITH_CLAUDE.txt: regenerated all embedded server source from the current files (18 of 23 sections had drifted) and updated the schema, endpoints, app.py behaviors, client admin panel, tools and deployment sections.
  - RECREATE_WITH_CHATGPT.txt: marked as historical; version bumped to match.
- Fix: tests now each get their own temp database. `Settings` read env vars once at import time, so every test after the first reused the first test's DB. `server/config.py` now uses `default_factory`; added `server/tests/test_isolation.py`.
- (Superseded by the removal above) Fix: `tools/build_zip.py` crashed with `NameError` (missing `import os`) while writing the source ZIP.
- Removed the ChatGPT-era release-ZIP workflow: `RECREATE_WITH_CHATGPT.txt`, `RECREATE_GUARDRAILS.md`, `tools/build_zip.py`, `tools/release_check.py`. Releases ship through git, GitHub Actions and Railway.
- Removed `justfile` (duplicate of `Makefile`), the empty root `package-lock.json` and `.gitignore~`.
- `.gitignore`: ignore only the root `package-lock.json` so `client/package-lock.json` can be committed (CI's npm cache needs it); also ignore `.pytest_cache/` and `.claude/settings.local.json`.
- The Docker image now includes `tools/`, so `print_db.py` (e.g. `--make-admin`) and `sync.py` can be run on Railway via `railway ssh`.
- Production now runs under gunicorn 26.2.0 (1 worker, 8 threads, `--timeout 0`) instead of Flask's development server, which logged "This is a development server" on Railway. One worker keeps SQLite and the in-memory login rate limiter in a single process; no timeout so the admin sync isn't killed.
- Deployment: Railway now deploys through its GitHub integration (new project on the `dan-claude` account, repo `dan-claude/ia-ratings`). Removed the `deploy` job and `RAILWAY_TOKEN` from CI; docs updated, including `railway ssh` for creating the first production admin.
- (Superseded by the removal above) Fix: release and source ZIPs no longer include `server/app.db` (user emails and password hashes), `client/dist/`, `.claude/settings.local.json`, `.DS_Store` or `*~` backup files.

## Unreleased (between 1.1.44 and 1.2.0, from git history)
- Archive.org login (`AUTH_SCHEME=ia`, default) with auto-created users and `users.ia_username` (migration v4); `--auth-scheme` CLI flag; `GET /api/config`.
- Admin panel in the client (Actions, Criteria, Users, DB Browser, Backup tabs) and the matching admin API.
- Database backup/restore as versioned JSON.
- Security hardening: session cookie flags and 8h lifetime, login/register rate limiting, session rotation on login, `order_by` validation, `password_hash` hidden from the DB browser, restore column validation, safe link rendering in descriptions.
- Description sync now uses aiohttp for concurrent fetches; added `tools/sync.py`.
- Railway deployment: multi-stage Dockerfile, `railway.toml`, GitHub Actions CI with auto-deploy.

## 1.1.44
- Updated API_CLIENT_SERVER.md to include all endpoints implemented in client and server (auth/register, criteria, films/next, admin sync, etc.)

## 1.1.44
- Added binding client–server API contract (API_CLIENT_SERVER.md) and documented recreation rules in RECREATE

## 1.1.43
- Added binding Behavioral Canon for description behavior and added build-time checks to prevent HTML rendering and require API description serialization

## 1.1.42
- Locked in two-ZIP artifact requirement (canonical release + updated source) with build-time enforcement

## 1.1.41
- Enforced build-time check that RECREATE Database Schema (summary) matches server/db.py CREATE TABLE columns

## 1.1.40
- Fixed RECREATE Database Schema (summary) films line to match actual SQLite schema (ia_identifier/description/metadata_json)

## 1.1.39
- Fixed RECREATE films schema summary to include description and correct column names; fixed build invariant to read metadata_json

## 1.1.38
- Fixed Database Schema documentation to explicitly include films.description column

- Documented films.metadata vs films.description (with JSON example) and enforced description normalization invariant in build tooling

## 1.1.37
- Clarified films.metadata vs films.description in Database Schema documentation

- Removed obsolete 'Project Structure (canonical)' subsection (without deleting other documentation) and removed duplicate noisy 'CANONICAL PROJECT STRUCTURE'

- Fixed RECREATE canonical project structure to list all files in the project ZIP
- Updated RECREATE Film Display and Film Panel Layout documentation to match current client behavior (including description)

- tools/build_zip.py now validates that RECREATE CLIENT section matches actual client behavior

- Updated RECREATE client build and runtime description to match actual client behavior

- Updated canonical project structure list to include all project files present in the ZIP (excluding caches/pyc)

- Synchronized canonical project structure with actual ZIP contents (added missing files)

- Documented client film panel layout: description displayed above embedded player

- Client now displays film description above embedded player; layout documented in RECREATE

- Added RECREATE integrity rule and build-time section completeness enforcement; added RECREATE_GUARDRAILS.md documenting process guardrails

- Restored full RECREATE_WITH_CHATGPT.txt instructions after accidental truncation
- Kept corrected canonical project structure (including tools)

- Fixed canonical project structure to include all tools/*.py files

- Updated canonical project structure documentation to match actual release contents

- Added documentation requirement + change-request template to RECREATE_WITH_CHATGPT.txt
- build_zip.py now enforces presence of those RECREATE sections

- Documented IA film description field in RECREATE_WITH_CHATGPT.txt (API + UI)

- Store Internet Archive film description in films table and return it via API
- Display film description above the embed viewer in the client

- Removed legacy ADMIN_TOKEN reference blocking normalized build
- Recomputed normalized Build SHA256
 - 2026-01-26
- Updated RECREATE_WITH_CHATGPT.txt with concrete layout/styling/responsiveness guidance for the scoring grid.
- Updated tools/build_zip.py to exclude .pytest_cache from staged builds.

## 0.4.0 - 2026-01-15
- Refactored Python/Flask backend into an object-oriented, multi-file architecture (services/models/routes/app factory).
- Preserved the same API contract for the React client.

## 0.5.0 - 2026-01-15
- Added a repository (data access) layer and refactored services to use repositories (cleaner separation of concerns).
- App wiring now uses a simple dependency injection pattern: create repositories, then services, then register routes.

## 0.6.0 - 2026-01-15
- Added a repository (data access) layer and refactored services to use repositories (cleaner separation of concerns).
- App wiring now uses a simple dependency injection pattern: create repositories, then services, then register routes.

## 0.7.0 - 2026-01-15
- Added a pytest-based server test suite (auth, criteria, films/ratings, admin sync) using Flask's test client and an isolated SQLite DB per test.
- Added server/requirements-dev.txt and server/pytest.ini.

## 0.8.0 - 2026-01-15
- Added tools/build_zip.py: a deterministic, self-checking zip builder that stages the repo, validates required files (including client/), and verifies ZIP contents.

## 1.1.0 - 2026-01-19
- Improved SQLite ACID behavior and application-level atomicity:
  - Database connections now set `journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout=5000`, and `foreign_keys=ON`.
  - Rating submission is now atomic: the server upserts the rating row and all criterion scores in a single transaction (`RatingRepository.upsert_rating_with_scores`).
- Test suite import fix (Option A): request helpers moved to `server/tests/helpers.py` and tests import them directly.

## 1.0.8 - 2026-01-15
- Server: serve the built React client (client/dist) directly from the Flask app with SPA fallback routing, eliminating the need for a separate static server in production.


## 1.0.9 - 2026-01-15
- Fixed server/app.py app-factory wiring: removed all import-time use of settings/db and moved it inside create_app().


## 1.1.0 - 2026-01-15
- Standardized Flask blueprint exports to the `*_bp` naming convention across server/routes/* and updated app imports accordingly.


## 1.1.1 - 2026-01-15
- Added logging to server (LOG_LEVEL + request/exception logs) and client (VITE_LOG_LEVEL logger + startup/API logs).

## 1.1.2 - 2026-01-19
- Fixed release ZIP builder semantics and determinism:
  - Build SHA256 now refers to a stable *staged manifest* hash (file paths + contents, with the Build SHA256 line normalized), not the ZIP's own hash.
  - ZIP contents verification now enumerates staged files so it automatically adapts to added/removed files.
  - ZIP creation is now deterministic (sorted file order, fixed timestamps, normalized permissions).


## 1.1.5
- Documented session-based auth, current API routes, and admin model (users.is_admin).

## 1.1.6
- Repaired RECREATE_WITH_CHATGPT.txt version/build-hash consistency and documented normalized build hashing.

## 1.1.7
- Added tools/release_check.py to run pytest and then build the release ZIP via tools/build_zip.py (single-command release workflow).

## 1.1.8
- Added build guardrail: tools/build_zip.py now fails if RECREATE_WITH_CHATGPT.txt omits required CLI tool documentation (including tools/print_db.py).

## 1.1.9
- Documented admin tool requirements in RECREATE_WITH_CHATGPT.txt (admin model via users.is_admin, promotion via tools/print_db.py, and admin endpoint/session requirements).

## 1.1.11
- Canonicalized release after updating print_db.py documentation.
- Bumped version, normalized Build SHA256, and rebuilt ZIP.

## 1.1.12
- Rewrote RECREATE instructions for tools/print_db.py so a fresh session can accurately recreate the CLI tool (flags, DB path resolution, default behavior, and admin mutations).

## 1.1.13
- Added invariants in RECREATE_WITH_CHATGPT.txt for tools/build_zip.py and tools/release_check.py (behavioral contract; bump version if behaviors change).
- Tightened RECREATE tool descriptions to focus on observable behaviors and rebuilt canonical ZIP.

## 1.1.14
- Tightened RECREATE print_db.py section to describe observable behaviors (not implementation) and rebuilt canonical release.

## 1.1.15
- Converted RECREATE print_db.py section to a strictly behavioral contract (no implementation-level details) and rebuilt canonical release.

## 1.1.16
- Documented supported CLI options for tools/build_zip.py, tools/release_check.py, and tools/print_db.py in RECREATE_WITH_CHATGPT.txt (from the actual argparse definitions).

## 1.1.17
- Updated client to match RECREATE UI behavior: one-film-at-a-time rating table/grid, per-criterion validation, archive link + identifier display, JSON submit of integer scores, and cookie-authenticated admin sync.
