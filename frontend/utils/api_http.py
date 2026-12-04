"""httpx, with the signed-in learner's API token attached.

The backend accepts learner calls only with the token it issued at login
(backend/services/learner_auth.py). The utils/*_api.py modules import this
module *as* httpx:

    from utils import api_http as httpx

so their existing httpx.get/post/put/delete calls send
"Authorization: Bearer <token>" without any other change. Everything else
(ConnectError, TimeoutException, Client, ...) is plain httpx.

When the backend answers 401 with auth_error (token missing or expired),
the learner is signed out and sent to the Login page with the backend's
message, instead of every widget on the page showing its own error.
"""

import httpx as _httpx
import streamlit as st
from httpx import *  # noqa: F401,F403  (exceptions, Client, Response, ...)


def _on_script_thread() -> bool:
    """st.session_state / st.switch_page only work on Streamlit's script
    thread; background threads (the free-notes autosave timer) have none."""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        return get_script_run_ctx(suppress_warning=True) is not None
    except Exception:
        return False


def _with_token(kwargs: dict) -> dict:
    # A background thread can't read the session, so it passes the token in
    # explicitly as auth_token=... (captured on the script thread).
    token = kwargs.pop("auth_token", None)
    if not token and _on_script_thread():
        token = st.session_state.get("auth_token")
    if token:
        headers = dict(kwargs.get("headers") or {})
        headers.setdefault("Authorization", f"Bearer {token}")
        kwargs["headers"] = headers
    return kwargs


def _check(response):
    if response.status_code == 401:
        try:
            body = response.json()
        except Exception:
            body = {}
        if (isinstance(body, dict) and body.get("auth_error") and _on_script_thread()
                and st.session_state.get("logged_in")):
            from utils.auth_guard import clear_login_state
            clear_login_state()
            st.session_state.login_error = body.get("error") or "Please sign in again."
            st.switch_page("pages/login.py")  # BaseException: not swallowed by callers' `except Exception`
    return response


def get(url, **kwargs):
    return _check(_httpx.get(url, **_with_token(kwargs)))


def post(url, **kwargs):
    return _check(_httpx.post(url, **_with_token(kwargs)))


def put(url, **kwargs):
    return _check(_httpx.put(url, **_with_token(kwargs)))


def delete(url, **kwargs):
    return _check(_httpx.delete(url, **_with_token(kwargs)))


def request(method, url, **kwargs):
    return _check(_httpx.request(method, url, **_with_token(kwargs)))
