from flask import Blueprint, Response, jsonify, current_app, request

from ..auth_session import current_user_id
from ..models.user import User

user_bp = Blueprint("user", __name__)

def _require_auth():
    uid = current_user_id()
    if not uid:
        return None, (jsonify({"error": "Not logged in"}), 401)
    return uid, None


@user_bp.get("/api/me")
def me():
    uid, err = _require_auth()
    if err:
        return err
    row = current_app.repos["users"].get_by_id(uid)
    if not row:
        return jsonify({"error": "Not logged in"}), 401
    user = User(
        id=int(row["id"]), email=str(row["email"]), created_at=str(row["created_at"]),
        is_admin=bool(row["is_admin"]), is_reviewer=bool(row["is_reviewer"]), is_judge=bool(row["is_judge"]),
    )
    return jsonify({
        "id": user.id, "email": user.email, "created_at": user.created_at,
        "is_admin": user.is_admin, "is_reviewer": user.is_reviewer, "is_judge": user.is_judge,
        "roles": user.roles,
    })


@user_bp.get("/api/me/films")
def my_films():
    """The films assigned to the caller with their status, alphabetical by title. Reviewers and
    judges only (403 otherwise). Listing does not mark anything as seen."""
    uid, err = _require_auth()
    if err:
        return err
    films = current_app.services["rating"].my_films(uid)
    if films is None:
        return jsonify({"error": "Forbidden"}), 403
    return jsonify({"films": films, "watch_time": current_app.services["rating"].watch_time(uid)})


@user_bp.get("/api/me/results")
def my_results():
    """The caller's own ranked films, one block per round (reviewing, judges' pool), with their scores and
    comments. Reviewers and judges only (403 otherwise)."""
    uid, err = _require_auth()
    if err:
        return err
    data = current_app.services["rating"].my_results(uid)
    if data is None:
        return jsonify({"error": "Forbidden"}), 403
    return jsonify(data)


@user_bp.get("/api/me/results.csv")
def my_results_csv():
    """The same lists as a CSV download (`?round=reviewers|judges` for just one round). Reviewers and judges only."""
    uid, err = _require_auth()
    if err:
        return err
    try:
        text = current_app.services["rating"].my_results_csv(uid, request.args.get("round"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if text is None:
        return jsonify({"error": "Forbidden"}), 403
    return Response(
        text,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="my_ratings.csv"'},
    )


@user_bp.get("/api/categories")
def categories():
    uid, err = _require_auth()
    if err:
        return err
    return jsonify(current_app.services["rating"].list_categories())
