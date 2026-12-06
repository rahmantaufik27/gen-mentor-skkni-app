"""
Cornell notebook API (Learning Path -> Notes), mounted under /api/notebook.

  GET    /notebook                     units, every sheet (rows + summary), Inbox
  GET    /notebook/inbox/count         items waiting for a cue (sidebar badge)
  POST   /notebook/inbox/<note_id>/suggest-cues   up to 3 AI-written cues for an Inbox item
  GET    /notebook/cues                per unit: cues and "not yet" cues (Reflection page)
  POST   /notebook/cards               add a row you write yourself {unit_code, cue, note, element_no?, starter?}
  PUT    /notebook/cards/<id>          edit a row {cue, note, element_no?}
  DELETE /notebook/cards/<id>          delete a row
  POST   /notebook/cards/<id>/result   self-test result {result: knew|notyet}
  POST   /notebook/cards/<id>/explain  AI explanation {mode: a|b|c} (hint-only for practice questions)
  POST   /notebook/inbox/<note_id>/file   file an Inbox item {unit_code, cue, note, element_no?}
  DELETE /notebook/inbox/<note_id>     remove an Inbox item (deletes the bookmark)
  PUT    /notebook/sheets/<unit>/summary  {summary}
  PUT    /notebook/sheets/<unit>/why   "where I will use it" / "why it matters" (saved in Reflection)
  POST   /notebook/sheets/<unit>/draft-summary   AI first draft of the summary

The learner is always the one in the API token (services/learner_auth.py).
"""

from flask import Blueprint, jsonify, request

from services.learner_auth import current_user_id
from services.notebook_service import NotebookService

notebook_bp = Blueprint("notebook", __name__, url_prefix="/api/notebook")


def init_notebook_routes(app, service: NotebookService):
    def reply(result):
        return jsonify(result), (200 if result.get("success") else 400)

    def body():
        return request.get_json(silent=True) or {}

    @notebook_bp.route("", methods=["GET"])
    def get_notebook():
        return reply(service.get_notebook(current_user_id()))

    @notebook_bp.route("/inbox/count", methods=["GET"])
    def inbox_count():
        return reply(service.inbox_count(current_user_id()))

    @notebook_bp.route("/inbox/<note_id>/suggest-cues", methods=["POST"])
    def suggest_cues(note_id):
        return reply(service.suggest_cues(current_user_id(), note_id))

    @notebook_bp.route("/cues", methods=["GET"])
    def cue_summary():
        return reply(service.cue_summary(current_user_id()))

    @notebook_bp.route("/cards", methods=["POST"])
    def add_card():
        d = body()
        return reply(service.add_card(current_user_id(), d.get("unit_code"), d.get("cue"), d.get("note"),
                                      d.get("element_no"), starter=bool(d.get("starter"))))

    @notebook_bp.route("/cards/<card_id>", methods=["PUT"])
    def update_card(card_id):
        d = body()
        extra = {"element_no": d.get("element_no")} if "element_no" in d else {}  # absent: keep the tag
        return reply(service.update_card(current_user_id(), card_id, d.get("cue"), d.get("note"), **extra))

    @notebook_bp.route("/cards/<card_id>", methods=["DELETE"])
    def delete_card(card_id):
        return reply(service.delete_card(current_user_id(), card_id))

    @notebook_bp.route("/cards/<card_id>/result", methods=["POST"])
    def mark_card(card_id):
        return reply(service.mark_card(current_user_id(), card_id, body().get("result")))

    @notebook_bp.route("/cards/<card_id>/explain", methods=["POST"])
    def explain_card(card_id):
        return reply(service.explain_card(current_user_id(), card_id, body().get("mode", "a")))

    @notebook_bp.route("/inbox/<note_id>/file", methods=["POST"])
    def file_item(note_id):
        d = body()
        return reply(service.file_inbox_item(current_user_id(), note_id, d.get("unit_code"), d.get("cue"), d.get("note"),
                                             d.get("element_no")))

    @notebook_bp.route("/inbox/<note_id>", methods=["DELETE"])
    def remove_item(note_id):
        return reply(service.remove_inbox_item(current_user_id(), note_id))

    @notebook_bp.route("/sheets/<unit_code>/summary", methods=["PUT"])
    def save_summary(unit_code):
        return reply(service.save_summary(current_user_id(), unit_code, body().get("summary")))

    @notebook_bp.route("/sheets/<unit_code>/why", methods=["PUT"])
    def save_why(unit_code):
        """The learner's "where I'll use it" / "why it matters" answers (stored in Reflection)."""
        return reply(service.save_why(current_user_id(), unit_code, body().get("answers") or {}))

    @notebook_bp.route("/sheets/<unit_code>/draft-summary", methods=["POST"])
    def draft_summary(unit_code):
        return reply(service.draft_summary(current_user_id(), unit_code))

    app.register_blueprint(notebook_bp)
