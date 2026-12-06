"""
Unit Discussion (Learning Path -> Discussion): a peer Q&A forum per SKKNI unit.

Grouping: Unit -> Topic ("General", or one material of that unit, as in the
knowledge graph) -> Thread (a Question or a Tip, with a one-line title) ->
Answers (one can be marked "best answer" by the asker).

The page:
  - Unit pills (with thread counts) and Topic chips (All topics / General /
    each material) instead of two dropdowns.
  - List view: filters All / Unanswered / Answered / Mine, search, thread
    cards with a status block (green = has a best answer, amber = no reply yet).
    Side: "Help a peer" (open questions), "Before you ask", your activity.
  - Thread view: the question, answers with the best one first, Helpful,
    Save to Notes (lands in the Notes Inbox), Mark as best answer (asker
    only), Delete (own posts), and an answer box.
  - "Ask a question" dialog: Question / Tip, unit + topic (pre-set to what
    you are looking at), title, similar threads as you type, details.

Reading Materials' "Discuss" button deep-links here (discussion_prefill_*).
Backed by /api/discussions/* (utils/discussion_api.py). The page body is an
st.fragment, so clicks don't rerun the whole learner hub.
"""

import re
from datetime import datetime
from html import escape

import streamlit as st

from components.notes import render_save_button
from utils.discussion_api import (
    list_discussion_posts, create_discussion_post, delete_discussion_post, set_best_answer,
    get_thread_counts, toggle_helpful,
)
from utils.learning_cycle import render_learning_cycle
from utils.materials_api import get_all_materials, get_all_units, material_source_id
from utils.notes_api import get_saved_source_ids, SOURCE_DISCUSSION
from utils.profile_api import profile_photo_url
from utils.reflection_api import get_reflection_questions

ALL, GENERAL = "__all__", "__general__"
FILTERS = {"all": "All", "open": "Unanswered", "done": "Answered", "mine": "Mine"}
HINT = "Tip: **bold**, _italic_ and ```code blocks``` all work."


# ============================================================================
# helpers
# ============================================================================

def _relative_time(iso_date: str) -> str:
    try:
        when = datetime.fromisoformat(iso_date)
    except (TypeError, ValueError):
        return ""
    seconds = max(0, (datetime.now() - when).total_seconds())
    if seconds < 60:
        return "just now"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    days = hours // 24
    if days < 7:
        return f"{days} day{'s' if days != 1 else ''} ago"
    return when.strftime("%d %b %Y").lstrip("0")


def _units() -> list:
    """[{code, short, name}] - the same short English names as Notes /
    Reflection; falls back to the graph's unit titles."""
    cached = st.session_state.get("disc_units")
    if cached:
        return cached
    cfg = get_reflection_questions()
    units = [{"code": u["code"], "short": u["short"], "name": u["name"]} for u in cfg.get("units", [])] \
        if cfg.get("success") else []
    if not units:
        result = get_all_units()
        units = [{"code": u["unit_code"], "short": u["unit_code"].split(".")[2] if u["unit_code"].count(".") >= 2 else u["unit_code"],
                  "name": u.get("title") or u["unit_code"]} for u in result.get("units", [])] if result.get("success") else []
    st.session_state.disc_units = units
    return units


def _materials(unit_code: str) -> list:
    """[(material_id, title)] for one unit - the per-material topics."""
    result = get_all_materials()
    return [(material_source_id(m), m.get("title") or "Untitled")
            for m in result.get("materials", []) if m.get("unit_code") == unit_code] if result.get("success") else []


def _posts(unit_code: str) -> list:
    cache = st.session_state.setdefault("disc_posts", {})
    if unit_code not in cache:
        result = list_discussion_posts(unit_code, all_topics=True)
        cache[unit_code] = result.get("posts", []) if result.get("success") else []
        if not result.get("success"):
            st.session_state.disc_flash = ("error", result.get("error", "Could not load the discussion."))
    return cache[unit_code]


