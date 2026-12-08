"""
Main Flask application for the Quiz Backend.

App-factory entry point: wires QuestionLoader -> QuizService -> QuizController
-> routes, and registers the auth blueprint. Run directly to start the dev server.
"""

import os
import sys
from flask import Flask, jsonify
from flask_cors import CORS

# Add current directory to path so `services.*`/`controllers.*`/`routes.*` absolute imports resolve
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from services.question_loader import QuestionLoader
from services.quiz_service import QuizService
from services.materials_service import MaterialsService
from services.practice_service import PracticeService
from services.chatbot_service import ChatbotService
from services.learning_path_stats_service import LearningPathStatsService
from services.notes_service import NotesService
from services.reflection_service import ReflectionService
from services.free_notes_service import FreeNotesService
from services.discussion_service import DiscussionService
from controllers.quiz_controller import QuizController
from controllers.materials_controller import MaterialsController
from controllers.practice_controller import PracticeController
from controllers.chatbot_controller import ChatbotController
from controllers.learning_path_stats_controller import LearningPathStatsController
from controllers.notes_controller import NotesController
from controllers.reflection_controller import ReflectionController
from controllers.free_notes_controller import FreeNotesController
from controllers.discussion_controller import DiscussionController
from routes.quiz_routes import init_quiz_routes
from routes.auth_routes import init_auth_routes
from routes.materials_routes import init_materials_routes
from routes.admin_routes import init_admin_routes
from routes.practice_routes import init_practice_routes
from routes.chatbot_routes import init_chatbot_routes
from routes.learning_path_stats_routes import init_learning_path_stats_routes
from routes.notes_routes import init_notes_routes
from routes.reflection_routes import init_reflection_routes
from routes.free_notes_routes import init_free_notes_routes
from routes.discussion_routes import init_discussion_routes
from routes.notebook_routes import init_notebook_routes
from routes.engagement_routes import init_engagement_routes
from services.engagement_service import EngagementService
from services.tutor_service import TutorService
from services.notebook_service import NotebookService
from services.neo4j_service import get_neo4j_service
from services.learner_auth import init_learner_auth


def _load_secret_key(base_dir: str) -> str:
    """SECRET_KEY env var, else backend/secret.key (created once with a
    random value; gitignored). Stable across restarts, so issued tokens
    stay valid."""
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key
    path = os.path.join(base_dir, "secret.key")
    if not os.path.exists(path):
        import secrets
        with open(path, "w", encoding="utf-8") as f:
            f.write(secrets.token_hex(32))
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


# Table creation is disabled at startup: the users/quiz schema already exists
# in the live database and is managed manually, not via these migration scripts.
# from migrations.001_create_users_table import create_users_table
# from migrations.002_create_quiz_tables import create_quiz_tables


