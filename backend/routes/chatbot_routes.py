"""
API routes for the chatbot endpoints - thin HTTP layer over ChatbotController.
Mounted under /api/chatbot/*.

The learning assistant: POST /chat returns a reply that knows the learner's unit and level,
is grounded in the unit's reference texts and never answers a pasted practice question
(services/tutor_service.py); GET /context returns what it knows about the learner.
"""

from flask import Blueprint, request, jsonify
from controllers.chatbot_controller import ChatbotController
from services.learner_auth import current_user_id

chatbot_bp = Blueprint("chatbot", __name__, url_prefix="/api/chatbot")


def init_chatbot_routes(app, controller: ChatbotController, tutor=None):
    """
    Initialize chatbot routes.

    Args:
        app: Flask application
        controller: ChatbotController instance
    """

    @chatbot_bp.route("/chat", methods=["POST"])
    def chat():
        """Return an assistant reply for the posted conversation."""
        data = request.get_json(silent=True) or {}
        messages = data.get("messages")

        if not isinstance(messages, list) or not messages:
            return jsonify({"success": False, "error": "A non-empty 'messages' list is required."}), 400

        if tutor is not None:
            # pedagogical assistant: knows the learner's unit and level, grounded in the unit's
            # reference texts, guards practice questions (services/tutor_service.py)
            result = tutor.reply(current_user_id(), messages, data.get("unit_code"), data.get("page"), data.get("guard"))
        else:
            result = controller.chat(messages)
        # 200 on success; 503 when the assistant/provider is unavailable, so the
        # client can tell a transient outage from a bad request (400 above).
        status_code = 200 if result.get("success") else 503
        return jsonify(result), status_code

    @chatbot_bp.route("/context", methods=["GET"])
    def context():
        """The learner context the assistant uses (role, units with levels, default unit)."""
        if tutor is None:
            return jsonify({"success": False, "error": "Not available"}), 404
        result = tutor.context(current_user_id())
        return jsonify(result), 200 if result.get("success") else 500

    @chatbot_bp.route("/health", methods=["GET"])
    def health():
        """Report whether the underlying LLM provider is reachable."""
        result = controller.health()
        status_code = 200 if result.get("success") else 500
        return jsonify(result), status_code

    app.register_blueprint(chatbot_bp)
