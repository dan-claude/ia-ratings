"""The words of the automatic emails: the subject, a plain-text version and an HTML version of each.

A builder is `builder(user_row, link, expires_at_iso) -> (subject, text, html)`; `link` is that person's own
one-time sign-in link, built from PUBLIC_URL. Every message is written for exactly one person."""
from datetime import datetime
from html import escape
from urllib.parse import quote

from ..categories import CATEGORY_KEYS
from .distribution_service import REVIEWS_PER_FILM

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


def _link_notes(link: str, expires_at: str) -> tuple[str, str]:
    """The same few sentences about the link, as plain text and as HTML."""
    when = _day(expires_at)
    text = (f"The link works once and expires on {when} (UTC). Don't forward it: whoever opens it first is signed in "
            f"as you. To come back later, open {_site(link)} and use \"Email me a link\".")
    html = (f"<p>The link works once and expires on {escape(when)} (UTC). Don't forward it: whoever opens it first is "
            f'signed in as you. To come back later, open <a href="{escape(_site(link), quote=True)}">the site</a> and use '
            f"<strong>Email me a link</strong>.</p>")
    return text, html


def _films_table(site: str, films: list[dict], judging: bool) -> str:
    rows = "".join(
        f'<tr><td{CELL}><a href="{escape(site + "/#/film/" + quote(f["identifier"], safe="") + ("/judges" if judging else ""), quote=True)}">'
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


class NotificationEmails:
    """Builds the emails. Needs the rating service to know which films each person holds."""

    def __init__(self, rating_service, ranking_service=None):
        self.rating = rating_service
        self.ranking = ranking_service
        self.table_budget = HTML_TABLE_BUDGET

    def _films(self, user, round: str) -> list[dict]:
        return [f for f in (self.rating.my_films(int(user["id"])) or []) if f["round"] == round]

    def reviewers_ready(self, user, link: str, expires_at: str) -> tuple[str, str, str]:
        films = self._films(user, "reviewers")
        n = _plural(len(films), "film")
        notes_text, notes_html = _link_notes(link, expires_at)
        intro = f"The films are ready to review. {n} {'has' if len(films) == 1 else 'have'} been assigned to you."
        advice = ("Rate them in any order, over as many sittings as you like. You can reopen any film from My films and "
                  "change your scores until the judges' pool is chosen.")
        text = (f"Hello,\n\n{intro}\n{advice}\n\nTo start, open this link, then press the Sign in button:\n{link}\n\n"
                f"{notes_text}\n\nYour films:\n{_films_text(films)}\n\nIf you were not expecting this message, you can ignore it.")
        html = (f"<p>Hello,</p><p>The films are ready to review. <strong>{escape(n)}</strong> "
                f"{'has' if len(films) == 1 else 'have'} been assigned to you. {escape(advice)}</p>"
                f"{_button(link, 'Sign in and start')}{notes_html}"
                f"<p><strong>Your films</strong></p>{_films_table(_site(link), films, False)}"
                f"<p>If you were not expecting this message, you can ignore it.</p>")
        return "Your films are ready to review", text, html

    def judges_ready(self, user, link: str, expires_at: str) -> tuple[str, str, str]:
        films = self._films(user, "judges")
        films.sort(key=lambda f: (f["title"].lower(), f["identifier"]))        # alphabetical: the order would reveal the ranking
        n = _plural(len(films), "film")
        notes_text, notes_html = _link_notes(link, expires_at)
        intro = f"The judges' round is ready: {n} for you to judge. The reviewers' scores are not shown."
        text = (f"Hello,\n\n{intro}\n\nTo start, open this link, then press the Sign in button:\n{link}\n\n"
                f"{notes_text}\n\nThe films to judge (in alphabetical order):\n{_films_text(films)}\n\n"
                f"If you were not expecting this message, you can ignore it.")
        html = (f"<p>Hello,</p><p>The judges' round is ready: <strong>{escape(n)}</strong> for you to judge. "
                f"The reviewers' scores are not shown.</p>{_button(link, 'Sign in and start')}{notes_html}"
                f"<p><strong>The films to judge</strong> (alphabetical)</p>{_films_table(_site(link), films, True)}"
                f"<p>If you were not expecting this message, you can ignore it.</p>")
        return "Films to judge", text, html

    # -- the emails to admins: the tables are in the message itself, nothing is attached ---------------------

    def all_reviewed(self, user, link: str, expires_at: str) -> tuple[str, str, str]:
        rows = [r for r in self.ranking.rankings() if r["reviews"] > 0]       # highest average total first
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
        notes_text, notes_html = _link_notes(link, expires_at)
        intro = f"Every film has now been rated by {REVIEWS_PER_FILM} reviewers. Highest average total first."
        more_text = more_html = ""
        if shown < n:
            more_text = f"\nShowing the top {shown} of {n} films. The full table, with downloads, is on the Results page: {site}/#/admin/results\n"
            more_html = (f'<p>Showing the top {shown} of {n} films. The full table, with downloads, is on the '
                         f'<a href="{escape(site, quote=True)}/#/admin/results">Results page</a>.</p>')
        text_rows = "\n".join(
            f"{r['rank']:>3}. {r['title']} - " + ", ".join(f"{k} {_num(r['category_averages'][k])}" for k in cats)
            + f", total {_num(r['average'])} ({r['reviews']} reviews)" for r in rows[:shown])
        text = (f"Hello,\n\n{intro}\n\nTo open the Results page, use this link, then press the Sign in button:\n{link}\n\n"
                f"{notes_text}\n\nAverages per category and in total:\n{text_rows}\n{more_text}")
        html = (f"<p>Hello,</p><p>{escape(intro)}</p>{_button(link, 'Sign in')}"
                f"<p>Then open <strong>Results</strong> for the full tables and downloads.</p>{notes_html}{table}{more_html}")
        return f"All {n} films have their reviews", text, html

    def judges_done(self, user, link: str, expires_at: str) -> tuple[str, str, str]:
        data = self.ranking.judge_rankings()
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
        notes_text, notes_html = _link_notes(link, expires_at)
        intro = (f"All {_plural(data['judges'], 'judge')} have rated all {_plural(data['pool_size'], 'film')}. "
                 "Highest judges' average first; the reviewers' average total is beside it for comparison.")
        text_rows = "\n".join(
            f"{r['rank'] if r['rank'] is not None else '-':>3}. {r['title']} - " + ", ".join(f"{k} {_num(r['category_averages'][k])}" for k in cats)
            + f", judges' total {_num(r['average'])}, reviewers' total {_num(r['reviewers_average'])}" for r in rows[:shown])
        text = (f"Hello,\n\n{intro}\n\nTo open the Results page, use this link, then press the Sign in button:\n{link}\n\n"
                f"{notes_text}\n\nThe judges' results:\n{text_rows}\n")
        html = (f"<p>Hello,</p><p>{escape(intro)}</p>{_button(link, 'Sign in')}{notes_html}{table}")
        return "The judges have finished", text, html
