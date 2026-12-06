"""
API routes for practice-session endpoints - thin HTTP layer over
PracticeController. Mounted under /api/practice/*.

Feedback after a session: GET /feedback/<session_id>, POST /feedback/<session_id>/pattern,
POST /feedback/item/<mistake_id> (services/practice_feedback_service.py).
History: GET /history (past sessions), GET /history/<session_id> (one session's results and feedback).

Mirrors /api/quiz/* (start/question/submit-answer/complete) for UI/UX
parity with Test, but is a fully separate blueprint: Practice never writes
to quiz_attempts/user_mastery_level, so it can't affect Test's scoring or
mastery logic.
"""

from flask import Blueprint, request, jsonify
from controllers.practice_controller import PracticeController
from services.learner_auth import current_user_id, foreign_session_response
from services.practice_feedback_service import PracticeFeedbackService

practice_bp = Blueprint("practice", __name__, url_prefix="/api/practice")
feedback_service = PracticeFeedbackService()


def init_practice_routes(app, controller: PracticeController):
    """
    Initialize practice routes

    Args:
        app: Flask application
        controller: PracticeController instance
    """

    @practice_bp.route("/start", methods=["POST"])
    def start_practice():
        """Start a new practice session"""
        user_id = current_user_id()

        if not user_id:
            return jsonify({"success": False, "error": "User ID required"}), 400

        result = controller.start_practice(user_id)
        status_code = 200 if result.get("success") else 400
        return jsonify(result), status_code

    @practice_bp.route("/question/<session_id>/<int:question_index>", methods=["GET"])
    def get_question(session_id, question_index):
        """Get a specific question"""
        denied = foreign_session_response(controller.practice_service.sessions, session_id)
        if denied:
            return denied
        result = controller.get_question(session_id, question_index)
        status_code = 200 if result.get("success") else 400
        return jsonify(result), status_code

    @practice_bp.route("/submit-answer", methods=["POST"])
    def submit_answer():
        """Submit an answer"""
        data = request.get_json() or {}
        session_id = data.get("session_id")
        question_index = data.get("question_index")
        selected_answer = data.get("selected_answer")

        if not all([session_id, question_index is not None, selected_answer]):
            return jsonify({"success": False, "error": "Missing required fields"}), 400

        denied = foreign_session_response(controller.practice_service.sessions, session_id)
        if denied:
            return denied

        result = controller.submit_answer(session_id, question_index, selected_answer)
        status_code = 200 if result.get("success") else 400
        return jsonify(result), status_code

    @practice_bp.route("/complete/<session_id>", methods=["POST"])
    def complete_practice(session_id):
        """Complete practice session and return results"""
        denied = foreign_session_response(controller.practice_service.sessions, session_id)
        if denied:
            return denied
        result = controller.complete_practice(session_id)
        status_code = 200 if result.get("success") else 400
        return jsonify(result), status_code

    @practice_bp.route("/analytics", methods=["GET"])
    def get_practice_analytics():
        """Get Practice Analytics dashboard summary (total sessions, per-unit progression)"""
        user_id = current_user_id()

        if not user_id:
            return jsonify({"success": False, "error": "User ID required"}), 400

        result = controller.get_practice_analytics(user_id)
        status_code = 200 if result.get("success") else 400
        return jsonify(result), status_code

    # -- feedback after a session (services/practice_feedback_service.py) --------
    # Mistakes are stored per learner; every query below is scoped to the token's user.

    @practice_bp.route("/feedback/<session_id>", methods=["GET"])
    def get_practice_feedback(session_id):
        """A finished session's mistakes (with any saved feedback) and its pattern"""
        result = feedback_service.get(current_user_id(), session_id)
        return jsonify(result), 200 if result.get("success") else 400

    @practice_bp.route("/feedback/<session_id>/pattern", methods=["POST"])
    def get_practice_pattern(session_id):
        """What the session's mistakes have in common (AI, saved)"""
        result = feedback_service.pattern(current_user_id(), session_id)
        return jsonify(result), 200 if result.get("success") else 400

    @practice_bp.route("/feedback/item/<mistake_id>", methods=["POST"])
    def get_mistake_feedback(mistake_id):
        """Feedback on one wrong answer (AI, saved); never the correct option"""
        result = feedback_service.item(current_user_id(), mistake_id)
        return jsonify(result), 200 if result.get("success") else 400

    @practice_bp.route("/history", methods=["GET"])
    def get_practice_history():
        """The learner's past practice sessions (with feedback status) and the units the next one covers"""
        return jsonify(feedback_service.history(current_user_id())), 200

    @practice_bp.route("/history/<session_id>", methods=["GET"])
    def get_practice_session(session_id):
        """One past session's results page, with its mistakes and feedback"""
        result = feedback_service.session(current_user_id(), session_id)
        return jsonify(result), 200 if result.get("success") else 404

    # Register blueprint
    app.register_blueprint(practice_bp)
