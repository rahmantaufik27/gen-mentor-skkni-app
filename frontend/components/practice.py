"""
Practice with Generative Questions learning method.

Self-contained module: exposes render_practice() as its only public entry
point. Same interactive UI/UX as Test (question navigation, answer
selection, submission, scoring, progress, results) - see
pages/test.py for the Test equivalent this mirrors - but sourced from
questions recommended for the user's weakest units (the same existing
recommendation flow: backend/services/neo4j_service.py::
get_recommended_questions), via a separate session-based backend
(backend/services/practice_service.py) that never touches
quiz_attempts/user_mastery_level. Test remains the sole source of mastery
truth; Practice is purely for reinforcement.

The start page lists the units the next session covers and every past session
(score, units, the pattern across its mistakes, feedback status); a kept session
reopens in the results page.

On completion the results page (components/practice_results.py) shows the score,
right/wrong per thinking level, each unit's level against its target, what the
mistakes have in common and feedback on each wrong answer (never the correct
option), with next steps into Notes and Reflection.
"""

from datetime import datetime
from html import escape

import streamlit as st

from utils.practice_api import (start_practice, get_question, submit_answer, complete_practice,
                                get_practice_history, get_practice_session)
from utils.gating import get_learning_gating
from utils.notes_api import get_saved_source_ids, SOURCE_QUESTION
from utils.theme import render_exam_navigator, confirm_exam_action
from components.notes import render_save_button
from components.practice_results import render_practice_results


def initialize_practice_state():
    """Initialize practice session state"""
    if "practice_session_id" not in st.session_state:
        st.session_state.practice_session_id = None
    if "practice_current_question" not in st.session_state:
        st.session_state.practice_current_question = 0
    if "practice_started" not in st.session_state:
        st.session_state.practice_started = False
    if "practice_completed" not in st.session_state:
        st.session_state.practice_completed = False
    if "practice_result" not in st.session_state:
        st.session_state.practice_result = None
    if "practice_show_review" not in st.session_state:
        st.session_state.practice_show_review = False
    if "practice_question_status" not in st.session_state:
        # 0-based question index -> "answered" | "skipped". Any index not in
        # here, below the frontier (practice_current_question), was visited
        # but has no explicit status yet (shouldn't normally happen); above
        # the frontier it simply hasn't been opened.
        st.session_state.practice_question_status = {}
    if "practice_view_index" not in st.session_state:
        # Which question is on screen right now. None means "whatever the
        # frontier is" - set explicitly only when the learner jumps to an
        # earlier (skipped/answered) question via the Question Navigator.
        st.session_state.practice_view_index = None
    if "practice_question_answers" not in st.session_state:
        # 0-based question index -> previously selected choice letter, so
        # revisiting an answered question pre-selects what was chosen
        # before (and lets the learner change it - submit_answer upserts
        # by index server-side, so resubmitting never double-counts).
        st.session_state.practice_question_answers = {}


def render_practice():
    """Render the Practice page: start screen, in-progress, or results."""
    initialize_practice_state()

    if not st.session_state.practice_started:
        _render_practice_start()
    elif st.session_state.practice_started and not st.session_state.practice_completed:
        _render_practice_progress()
    else:
        _render_practice_results()


def _when(value) -> str:
    """ISO time -> "23 Nov · 09:12" (with the year when it is not this year)."""
    try:
        t = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return "-"
    return t.strftime("%d %b · %H:%M" if t.year == datetime.now().year else "%d %b %Y · %H:%M").lstrip("0")


def _session_key(s: dict) -> str:
    return s.get("session_id") or s.get("completed_at") or ""


def _begin_practice():
    result = start_practice()
    if result.get("success"):
        st.session_state.practice_session_id = result.get("session_id")
        st.session_state.practice_current_question = 0
        st.session_state.practice_started = True
        st.session_state.practice_completed = False
        st.rerun()
    st.error(result.get("error", "No practice questions recommended right now."))


