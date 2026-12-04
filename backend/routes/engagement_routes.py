"""
Engagement page routes (see services/engagement_service.py):
  GET /api/engagement               everything the page shows
  PUT /api/engagement/weekly-goal   {"days": 1..7}
"""

from flask import Blueprint, jsonify, request

from services.engagement_service import EngagementService
from services.learner_auth import current_user_id

engagement_bp = Blueprint("engagement", __name__, url_prefix="/api/engagement")


def init_engagement_routes(app, service: EngagementService):
    @engagement_bp.route("", methods=["GET"])
    def get_engagement():
        user_id = current_user_id()
        if not user_id:
            return jsonify({"success": False, "error": "User ID required"}), 400
        result = service.get_engagement(user_id)
        return jsonify(result), 200 if result.get("success") else 400

    @engagement_bp.route("/weekly-goal", methods=["PUT"])
    def set_weekly_goal():
        user_id = current_user_id()
        if not user_id:
            return jsonify({"success": False, "error": "User ID required"}), 400
        result = service.set_weekly_goal(user_id, (request.get_json() or {}).get("days"))
        return jsonify(result), 200 if result.get("success") else 400

    app.register_blueprint(engagement_bp)
