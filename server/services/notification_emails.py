"""The words of the automatic emails: the subject, a plain-text version and an HTML version of each.

A builder is `builder(party_id, user_row, link, expires_at_iso) -> (subject, text, html)`; `link` is that person's own
one-time sign-in link, built from PUBLIC_URL. Every message is written for exactly one person, and says which place it
is about: a watch party's emails name the party and its host (the main contest's read as they always did)."""
from datetime import datetime
from html import escape
from urllib.parse import quote

from ..categories import CATEGORY_KEYS
from ..repositories.party_repo import MAIN_PARTY_ID

TABLE_STYLE = "border-collapse:collapse;font-size:13px"
CELL = ' style="padding:3px 10px 3px 0;text-align:left"'


def _site(link: str) -> str:
    """The site's address, taken from the person's own sign-in link."""
    return link.split("/signin#", 1)[0]


def _day(expires_at_iso: str) -> str:
    return datetime.strptime(expires_at_iso, "%Y-%m-%dT%H:%M:%SZ").strftime("%d %B %Y").lstrip("0")


def _button(link: str, label: str) -> str:
    return (f'<p><a href="{escape(link, quote=True)}" style="display:inline-block;background:#1a56c4;color:#ffffff;'
            f'text-decoration:none;padding:9px 18px;border-radius:6px;font-weight:bold">{escape(label)}</a></p>')


def _link_notes(link: str, expires_at: str, reusable: bool = False) -> tuple[str, str]:
    """The same few sentences about the link, as plain text and as HTML."""
    when = _day(expires_at)
    works = (f"The link can be used as many times as you like until {when} (UTC), so you can come back to it. Don't forward it: "
             "anyone who has it can sign in as you." if reusable else
             f"The link works once and expires on {when} (UTC). Don't forward it: whoever opens it first is signed in as you.")
    text = f"{works} To come back later, open {_site(link)} and use \"Email me a link\"."
    html = (f"<p>{escape(works)} To come back later, open <a href=\"{escape(_site(link), quote=True)}\">the site</a> and use "
            f"<strong>Email me a link</strong>.</p>")
    return text, html


def _films_table(site: str, films: list[dict], judging: bool, party_id: int = MAIN_PARTY_ID) -> str:
    rows = "".join(
        f'<tr><td{CELL}><a href="{escape(site + "/#" + _where(party_id) + "/film/" + quote(f["identifier"], safe="") + ("/judges" if judging else ""), quote=True)}">'
        f'{escape(f["title"])}</a></td><td{CELL}>{escape(f["creator"] or "")}</td></tr>' for f in films)
    return (f'<table cellpadding="0" cellspacing="0" style="{TABLE_STYLE}"><tr><th{CELL}>Film</th><th{CELL}>By</th></tr>'
            f"{rows}</table>")


def _films_text(films: list[dict]) -> str:
    return "\n".join(f"- {f['title']}" + (f" (by {f['creator']})" if f["creator"] else "") for f in films)


# Gmail cuts an HTML email off at about 102 KB, so the rows of a table stop here (the rest is on the Results
# page, which the email says). Lean markup (attributes, no per-cell styles) fits several hundred films.
HTML_TABLE_BUDGET = 90_000


def _num(x) -> str:
    return "-" if x is None else f"{x:.2f}"


def _ranking_table(rows: list[dict], first_headers: list, row_cells, budget: int) -> tuple[str, int]:
    """An HTML table of ranked rows, cut off when it would pass `budget` bytes. Returns (html, rows shown).
    row_cells(row) -> the <td> cells of one row (already escaped)."""
    head = ('<table cellpadding="3" cellspacing="0" border="0" style="font-size:13px;border-collapse:collapse"><tr>'
            + "".join(f'<th align="{a}">{escape(h)}</th>' for h, a in first_headers) + "</tr>")
    parts, size, shown = [], len(head) + 8, 0
    for r in rows:
        row = f"<tr>{row_cells(r)}</tr>"
        if size + len(row.encode("utf-8")) > budget:
            break
        parts.append(row)
        size += len(row.encode("utf-8"))
        shown += 1
    return head + "".join(parts) + "</table>", shown


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