def _render_next_card(gating: dict, next_units: list):
    """Navy card: what the next session covers, and the Start button."""
    with st.container(key="gm_ph_next"):
        if not gating["practice_enabled"]:
            st.markdown('<div class="gm-ph-nx"><div class="k">Next session</div><div class="t">Practice opens after '
                        'your Pre-Test</div><div class="s">The Pre-Test shows which units are below target; Practice '
                        'then works on those.</div></div>', unsafe_allow_html=True)
            if st.button("Go to Test", key="practice_disabled_go_test", type="primary"):
                st.session_state.current_page = "test"
                st.rerun()
            return
        if not next_units:
            st.markdown('<div class="gm-ph-nx"><div class="k">Next session</div><div class="t">Every unit is at its '
                        'target in Practice</div><div class="s">Nothing is left to practise for now. Your next step is '
                        'on the Test page, where an evaluation confirms it.</div></div>', unsafe_allow_html=True)
            if st.button("Go to Test", key="gm_ph_go_test", type="primary"):
                st.session_state.current_page = "test"
                st.rerun()
            return
        chips = "".join(
            f'<span><b>{escape(u["short"])}</b> {escape(u["name"])} · {escape(u.get("level") or "no level")} → '
            f'{escape(u.get("target") or "C4")}</span>' for u in next_units)
        n = len(next_units)
        st.markdown(f'<div class="gm-ph-nx"><div class="k">Next session</div>'
                    f'<div class="t">{n} unit{"s" if n != 1 else ""} still below target</div>'
                    f'<div class="chips">{chips}</div>'
                    '<div class="s">Multiple choice, no time limit. Not counted toward your mastery: the Test is.</div>'
                    '</div>', unsafe_allow_html=True)
        if st.button("Start practice", key="start_practice_btn", type="primary"):
            _begin_practice()


def _feedback_line(s: dict) -> str:
    if not s.get("kept"):
        return "Saved before feedback existed · score only"
    if not s.get("mistakes"):
        return "No mistakes"
    line = f"Feedback on {s.get('with_feedback', 0)} of {s['mistakes']} mistake{'s' if s['mistakes'] != 1 else ''}"
    return line + (" · pattern ready" if s.get("has_pattern") else "")


def _render_session_list(sessions: list, selected: str):
    with st.container(key="gm_ph_list"):
        st.markdown('<div class="gm-ph-lh"><h2>Your practice sessions</h2><span>Feedback is kept with each session</span></div>',
                    unsafe_allow_html=True)
        for i, s in enumerate(sessions):
            on = _session_key(s) == selected
            units = "".join(f"<span>{escape(u)}</span>" for u in s.get("units") or [])
            with st.container(key=f"gm_ph_s_{i}"):
                st.markdown(f'<div class="gm-ph-s{" on" if on else ""}{"" if s.get("kept") else " old"}">'
                            f'<div class="top"><b>{escape(_when(s.get("completed_at")))}</b>'
                            f'<em>{s.get("correct_answers", 0)} / {s.get("total_questions", 0)}</em></div>'
                            f'<div class="u">{units}</div><div class="f">{escape(_feedback_line(s))}</div></div>',
                            unsafe_allow_html=True)
                if st.button(f"Show the session of {_when(s.get('completed_at'))}", key=f"gm_ph_pick_{i}"):
                    st.session_state.ph_selected = _session_key(s)
                    st.rerun()


def _session_detail(session_id: str) -> dict:
    cache = st.session_state.setdefault("ph_detail", {})
    if session_id not in cache:
        cache[session_id] = get_practice_session(session_id)
    return cache[session_id]


def _open_full_results(detail: dict, s: dict):
    session_id = detail.get("feedback_session") or s.get("session_id")
    if detail.get("pattern") and detail["pattern"].get("text"):
        st.session_state.setdefault("pf_pattern", {})[session_id] = detail["pattern"]
    st.session_state.practice_result = dict(detail, from_history=True, completed_at=s.get("completed_at"))
    st.session_state.practice_started = True
    st.session_state.practice_completed = True
    st.session_state.ph_detail = {}  # feedback written on the results page shows next time
    st.rerun()


def _status_chip(m: dict) -> str:
    if m.get("recall") or (m.get("feedback") or {}).get("kind") == "recall":
        return '<span class="st recall">Hint · recall</span>'
    if m.get("feedback"):
        return '<span class="st ok">Feedback ready</span>'
    return '<span class="st none">No feedback yet</span>'


