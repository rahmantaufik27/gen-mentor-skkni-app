"""
Learning Assistant floating widget: a bubble pinned to a corner of every
learner page (one render_chatbot_widget() call in pages/learner_profile.py,
outside the per-page branching) that opens a compact chat panel.

Pedagogical version (backend/services/tutor_service.py):
  - Context strip: the unit it is helping with (defaults to the unit open on
    Notes / Discussion, else the learner's weakest unit; the learner can
    switch), their level and target in it, and the page they are on. It
    knows the learner's role, the unit and their level; it never sees their
    test answers.
  - Replies are based on the unit's course material when it covers the
    question, show their sources (slide decks, matching KUK) and end with a
    "Check yourself" question.
  - A practice question pasted into the chat is never answered: the panel
    shows a guarded card ("answer hidden") with Hint / Similar example /
    Guiding questions, level-aware (recall questions only point to the
    material).
  - Quick buttons: Explain simpler, At work how?, Explain this unit, Quiz me,
    What should I study next? (the last one from the Engagement "Next up"
    list, no AI call).
  - A one-shot proactive greeting when the learner has Remedial units.

Conversation history lives in session state only.
"""

import hashlib
import uuid
from html import escape

import streamlit as st

from utils.chatbot_api import send_chat_message, get_chat_context
from utils.practice_api import record_chatbot_attempt, get_learning_path_stats
from utils.notes_api import get_saved_source_ids, SOURCE_CHAT, SOURCE_QUESTION
from components.notes import render_save_button

_HISTORY_KEY = "chatbot_messages"
_CONV_KEY = "chatbot_conversation_id"
_OPEN_KEY = "chatbot_widget_open"
_UNREAD_KEY = "chatbot_widget_unread"
_PROACTIVE_SENT_KEY = "chatbot_proactive_sent"
_SAVED_IDS_CACHE_KEY = "chatbot_saved_ids_cache"
_SAVED_IDS_DIRTY_KEY = "chatbot_saved_ids_dirty"
_CTX_KEY = "chatbot_ctx"
_PENDING_KEY = "chatbot_pending"

GUARD_MODES = (("hint", "Hint"), ("example", "Similar example"), ("guide", "Guiding questions"))
PAGE_LABELS = {
    "profile": "My Profile", "engagement": "Engagement", "learning_path": "Learning Path",
    "reading_materials": "Reading Materials", "material_detail": "Reading Materials", "practice": "Practice",
    "notes": "Notes", "reflection_learning": "Reflection", "discussion": "Discussion",
    "data_analytics": "Data Analytics", "test": "Test", "onboarding": "Onboarding",
}

_WELCOME = (
    "👋 Hi! I'm your learning assistant. I know your role, the unit you're working on and your level, and I "
    "answer from your course materials. Ask about any concept you're stuck on, or tap one of the buttons below."
)


def _chat_source_id(content: str) -> str:
    """Stable id for a chat message note (a content hash, so saving the same text twice is a no-op)."""
    return "msg_" + hashlib.md5((content or "").encode("utf-8")).hexdigest()[:16]


def _init_state():
    st.session_state.setdefault(_HISTORY_KEY, [])
    st.session_state.setdefault(_CONV_KEY, str(uuid.uuid4()))
    st.session_state.setdefault(_OPEN_KEY, False)
    st.session_state.setdefault(_UNREAD_KEY, False)


def _maybe_send_proactive_nudge():
    """Once per session: with Remedial units, the assistant opens the conversation itself and the
    bubble shows unread (a purely reactive tutor goes largely unused)."""
    if st.session_state.get(_PROACTIVE_SENT_KEY):
        return
    st.session_state[_PROACTIVE_SENT_KEY] = True  # before the call, so a slow backend can't retry every rerun
    stats = get_learning_path_stats()
    if not stats.get("success"):
        return
    remedial = stats.get("remedial_units", 0)
    if remedial <= 0:
        return
    st.session_state[_HISTORY_KEY].append({"role": "assistant", "content": (
        f"👋 Hi again! You still have **{remedial} unit{'s' if remedial != 1 else ''}** marked Remedial. "
        "Want to go over what's tripping you up? Ask me about any concept, or tap \"What should I study next?\".")})
    st.session_state[_UNREAD_KEY] = True


