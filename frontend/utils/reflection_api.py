"""
Learning Reflection API utilities for frontend integration.

Thin httpx wrappers around the backend's /api/reflection/* endpoints, matching
the {"success": bool, ...}-never-raises convention used by the other api utils.

The question config (steps, options, units) comes from the backend; each
saved reflection is an "entry" with its own entry_id (see
backend/services/reflection_service.py).
"""

from utils import api_http as httpx  # adds the learner API token
from config import backend_endpoint

_TIMEOUT = 20


def _call(method: str, path: str, **kwargs) -> dict:
    try:
        response = getattr(httpx, method)(f"{backend_endpoint}api/reflection/{path}", timeout=_TIMEOUT, **kwargs)
        try:
            body = response.json()
        except Exception:
            body = {}
        if response.status_code == 200:
            return body
        return {"success": False, "error": body.get("error") or f"Status code: {response.status_code}"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def get_reflection_questions() -> dict:
    """The guided-reflection config: steps, questions, options, units."""
    return _call("get", "questions")


def list_reflections() -> dict:
    """The learner's reflections, newest first ({"entries": [...]})."""
    return _call("get", "entries")


def save_reflection(entry_id, unit_code, answers: dict) -> dict:
    """Create (entry_id None) or update a reflection. Returns {"entry_id": ...}."""
    return _call("post", "entries", json={"entry_id": entry_id, "unit_code": unit_code, "answers": answers})


def set_reflection_followup(entry_id: str, status: str) -> dict:
    """How a past plan went: done | partly | notyet."""
    return _call("put", f"entries/{entry_id}/followup", json={"status": status})


def get_efficacy(unit_code: str) -> dict:
    """Confidence per SKKNI element over time, against what the learner has shown
    (services/efficacy_service.py): {"points", "elements", "calibration", "current_level", "target"}."""
    return _call("get", "efficacy", params={"unit_code": unit_code})
