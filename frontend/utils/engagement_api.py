"""
Engagement page API helpers, wrapping /api/engagement
(backend/routes/engagement_routes.py). Every function returns a
{"success": bool, ...} dict and never raises.
"""

from utils import api_http as httpx  # adds the learner API token
from config import backend_endpoint

_TIMEOUT = 20


def _call(method: str, path: str, **kwargs) -> dict:
    try:
        response = getattr(httpx, method)(f"{backend_endpoint}api/engagement{path}", timeout=_TIMEOUT, **kwargs)
        try:
            body = response.json()
        except Exception:
            body = {}
        if response.status_code == 200:
            return body
        return {"success": False, "error": body.get("error") or f"Status code: {response.status_code}"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def get_engagement() -> dict:
    """Days (12 weeks), streaks, weekly goal, totals, units, peer standing, help and next-up actions."""
    return _call("get", "")


def set_weekly_goal(days: int) -> dict:
    return _call("put", "/weekly-goal", json={"days": int(days)})