def render_chatbot_widget():
    """Render the floating bubble, expanding into the chat panel when open."""
    if not st.session_state.get("logged_in"):
        return
    _init_state()
    _maybe_send_proactive_nudge()

    is_open = st.session_state[_OPEN_KEY]
    bubble_state = "unread" if (st.session_state[_UNREAD_KEY] and not is_open) else "idle"
    with st.container(key=f"chatbot_bubble_wrap_{bubble_state}"):
        if st.button(":material/close:" if is_open else ":material/chat:", key="chatbot_bubble_btn",
                     help="Close" if is_open else "Learning Assistant"):
            opening = not is_open
            st.session_state[_OPEN_KEY] = opening
            if opening:
                st.session_state[_UNREAD_KEY] = False
                st.session_state[_SAVED_IDS_DIRTY_KEY] = True
                st.session_state[_CTX_KEY] = None  # fresh levels for this open
            st.rerun()
    if is_open:
        _render_panel()


# ============================================================================
# context
# ============================================================================

def _get_saved_chat_ids() -> set:
    """Saved chat-note ids, refetched only when the panel is (re)opened (the panel reruns on every
    click anywhere in the app while open)."""
    if st.session_state.get(_SAVED_IDS_DIRTY_KEY, True):
        st.session_state[_SAVED_IDS_CACHE_KEY] = get_saved_source_ids(SOURCE_CHAT)
        st.session_state[_SAVED_IDS_DIRTY_KEY] = False
    return st.session_state[_SAVED_IDS_CACHE_KEY]


def _context() -> dict:
    ctx = st.session_state.get(_CTX_KEY)
    if not ctx:
        ctx = get_chat_context()
        if not ctx.get("success"):
            ctx = {"success": False, "units": [], "role": {}, "default_unit": None}
        st.session_state[_CTX_KEY] = ctx
    return ctx


def _page_unit():
    page = st.session_state.get("current_page")
    if page == "notes":
        return st.session_state.get("nb_unit")
    if page == "discussion":
        return st.session_state.get("disc_unit")
    return None


def _unit_strip(ctx: dict):
    """'Helping with' unit picker (follows the page's unit until the learner picks one) + level + page."""
    units = {u["code"]: u for u in ctx.get("units") or []}
    if not units:
        return None
    default = _page_unit() if _page_unit() in units else (ctx.get("default_unit") or next(iter(units)))
    if st.session_state.get("chatbot_page_unit") != default:
        st.session_state.chatbot_page_unit = default
        st.session_state.chatbot_unit_pick = default
    if st.session_state.get("chatbot_unit_pick") not in units:
        st.session_state.chatbot_unit_pick = default
    with st.container(key="chatbot_ctx"):
        code = st.selectbox("Helping with", list(units), key="chatbot_unit_pick",
                            format_func=lambda c: f"Helping with {units[c]['short']} · {units[c]['name']}",
                            label_visibility="collapsed")
        u = units[code]
        if u.get("level"):
            level = (f"Your level {u['level']} · Mastered" if u.get("status") == "Mastered"
                     else f"Your level {u['level']} → target {u.get('target') or 'C4'}")
        else:
            level = "Not tested yet"
        page = PAGE_LABELS.get(st.session_state.get("current_page"), "")
        st.markdown(f'<div class="gm-cb-ctx"><span class="lv">{escape(level)}</span>'
                    + (f'<span class="pg">On: {escape(page)}</span>' if page else "") +
                    '</div><div class="gm-cb-note">It knows your role, this unit and your level. '
                    'It never sees your test answers.</div>', unsafe_allow_html=True)
    return u


# ============================================================================
# sending (a click sets a pending request; the next run sends it under a spinner)
# ============================================================================

def _ask(text: str, label: str = None):
    """Send a message. label: what the learner's bubble shows, if not the message itself."""
    st.session_state[_HISTORY_KEY].append({"role": "user", "content": text, "label": label})
    record_chatbot_attempt()  # Learning Path stats only
    st.session_state[_PENDING_KEY] = {"type": "chat"}
    st.rerun()