def create_app(config=None):
    """
    Create and configure Flask application
    
    Args:
        config: Configuration dictionary
        
    Returns:
        Flask application
    """
    app = Flask(__name__)

    # Default configuration
    if config is None:
        config = {}

    # Get paths
    base_dir = os.path.dirname(os.path.abspath(__file__))
    data_dir = os.path.join(base_dir, "data")
    storage_dir = os.path.join(base_dir, "storage")

    # Create directories if they don't exist
    os.makedirs(data_dir, exist_ok=True)
    os.makedirs(storage_dir, exist_ok=True)

    # Configuration
    app.config.update(
        JSON_SORT_KEYS=False,
        JSONIFY_PRETTYPRINT_REGULAR=True,
        # Signs the session cookie and the learner API tokens
        # (services/learner_auth.py). Never a hard-coded value: anyone who
        # knew it could forge a token for any user.
        SECRET_KEY=_load_secret_key(base_dir),
        SESSION_COOKIE_SECURE=False,  # Set to True in production with HTTPS
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax"
    )

    # CORS only matters for browser JavaScript; the Streamlit frontend calls
    # the API server-side. Limit it to the frontend's origin(s).
    CORS(app, origins=[o.strip() for o in os.environ.get("CORS_ORIGINS", "http://localhost:8501").split(",") if o.strip()])

    # Every learner /api/* call needs the token issued at login.
    init_learner_auth(app)

    # Largest request accepted (profile photos are the only uploads). Bigger
    # requests get a JSON 413 instead of being read into memory / saved.
    app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024

    @app.errorhandler(413)
    def _too_large(_e):
        return jsonify({"success": False, "error": "That file is too large (5 MB at most)."}), 413

    # Initialize services
    question_loader = QuestionLoader(data_dir)
    quiz_service = QuizService(question_loader)
    materials_service = MaterialsService()
    practice_service = PracticeService()
    # Standalone learning assistant - independent of DB/Neo4j/user model
    # (see services/chatbot_service.py and services/llm/).
    chatbot_service = ChatbotService()
    # Lightweight Learning Path statistics (reads Practice/mastery, appends to
    # its own user_activity log) - see services/learning_path_stats_service.py.
    stats_service = LearningPathStatsService()
    # Notes/bookmarks - standalone CRUD over its own user_notes table
    # (see services/notes_service.py), independent of all other modules.
    notes_service = NotesService()
    # Learning Reflection - config-backed questions + per-user answers in its
    # own user_reflections table (see services/reflection_service.py).
    reflection_service = ReflectionService()
    # User-authored WYSIWYG free notes (Cue Questions -> Free Question, Key
    # Points -> Free Notes) - standalone CRUD over its own user_free_notes
    # table (see services/free_notes_service.py).
    free_notes_service = FreeNotesService()
    # Peer-to-peer Q&A forum, one thread per unit (Learning Path ->
    # Discussion) - standalone CRUD over its own unit_discussion_posts
    # table (see services/discussion_service.py).
    discussion_service = DiscussionService()

    # Initialize controllers
    controller = QuizController(quiz_service)
    materials_controller = MaterialsController(materials_service)
    practice_controller = PracticeController(practice_service)
    chatbot_controller = ChatbotController(chatbot_service)
    stats_controller = LearningPathStatsController(stats_service)
    notes_controller = NotesController(notes_service)
    reflection_controller = ReflectionController(reflection_service)
    free_notes_controller = FreeNotesController(free_notes_service)
    discussion_controller = DiscussionController(discussion_service)

    # Initialize routes
    init_quiz_routes(app, controller)
    init_materials_routes(app, materials_controller)
    init_admin_routes(app, quiz_service, practice_service)
    init_practice_routes(app, practice_controller)
    notebook_service = NotebookService(get_neo4j_service())
    init_chatbot_routes(app, chatbot_controller, TutorService(notebook_service))
    init_learning_path_stats_routes(app, stats_controller)
    init_notes_routes(app, notes_controller)
    init_reflection_routes(app, reflection_controller)
    init_free_notes_routes(app, free_notes_controller)
    init_discussion_routes(app, discussion_controller)
    # Cornell notebook (Learning Path -> Notes), see services/notebook_service.py
    init_notebook_routes(app, notebook_service)
    # Engagement page (streaks, weekly goal, badges, peers), see services/engagement_service.py
    init_engagement_routes(app, EngagementService(stats_service))

    # Initialize authentication
    print("Initializing authentication system...")
    # create_users_table()  # Create users table if it doesn't exist
    init_auth_routes(app)  # Initialize auth routes

    # Root endpoint
    @app.route("/", methods=["GET"])
    def root():
        """Root endpoint"""
        return jsonify({
            "message": "Gen-Mentor Backend API",
            "version": "1.0.0",
            "endpoints": {
                "auth": {
                    "register": "POST /api/auth/register",
                    "login": "POST /api/auth/login",
                    "logout": "POST /api/auth/logout",
                    "get_current_user": "GET /api/auth/me"
                },
                "quiz": {
                    "health": "/api/quiz/health",
                    "start_quiz": "POST /api/quiz/start",
                    "get_question": "GET /api/quiz/question/<session_id>/<question_index>",
                    "submit_answer": "POST /api/quiz/submit-answer",
                    "get_progress": "GET /api/quiz/progress/<session_id>",
                    "complete_quiz": "POST /api/quiz/complete/<session_id>",
                    "get_results": "GET /api/quiz/results/<session_id>",
                    "get_all_results": "GET /api/quiz/all-results",
                    "get_results_summary": "GET /api/quiz/results-summary",
                    "get_mastery_summary": "GET /api/quiz/mastery-summary",
                    "get_test_analytics": "GET /api/quiz/test-analytics",
                    "get_unit_code_map": "GET /api/quiz/unit-codes",
                    "get_recommended_questions": "GET /api/quiz/recommended-questions"
                },
                "materials": {
                    "get_all": "GET /api/materials/all",
                    "get_recommended": "GET /api/materials/recommended",
                    "generate_learning": "POST /api/materials/generate-learning"
                },
                "practice": {
                    "start_practice": "POST /api/practice/start",
                    "get_question": "GET /api/practice/question/<session_id>/<question_index>",
                    "submit_answer": "POST /api/practice/submit-answer",
                    "complete_practice": "POST /api/practice/complete/<session_id>",
                    "get_practice_analytics": "GET /api/practice/analytics"
                },
                "chatbot": {
                    "chat": "POST /api/chatbot/chat",
                    "health": "GET /api/chatbot/health"
                },
                "learning_path": {
                    "get_stats": "GET /api/learning-path/stats",
                    "record_activity": "POST /api/learning-path/activity"
                },
                "notes": {
                    "list": "GET /api/notes",
                    "keys": "GET /api/notes/keys",
                    "create": "POST /api/notes",
                    "delete": "DELETE /api/notes"
                },
                "reflection": {
                    "get_questions": "GET /api/reflection/questions",
                    "get_answers": "GET /api/reflection/answers",
                    "save_answer": "POST /api/reflection/answers",
                    "delete_answer": "DELETE /api/reflection/answers"
                },
                "free_notes": {
                    "list": "GET /api/free-notes",
                    "create": "POST /api/free-notes",
                    "update": "PUT /api/free-notes",
                    "delete": "DELETE /api/free-notes"
                },
                "discussions": {
                    "list": "GET /api/discussions?unit_code=",
                    "create": "POST /api/discussions",
                    "delete": "DELETE /api/discussions"
                },
                "admin": {
                    "login": "POST /api/admin/login",
                    "logout": "POST /api/admin/logout",
                    "get_all_users": "GET /api/admin/users",
                    "update_inference_method": "PUT /api/admin/users/<user_id>/inference-method",
                    "bulk_update_inference_method": "PUT /api/admin/users/inference-method"
                }
            }
        }), 200

    # Error handlers
    @app.errorhandler(404)
    def not_found(error):
        """Handle 404 errors"""
        return jsonify({"error": "Endpoint not found"}), 404

    @app.errorhandler(500)
    def internal_error(error):
        """Handle 500 errors"""
        return jsonify({"error": "Internal server error"}), 500

    return app