def _render_session_panel(s: dict):
    levels = s.get("levels") or {}
    detail = _session_detail(s["session_id"]) if s.get("kept") else {}
    goal = {g.get("short"): g.get("target") for g in (detail.get("goal") or {}).values()}

    def reached(short, level):
        target = goal.get(short)
        try:
            return bool(target) and int(level[1:]) >= int(target[1:])
        except (TypeError, ValueError, IndexError):
            return False

    parts = [f"{u} reached target" if reached(u, lv) else f"{u} now {lv}" for u, lv in levels.items() if lv]
    n_units = len(s.get("units") or [])
    summary = (f"{s.get('total_questions', 0)} questions in {n_units} unit{'s' if n_units != 1 else ''}"
               + (" · " + ", ".join(parts) if parts else ""))
    with st.container(key="gm_ph_sel"):
        with st.container(key="gm_ph_selhead"):
            st.markdown(f'<div class="gm-ph-sh"><div class="k">Practice session</div>'
                        f'<h2>{escape(_when(s.get("completed_at")))}</h2><div class="s">{escape(summary)}</div></div>',
                        unsafe_allow_html=True)
            if s.get("kept") and detail.get("success"):
                if st.button("Open full results", key="gm_ph_open", type="primary"):
                    _open_full_results(detail, s)
        if not s.get("kept"):
            st.markdown('<div class="gm-ph-old">This session is from before feedback was kept, so only its score and '
                        'levels are stored.</div>', unsafe_allow_html=True)
            return
        if not detail.get("success"):
            st.warning(detail.get("error") or "Could not load this session.")
            return
        mistakes = detail.get("mistakes") or []
        pattern = (detail.get("pattern") or {}).get("text")
        if pattern:
            st.markdown(f'<div class="gm-ph-pat"><b>What your mistakes had in common</b><span lang="id">{escape(pattern)}'
                        '</span></div>', unsafe_allow_html=True)
        if not mistakes:
            st.markdown('<div class="gm-ph-none"><b>No wrong answers.</b> Every question you answered in this session '
                        'was right.</div>', unsafe_allow_html=True)
            return
        rows = "".join(
            f'<div class="m"><span class="n">Q{m.get("number")}</span>'
            f'<span class="x" lang="id">{escape(" ".join((m.get("question_text") or "").split()))}</span>'
            f'<span class="meta">{escape(m.get("unit_short") or "")} · {escape(m.get("bloom") or "")}</span>'
            f'{_status_chip(m)}</div>' for m in mistakes)
        missing = sum(1 for m in mistakes if not m.get("feedback"))
        foot = ("Open full results to read the saved feedback."
                if not missing else
                f"Open full results to read the saved feedback or get it for the other {missing}: written by the "
                "AI in about 20 seconds each, then kept with this session.")
        st.markdown(f'<div class="gm-ph-mh">Mistakes</div><div class="gm-ph-ms">{rows}</div>'
                    f'<div class="gm-ph-foot">{escape(foot)}</div>', unsafe_allow_html=True)


def _render_practice_start():
    """
    Practice start page: the units the next session covers (with the Start
    button), then every past session with what was kept of it - the score,
    the units, the pattern across its mistakes and the feedback on each.
    "Open full results" reopens a kept session in the results page.

    Always visible - before the Pre-Test the Start button becomes "Go to
    Test" (Practice works on the units the Pre-Test found below target).
    """
    gating = get_learning_gating()
    history = get_practice_history() if gating["practice_enabled"] else {"sessions": [], "next": []}
    sessions = history.get("sessions") or []

    st.markdown('<div class="gm-ph-page"></div>', unsafe_allow_html=True)
    _render_next_card(gating, history.get("next") or [])

    if not sessions:
        if gating["practice_enabled"]:
            st.markdown('<div class="gm-ph-empty">Your practice sessions will be listed here, each with its score, '
                        'what your mistakes had in common and the feedback on each one.</div>', unsafe_allow_html=True)
        return
    keys = [_session_key(s) for s in sessions]
    selected = st.session_state.get("ph_selected")
    if selected not in keys:
        selected = keys[0]
    left, right = st.columns([1, 1.75], gap="medium")
    with left:
        _render_session_list(sessions, selected)
    with right:
        _render_session_panel(sessions[keys.index(selected)])