def ask_about(text: str, label: str = None):
    """Open the panel and send a message from another page (e.g. "Ask the assistant about it" on the
    Practice results). The caller reruns the app; the widget sends it on that run."""
    _init_state()
    st.session_state[_HISTORY_KEY].append({"role": "user", "content": text, "label": label})
    record_chatbot_attempt()
    st.session_state[_PENDING_KEY] = {"type": "chat"}
    st.session_state[_OPEN_KEY] = True
    st.session_state[_UNREAD_KEY] = False


def _payload(history: list) -> list:
    return [{"role": m["role"], "content": m["content"]} for m in history
            if m.get("content") and m.get("kind") != "next"]


def _process_pending(messages_box, unit: dict):
    # Kept until the reply is stored: if the learner sends something while it runs, Streamlit
    # interrupts this run and the next one sends the (newer) conversation again.
    pending = st.session_state.get(_PENDING_KEY)
    if not pending:
        return
    history = st.session_state[_HISTORY_KEY]
    if pending["type"] == "guard" and not (pending["index"] < len(history) and history[pending["index"]].get("guarded")):
        st.session_state.pop(_PENDING_KEY, None)
        return
    page = PAGE_LABELS.get(st.session_state.get("current_page"))
    code = (unit or {}).get("code")
    with messages_box:
        with st.chat_message("assistant"):
            with st.spinner("Thinking… on this computer it can take a moment."):
                if pending["type"] == "guard":
                    msg = history[pending["index"]]
                    result = send_chat_message(_payload(history), code, page,
                                               {"question_id": msg["question"]["id"], "mode": pending["mode"]})
                else:
                    result = send_chat_message(_payload(history), code, page)
    st.session_state.pop(_PENDING_KEY, None)
    if not result.get("success"):
        st.session_state.chatbot_error = result.get("error") or "The assistant is unavailable right now."
        st.rerun()
    if pending["type"] == "guard":
        msg = history[pending["index"]]
        msg.setdefault("modes", {})[pending["mode"]] = result.get("reply", "")
        msg["mode"] = pending["mode"]
    elif result.get("guarded"):
        mode = result.get("mode") or "hint"
        history.append({"role": "assistant", "content": result.get("reply", ""), "guarded": True,
                        "question": result.get("question") or {}, "recall": result.get("recall"),
                        "mode": mode, "modes": {mode: result.get("reply", "")}})
    else:
        history.append({"role": "assistant", "content": result.get("reply", ""), "check": result.get("check", ""),
                        "sources": result.get("sources") or {}, "unit": result.get("unit") or {}})
    st.rerun()


def _study_next(ctx: dict):
    """'What should I study next?': the Engagement page's Next-up list (no AI call)."""
    from utils.engagement_api import get_engagement
    data = get_engagement()
    actions = (data.get("next_up") or [])[:3] if data.get("success") else []
    if actions:
        text = "Here's what I'd do next, picked from your tests, notes and reflections:\n\n" + "\n".join(
            f"{i}. **{a['title']}**" + (f" ({a['sub']})" if a.get("sub") else "") for i, a in enumerate(actions, 1))
    else:
        weakest = next((u for u in ctx.get("units") or [] if u["code"] == ctx.get("default_unit")), None)
        text = ("You're all caught up on your next steps. "
                + (f"Your weakest unit is **{weakest['short']} · {weakest['name']}**: a practice set there is a "
                   "good use of your time." if weakest else "Keep your weekly goal going with a material or a practice set."))
    history = st.session_state[_HISTORY_KEY]
    history.append({"role": "user", "content": "What should I study next?"})
    history.append({"role": "assistant", "content": text, "kind": "next", "actions": actions})
    st.rerun()


# ============================================================================
# panel
# ============================================================================

