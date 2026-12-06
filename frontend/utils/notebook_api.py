"""
Cornell notebook API helpers (Learning Path -> Notes), wrapping
/api/notebook/* (backend/routes/notebook_routes.py). Every function returns
a {"success": bool, ...} dict and never raises.
"""

from utils import api_http as httpx  # adds the learner API token
from config import backend_endpoint

_TIMEOUT = 20
_LLM_TIMEOUT = 600  # explanations run on the local LLM, which can be slow


def _call(method: str, path: str, timeout: float = _TIMEOUT, **kwargs) -> dict:
    try:
        response = getattr(httpx, method)(f"{backend_endpoint}api/notebook{path}", timeout=timeout, **kwargs)
        try:
            body = response.json()
        except Exception:
            body = {}
        if response.status_code == 200:
            return body
        return {"success": False, "error": body.get("error") or f"Status code: {response.status_code}"}
    except httpx.TimeoutException:
        return {"success": False, "error": "The AI took too long to answer. Please try again."}
    except Exception as e:
        return {"success": False, "error": str(e)}


def get_notebook() -> dict:
    return _call("get", "")


def get_note_cues() -> dict:
    """Per unit: {"cues": [...], "not_yet": [...]} (for the Reflection page)."""
    return _call("get", "/cues")


def add_card(unit_code: str, cue: str, note: str, element_no=None, starter: bool = False) -> dict:
    """element_no: the SKKNI element (1, 2, ...) the cue covers, or None; starter: one of the starter cues."""
    return _call("post", "/cards", json={"unit_code": unit_code, "cue": cue, "note": note,
                                          "element_no": element_no, "starter": starter})


_KEEP = object()


def update_card(card_id: str, cue: str, note: str, element_no=_KEEP) -> dict:
    """element_no left out keeps the row's element tag; None removes it."""
    body = {"cue": cue, "note": note}
    if element_no is not _KEEP:
        body["element_no"] = element_no
    return _call("put", f"/cards/{card_id}", json=body)


def delete_card(card_id: str) -> dict:
    return _call("delete", f"/cards/{card_id}")


def mark_card(card_id: str, result: str) -> dict:
    return _call("post", f"/cards/{card_id}/result", json={"result": result})


def explain_card(card_id: str, mode: str) -> dict:
    return _call("post", f"/cards/{card_id}/explain", timeout=_LLM_TIMEOUT, json={"mode": mode})


def file_inbox_item(note_id: str, unit_code: str, cue: str, note: str, element_no=None) -> dict:
    return _call("post", f"/inbox/{note_id}/file",
                 json={"unit_code": unit_code, "cue": cue, "note": note, "element_no": element_no})


def remove_inbox_item(note_id: str) -> dict:
    return _call("delete", f"/inbox/{note_id}")


def save_summary(unit_code: str, summary: str) -> dict:
    return _call("put", f"/sheets/{unit_code}/summary", json={"summary": summary})


def save_why(unit_code: str, answers: dict) -> dict:
    """{"cue_job_application": {"selected": [...], "other": "..."}, "cue_role_importance": {...}};
    saved into the learner's reflection on the unit."""
    return _call("put", f"/sheets/{unit_code}/why", json={"answers": answers})


def draft_summary(unit_code: str) -> dict:
    return _call("post", f"/sheets/{unit_code}/draft-summary", timeout=_LLM_TIMEOUT)


def suggest_cues(note_id: str) -> dict:
    """Up to 3 AI-written cues for an Inbox item ({"cues": [...]})."""
    return _call("post", f"/inbox/{note_id}/suggest-cues", timeout=_LLM_TIMEOUT)


# -- sidebar badge -------------------------------------------------------------
# The number of saved items still waiting for a cue, shown next to "Notes" in
# the sidebar. Cached per session for a short while (the sidebar is drawn on
# every full rerun); anything that changes the Inbox calls invalidate_inbox_count().

_BADGE_TTL = 30  # seconds


def inbox_count() -> int:
    import time
    import streamlit as st

    cached = st.session_state.get("nb_inbox_count")
    if cached and time.time() - cached[1] < _BADGE_TTL:
        return cached[0]
    result = _call("get", "/inbox/count", timeout=5)
    count = int(result.get("count", 0)) if result.get("success") else 0
    st.session_state.nb_inbox_count = (count, time.time())
    return count


def invalidate_inbox_count():
    import streamlit as st
    st.session_state.pop("nb_inbox_count", None)
