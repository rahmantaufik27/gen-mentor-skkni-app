"""Learner API authentication.

POST /api/auth/login returns a signed token (itsdangerous, keyed by the app's
SECRET_KEY). The frontend sends it on every call as
    Authorization: Bearer <token>
and init_learner_auth() checks it once, before any learner route runs:

  * no / bad / expired token          -> 401 {"auth_error": true}
  * a user_id in the query string, JSON
    body or form that isn't the token's -> 403
  * otherwise g.user_id = the token's user, which routes read through
    current_user_id() instead of trusting a user_id sent by the client.

Tokens are stateless (nothing stored server-side), so they survive a backend
restart; they expire after TOKEN_MAX_AGE. Admin endpoints (/api/admin/*) keep
their own X-Admin-Token check and are skipped here.
"""

import re

from flask import g, jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

TOKEN_MAX_AGE = 24 * 60 * 60  # seconds
_SALT = "gamaskill-learner-token"

# Reachable without a learner token.
_PUBLIC = {
    "/api/auth/register", "/api/auth/login", "/api/auth/logout", "/api/auth/me",
    "/api/auth/verify-email", "/api/auth/resend-verification",
    "/api/auth/forgot-password", "/api/auth/reset-password",
    "/api/quiz/health", "/api/chatbot/health",
    # static catalogue data, the same for everyone
    "/api/materials/all", "/api/materials/units", "/api/quiz/unit-codes", "/api/reflection/questions",
}
# Profile photos are loaded by the browser (<img src>), which can't send the header.
_PUBLIC_PATTERNS = [re.compile(r"^/api/auth/profile-photo/[^/]+$")]

_serializer = None


def issue_token(user_id) -> str:
    return _serializer.dumps({"uid": str(user_id)})


def current_user_id() -> str:
    """The authenticated learner's id (set by the before_request hook)."""
    return g.get("user_id")


def foreign_session_response(sessions: dict, session_id):
    """For the in-memory exam / practice sessions: a 403 response when the
    session exists but was started by another user, else None (an unknown
    id is left to the service's own "Session not found")."""
    session = sessions.get(session_id) if session_id else None
    if session is not None and str(session.get("user_id")) != str(current_user_id()):
        return jsonify({"success": False, "error": "This session belongs to another user."}), 403
    return None


def _is_public(path: str) -> bool:
    if not path.startswith("/api/") or path.startswith("/api/admin/") or path == "/api/admin":
        return True
    return path in _PUBLIC or any(p.match(path) for p in _PUBLIC_PATTERNS)


def _claimed_user_ids():
    """Every user_id the client put in the request (query, JSON body, form)."""
    claimed = []
    if "user_id" in request.args:
        claimed.append(request.args.get("user_id"))
    if request.is_json:
        body = request.get_json(silent=True)
        if isinstance(body, dict) and body.get("user_id") is not None:
            claimed.append(body.get("user_id"))
    if request.form and "user_id" in request.form:
        claimed.append(request.form.get("user_id"))
    return [str(c) for c in claimed if c not in (None, "")]


def init_learner_auth(app):
    global _serializer
    _serializer = URLSafeTimedSerializer(app.config["SECRET_KEY"], salt=_SALT)

    @app.before_request
    def _require_learner_token():
        if request.method == "OPTIONS" or _is_public(request.path):
            return None

        header = request.headers.get("Authorization", "")
        token = header[7:].strip() if header.startswith("Bearer ") else ""
        if not token:
            return jsonify({"success": False, "auth_error": True, "error": "Please sign in."}), 401
        try:
            payload = _serializer.loads(token, max_age=TOKEN_MAX_AGE)
        except SignatureExpired:
            return jsonify({"success": False, "auth_error": True,
                            "error": "Your session has expired. Please sign in again."}), 401
        except BadSignature:
            return jsonify({"success": False, "auth_error": True, "error": "Please sign in."}), 401

        g.user_id = str(payload.get("uid"))
        if any(uid != g.user_id for uid in _claimed_user_ids()):
            return jsonify({"success": False, "error": "You can only access your own data."}), 403
        return None