def _render_practice_progress():
    """Render practice in progress.

    `practice_current_question` is the FRONTIER - the furthest index ever
    reached by forward (Submit/Skip) progression. `practice_view_index`
    is what's actually on screen right now; it's None (meaning "= the
    frontier") unless the learner jumped to an earlier skipped/answered
    question via the Question Navigator. Jumping is always safe: viewing
    an already-answered question is read-only (no re-submit, so the
    backend's answers list never gets a duplicate entry for that index);
    viewing a skipped question allows a real, first-time Submit for it.
    """
    session_id = st.session_state.practice_session_id
    frontier_index = st.session_state.practice_current_question
    status = st.session_state.practice_question_status

    view_index = st.session_state.practice_view_index
    if view_index is None:
        view_index = frontier_index
    is_frontier = view_index == frontier_index
    view_status = status.get(view_index)

    # Probe total_questions without assuming the frontier index is still
    # in range (it won't be once every question has been visited at least
    # once, via answer or skip, but some were only skipped).
    # Cached per session so each rerun costs one get_question call, not two.
    total_cache_key = f"practice_total_questions_{session_id}"
    if total_cache_key not in st.session_state:
        probe = get_question(session_id, 0)
        if probe.get("success"):
            st.session_state[total_cache_key] = probe.get("total_questions", 1)
    total_questions = st.session_state.get(total_cache_key, 1)

    if is_frontier and frontier_index >= total_questions:
        # Every question has been opened. Nothing finishes automatically -
        # the learner ends the exam with "Submit All Answers" - so keep a
        # question on screen: the first one still unanswered, else the last.
        remaining = [i for i in range(total_questions) if status.get(i) != "answered"]
        if remaining:
            st.warning(
                f"You've gone through all {total_questions} questions, but "
                f"{len(remaining)} are still unanswered. Answer them from the "
                "Question Navigator, or click Submit All Answers to finish now."
            )
            view_index = remaining[0]
        else:
            st.success(
                "All questions answered. You can still review or change any answer - "
                "click Submit All Answers when you're done."
            )
            view_index = total_questions - 1
        view_status = status.get(view_index)

    question_result = get_question(session_id, view_index)
    if not question_result.get("success"):
        st.error("Failed to load question")
        return

    total_questions = question_result.get("total_questions", total_questions)
    question_number = question_result.get("question_number", view_index + 1)
    question_text = question_result.get("question_text", "")
    unit = question_result.get("unit", "")
    bloom_level = question_result.get("bloom_level", "")
    choices = question_result.get("choices", [])
    question_id = question_result.get("question_id")

    topbar_col, exit_col = st.columns([5, 1])
    with topbar_col:
        st.markdown(
            f"""
            <div class="gm-exam-topbar">
                <div class="gm-exam-topbar-fields">
                    <div class="gm-exam-field">
                        <span class="gm-exam-field-k">Unit Competency</span>
                        <span class="gm-exam-field-v">{unit}</span>
                    </div>
                    <div class="gm-exam-field">
                        <span class="gm-exam-field-k">Bloom Level</span>
                        <span class="gm-exam-level-chip">{bloom_level}</span>
                    </div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with exit_col:
        answered_count = sum(1 for v in status.values() if v == "answered")
        unanswered_count = total_questions - answered_count

        def _exit_exam():
            st.session_state.practice_started = False
            st.session_state.practice_current_question = 0
            st.session_state.practice_session_id = None
            st.session_state.practice_question_status = {}
            st.session_state.practice_question_answers = {}
            st.session_state.practice_view_index = None
            st.session_state.current_page = "data_analytics"
            return None

        def _submit_all():
            result = complete_practice(session_id)
            if not result.get("success"):
                return result.get("error") or "Could not submit your answers. Please try again."
            st.session_state.practice_completed = True
            st.session_state.practice_result = result
            st.session_state.practice_view_index = None
            return None

        if st.button("Exit Exam", use_container_width=True, key="practice_exit_top"):
            confirm_exam_action(
                "Exit without scoring?",
                "Nothing will be scored or saved, and this Practice session will be discarded.",
                "Yes, exit",
                _exit_exam,
            )
        if st.button("Submit All Answers", use_container_width=True, key="practice_submit_all_top"):
            if unanswered_count:
                detail = (
                    f"You have answered {answered_count} of {total_questions} questions. "
                    f"The {unanswered_count} unanswered question(s) will be scored as incorrect."
                )
            else:
                detail = f"You have answered all {total_questions} questions."
            confirm_exam_action(
                "Submit all answers?",
                detail + " Your Practice will be scored now and you can't change answers afterward.",
                "Yes, submit",
                _submit_all,
            )

    progress_percentage = min(frontier_index, total_questions) / total_questions
    st.markdown(
        f"""
        <div class="gm-exam-progress-wrap">
            <div class="gm-exam-progress-label">Question {question_number} of {total_questions}</div>
            <div class="gm-exam-progress-track">
                <div class="gm-exam-progress-fill" style="width:{progress_percentage * 100:.1f}%"></div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if not is_frontier:
        note = "You already answered this question - you can change your answer below." if view_status == "answered" else "You skipped this question earlier. You can answer it now."
        back_col1, back_col2 = st.columns([4, 1])
        with back_col1:
            st.info(note)
        with back_col2:
            if st.button("Back to Current", use_container_width=True, key="practice_back_to_current"):
                st.session_state.practice_view_index = None
                st.rerun()

    main_col, nav_col = st.columns([3, 1.1])

    with main_col:
        with st.container(key="gm_exam_question_card"):
            if view_status == "answered":
                st.markdown('<span class="gm-question-answered-marker"></span>', unsafe_allow_html=True)
            st.markdown(f"**Question {question_number}**")
            st.write(f"### {question_text}")

            if not choices:
                st.warning("No answer choices available")
                return

            choice_options = [f"{choice.get('id')}. {choice.get('text')}" for choice in choices]

            # Pre-select whatever was previously chosen (if anything), so
            # revisiting an answered question shows - and lets the learner
            # change - their existing answer instead of starting blank.
            previous_choice = st.session_state.practice_question_answers.get(view_index)
            preselect_idx = None
            if previous_choice:
                for i, opt in enumerate(choice_options):
                    if opt.split(".")[0] == previous_choice:
                        preselect_idx = i
                        break

            selected_text = st.radio(
                label="Select your answer:",
                options=choice_options,
                key=f"practice_question_{view_index}",
                index=preselect_idx,
            )

            st.divider()
            col1, col2, col3 = st.columns(3)

            with col1:
                submit_disabled = not selected_text
                if st.button("Submit Answer", use_container_width=True, type="primary", disabled=submit_disabled):
                    selected_choice_id = selected_text.split(".")[0]
                    submit_result = submit_answer(session_id, view_index, selected_choice_id)

                    if submit_result.get("success"):
                        status[view_index] = "answered"
                        st.session_state.practice_question_answers[view_index] = selected_choice_id
                        if is_frontier:
                            st.session_state.practice_current_question = frontier_index + 1
                        st.session_state.practice_view_index = None
                        st.rerun()
                    else:
                        st.error(f"Failed to submit answer: {submit_result.get('error')}")

            with col2:
                if view_status != "answered" and st.button("Skip", use_container_width=True, key="practice_skip_btn"):
                    status[view_index] = "skipped"
                    if is_frontier:
                        st.session_state.practice_current_question = frontier_index + 1
                    st.session_state.practice_view_index = None
                    st.rerun()

            with col3:
                if question_id:
                    saved_q_ids = get_saved_source_ids(SOURCE_QUESTION)
                    snapshot = question_text + "\n\n" + "\n".join(f"- {opt}" for opt in choice_options)
                    render_save_button(
                        SOURCE_QUESTION, str(question_id), snapshot,
                        title=f"{unit} · {bloom_level}",
                        source_ref={"unit": unit, "bloom_level": bloom_level, "question_text": question_text},
                        saved_ids=saved_q_ids, key=f"note_q_{question_id}",
                    )

    with nav_col:
        render_exam_navigator(
            total_questions, status, frontier_index + 1, view_index + 1,
            key_prefix="practice", view_state_key="practice_view_index",
        )


def _reset_practice(page=None):
    """Leave the results: clear the finished session; page=None starts a new practice."""
    st.session_state.practice_started = False
    st.session_state.practice_current_question = 0
    st.session_state.practice_session_id = None
    st.session_state.practice_completed = False
    st.session_state.practice_result = None
    st.session_state.practice_show_review = False
    st.session_state.practice_question_status = {}
    st.session_state.practice_question_answers = {}
    st.session_state.practice_view_index = None
    st.session_state.ph_detail = {}  # the history panel reloads, with any feedback written on the results page
    if page:
        st.session_state.current_page = page
    st.rerun()


def _render_practice_results():
    """Results with feedback on each mistake (components/practice_results.py)."""
    render_practice_results(st.session_state.practice_result or {}, _reset_practice)
