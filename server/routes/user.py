from flask import Blueprint, current_app, g, jsonify, request

from ..access import signed_in
from ..repositories.party_repo import MAIN_PARTY_ID
from ..models.user import User
from ..services.rating_service import RatingService

user_bp = Blueprint("user", __name__)


def places_for(user_id: int, is_site_admin: bool) -> list[dict]:
    """The places a person can be in: the main contest if they hold a role there (or are a site admin), every watch
    party they belong to, and (for a site admin) every watch party, which they can act in as a host. Each is
    `{party_id, name, status, roles, is_main, acting_as_admin}`: `roles` are what they hold there (host, reviewer,
    judge), and a site admin who holds none still gets `acting_as_admin`."""
    parties = {int(p["id"]): p for p in current_app.repos["parties"].list_all()}
    held = {p["party_id"]: p["roles"] for p in current_app.repos["memberships"].places_for_user(user_id)}
    out = []
    for pid, party in parties.items():
        roles = held.get(pid, [])
        if not (roles or is_site_admin):
            continue
        out.append({"party_id": pid, "name": party["name"], "status": party["status"], "is_main": pid == MAIN_PARTY_ID,
                    "roles": roles, "acting_as_admin": bool(is_site_admin and "host" not in roles and pid != MAIN_PARTY_ID)
                    or (pid == MAIN_PARTY_ID and is_site_admin)})
    return out


@user_bp.get("/api/me")
@signed_in
def me():
    row = g.user
    user = User(
        id=int(row["id"]), email=str(row["email"]), created_at=str(row["created_at"]),
        is_admin=bool(row["is_admin"]), is_reviewer=bool(row["is_reviewer"]), is_judge=bool(row["is_judge"]),
    )
    last = row["last_party_id"]
    places = places_for(user.id, user.is_admin)
    if last not in {p["party_id"] for p in places}:
        last = None                                     # a place they no longer belong to, or one that was deleted
    # is_reviewer / is_judge / roles describe the main contest (as they always did); `places` has the rest.
    return jsonify({
        "id": user.id, "email": user.email, "created_at": user.created_at,
        "is_admin": user.is_admin, "is_reviewer": user.is_reviewer, "is_judge": user.is_judge,
        "roles": user.roles, "places": places, "last_party_id": last,
    })


@user_bp.put("/api/me/place")
@signed_in
def set_place():
    """Remember the place the person is using now (they land there after signing in): `{"party_id": 3}`.
    404 for a place they can't be in (or that doesn't exist)."""
    data = request.get_json(silent=True) or {}
    party_id = data.get("party_id")
    if isinstance(party_id, bool) or not isinstance(party_id, int):
        return jsonify({"error": "party_id (a number) is required"}), 400
    if party_id not in {p["party_id"] for p in places_for(g.user_id, bool(g.user["is_admin"]))}:
        return jsonify({"error": "Not found"}), 404
    current_app.repos["users"].set_last_party(g.user_id, party_id)
    return jsonify({"ok": True, "party_id": party_id})


@user_bp.get("/api/categories")
@signed_in
def categories():
    return jsonify(RatingService.list_categories())