_ROUND_NAME = {"reviewers": "Reviewing", "judges": "Judges' round"}
_POOL_TEXT = {
    "judges_gone": "The finalists are no longer in place after the restore. You will get another email when the judging round starts again.",
    "judges_new": "The finalists are now in place. Open My films to see the films you are asked to judge.",
    "judges_changed": "The films to judge are not the same as before the restore. Open My films for the current list.",
    "reviewing_reopened": "The finalists are no longer in place, so reviewing is open again: you can change your scores until the finalists are chosen once more.",
    "reviewing_closed": "The finalists are now in place, so reviewing is closed: scores can be viewed but not changed.",
}
_BACKUP_TEXT = ("Your emailed backups were switched off by the restore. To get them again, open Admin, then Exports and safety, "
                "set the backup password and turn them on.")


def _where(party_id: int) -> str:
    """The part of a page address that names the place: nothing for the main contest, `/p/<id>` for a watch party."""
    return "" if int(party_id) == MAIN_PARTY_ID else f"/p/{int(party_id)}"


def _film_url(site: str, item: dict, party_id: int = MAIN_PARTY_ID) -> str:
    return site + "/#" + _where(party_id) + "/film/" + quote(item["identifier"], safe="") + ("/judges" if item["round"] == "judges" else "")


