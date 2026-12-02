"""The words of the automatic emails: the subject, a plain-text version and an HTML version of each.

A builder is `builder(user_row, link, expires_at_iso) -> (subject, text, html)`; `link` is that person's own
one-time sign-in link, built from PUBLIC_URL. Every message is written for exactly one person."""
from datetime import datetime
from html import escape
from urllib.parse import quote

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


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


class NotificationEmails:
    """Builds the emails. Needs the rating service to know which films each person holds."""

    def __init__(self, rating_service):
        self.rating = rating_service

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
