"""
Chatbot API utilities for frontend integration.

Thin httpx wrappers around the backend's /api/chatbot/* endpoints, matching
the {"success": bool, ...}-never-raises convention used by utils/quiz_api.py.

Unlike the other api utils, these read the JSON body even on non-2xx
responses, so the assistant's specific error message (e.g. "Ollama is not
running") reaches the UI instead of a generic status code.
"""

from utils import api_http as httpx  # adds the learner API token
from config import backend_endpoint

# Generous timeout: local LLM inference on the first token can be slow.
_CHAT_TIMEOUT = 180
_HEALTH_TIMEOUT = 10


def send_chat_message(messages: list, unit_code: str = None, page: str = None, guard: dict = None) -> dict:
    """
    Send the conversation and get the assistant's next reply.

    Args:
        messages: [{"role": "user"|"assistant", "content": str}, ...]
        unit_code: the unit the learner is working on (the panel's "Helping with")
        page: the page the learner is on (e.g. "Notes")
        guard: {"question_id", "mode": "hint"|"example"|"guide"} for another kind of help on a
               practice question the assistant is already guarding

    Returns:
        {"success": True, "reply": str, "check": str, "guarded": False, "unit": {...},
         "sources": {"kuk": [...], "slides": [...], "grounded": bool}}
        or, for a practice question: {"success": True, "reply": str, "guarded": True, "mode": str,
         "recall": bool, "question": {"id", "unit", "short", "bloom"}}
        or {"success": False, "error": str}
    """
    try:
        url = f"{backend_endpoint}api/chatbot/chat"
        payload = {"messages": messages, "unit_code": unit_code, "page": page, "guard": guard}
        response = httpx.post(url, json=payload, timeout=_CHAT_TIMEOUT)
        try:
            return response.json()
        except Exception:
            return {"success": False, "error": f"The assistant service returned an unexpected response (status {response.status_code})."}
    except httpx.ConnectError:
        return {"success": False, "error": "Could not reach the backend service. Make sure it is running."}
    except Exception as e:
        return {"success": False, "error": f"Could not reach the assistant: {e}"}


def get_chat_context() -> dict:
    """What the assistant knows about the learner: {"role", "default_unit", "units": [{code, short, name,
    title, level, target, status}]}."""
    try:
        response = httpx.get(f"{backend_endpoint}api/chatbot/context", timeout=_HEALTH_TIMEOUT * 2)
        try:
            return response.json()
        except Exception:
            return {"success": False, "error": f"Status code: {response.status_code}"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def check_chatbot_health() -> dict:
    """
    Check whether the underlying LLM provider (Ollama) is reachable.

    Returns:
        {"success": True, "available": bool} or {"success": False, ...}
    """
    try:
        url = f"{backend_endpoint}api/chatbot/health"
        response = httpx.get(url, timeout=_HEALTH_TIMEOUT)
        try:
            return response.json()
        except Exception:
            return {"success": False, "available": False}
    except Exception as e:
        return {"success": False, "available": False, "error": str(e)}