def _render_panel():
    ctx = _context()
    with st.container(key="chatbot_panel"):
        title_col, minimize_col = st.columns([6, 1], vertical_alignment="center")
        with title_col:
            st.markdown('<div class="gm-cb-title">Learning assistant</div>'
                        '<div class="gm-cb-sub">Answers from your course materials · runs on this server</div>',
                        unsafe_allow_html=True)
        with minimize_col:
            if st.button(":material/close_fullscreen:", key="chatbot_minimize_btn", help="Minimize"):
                st.session_state[_OPEN_KEY] = False
                st.rerun()
        unit = _unit_strip(ctx)

        # The message box is created here but filled at the end, after the buttons and the form below
        # have handled a click (so a message sent while a reply is loading is not lost).
        messages = st.container(height=340, key="chatbot_messages_box")

        short = (unit or {}).get("short") or "this unit"
        with st.container(key="chatbot_btns_chips"):
            if st.button("Explain this unit", key="chatbot_chip_explain") and unit:
                _ask(f"Jelaskan ide utama unit {unit['short']} ({unit['title']}) secara singkat, dengan satu contoh.",
                     label=f"Explain unit {unit['short']}")
            if st.button(f"Quiz me on {short}", key="chatbot_chip_quiz") and unit:
                _ask(f"Beri saya satu pertanyaan singkat untuk mengecek pemahaman saya tentang unit {unit['short']} "
                     f"({unit['title']}). Jangan beri jawabannya dulu; tunggu jawaban saya.",
                     label=f"Quiz me on {unit['short']}")
            if st.button("What should I study next?", key="chatbot_chip_next"):
                _study_next(ctx)

        # A form, not st.chat_input (which docks to the bottom of the whole app), so Enter submits.
        with st.form("chatbot_widget_form", clear_on_submit=True, border=False):
            input_col, send_col = st.columns([5, 1])
            with input_col:
                prompt = st.text_input("Message", label_visibility="collapsed",
                                       placeholder=f"Ask about {short}…" if unit else "Type your question…")
            with send_col:
                submitted = st.form_submit_button("➤", use_container_width=True)
        if submitted and prompt.strip():
            _ask(prompt.strip())

        foot_l, foot_r = st.columns([3, 1], vertical_alignment="center")
        with foot_l:
            st.markdown('<div class="gm-cb-foot">Can be wrong: check the cited material. '
                        'Practice answers are never given.</div>', unsafe_allow_html=True)
        with foot_r:
            if st.button("Clear", key="chatbot_widget_clear", use_container_width=True):
                st.session_state[_HISTORY_KEY] = []
                st.session_state[_CONV_KEY] = str(uuid.uuid4())
                st.session_state.pop(_PENDING_KEY, None)
                st.rerun()

        history = st.session_state[_HISTORY_KEY]
        saved_chat_ids = _get_saved_chat_ids()
        last_assistant = max((i for i, m in enumerate(history) if m["role"] == "assistant"), default=-1)
        with messages:
            if not history:
                with st.chat_message("assistant"):
                    st.markdown(_WELCOME)
            for idx, msg in enumerate(history):
                with st.chat_message(msg["role"]):
                    if msg["role"] == "user":
                        st.markdown(msg.get("label") or msg["content"])
                    elif msg.get("guarded"):
                        _render_guarded(msg, idx, history)
                    elif msg.get("kind") == "next":
                        _render_next(msg, idx)
                    else:
                        _render_reply(msg, idx, history, saved_chat_ids, ctx, idx == last_assistant)
            error = st.session_state.pop("chatbot_error", None)
            if error:
                st.error(f"⚠️ {error}")
        _process_pending(messages, unit)


