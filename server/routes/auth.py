import logging

from flask import Blueprint, current_app, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from ..access import public
from ..auth_session import end_session, start_session

logger = logging.getLogger(__name__)

auth_bp = Blueprint("auth", __name__)

# M3: Rate limiter — init_app() is called in create_app() so it binds to the app.
# Routes that take a secret (the magic-link sign-in) put @limiter.limit(...) on themselves.
limiter = Limiter(key_func=get_remote_address)


REQUEST_LINK_MESSAGE = (
    "If that address belongs to an invited person, a sign-in link is on its way. It can take a minute "
    "to arrive: check your spam folder, and wait a few minutes before asking again."
)


ADMIN_LINK_MESSAGE = ("Administrators sign in with a one-time link sent by email. Use \"Email me a link\" on the sign-in page "
                      "(or ask another administrator to send you one).")


def admin_needs_email_link(user) -> bool:
    """Is a reusable sign-in link refused for this account? Yes for an administrator whenever email is set up (a one-time link can
    be sent instead). Not in the local dev entrypoint, and not when ALLOW_ADMIN_REUSABLE_LINKS=1 (a way back in if email is down)."""
    if not user or not user["is_admin"] or current_app.config.get("DEV_MODE") or current_app.config.get("ALLOW_ADMIN_REUSABLE_LINKS"):
        return False
    return bool(current_app.services["email_links"].status(dev_url())["configured"])


def dev_url():
    """The browser's own address, used for emailed links only in the local dev entrypoint with no
    PUBLIC_URL; never in production (a forged Host header must not steer a link)."""
    return request.host_url if current_app.config.get("DEV_MODE") else None


@auth_bp.post("/api/auth/logout")
@public
def logout():
    end_session()  # also deletes the server-side session, so a copied cookie stops working
    return jsonify({"ok": True})


@auth_bp.get("/api/auth/options")
@public
def options():
    """What the signed-out page may offer: the email form only if emailing a link can work."""
    return jsonify({"email_link": current_app.services["email_links"].status(dev_url())["configured"]})


@auth_bp.post("/api/auth/request-link")
@public
@limiter.limit("5 per minute; 20 per hour")
def request_link():
    """Self-service: email a one-time link to this address if it belongs to an invited person.
    The answer is identical for known, unknown and throttled addresses (and doesn't wait for the
    send), so it can't be used to find out who is registered. No self-signup: only existing users."""
    data = request.get_json(silent=True)
    email = data.get("email") if isinstance(data, dict) else None
    if not isinstance(email, str) or not email.strip() or len(email) > 254:
        return jsonify({"error": "Enter your email address."}), 400
    emails = current_app.services["email_links"]
    if not emails.status(dev_url())["configured"]:
        return jsonify({"error": "Emailing sign-in links is not set up. Ask an administrator for a link."}), 409
    emails.request_link(email, dev_url())
    return jsonify({"ok": True, "message": REQUEST_LINK_MESSAGE}), 202


def _short(value, limit: int = 160) -> str:
    """A browser-sent value made safe for one log line: text only, no query string or fragment, no line breaks, cut short."""
    text = value if isinstance(value, str) else ""
    text = text.split("?", 1)[0].split("#", 1)[0]
    return repr(text[:limit])


@auth_bp.post("/api/csp-report")
@public
@limiter.limit("30 per minute")
def csp_report():
    """Browsers send a violation of the report-only Content-Security-Policy here (see SECURITY_HEADERS in app.py). Nothing is
    stored: one short log line (`csp.report ...`), then 204. Rate limited, small bodies only, and every value is cut down to
    plain text with no query string, so a hostile page can't flood the log or fill it with long or multi-line text."""
    if (request.content_length or 0) <= 8192:
        data = request.get_json(silent=True, force=True)
        report = data.get("csp-report") if isinstance(data, dict) else None
        if isinstance(report, dict):
            logger.warning("csp.report directive=%s blocked=%s page=%s", _short(report.get("effective-directive") or report.get("violated-directive"), 60),
                           _short(report.get("blocked-uri"), 120), _short(report.get("document-uri"), 120))
    return "", 204


@auth_bp.post("/api/auth/signin")
@public
@limiter.limit("10 per minute; 50 per hour")
def signin():
    """Sign in with a magic link's secret (the client sends the token from the link's fragment
    after the person presses "Sign in"). The link is reusable until it expires or is cancelled."""
    data = request.get_json(silent=True) or {}
    # Shows which address the rate limit counts (see TRUSTED_PROXY_HOPS): with the right number
    # of proxy hops remote_addr is the person's own address. No email or token is logged.
    logger.info(
        "signin.attempt remote_addr=%s x_forwarded_for=%s",
        request.remote_addr,
        request.headers.get("X-Forwarded-For", "-"),
    )
    token = data.get("token")
    audit = current_app.services["audit"]
    via = "reusable_link"
    uid = current_app.services["links"].redeem(token)               # an admin-issued link (reusable) ...
    emailed_reusable = False
    if uid is None:
        found = current_app.services["email_links"].redeem_detail(token)    # ... or an emailed one (a one-time one is used up by this)
        uid, emailed_reusable = found if found else (None, False)
        via = "emailed_link"
    if uid is None:
        audit.record_failed_signin()
        # One message for unknown, cancelled and expired links: don't tell a guesser which.
        return jsonify({"error": "This sign-in link is not valid any more. Ask an administrator for a new one."}), 401
    user = current_app.repos["users"].get_by_id(uid)
    if user is not None and user["archived_at"]:                     # a removed person: the same answer as for any link that doesn't work
        audit.record_failed_signin()
        return jsonify({"error": "This sign-in link is not valid any more. Ask an administrator for a new one."}), 401
    if (via == "reusable_link" or emailed_reusable) and admin_needs_email_link(user):
        audit.record("signin_refused", actor_id=uid, actor_email=user["email"], detail={"why": "administrators use emailed one-time links"})
        return jsonify({"error": ADMIN_LINK_MESSAGE, "code": "admin_needs_email_link"}), 401
    if via == "reusable_link":
        current_app.services["links"].touch(token)                  # when it was last used, and how many times
    # L4: a fresh session after successful auth prevents session fixation.
    start_session(uid)
    audit.record("signin", actor_id=uid, actor_email=user["email"] if user else None, detail={"via": via})
    return jsonify({"ok": True})
