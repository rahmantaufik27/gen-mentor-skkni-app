"""
API routes for Learning Reflection - thin HTTP layer over ReflectionController.
Mounted under /api/reflection/*.

  - GET  /reflection/questions                  -> question config (public)
  - GET  /reflection/entries                    -> the learner's reflections, newest first
  - POST /reflection/entries                    -> create (no entry_id) or update one reflection
  - PUT  /reflection/entries/<entry_id>/followup -> how the plan went (done|partly|notyet)
  - GET  /reflection/efficacy?unit_code=        -> confidence per element over time, vs. what the
                                                   learner has shown (services/efficacy_service.py)

The learner is always the one in the API token (services/learner_auth.py).
"""

from flask import Blueprint, request, jsonify
from controllers.reflection_controller import ReflectionController
from services.learner_auth import current_user_id
from services.efficacy_service import EfficacyService

reflection_bp = Blueprint("reflection", __name__, url_prefix="/api/reflection")


def init_reflection_routes(app, controller: ReflectionController):
    """Initialize reflection routes."""

    def _reply(result):
        return jsonify(result), (200 if result.get("success") else 400)

    @reflection_bp.route("/questions", methods=["GET"])
    def get_questions():
        return _reply(controller.get_questions())

    @reflection_bp.route("/entries", methods=["GET"])
    def list_entries():
        return _reply(controller.list_entries(current_user_id()))

    @reflection_bp.route("/entries", methods=["POST"])
    def save_entry():
        data = request.get_json() or {}
        return _reply(controller.save_entry(
            current_user_id(), data.get("entry_id"), data.get("unit_code"), data.get("answers") or {}))

    @reflection_bp.route("/entries/<entry_id>/followup", methods=["PUT"])
    def set_followup(entry_id):
        data = request.get_json() or {}
        return _reply(controller.set_followup(current_user_id(), entry_id, data.get("status")))

    efficacy = EfficacyService()

    @reflection_bp.route("/efficacy", methods=["GET"])
    def get_efficacy():
        return _reply(efficacy.overview(current_user_id(), (request.args.get("unit_code") or "").strip()))

    app.register_blueprint(reflection_bp)