def _invalidate(unit_code: str = None):
    if unit_code:
        st.session_state.setdefault("disc_posts", {}).pop(unit_code, None)
    else:
        st.session_state.disc_posts = {}
    st.session_state.disc_counts = None


def _counts() -> dict:
    if st.session_state.get("disc_counts") is None:
        result = get_thread_counts()
        st.session_state.disc_counts = result.get("counts", {}) if result.get("success") else {}
    return st.session_state.disc_counts


def _best(post) -> dict:
    return next((r for r in post.get("replies", []) if r.get("is_best_answer")), None)


def _is_answered(post) -> bool:
    return post.get("kind") == "question" and _best(post) is not None


def _is_open(post) -> bool:
    return post.get("kind") == "question" and _best(post) is None


def _topic_of(post) -> str:
    return post.get("material_id") or GENERAL


def _plain(text: str, limit: int = 220) -> str:
    text = re.sub(r"```.*?```", " [code] ", text or "", flags=re.S)
    text = re.sub(r"[*_`#>]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _avatar(post, size=24) -> str:
    name = post.get("author_name") or "Learner"
    if post.get("author_photo_path"):
        return (f'<img class="gm-dc-av" src="{escape(profile_photo_url(post.get("user_id")))}" '
                f'style="width:{size}px;height:{size}px" alt="">')
    initials = "".join(p[0] for p in name.split()[:2]).upper() or "?"
    return f'<span class="gm-dc-av" style="width:{size}px;height:{size}px">{escape(initials)}</span>'


def _author(post, me) -> str:
    name = post.get("author_name") or "Learner"
    return f"You ({name})" if post.get("user_id") == me else name


def _words(text: str) -> list:
    return [w for w in re.split(r"[^a-z0-9]+", (text or "").lower()) if len(w) >= 4]


# ============================================================================
# ask dialog
# ============================================================================

@st.dialog("Ask a question", width="large")
def _ask_dialog(units: list, start_unit: str, start_topic: str):
    by_code = {u["code"]: u for u in units}
    st.session_state.setdefault("dq_kind", "question")
    st.session_state.setdefault("dq_unit", start_unit)
    kind = st.segmented_control("Type", ["question", "tip"], key="dq_kind", label_visibility="collapsed",
                                format_func=lambda k: "Question" if k == "question" else "Share a tip") or "question"

    with st.container(key="gm_dc_where"):
        st.markdown('<div class="gm-dc-lbl">Unit</div>', unsafe_allow_html=True)
        unit = st.pills("Unit", list(by_code), key="dq_unit", selection_mode="single", label_visibility="collapsed",
                        format_func=lambda c: f"{by_code[c]['short']} · {by_code[c]['name']}") or start_unit
        topics = [(GENERAL, "General")] + _materials(unit)
        names = dict(topics)
        topic_key = f"dq_topic_{unit}"
        st.session_state.setdefault(topic_key, start_topic if unit == start_unit and start_topic in names else GENERAL)
        st.markdown('<div class="gm-dc-lbl">Topic in this unit</div>', unsafe_allow_html=True)
        topic = st.pills("Topic", [t for t, _ in topics], key=topic_key, selection_mode="single",
                         label_visibility="collapsed", format_func=lambda t: names.get(t, t)) or GENERAL
        st.markdown(f'<div class="gm-dc-where">Will appear in: <b>{escape(by_code[unit]["short"])} '
                    f'{escape(by_code[unit]["name"])} › {escape(names.get(topic, "General"))}</b></div>',
                    unsafe_allow_html=True)

    title = st.text_input("Your tip in one line" if kind == "tip" else "Your question in one line", key="dq_title",
                          max_chars=160, placeholder="e.g. Kenapa form reload saat submit?")
    words = _words(title)
    if words:
        similar = [p for p in _posts(unit) if any(w in (p.get("title") or "").lower() for w in words)][:3]
        if similar:
            with st.container(key="gm_dc_similar"):
                st.markdown('<div class="gm-dc-sim-h">Already asked? These look similar:</div>', unsafe_allow_html=True)
                for p in similar:
                    status = "Answered" if _is_answered(p) else f"{len(p.get('replies', []))} replies"
                    if st.button(f"{p.get('title')}  ·  {status}", key=f"dq_sim_{p['id']}"):
                        st.session_state.disc_unit_next = unit
                        st.session_state.disc_view, st.session_state.disc_open = "thread", p["id"]
                        st.rerun()
    body = st.text_area("Details", key="dq_body", height=140,
                        placeholder="What did you try? Paste the code or the error if there is one.")
    st.caption(HINT)
    c1, c2 = st.columns([1, 1], gap="small")
    with c1:
        if st.button("Cancel", key="dq_cancel", use_container_width=True):
            st.rerun()
    with c2:
        if st.button("Share tip" if kind == "tip" else "Post question", key="dq_post", type="primary",
                     use_container_width=True):
            if len(title.strip()) < 6:
                st.error("Write your question in one line first (at least a few words).")
                return
            material_id = None if topic == GENERAL else topic
            result = create_discussion_post(unit, body.strip() or title.strip(), None, material_id,
                                            names.get(topic) if material_id else None, title.strip(), kind)
            if not result.get("success"):
                st.error(result.get("error", "Could not post it."))
                return
            for k in [k for k in st.session_state if isinstance(k, str) and k.startswith("dq_")]:
                del st.session_state[k]
            _invalidate(unit)
            st.session_state.disc_unit_next = unit
            st.session_state.disc_topic_next = ALL
            st.session_state.disc_view, st.session_state.disc_open = "thread", result.get("post_id")
            st.session_state.disc_flash = ("ok", "Posted. Everyone learning this unit can see it now.")
            st.rerun()


# ============================================================================
# list view
# ============================================================================

def _thread_card(post, me, topic_names):
    pid = post["id"]
    n = len(post.get("replies", []))
    answered, open_q = _is_answered(post), _is_open(post)
    state = "done" if answered else ("open" if open_q and n == 0 else "plain")
    best = _best(post)
    with st.container(key=f"gm_dc_t_{pid}"):
        left, right = st.columns([0.13, 1], gap="small")
        with left:
            tick = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" aria-hidden="true"><path d="m5 12 4.5 4.5L19 7"/></svg>' if answered else ""
            st.markdown(f'<div class="gm-dc-status {state}"><b>{n}</b><span>{"reply" if n == 1 else "replies"}</span>{tick}</div>',
                        unsafe_allow_html=True)
        with right:
            if st.button(post.get("title") or "(untitled)", key=f"gm_dc_open_{pid}"):
                st.session_state.disc_view, st.session_state.disc_open = "thread", pid
                st.rerun(scope="fragment")
            kind = "Tip" if post.get("kind") == "tip" else "Question"
            best_txt = f'<span class="best">Best answer by {escape(best.get("author_name") or "")}</span>' if answered and best else ""
            st.markdown(
                f'<div class="gm-dc-ex" lang="id">{escape(_plain(post.get("body"), 200))}</div>'
                f'<div class="gm-dc-meta"><span class="kind {kind.lower()}">{kind}</span>'
                f'<span class="topic">{escape(topic_names.get(_topic_of(post), post.get("material_title") or "General"))}</span>'
                f'<span class="who">{_avatar(post)}{escape(_author(post, me))} · {escape(_relative_time(post.get("created_at")))}</span>'
                f'{best_txt}</div>', unsafe_allow_html=True)


def _list_view(posts_in_topic, all_unit_posts, unit, me, topic_names, start_topic):
    left, right = st.columns([2.3, 1], gap="medium")
    tests = {"all": lambda p: True, "open": _is_open, "done": _is_answered, "mine": lambda p: p.get("user_id") == me}
    with left:
        st.session_state.setdefault("disc_filter", "all")
        flt = st.segmented_control(
            "Filter", list(FILTERS), key="disc_filter", label_visibility="collapsed",
            format_func=lambda f: f"{FILTERS[f]} · {sum(1 for p in posts_in_topic if tests[f](p))}") or "all"
        query = st.text_input("Search", key="disc_query", placeholder="Search this unit's threads",
                              label_visibility="collapsed")
        q = query.strip().lower()
        shown = [p for p in posts_in_topic if tests[flt](p)
                 and (not q or q in ((p.get("title") or "") + " " + (p.get("body") or "")).lower())]
        shown = sorted(shown, key=lambda p: p.get("created_at") or "", reverse=True)
        shown = sorted(shown, key=lambda p: not _is_open(p))  # open questions first, newest first within
        if shown:
            for post in shown:
                _thread_card(post, me, topic_names)
        else:
            empty_unit = not all_unit_posts
            st.markdown(f'<div class="gm-dc-empty"><div class="t">{"No threads in " + escape(unit["short"]) + " yet" if empty_unit else "Nothing matches"}</div>'
                        f'<div class="s">{"Be the first to ask. Everyone learning this unit will see it and can answer." if empty_unit else "Try another filter, topic or search word."}</div></div>',
                        unsafe_allow_html=True)
    with right:
        open_qs = [p for p in all_unit_posts if _is_open(p)]
        with st.container(key="gm_dc_help"):
            title = (f"{len(open_qs)} question{'s' if len(open_qs) != 1 else ''} in {unit['short']} still need an answer"
                     if open_qs else f"Every question in {unit['short']} has an answer")
            st.markdown(f'<div class="gm-dc-help-k">Help a peer</div><div class="gm-dc-help-t">{escape(title)}</div>'
                        '<div class="gm-dc-help-s">Answering is a good way to check you understood the unit yourself.</div>',
                        unsafe_allow_html=True)
            for p in open_qs[:3]:
                if st.button(p.get("title") or "(untitled)", key=f"gm_dc_help_{p['id']}", use_container_width=True):
                    st.session_state.disc_view, st.session_state.disc_open = "thread", p["id"]
                    st.rerun(scope="fragment")
        st.markdown(
            '<div class="gm-dc-card"><div class="k">Before you ask</div>'
            '<div class="row"><span class="ic chat"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" '
            'stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M4 5h16v11H9l-5 4z"/></svg></span>'
            '<div><b>Ask the assistant</b><br>A quick explanation any time, '
            'from the chat bubble at the bottom right.</div></div>'
            '<div class="row"><span class="ic notes"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" '
            'stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M5 4h11l3 3v13H5z"/><path d="M9 9h6M9 13h6"/></svg></span>'
            '<div><b>Check your Notes</b><br>You may already have a cue '
            'about it on this unit\'s sheet.</div></div></div>', unsafe_allow_html=True)
        asked = sum(1 for p in all_unit_posts if p.get("user_id") == me)
        replies = [r for p in all_unit_posts for r in p.get("replies", []) if r.get("user_id") == me]
        bests = sum(1 for r in replies if r.get("is_best_answer"))
        st.markdown(
            f'<div class="gm-dc-card"><div class="k">Your activity in {escape(unit["short"])}</div><div class="stats">'
            f'<div><b>{asked}</b><span>asked</span></div><div><b>{len(replies)}</b><span>answered</span></div>'
            f'<div class="good"><b>{bests}</b><span>best answer{"s" if bests != 1 else ""}</span></div></div></div>',
            unsafe_allow_html=True)


# ============================================================================
# thread view
# ============================================================================

def _reply_card(reply, thread, me, unit_code, saved_ids, topic_title):
    rid = reply["id"]
    best = reply.get("is_best_answer")
    with st.container(key=f"gm_dc_r_{'best' if best else 'n'}_{rid}"):
        if best:
            st.markdown('<div class="gm-dc-best">✓ Best answer · chosen by the asker</div>', unsafe_allow_html=True)
        st.markdown(reply.get("body") or "")
        st.markdown(f'<div class="gm-dc-meta"><span class="who">{_avatar(reply)}<b>{escape(_author(reply, me))}</b> · '
                    f'{escape(_relative_time(reply.get("created_at")))}</span></div>', unsafe_allow_html=True)
        with st.container(key=f"gm_dc_btns_{rid}"):
            mine = reply.get("user_id") == me
            label = f":material/thumb_up: Helpful · {reply.get('helpful', 0)}"
            if st.button(label, key=f"gm_dc_help{'on' if reply.get('helped_by_me') else 'off'}_{rid}",
                         disabled=mine, help="You can't mark your own answer" if mine else "Mark as helpful"):
                result = toggle_helpful(rid)
                if result.get("success"):
                    reply["helpful"], reply["helped_by_me"] = result["helpful"], result["helped_by_me"]
                st.rerun(scope="fragment")
            render_save_button(
                SOURCE_DISCUSSION, rid, reply.get("body") or "", title=thread.get("title"),
                source_ref={"unit_code": unit_code, "thread_id": thread["id"], "thread_title": thread.get("title"),
                            "material_title": topic_title},
                saved_ids=saved_ids, key=f"gm_dc_save_{rid}", use_container_width=False)
            if thread.get("user_id") == me and not mine:
                if st.button("Unmark best answer" if best else "Mark as best answer", key=f"gm_dc_mark_{rid}"):
                    set_best_answer(rid, not best)
                    _invalidate(unit_code)
                    st.rerun(scope="fragment")
            if mine and st.button(":material/delete:", key=f"gm_dc_del_{rid}", help="Delete your answer"):
                delete_discussion_post(rid)
                _invalidate(unit_code)
                st.rerun(scope="fragment")


def _thread_view(thread, all_unit_posts, unit, me, topic_names):
    unit_code = unit["code"]
    topic_title = topic_names.get(_topic_of(thread), thread.get("material_title") or "General")
    left, right = st.columns([2.3, 1], gap="medium")
    with left:
        if st.button(f"← All threads in {unit['short']}", key="gm_dc_back"):
            st.session_state.disc_view = "list"
            st.rerun(scope="fragment")
        kind = "Tip" if thread.get("kind") == "tip" else "Question"
        status = "" if kind == "Tip" else (
            '<span class="st done">Answered</span>' if _is_answered(thread) else '<span class="st open">Unanswered</span>')
        with st.container(key="gm_dc_question"):
            st.markdown(f'<div class="gm-dc-meta"><span class="kind {kind.lower()}">{kind}</span>'
                        f'<span class="topic">{escape(topic_title)}</span>{status}</div>'
                        f'<div class="gm-dc-qt" lang="id">{escape(thread.get("title") or "")}</div>', unsafe_allow_html=True)
            if (thread.get("body") or "").strip() != (thread.get("title") or "").strip():
                st.markdown(thread.get("body") or "")
            st.markdown(f'<div class="gm-dc-meta foot"><span class="who">{_avatar(thread, 26)}<b>{escape(_author(thread, me))}</b> · '
                        f'asked {escape(_relative_time(thread.get("created_at")))}</span></div>', unsafe_allow_html=True)
            if thread.get("user_id") == me:
                confirm = st.session_state.get("disc_confirm_del") == thread["id"]
                with st.container(key=f"gm_dc_btns_q_{thread['id']}"):
                    if not confirm:
                        if st.button(":material/delete: Delete question", key="gm_dc_qdel"):
                            st.session_state.disc_confirm_del = thread["id"]
                            st.rerun(scope="fragment")
                    else:
                        st.markdown('<span class="gm-dc-confirm">Delete this question and all its answers?</span>',
                                    unsafe_allow_html=True)
                        if st.button("Delete", key="gm_dc_qdel_yes"):
                            delete_discussion_post(thread["id"])
                            _invalidate(unit_code)
                            st.session_state.disc_view = "list"
                            st.session_state.pop("disc_confirm_del", None)
                            st.rerun(scope="fragment")
                        if st.button("Cancel", key="gm_dc_qdel_no"):
                            st.session_state.pop("disc_confirm_del", None)
                            st.rerun(scope="fragment")

        replies = sorted(thread.get("replies", []), key=lambda r: not r.get("is_best_answer"))
        heading = (f"{len(replies)} answer{'s' if len(replies) != 1 else ''}" if replies
                   else "No answers yet. Be the first to help.")
        st.markdown(f'<div class="gm-dc-rh">{heading}</div>', unsafe_allow_html=True)
        saved_ids = get_saved_source_ids(SOURCE_DISCUSSION)
        for reply in replies:
            _reply_card(reply, thread, me, unit_code, saved_ids, topic_title)

        with st.container(key="gm_dc_answer"):
            version = st.session_state.get(f"disc_ans_v_{thread['id']}", 0)
            st.markdown('<div class="gm-dc-rh">Your answer</div>', unsafe_allow_html=True)
            body = st.text_area("Your answer", key=f"disc_ans_{thread['id']}_{version}", height=120,
                                label_visibility="collapsed",
                                placeholder="Explain it the way you'd explain it to a classmate. A small code example helps.")
            st.caption(HINT)
            if st.button("Post answer", key="gm_dc_post_answer", type="primary"):
                if not body.strip():
                    st.error("Write your answer first.")
                else:
                    result = create_discussion_post(unit_code, body.strip(), thread["id"], thread.get("material_id"),
                                                    thread.get("material_title"))
                    if result.get("success"):
                        st.session_state[f"disc_ans_v_{thread['id']}"] = version + 1
                        _invalidate(unit_code)
                        st.session_state.disc_flash = ("ok", "Answer posted. Thanks for helping!")
                        st.rerun(scope="fragment")
                    st.error(result.get("error", "Could not post your answer."))
    with right:
        related = [p for p in all_unit_posts if p["id"] != thread["id"]]
        related.sort(key=lambda p: _topic_of(p) != _topic_of(thread))
        with st.container(key="gm_dc_related"):
            st.markdown('<div class="gm-dc-card-k">Related threads</div>', unsafe_allow_html=True)
            if not related:
                st.markdown('<div class="gm-dc-muted">No other threads in this unit yet.</div>', unsafe_allow_html=True)
            for p in related[:4]:
                n = len(p.get("replies", []))
                if st.button(f"{p.get('title')}  ·  {n} repl{'y' if n == 1 else 'ies'}", key=f"gm_dc_rel_{p['id']}",
                             use_container_width=True):
                    st.session_state.disc_open = p["id"]
                    st.rerun(scope="fragment")
        st.markdown(f'<div class="gm-dc-tip"><b>Found what you needed?</b> Save an answer to Notes; it lands in your '
                    f'Inbox, ready to become a cue on the {escape(unit["short"])} sheet.</div>', unsafe_allow_html=True)


# ============================================================================
# page
# ============================================================================

def render_discussion():
    # fresh data whenever the page itself is opened
    st.session_state.disc_posts = {}
    st.session_state.disc_counts = None
    # one-shot deep link from Reading Materials' "Discuss" button
    unit = st.session_state.pop("discussion_prefill_unit", None)
    material = st.session_state.pop("discussion_prefill_material_id", None)
    material_title = st.session_state.pop("discussion_prefill_material_title", None)
    if unit:
        st.session_state.disc_unit_next = unit
        st.session_state.disc_topic_next = material or GENERAL
        st.session_state.disc_topic_next_title = material_title
        st.session_state.disc_view = "list"
    _discussion_fragment()


@st.fragment
def _discussion_fragment():
    units = _units()
    if not units:
        st.error("Could not load the list of units. Please try again later.")
        return
    by_code = {u["code"]: u for u in units}
    me = str(st.session_state.get("userId"))
    counts = _counts()

    # requested unit / topic (deep link, after posting) - applied before the widgets
    jumped = False  # moved here on purpose (posted / opened a thread there): keep the view
    if st.session_state.get("disc_unit_next") in by_code:
        st.session_state.disc_unit_pick = st.session_state.pop("disc_unit_next")
        jumped = True
    if st.session_state.get("disc_unit_pick") not in by_code:
        st.session_state.disc_unit_pick = st.session_state.get("disc_unit") if st.session_state.get("disc_unit") in by_code \
            else max(units, key=lambda u: counts.get(u["code"], 0))["code"]
    st.session_state.setdefault("disc_view", "list")

    st.markdown('<div class="gm-dc-page"></div>', unsafe_allow_html=True)
    render_learning_cycle("discussion")
    top_l, top_r = st.columns([3, 1], vertical_alignment="center")
    with top_l:
        st.markdown('<div class="gm-dc-intro">Ask about anything you\'re stuck on, and help others with what you '
                    'already know. Explaining it to someone is one of the best ways to check you really understand it.</div>',
                    unsafe_allow_html=True)
    ask_clicked = top_r.button(":material/add: Ask a question", key="gm_dc_ask", type="primary", use_container_width=True)

    flash = st.session_state.pop("disc_flash", None)
    if flash:
        (st.success if flash[0] == "ok" else st.error)(flash[1])

    with st.container(key="gm_dc_units"):
        st.pills("Unit", list(by_code), key="disc_unit_pick", selection_mode="single", label_visibility="collapsed",
                 format_func=lambda c: f"{by_code[c]['short']} · {by_code[c]['name']} · {counts.get(c, 0)}")
    code = st.session_state.get("disc_unit_pick") or st.session_state.get("disc_unit") or units[0]["code"]
    if code != st.session_state.get("disc_unit") and not jumped:
        st.session_state.disc_view = "list"  # the learner picked another unit: show its thread list
    st.session_state.disc_unit = code
    unit = by_code[code]

    all_unit_posts = _posts(code)
    materials = _materials(code)
    topic_names = {GENERAL: "General", **dict(materials)}
    topic_key = f"disc_topic_pick_{code}"
    if st.session_state.get("disc_topic_next"):
        wanted = st.session_state.pop("disc_topic_next")
        wanted_title = st.session_state.pop("disc_topic_next_title", None)
        ids = {GENERAL, ALL} | {m for m, _ in materials}
        if wanted not in ids:  # the link's material id differs: match the material by its title
            wanted = next((m for m, t in materials if wanted_title and t == wanted_title), GENERAL)
        st.session_state[topic_key] = wanted
    st.session_state.setdefault(topic_key, ALL)
    topic_counts = {}
    for p in all_unit_posts:
        topic_counts[_topic_of(p)] = topic_counts.get(_topic_of(p), 0) + 1
    options = [ALL, GENERAL] + [m for m, _ in materials]
    labels = {ALL: "All topics", **topic_names}
    with st.container(key="gm_dc_topics"):
        topic = st.pills("Topic", options, key=topic_key, selection_mode="single", label_visibility="collapsed",
                         format_func=lambda t: labels.get(t, t) + (
                             f" · {len(all_unit_posts) if t == ALL else topic_counts.get(t, 0)}"
                             if (len(all_unit_posts) if t == ALL else topic_counts.get(t, 0)) else "")) or ALL
    posts_in_topic = all_unit_posts if topic == ALL else [p for p in all_unit_posts if _topic_of(p) == topic]

    if ask_clicked:
        for k in [k for k in st.session_state if isinstance(k, str) and k.startswith("dq_")]:
            del st.session_state[k]
        _ask_dialog(units, code, GENERAL if topic == ALL else topic)

    thread = next((p for p in all_unit_posts if p["id"] == st.session_state.get("disc_open")), None)
    if st.session_state.disc_view == "thread" and thread:
        _thread_view(thread, all_unit_posts, unit, me, topic_names)
    else:
        st.session_state.disc_view = "list"
        _list_view(posts_in_topic, all_unit_posts, unit, me, topic_names, topic)