if __name__ == "__main__":
    app = create_app()
    print("\n" + "="*50)
    print("Starting Gen-Mentor Backend Server...")
    print("="*50)
    print("Endpoints available at:")
    print("  - API Root: http://127.0.0.1:5000")
    print("  - Register: POST http://127.0.0.1:5000/api/auth/register")
    print("  - Login: POST http://127.0.0.1:5000/api/auth/login")
    print("  - Logout: POST http://127.0.0.1:5000/api/auth/logout")
    print("="*50 + "\n")

    # Flask's own app.run() dev server is single-threaded by default - it
    # handles one request at a time, which doesn't hold up under real
    # concurrent load (found during a 200-concurrent-user scalability
    # audit). waitress is the production-grade replacement used here
    # instead of gunicorn because gunicorn needs fork(), which Windows
    # doesn't have. threads=16 lets that many requests run at once, kept
    # under config/database.py's connection pool cap (_POOL_MAXCONN=20) so
    # a full burst of requests never queues waiting on a free pooled
    # connection.
    #
    # Set FLASK_DEBUG=1 to fall back to Flask's dev server instead (auto-
    # reload + interactive in-browser traceback debugger) while actively
    # developing a change - waitress doesn't have either of those, but is
    # what actually gets used day-to-day / at real load.
    if os.environ.get("FLASK_DEBUG") == "1":
        app.run(host="127.0.0.1", port=5000, debug=True)
    else:
        from waitress import serve
        print("Serving with waitress (production WSGI server, threads=16)\n")
        serve(app, host="127.0.0.1", port=5000, threads=16)