def _render_reply(msg: dict, idx: int, history: list, saved_ids: set, ctx: dict, latest: bool):
    st.markdown(msg["content"])
    sources = msg.get("sources") or {}
    chips = []
    for s in sources.get("slides") or []:
        title = escape(s.get("title") or "Slides")
        chips.append(f'<a class="src" href="{escape(s["url"])}" target="_blank" rel="noopener">{title}</a>'
                     if s.get("url") else f'<span class="src">{title}</span>')
    for k in sources.get("kuk") or []:
        chips.append(f'<span class="kuk">KUK {escape(k)}</span>')
    if sources and not sources.get("grounded"):
        chips.append('<span class="gen">Not in this unit\'s material: general knowledge</span>')
    if chips:
        st.markdown('<div class="gm-cb-src"><span class="k">Sources</span>' + "".join(chips) + "</div>",
                    unsafe_allow_html=True)
    if msg.get("check"):
        st.markdown(f'<div class="gm-cb-check"><b>Check yourself</b><div lang="id">{escape(msg["check"])}</div></div>',
                    unsafe_allow_html=True)
    if not msg.get("content") or msg.get("sources") is None:
        return  # greetings have nothing worth saving
    prev = history[idx - 1] if idx > 0 else {}
    with st.container(key=f"chatbot_btns_msg_{idx}"):
        render_save_button(
            SOURCE_CHAT, _chat_source_id(msg["content"]), msg["content"], title="Chatbot answer",
            source_ref={"conversation_id": st.session_state.get(_CONV_KEY), "role": "assistant", "index": idx,
                        "prompt": (prev.get("content", "") if prev.get("role") == "user" else "")[:300],
                        "unit_code": (msg.get("unit") or {}).get("code")},
            saved_ids=saved_ids, key=f"chatwidget_note_{idx}", use_container_width=False, icon_only=True)
        if latest:
            if st.button("Explain simpler", key=f"chatbot_simpler_{idx}"):
                _ask("Jelaskan lagi dengan lebih sederhana, dengan contoh sehari-hari.", label="Explain simpler")
            role = (ctx.get("role") or {}).get("name") or "web developer"
            if st.button("At work, how?", key=f"chatbot_work_{idx}"):
                _ask(f"Bagaimana ini dipakai di pekerjaan saya sebagai {role}? Beri satu contoh nyata.",
                     label="How do I use this at work?")


def _render_guarded(msg: dict, idx: int, history: list):
    q = msg.get("question") or {}
    st.markdown(f'<div class="gm-cb-guard-h"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" '
                f'stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" '
                f'aria-hidden="true"><path d="M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3"/></svg>'
                f'Practice question from {escape(q.get("short") or "your bank")} · answer hidden</div>'
                '<div class="gm-cb-guard-s">This is in your question bank, so I won\'t pick or rank the options. '
                'Work it out with one of these:</div>', unsafe_allow_html=True)
    current = msg.get("mode") or "hint"
    with st.container(key=f"chatbot_btns_guard_{idx}"):
        for mode, label in GUARD_MODES:
            if st.button(label, key=f"chatbot_gmode_{idx}_{mode}", type="primary" if mode == current else "secondary"):
                if mode in (msg.get("modes") or {}):
                    msg["mode"] = mode
                    st.rerun()
                st.session_state[_PENDING_KEY] = {"type": "guard", "index": idx, "mode": mode}
                st.rerun()
    text = (msg.get("modes") or {}).get(current) or msg.get("content") or ""
    st.markdown(text)
    if msg.get("recall"):
        st.markdown(f'<div class="gm-cb-recall">Recall question ({escape(q.get("bloom") or "C1")}): the hint points '
                    'to the material instead of defining the term, because the definition would be the answer.</div>',
                    unsafe_allow_html=True)
    prev = history[idx - 1] if idx > 0 and history[idx - 1]["role"] == "user" else {}
    with st.container(key=f"chatbot_btns_gact_{idx}"):
        if st.button("Try it in Practice", key=f"chatbot_practice_{idx}"):
            st.session_state.current_page = "practice"
            st.session_state[_OPEN_KEY] = False
            st.rerun()
        if q.get("id") and prev.get("content"):
            render_save_button(
                SOURCE_QUESTION, str(q["id"]), prev["content"][:2000], title=f"{q.get('unit', '')} · {q.get('bloom', '')}",
                source_ref={"unit": q.get("unit"), "bloom_level": q.get("bloom"),
                            "question_text": prev["content"].split("\n")[0][:500]},
                key=f"chatbot_saveq_{idx}", use_container_width=False)


def _render_next(msg: dict, idx: int):
    st.markdown(msg["content"])
    actions = msg.get("actions") or []
    if not actions:
        return
    with st.container(key=f"chatbot_btns_next_{idx}"):
        for i, a in enumerate(actions):
            if st.button(a.get("cta") or "Open", key=f"chatbot_next_{idx}_{i}"):
                from components.engagement import _go
                st.session_state[_OPEN_KEY] = a.get("page") == "chat"
                _go(a)
