"""Who may do what, and in which place.

Every `/api/` route is marked with exactly one **access class** by one of the decorators below; a test lists every
route and fails if one has no class, so a new route can't be added without deciding who may call it.

| class      | who                                                                          | decorator   |
|------------|------------------------------------------------------------------------------|-------------|
| public     | anyone, signed in or not                                                     | `@public`   |
| signed_in  | any signed-in person (nothing to do with a place)                            | `@signed_in`|
| member     | someone who belongs to the place (any role), or a site admin                 | `@member`   |
| host       | the place's host, or a site admin (who acts as host everywhere)              | `@host`     |
| site       | a site admin only                                                            | `@site`     |

"The place" is the party in the URL (`/api/parties/<id>/...`), or the main contest (party 1) for the old addresses
(`/api/...`). Someone who doesn't belong to a place gets **404** for it (so they can't tell which watch parties exist),
a member who isn't its host gets 403 on host routes, and a closed place refuses every change with 409 `party_closed`
(it can still be read and downloaded). The main contest is a place like any other: someone who holds no role in it (a person
who only belongs to watch parties, or has no role anywhere) gets the same 404 for its routes, so a watch-party guest never
reaches the main contest's films or progress.
"""
from functools import wraps

from flask import current_app, g, jsonify, request, session

from .auth_session import current_user_id
from .repositories.party_repo import MAIN_PARTY_ID  # noqa: F401  (place_id() default)

PUBLIC, SIGNED_IN, MEMBER, HOST, SITE = "public", "signed_in", "member", "host", "site"
CLASSES = (PUBLIC, SIGNED_IN, MEMBER, HOST, SITE)
_READ_ONLY_METHODS = ("GET", "HEAD", "OPTIONS")


def _refuse(status: int, message: str, **extra):
    return jsonify({"error": message, **extra}), status


def place_id() -> int:
    """The place this request is about (the main contest unless the address names a party)."""
    return int(getattr(g, "party_id", MAIN_PARTY_ID))


def ctx():
    """The services of this request's place (only after a `member` or `host` route has been entered)."""
    return g.ctx


def enter(level: str):
    """Check the caller against the access class. Returns None to carry on, or an error response."""
    if level == PUBLIC:
        return None
    uid = current_user_id()
    if not uid:
        return _refuse(401, "Not logged in")
    user = current_app.repos["users"].get_by_id(uid)
    if not user or user["archived_at"]:
        return _refuse(401, "Not logged in")
    g.user_id, g.user, g.is_site_admin = uid, user, bool(user["is_admin"])
    if level == SIGNED_IN:
        return None
    if level == SITE:
        return None if g.is_site_admin else _refuse(403, "Forbidden")

    party_id = place_id()
    party = current_app.repos["parties"].get(party_id)
    if party is None:
        return _refuse(404, "Not found")
    roles = current_app.repos["memberships"].roles(party_id, uid)
    if not (g.is_site_admin or roles):
        return _refuse(404, "Not found")          # not theirs (the main contest included): indistinguishable from a party that doesn't exist
    if level == HOST and not (g.is_site_admin or "host" in roles):
        return _refuse(403, "Forbidden")
    g.party, g.roles, g.ctx = party, roles, current_app.registry.get(party_id)
    if party["status"] == "closed" and request.method not in _READ_ONLY_METHODS:
        return _refuse(409, "This watch party is closed: it can be looked at and downloaded from, but not changed.",
                       code="party_closed")
    return None


def _marked(level: str):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            refused = enter(level)
            if refused is not None:
                return refused
            return fn(*args, **kwargs)
        wrapper.access = level
        return wrapper
    return decorator


public = _marked(PUBLIC)
signed_in = _marked(SIGNED_IN)
member = _marked(MEMBER)
host = _marked(HOST)
site = _marked(SITE)


def fresh_login(minutes: int = 15):
    """For destructive or powerful admin actions: the person must have signed in within the last `minutes`. Put it under the
    access decorator. When it isn't satisfied the answer is 401 `reauth_required`, and the page offers to email a fresh link.
    It applies only when email is set up (otherwise a fresh link couldn't be sent), is off in the local dev entrypoint, and
    can be turned off with REQUIRE_FRESH_LOGIN=0."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if (not current_app.config.get("DEV_MODE") and current_app.config.get("REQUIRE_FRESH_LOGIN", True)
                    and current_app.services["email_links"].status(None)["configured"]):
                age = current_app.repos["sessions"].age_seconds(session.get("sid") or "")
                if age is None or age > minutes * 60:
                    return _refuse(401, "For safety, this needs a recent sign-in. Ask for a new sign-in link and open it, then try again.",
                                   code="reauth_required")
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def route_classes(app) -> dict[str, str | None]:
    """{endpoint: access class or None} for every `/api/` route (used by the test that insists every route has one)."""
    out: dict[str, str | None] = {}
    for rule in app.url_map.iter_rules():
        if rule.rule.startswith("/api/"):
            out[rule.endpoint] = getattr(app.view_functions[rule.endpoint], "access", None)
    return out