class NotificationEmails:
    """Builds the emails. Needs each place's own services (through the registry) to know which films each person holds."""

    def __init__(self, registry):
        self.registry = registry
        self.table_budget = HTML_TABLE_BUDGET

    def _films(self, party_id: int, user, round: str) -> list[dict]:
        return [f for f in (self.registry.get(party_id).rating.my_films(int(user["id"])) or []) if f["round"] == round]

    def _place(self, party_id: int) -> tuple[str, str, str]:
        """(subject prefix, plain-text first line, HTML first line) naming the place: empty for the main contest."""
        if int(party_id) == MAIN_PARTY_ID:
            return "", "", ""
        ctx = self.registry.get(party_id)
        hosts = ctx.host_emails()
        by = (" Hosted by " + ", ".join(hosts) + ".") if hosts else ""
        line = f"This is about the watch party \"{ctx.name}\".{by}"
        return f"{ctx.name}: ", line + "\n\n", f"<p>{escape(line)}</p>"

    def reviewers_ready(self, party_id: int, user, link: str, expires_at: str, reusable: bool = False) -> tuple[str, str, str]:
        films = self._films(party_id, user, "reviewers")
        prefix, place_text, place_html = self._place(party_id)
        n = _plural(len(films), "film")
        notes_text, notes_html = _link_notes(link, expires_at, reusable)
        intro = f"The films are ready to review. {n} {'has' if len(films) == 1 else 'have'} been assigned to you."
        advice = ("Rate them in any order, over as many sittings as you like. You can reopen any film from My films and "
                  "change your scores until the finalists are chosen.")
        text = (f"Hello,\n\n{place_text}{intro}\n{advice}\n\nTo start, open this link, then press the Sign in button:\n{link}\n\n"
                f"{notes_text}\n\nYour films:\n{_films_text(films)}\n\nIf you were not expecting this message, you can ignore it.")
        html = (f"<p>Hello,</p>{place_html}<p>The films are ready to review. <strong>{escape(n)}</strong> "
                f"{'has' if len(films) == 1 else 'have'} been assigned to you. {escape(advice)}</p>"
                f"{_button(link, 'Sign in and start')}{notes_html}"
                f"<p><strong>Your films</strong></p>{_films_table(_site(link), films, False, party_id)}"
                f"<p>If you were not expecting this message, you can ignore it.</p>")
        return prefix + "Your films are ready to review", text, html

    def judges_ready(self, party_id: int, user, link: str, expires_at: str, reusable: bool = False) -> tuple[str, str, str]:
        prefix, place_text, place_html = self._place(party_id)
        films = self._films(party_id, user, "judges")
        films.sort(key=lambda f: (f["title"].lower(), f["identifier"]))        # alphabetical: the order would reveal the ranking
        n = _plural(len(films), "film")
        notes_text, notes_html = _link_notes(link, expires_at, reusable)
        intro = f"The judges' round is ready: {n} for you to judge. The reviewers' scores are not shown."
        text = (f"Hello,\n\n{place_text}{intro}\n\nTo start, open this link, then press the Sign in button:\n{link}\n\n"
                f"{notes_text}\n\nThe films to judge (in alphabetical order):\n{_films_text(films)}\n\n"
                f"If you were not expecting this message, you can ignore it.")
        html = (f"<p>Hello,</p>{place_html}<p>The judges' round is ready: <strong>{escape(n)}</strong> for you to judge. "
                f"The reviewers' scores are not shown.</p>{_button(link, 'Sign in and start')}{notes_html}"
                f"<p><strong>The films to judge</strong> (alphabetical)</p>{_films_table(_site(link), films, True, party_id)}"
                f"<p>If you were not expecting this message, you can ignore it.</p>")
        return prefix + "Films to judge", text, html

    def restored(self, party_id: int, user, link: str, expires_at: str, payload=None, reusable: bool = False) -> tuple[str, str, str]:
        """After a restore: what happened, how to sign in again, and only what applies to this person."""
        p = payload or {}
        site = _site(link)
        from .restore_report import friendly
        when = friendly(p.get("exported_at"))
        notes_text, notes_html = _link_notes(link, expires_at, reusable)
        signed_out = p.get("signed_out", True)
        intro = (f"The Film Rater was restored from a backup made on {when}. Anything saved after that time is gone."
                 + (" You were signed out." if signed_out else ""))
        sign_in = ("To sign in again, open this link, then press the Sign in button:" if signed_out
                   else "You are still signed in. If that changes, this link signs you back in:")
        lost, changed = p.get("lost") or [], p.get("changed") or []
        # (an entry is a plain key for the main contest, or {"party": name, "key": key} for a watch party)
        pool = []
        for entry in p.get("pool") or []:
            key, where = (entry, "") if isinstance(entry, str) else (entry.get("key"), entry.get("party"))
            if key in _POOL_TEXT:
                pool.append(f"{where}: {_POOL_TEXT[key]}" if where else _POOL_TEXT[key])
        for name in p.get("parties_gone") or []:
            pool.append(f'The watch party "{name}" is not in the restored data, so it is gone.')
        backup = _BACKUP_TEXT if p.get("backup_off") else ""

        def place(i):
            """What a film's line says about where it was rated: the round, and the party if it isn't the main contest."""
            label = _ROUND_NAME.get(i["round"], i["round"])
            return f"{i['party']}, {label}" if i.get("party") else label

        text = [f"Hello,\n\n{intro}\n\n{sign_in}\n{link}\n\n{notes_text}"]
        html = [f"<p>Hello,</p><p>{escape(intro)}</p><p>{escape(sign_in.replace(':', '.'))}</p>"
                f"{_button(link, 'Sign in')}{notes_html}"]
        if lost:
            text.append("These ratings were not in the backup. Please rate them again:\n"
                        + "\n".join(f"- {i['title']} ({place(i)}): {_film_url(site, i, i.get('party_id', MAIN_PARTY_ID))}" for i in lost))
            html.append("<p><strong>These ratings were not in the backup. Please rate them again:</strong></p><ul>"
                        + "".join(f'<li><a href="{escape(_film_url(site, i, i.get("party_id", MAIN_PARTY_ID)), quote=True)}">{escape(i["title"])}</a> '
                                  f'({escape(place(i))})</li>' for i in lost) + "</ul>")
        if changed:
            def line(i):
                return (f"total {i['before']} before, {i['after']} now" if i["before"] != i["after"]
                        else ("the comment or a score in a category is different"))
            text.append("These saved scores went back to the version in the backup. Check them and change any that are not what you chose:\n"
                        + "\n".join(f"- {i['title']} ({place(i)}): {line(i)}: {_film_url(site, i, i.get('party_id', MAIN_PARTY_ID))}" for i in changed))
            html.append("<p><strong>These saved scores went back to the version in the backup.</strong> Check them and change any "
                        "that are not what you chose:</p><ul>"
                        + "".join(f'<li><a href="{escape(_film_url(site, i, i.get("party_id", MAIN_PARTY_ID)), quote=True)}">{escape(i["title"])}</a> '
                                  f'({escape(place(i))}): {escape(line(i))}</li>' for i in changed) + "</ul>")
        for t in pool:
            text.append(t)
            html.append(f"<p>{escape(t)}</p>")
        if backup:
            text.append(backup)
            html.append(f"<p>{escape(backup)}</p>")
        if not (lost or changed or pool or backup):
            text.append("Nothing you saved was lost.")
            html.append("<p>Nothing you saved was lost.</p>")
        text.append("If you were not expecting this message, you can ignore it.")
        html.append("<p>If you were not expecting this message, you can ignore it.</p>")
        return "The Film Rater was restored from a backup", "\n\n".join(text), "".join(html)

    # -- the emails to admins: the tables are in the message itself, nothing is attached ---------------------

    def all_reviewed(self, party_id: int, user, link: str, expires_at: str, reusable: bool = False) -> tuple[str, str, str]:
        ctx = self.registry.get(party_id)
        prefix, place_text, place_html = self._place(party_id)
        results = f"/#{_where(party_id)}/admin/results"
        rows = [r for r in ctx.ranking.rankings() if r["reviews"] > 0]       # highest average total first
        n = len(rows)
        cats = [r_ for r_ in CATEGORY_KEYS]

        def cells(r):
            c = r["category_averages"]
            return (f'<td align="right">{r["rank"]}</td><td>{escape(r["title"])}'
                    + (f' <small>{escape(r["creator"])}</small>' if r["creator"] else "") + "</td>"
                    + "".join(f'<td align="right">{_num(c[k])}</td>' for k in cats)
                    + f'<td align="right"><b>{_num(r["average"])}</b></td><td align="right">{r["reviews"]}</td>')

        table, shown = _ranking_table(
            rows, [("#", "right"), ("Film", "left"), *[(k.capitalize(), "right") for k in cats], ("Total", "right"), ("Reviews", "right")],
            cells, self.table_budget)
        site = _site(link)
        notes_text, notes_html = _link_notes(link, expires_at, reusable)
        needed = ctx.distribution.reviews_needed()
        intro = f"Every film has now been rated by {_plural(needed, 'reviewer')}. Highest average total first."
        more_text = more_html = ""
        if shown < n:
            more_text = f"\nShowing the top {shown} of {n} films. The full table, with downloads, is on the Results and Rankings page: {site}{results}\n"
            more_html = (f'<p>Showing the top {shown} of {n} films. The full table, with downloads, is on the '
                         f'<a href="{escape(site + results, quote=True)}">Results and Rankings page</a>.</p>')
        text_rows = "\n".join(
            f"{r['rank']:>3}. {r['title']} - " + ", ".join(f"{k} {_num(r['category_averages'][k])}" for k in cats)
            + f", total {_num(r['average'])} ({r['reviews']} reviews)" for r in rows[:shown])
        text = (f"Hello,\n\n{place_text}{intro}\n\nTo open the Results page, use this link, then press the Sign in button:\n{link}\n\n"
                f"{notes_text}\n\nAverages per category and in total:\n{text_rows}\n{more_text}")
        html = (f"<p>Hello,</p>{place_html}<p>{escape(intro)}</p>{_button(link, 'Sign in')}"
                f"<p>Then open <strong>Results</strong> for the full tables and downloads.</p>{notes_html}{table}{more_html}")
        return prefix + f"All {n} films have their reviews", text, html

    def judges_done(self, party_id: int, user, link: str, expires_at: str, reusable: bool = False) -> tuple[str, str, str]:
        prefix, place_text, place_html = self._place(party_id)
        data = self.registry.get(party_id).ranking.judge_rankings()
        rows = data["films"]                                                    # ranked by the judges' average
        cats = list(CATEGORY_KEYS)

        def cells(r):
            c = r["category_averages"]
            return (f'<td align="right">{r["rank"] if r["rank"] is not None else "-"}</td><td>{escape(r["title"])}</td>'
                    + "".join(f'<td align="right">{_num(c[k])}</td>' for k in cats)
                    + f'<td align="right"><b>{_num(r["average"])}</b></td><td align="right">{_num(r["reviewers_average"])}</td>')

        table, shown = _ranking_table(
            rows, [("#", "right"), ("Film", "left"), *[(k.capitalize(), "right") for k in cats], ("Judges", "right"), ("Reviewers", "right")],
            cells, self.table_budget)
        site = _site(link)
        notes_text, notes_html = _link_notes(link, expires_at, reusable)
        intro = (f"All {_plural(data['judges'], 'judge')} have rated all {_plural(data['pool_size'], 'film')}. "
                 "Highest judges' average first; the reviewers' average total is beside it for comparison.")
        text_rows = "\n".join(
            f"{r['rank'] if r['rank'] is not None else '-':>3}. {r['title']} - " + ", ".join(f"{k} {_num(r['category_averages'][k])}" for k in cats)
            + f", judges' total {_num(r['average'])}, reviewers' total {_num(r['reviewers_average'])}" for r in rows[:shown])
        text = (f"Hello,\n\n{place_text}{intro}\n\nTo open the Results page, use this link, then press the Sign in button:\n{link}\n\n"
                f"{notes_text}\n\nThe judges' results:\n{text_rows}\n")
        html = (f"<p>Hello,</p>{place_html}<p>{escape(intro)}</p>{_button(link, 'Sign in')}{notes_html}{table}")
        return prefix + "The judges have finished", text, html
