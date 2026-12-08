"""
Test Page Component for Streamlit (formerly "Quiz")

Route Protection:
- Requires authentication (redirects to login if not authenticated)
- Only accessible to authenticated users
- Displays personalized test assessment for learners

The underlying scoring/mastery logic (utils/quiz_api.py, still calling the
existing /api/quiz/* endpoints) is unchanged - only presentation/naming and
availability gating are new here.

Evaluations run in a loop until every unit reaches its target (see
utils/gating.py and QuizService.start_quiz): the Pre-Test once, the
Post-Test (all units) once Practice brings every unit to target, then a
re-evaluation of just the units still below target each time Practice
brings those to target. A unit at target keeps its result. The start
screen (render_test_start) shows this journey; Test History
(show_test_history()) lists every evaluation.
"""

import pandas as pd
import streamlit as st
from utils.quiz_api import (
    start_quiz, get_question, submit_answer,
    complete_quiz, get_quiz_history, get_unit_code_map,
    get_evaluation_journey,
)
from html import escape
from utils.gating import get_learning_gating
from utils.theme import render_exam_navigator, confirm_exam_action
from datetime import datetime
import json
# from utils.auth_guard import require_authentication


def _get_code_map() -> dict:
    """Truncated -> full unit_code map (see utils/quiz_api.py::get_unit_code_map and
    components/mastery_dashboard.py's identical helper). Falls back to an empty map on
    failure so callers can always .get(code, code) without special-casing errors."""
    result = get_unit_code_map()
    return result.get("unit_codes", {}) if result.get("success") else {}


def initialize_test_state():
    """Initialize test session state"""
    if "test_session_id" not in st.session_state:
        st.session_state.test_session_id = None
    if "test_current_question" not in st.session_state:
        st.session_state.test_current_question = 0
    if "test_started" not in st.session_state:
        st.session_state.test_started = False
    if "test_completed" not in st.session_state:
        st.session_state.test_completed = False
    if "test_result" not in st.session_state:
        st.session_state.test_result = None
    if "test_question_status" not in st.session_state:
        st.session_state.test_question_status = {}
    if "test_view_index" not in st.session_state:
        st.session_state.test_view_index = None
    if "test_question_answers" not in st.session_state:
        # 0-based question index -> previously selected choice letter, so
        # revisiting an answered question pre-selects what was chosen
        # before (and lets the learner change it - submit_answer upserts
        # by index server-side, so resubmitting never double-counts).
        st.session_state.test_question_answers = {}


def render_test_page():
    """Render the main test page"""
    # NOTE: st.set_page_config() is called by main.py, not here

    initialize_test_state()

    # Test not started
    if not st.session_state.test_started:
        render_test_start()

    # Test in progress
    elif st.session_state.test_started and not st.session_state.test_completed:
        render_test_progress()

    # Test completed
    else:
        render_test_results()


def _stage_label(stage: str, eval_round=None) -> str:
    """Human label for a test stage: Pre-Test, Post-Test (round 1), Re-evaluation N (rounds 2+)."""
    if stage == "reeval":
        return f"Re-evaluation {eval_round}" if eval_round else "Re-evaluation"
    return "Post-Test" if stage == "post" else "Pre-Test"


def _next_label(eval_round) -> str:
    return "Post-Test" if (eval_round or 1) <= 1 else f"Re-evaluation {eval_round}"


def _the(label: str) -> str:
    """'the Post-Test', but 'Re-evaluation 2': a numbered evaluation takes no article."""
    return label if (label or "").startswith("Re-evaluation") else f"the {label}"


def _when(value, fmt="%d %b"):
    try:
        return datetime.fromisoformat(str(value)).strftime(fmt).lstrip("0")
    except (TypeError, ValueError):
        return "-"


def _rank(level) -> int:
    try:
        return int(str(level or "")[1:])
    except ValueError:
        return 0


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _start_test_session():
    result = start_quiz()
    if result.get("success"):
        st.session_state.test_session_id = result.get("session_id")
        st.session_state.test_current_question = 0
        st.session_state.test_started = True
        st.session_state.test_completed = False
        st.rerun()
    st.error(f"Could not start: {result.get('error', 'Unknown error')}")


def render_test_start():
    """
    Before the Pre-Test: what the Pre-Test is, and its Start button.

    After it, the evaluation journey (GET /api/quiz/journey):
      - a stepper: Pre-Test -> Learning -> Post-Test -> Learning ->
        Re-evaluation N ... -> Complete
      - an action card in one of three states: locked (units still below
        target, with their Practice level), open (Start), complete
      - each unit across every evaluation; a unit already at target is
        "kept" and not tested again in a re-evaluation
    Rounds are unlimited: a re-evaluation tests only the units still below
    target, 6 questions each, and opens once Practice brings them to target
    (QuizService.start_quiz enforces the same rule).
    """
    gating = get_learning_gating()
    if not gating.get("pre_test_completed"):
        _render_pretest_start(gating)
        return
    journey = get_evaluation_journey()
    if not journey.get("success"):
        st.error(journey.get("error") or "Could not load your evaluations.")
        return
    _render_journey(journey)


def _render_pretest_start(gating: dict):
    with st.container(border=True):
        st.markdown("#### 📝 Start Your Pre-Test")

    col1, col2 = st.columns(2)
    with col1:
        st.markdown("""
        #### Pre-Test Information
        - **Total Questions:** 36
        - **Question Types:** Multiple Choice
        - **Time Limit:** No time limit
        - **Randomization:** Questions are randomized
        - The Pre-Test assesses your knowledge across all six units.
        - After it, Practice works on the units below target. The
          **Post-Test** opens once they reach target, and a short
          **re-evaluation** follows for any unit still below.

        #### How to Take the Test
        1. Click "Start Pre-Test" to begin
        2. Answer each question by selecting one option
        3. Click "Next Question" to proceed
        4. Review your progress at the top
        5. Complete all questions to see results
        """)
    with col2:
        st.info("""
        ✅ **Tips for Success**
        - Read each question carefully
        - Consider all options before answering
        - Results will show your score, your level per unit and what to practise
        - Between evaluations, Practice lets you work on your weakest units as
          many times as you like
        """)
    st.divider()
    if st.button("Start Pre-Test", use_container_width=True, type="primary", key="start_test_btn",
                 disabled=not gating["test_enabled"]):
        _start_test_session()


def _units_text(codes, shorts) -> str:
    names = [shorts.get(c, c.split(".")[-1]) for c in codes]
    if not names:
        return "no gap"
    return _plural(len(names), "unit") if len(names) > 3 else ", ".join(sorted(names))


def _render_journey(j: dict):
    evaluations = j.get("evaluations") or []
    units = sorted(j.get("units") or [], key=lambda u: u.get("short") or u["unit_code"])
    shorts = {u["unit_code"]: u.get("short") or u["unit_code"].split(".")[-1] for u in units}
    total = len(units)
    rounds_done = sum(1 for e in evaluations if e["stage"] in ("post", "reeval"))
    next_round = j.get("next_eval_round") or rounds_done + 1
    next_label = _next_label(next_round)
    complete = bool(j.get("training_complete"))
    open_now = j.get("next_test_stage") in ("post", "reeval")
    below = [u for u in units if u.get("mastery_status") != "Mastered"]

    # ---- stepper
    steps, state, prev_below = [], {}, []
    for i, e in enumerate(evaluations):
        if i:
            steps.append(("Learning", _units_text(prev_below, shorts), "done"))
        state.update(e.get("units") or {})
        at = sum(1 for v in state.values() if v.get("status") == "Mastered")
        steps.append((_stage_label(e["stage"], e.get("round")), f"{_when(e['date'])} · {at} of {total} at target", "done"))
        prev_below = [c for c, v in state.items() if v.get("status") != "Mastered"]
    if complete:
        steps.append(("Complete", "all units at target", "now"))
    else:
        steps.append(("Learning", _units_text(prev_below, shorts), "done" if open_now else "now"))
        steps.append((next_label, "open now" if open_now else "locked", "now" if open_now else "todo"))
        steps.append(("Complete", "when no gap is left", "todo"))
    html = ""
    for i, (label, sub, kind) in enumerate(steps):
        current = ' aria-current="step"' if kind == "now" else ""
        html += (f'<li class="{kind}"{current}><b>{escape(label)}</b><span>{escape(sub)}</span></li>'
                 + ('<li class="ar" aria-hidden="true">→</li>' if i < len(steps) - 1 else ""))
    st.markdown(f'<div class="gm-tj-page"></div><nav class="gm-tj-steps" aria-label="Evaluation journey"><ol>{html}</ol></nav>',
                unsafe_allow_html=True)

    left, right = st.columns([1, 1.75], gap="medium")
    with left:
        if complete:
            _card_complete(evaluations, total, j.get("record") or {})
        elif open_now:
            _card_open(j, next_label, rounds_done, total, shorts)
        else:
            _card_locked(evaluations, below, next_label, rounds_done)
    with right:
        _unit_table(evaluations, units, complete, rounds_done, next_label, set(j.get("gap_units") or []))

    if "test_show_review" not in st.session_state:
        st.session_state.test_show_review = False
    with st.container(key="gm_tj_review"):
        if st.button("Hide the question review" if st.session_state.test_show_review else "Show the question review of each evaluation",
                     key="gm_tj_review_btn"):
            st.session_state.test_show_review = not st.session_state.test_show_review
            st.rerun()
    if st.session_state.test_show_review:
        show_test_history()


def _card_locked(evaluations, below, next_label, rounds_done):
    last = _stage_label(evaluations[-1]["stage"], evaluations[-1].get("round")) if evaluations else "the Pre-Test"
    n = len(below)
    them = "all of them" if n > 1 else "it"
    rows = ""
    for u in below:
        target, level = u.get("target_level") or "C4", u.get("practice_level")
        if u.get("practice_reached"):
            state, text = "ok", f"{level} in Practice ✓"
        elif level and _rank(level) >= _rank(target):
            state, text = "todo", f"Practise it again since {_the(last)}"
        elif level:
            state, text = "todo", f"{level} in Practice · target {target}"
        else:
            since = f"since {_the(last)}" if rounds_done else "yet"
            state, text = "todo", f"Not practised {since} · target {target}"
        rows += (f'<div class="u {state}"><span><code>{escape(u.get("short") or "")}</code> {escape(u.get("name") or "")}</span>'
                 f'<b>{escape(text)}</b></div>')
    with st.container(key="gm_tj_act_locked"):
        st.markdown(f'<div class="gm-tj-act"><span class="chip">{escape(next_label)} · locked</span>'
                    f'<h2>Close the gap first</h2><p>After {escape(_the(last))}, {_plural(n, "unit")} '
                    f'{"is" if n == 1 else "are"} still below target. {"The " if rounds_done == 0 else ""}'
                    f'{escape(next_label)} opens when Practice brings {them} to target.</p>'
                    f'<div class="rows">{rows}</div></div>', unsafe_allow_html=True)
        if st.button("Go to Practice", key="test_disabled_go_practice", type="primary"):
            st.session_state.current_page = "practice"
            st.rerun()


def _card_open(j, next_label, rounds_done, total, shorts):
    if rounds_done == 0:
        title = f"Check all {total} units again"
        text = (f"{6 * total} questions, one at each level C1 to C6 for every unit. A unit still below target goes back "
                "to Practice, and a re-evaluation of just those units opens when it reaches target.")
    else:
        gap = sorted(j.get("gap_units") or [], key=lambda c: shorts.get(c, c))
        n = len(gap)
        codes = " and ".join(shorts.get(c, c) for c in gap) if n <= 2 else ", ".join(shorts.get(c, c) for c in gap)
        kept = total - n
        title = f"Check the {_plural(n, 'unit')} that {'was' if n == 1 else 'were'} below target"
        text = (f"{6 * n} questions: {codes}, one at each level C1 to C6. "
                + (f"The {_plural(kept, 'unit')} already at target keep{'s' if kept == 1 else ''} their earlier result. " if kept else "")
                + "A unit still below target goes back to Practice, and a new round opens when it reaches target.")
    with st.container(key="gm_tj_act_open"):
        st.markdown(f'<div class="gm-tj-act"><span class="chip">{escape(next_label)} · open</span>'
                    f'<h2>{escape(title)}</h2><p>{escape(text)}</p></div>', unsafe_allow_html=True)
        if st.button(f"Start {next_label}", key="start_test_btn", type="primary"):
            _start_test_session()


def _card_complete(evaluations, total, record):
    last = evaluations[-1] if evaluations else {}
    label = _stage_label(last.get("stage"), last.get("round")) if last else "your last evaluation"
    try:
        days = (datetime.fromisoformat(last["date"]) - datetime.fromisoformat(evaluations[0]["date"])).days
    except (KeyError, TypeError, ValueError, IndexError):
        days = None
    span = "" if days is None else (" on the same day" if days == 0 else f" in {_plural(days, 'day')}")
    first, latest = record.get("confidence_first"), record.get("confidence_last")
    conf = (f"{first} → {latest}" if first is not None and latest is not None and first != latest
            else (f"{latest}" if latest is not None else "–"))
    stats = [
        (record.get("practice_sessions", 0), "practice sessions"),
        (record.get("cues", 0), f"note cues, {record.get('cues_known', 0)} known in self-test"),
        (record.get("reflections", 0), "reflections"),
        (conf, "average confidence (1 to 5)" if latest is not None else "no confidence ratings yet"),
    ]
    grid = "".join(f'<div><b>{escape(str(v))}</b><span>{escape(t)}</span></div>' for v, t in stats)
    with st.container(key="gm_tj_act_done"):
        st.markdown(f'<div class="gm-tj-act"><span class="chip">Training complete</span>'
                    f'<h2>All {total} units are at target</h2><p>Confirmed by {escape(_the(label))} on '
                    f'{escape(_when(last.get("date"), "%d %b %Y"))}, after {_plural(len(evaluations), "evaluation")}{span}.</p>'
                    f'<div class="stats">{grid}</div></div>', unsafe_allow_html=True)
        if st.button("See my learning record", key="gm_tj_record"):
            st.session_state.current_page = "data_analytics"
            st.rerun()


def _unit_table(evaluations, units, complete, rounds_done, next_label, gap_units):
    targets = {u.get("target_level") or "C4" for u in units}
    uniform = len(targets) == 1
    pending = not complete
    to_test = {u["unit_code"] for u in units} if rounds_done == 0 else gap_units
    head = "<th>Unit</th>" + ("" if uniform else "<th>Target</th>")
    for e in evaluations:
        head += f'<th>{escape(_stage_label(e["stage"], e.get("round")))}<span>{escape(_when(e["date"]))}</span></th>'
    if pending:
        head += f'<th>{escape(next_label)}<span>next</span></th>'
    head += "<th>Status</th>"
    body = ""
    for u in units:
        code = u["unit_code"]
        row = f'<td class="nm"><code>{escape(u.get("short") or "")}</code> {escape(u.get("name") or "")}</td>'
        if not uniform:
            row += f'<td>{escape(u.get("target_level") or "C4")}</td>'
        seen = False
        for e in evaluations:
            v = (e.get("units") or {}).get(code)
            if v:
                ok = v.get("status") == "Mastered"
                row += f'<td><span class="lv {"at" if ok else "below"}">{escape(v.get("level") or "-")}</span></td>'
                seen = True
            else:
                row += f'<td><span class="kept">{"kept" if seen else "–"}</span></td>'
        if pending:
            row += ('<td><span class="totest">to test</span></td>' if code in to_test
                    else '<td><span class="kept">kept</span></td>')
        if u.get("mastery_status") == "Mastered":
            status = '<span class="st ok">At target</span>'
        elif u.get("practice_reached"):
            status = '<span class="st ready">Ready to re-test</span>'
        else:
            status = '<span class="st below">Below target</span>'
        body += f"<tr>{row}<td>{status}</td></tr>"
    side = f"Target {next(iter(targets))} for every unit" if uniform else "Targets differ per unit"
    st.markdown(f'<section class="gm-tj-units" aria-label="Units across evaluations"><div class="h"><h2>Each unit across '
                f'evaluations</h2><span>{escape(side)}</span></div><div class="tw"><table><thead><tr>{head}</tr></thead>'
                f'<tbody>{body}</tbody></table></div><div class="foot">“Kept” means the unit reached target in an earlier '
                'evaluation and is not tested again. Every evaluation is stored, so Data Analytics shows the whole path.'
                '</div></section>', unsafe_allow_html=True)


def render_test_progress():
    """Render test in progress.

    Same frontier/view-index/status pattern as Practice (see
    components/practice.py::_render_practice_progress for the full
    rationale) - duplicated here rather than shared, since Test's
    backend calls (submit_answer/complete_quiz from utils/quiz_api) are
    a different module than Practice's."""
    session_id = st.session_state.test_session_id
    frontier_index = st.session_state.test_current_question
    status = st.session_state.test_question_status

    view_index = st.session_state.test_view_index
    if view_index is None:
        view_index = frontier_index
    is_frontier = view_index == frontier_index
    view_status = status.get(view_index)

    # Cached per session so each rerun costs one get_question call, not two.
    total_cache_key = f"test_total_questions_{session_id}"
    if total_cache_key not in st.session_state:
        probe = get_question(session_id, 0)
        if probe.get("success"):
            st.session_state[total_cache_key] = probe.get("total_questions", 36)
    total_questions = st.session_state.get(total_cache_key, 36)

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

    # Get current question
    question_result = get_question(session_id, view_index)
    if not question_result.get("success"):
        st.error("Failed to load question")
        return

    # Question data is at root level of response (not nested under "question" key)
    total_questions = question_result.get("total_questions", total_questions)
    question_number = question_result.get("question_number", view_index + 1)
    question_text = question_result.get("question_text", "")
    unit = question_result.get("unit", "")
    bloom_level = question_result.get("bloom_level", "")
    choices = question_result.get("choices", [])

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
            st.session_state.test_started = False
            st.session_state.test_current_question = 0
            st.session_state.test_session_id = None
            st.session_state.test_question_status = {}
            st.session_state.test_question_answers = {}
            st.session_state.test_view_index = None
            st.session_state.current_page = "data_analytics"
            return None

        def _submit_all():
            result = complete_quiz(session_id)
            if not result.get("success"):
                return result.get("error") or "Could not submit your answers. Please try again."
            st.session_state.test_completed = True
            st.session_state.test_result = result
            st.session_state.test_view_index = None
            return None

        if st.button("Exit Exam", use_container_width=True, key="test_exit_top"):
            confirm_exam_action(
                "Exit without scoring?",
                "Nothing will be scored or saved, and you will need to start the Test again from question 1.",
                "Yes, exit",
                _exit_exam,
            )
        if st.button("Submit All Answers", use_container_width=True, key="test_submit_all_top"):
            if unanswered_count:
                detail = (
                    f"You have answered {answered_count} of {total_questions} questions. "
                    f"The {unanswered_count} unanswered question(s) will be scored as incorrect."
                )
            else:
                detail = f"You have answered all {total_questions} questions."
            confirm_exam_action(
                "Submit all answers?",
                detail + " Your Test will be scored now and you can't change answers afterward. The Test can only be taken once, so this result is final.",
                "Yes, submit",
                _submit_all,
            )

    # Progress bar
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
            if st.button("Back to Current", use_container_width=True, key="test_back_to_current"):
                st.session_state.test_view_index = None
                st.rerun()

    main_col, nav_col = st.columns([3, 1.1])

    with main_col:
        with st.container(key="gm_exam_question_card"):
            if view_status == "answered":
                st.markdown('<span class="gm-question-answered-marker"></span>', unsafe_allow_html=True)
            st.markdown(f"**Question {question_number}**")
            st.write(f"### {question_text}")

            # Answer options
            if not choices:
                st.warning("No answer choices available")
                return

            # Create choice text with letters
            choice_options = [f"{choice.get('id')}. {choice.get('text')}" for choice in choices]

            # Pre-select whatever was previously chosen (if anything), so
            # revisiting an answered question shows - and lets the learner
            # change - their existing answer instead of starting blank.
            previous_choice = st.session_state.test_question_answers.get(view_index)
            preselect_idx = None
            if previous_choice:
                for i, opt in enumerate(choice_options):
                    if opt.split(".")[0] == previous_choice:
                        preselect_idx = i
                        break

            # Store selected answer
            selected_text = st.radio(
                label="Select your answer:",
                options=choice_options,
                key=f"test_question_{view_index}",
                index=preselect_idx,
            )

            st.divider()
            col1, col2 = st.columns(2)

            with col1:
                submit_disabled = not selected_text
                if st.button("Submit Answer", use_container_width=True, type="primary", disabled=submit_disabled):
                    selected_choice_id = selected_text.split(".")[0]  # Extract letter (A, B, C, D)
                    submit_result = submit_answer(
                        session_id,
                        view_index,
                        selected_choice_id
                    )

                    if submit_result.get("success"):
                        status[view_index] = "answered"
                        st.session_state.test_question_answers[view_index] = selected_choice_id
                        if is_frontier:
                            st.session_state.test_current_question = frontier_index + 1
                        st.session_state.test_view_index = None
                        st.rerun()
                    else:
                        st.error(f"Failed to submit answer: {submit_result.get('error')}")

            with col2:
                if view_status != "answered" and st.button("Skip", use_container_width=True, key="test_skip_btn"):
                    status[view_index] = "skipped"
                    if is_frontier:
                        st.session_state.test_current_question = frontier_index + 1
                    st.session_state.test_view_index = None
                    st.rerun()

    with nav_col:
        render_exam_navigator(
            total_questions, status, frontier_index + 1, view_index + 1,
            key_prefix="test", view_state_key="test_view_index",
        )


LEVEL_NAMES = (("C1", "Remember"), ("C2", "Understand"), ("C3", "Apply"), ("C4", "Analyse"), ("C5", "Evaluate"), ("C6", "Create"))


def _leave_results(page=None):
    """Clear the finished attempt; page None goes back to the Test overview (the journey)."""
    for key, value in (("test_started", False), ("test_current_question", 0), ("test_session_id", None),
                       ("test_completed", False), ("test_result", None), ("test_question_status", {}),
                       ("test_question_answers", {}), ("test_view_index", None), ("test_show_review", False)):
        st.session_state[key] = value
    if page:
        st.session_state.current_page = page
    st.rerun()


def render_test_results():
    """
    Results of the evaluation just taken (Pre-Test, Post-Test or a re-evaluation):
    score, right/wrong per thinking level, each tested unit's level against its target
    (with the level it had before), the units a re-evaluation did not test again, and
    what comes next - Practice and the units' materials, or Training complete.
    """
    r = st.session_state.test_result or {}
    stage, rnd = r.get("test_stage", "pre"), r.get("eval_round")
    label = _stage_label(stage, rnd)
    journey = get_evaluation_journey()
    evals = journey.get("evaluations") or [] if journey.get("success") else []
    units = {u["unit_code"]: u for u in (journey.get("units") or [])}
    tested = r.get("unit_mastery") or {}
    shorts = {c: (units.get(c) or {}).get("short") or c.split(".")[-1] for c in set(units) | set(tested)}
    names = {c: (units.get(c) or {}).get("name") or "" for c in shorts}
    this_eval, earlier = (evals[-1], evals[:-1]) if evals else ({}, [])

    def previous(code):
        for e in reversed(earlier):
            v = (e.get("units") or {}).get(code)
            if v:
                return v.get("level"), _stage_label(e["stage"], e.get("round"))
        return None, None

    below = sorted((c for c, d in tested.items() if not d.get("is_mastered")), key=lambda c: shorts.get(c, c))
    complete = bool(journey.get("training_complete"))
    total = r.get("total_questions", 0)
    n_units = len(tested)

    # ---- head
    if stage == "reeval":
        prev = _stage_label(earlier[-1]["stage"], earlier[-1].get("round")) if earlier else "the last evaluation"
        sub = (f"{total} questions on the {_plural(n_units, 'unit')} that {'was' if n_units == 1 else 'were'} below "
               f"target after {_the(prev)}.")
    elif stage == "post":
        sub = f"{total} questions on all {n_units} units, one at each level C1 to C6 per unit."
    else:
        sub = f"{total} questions on all {n_units} units: your starting level on each."
    left, right = st.columns([2.6, 2], vertical_alignment="bottom")
    with left:
        st.markdown(f'<div class="gm-tr-page"></div><div class="gm-pf-head"><div class="k">Test · {escape(label)} · '
                    f'{escape(_when(this_eval.get("date"), "%d %b %Y"))}</div><h1>{escape(label)} complete</h1>'
                    f'<div class="s">{escape(sub)}</div></div>', unsafe_allow_html=True)
    with right:
        with st.container(key="gm_tr_btns_head"):
            if st.button("Test overview", key="gm_tj_overview"):
                _leave_results()
            if below:
                if st.button("Go to Practice", key="gm_tr_practice_top", type="primary"):
                    _leave_results("practice")
            elif st.button("See my learning record", key="gm_tr_record_top", type="primary"):
                _leave_results("data_analytics")

    # ---- summary: score, by level, against the goal
    review = r.get("review") or []
    counts = {code: [0, 0, 0] for code, _ in LEVEL_NAMES}  # correct, wrong, skipped
    for q in review:
        lv = (q.get("bloom_level") or "").upper()
        if lv in counts:
            counts[lv][0 if q.get("is_correct") else (1 if q.get("answered") else 2)] += 1
    top = max([sum(v) for v in counts.values()] + [1])
    any_skipped = any(v[2] for v in counts.values())
    bars = ""
    for code, name in LEVEL_NAMES:
        ok, bad, skip = counts[code]
        n = ok + bad + skip
        bars += (f'<div class="lv"><b>{f"{ok} of {n}" if n else "–"}</b>'
                 f'<div class="bar" aria-hidden="true"><i class="skip" style="height:{skip / top * 100:.0f}%"></i>'
                 f'<i class="bad" style="height:{bad / top * 100:.0f}%"></i>'
                 f'<i class="ok" style="height:{ok / top * 100:.0f}%"></i></div>'
                 f'<span class="c">{code}</span><span class="n">{name}</span></div>')
    goal = ""
    for code in sorted(tested, key=lambda c: shorts.get(c, c)):
        d = tested[code]
        level, target = d.get("unit_mastery_level"), d.get("target_level") or "C4"
        ok = bool(d.get("is_mastered"))
        segs = "".join(f'<span class="{"on" if k <= _rank(level) else ""}{" tgt" if k == _rank(target) else ""}"></span>'
                       for k in range(1, 7))
        text = (f"{level} · target reached" if ok else f"{level} · target {target}") if level else f"No level · target {target}"
        before, where = previous(code)
        change = ""
        if before:
            change = (f"▲ from {before} in {_the(where)}" if _rank(level) > _rank(before)
                      else f"Same as {_the(where)} ({before})" if _rank(level) == _rank(before)
                      else f"▼ from {before} in {_the(where)}")
        goal += (f'<div class="g {"ok" if ok else "todo"}"><div class="t"><span><code>{escape(shorts.get(code, code))}</code> '
                 f'{escape(names.get(code, ""))}</span><b>{escape(text)}</b></div><div class="seg" aria-hidden="true">{segs}</div>'
                 + (f'<div class="s">{escape(change)}</div>' if change else "") + '</div>')
    score, max_score = r.get("total_score", 0), r.get("max_score") or r.get("max_possible_score") or 1
    reached = n_units - len(below)
    st.markdown(
        f'<section class="gm-pf-sum gm-tr-sum" aria-label="Summary">'
        f'<div class="p score"><div class="k">Score</div><div class="big"><b>{r.get("correct_answers", 0)}</b>'
        f'<span>of {total} correct</span></div><div class="s">{score} of {max_score} points ({score / max_score * 100:.0f}%). '
        f'Harder levels count for more. {reached} of {_plural(n_units, "unit")} tested reached target.</div></div>'
        f'<div class="p levels"><div class="h"><div class="k">By thinking level</div><div class="legend">'
        f'<span><i class="ok"></i>Correct</span><span><i class="bad"></i>Wrong</span>'
        + ('<span><i class="skip"></i>Skipped</span>' if any_skipped else "") + '</div></div>'
        f'<div class="grid">{bars}</div></div>'
        f'<div class="p goal"><div class="k">Against your goal · {"units tested" if stage == "reeval" else "all units"}</div>'
        f'{goal or "<div class=s>No unit level this time.</div>"}</div></section>', unsafe_allow_html=True)

    # ---- units a re-evaluation did not test again
    kept = [u for c, u in sorted(units.items(), key=lambda kv: kv[1].get("short") or kv[0]) if c not in tested]
    if stage == "reeval" and kept:
        chips = "".join(f'<span><b>{escape(u.get("short") or "")}</b> {escape(u.get("unit_mastery_level") or "-")} · '
                        f'{escape(previous(u["unit_code"])[1] or "earlier")}</span>' for u in kept)
        st.markdown(f'<section class="gm-tr-kept" aria-label="Units not tested again"><b>{_plural(len(kept), "unit")} not '
                    f'tested again, already at target:</b>{chips}</section>', unsafe_allow_html=True)

    # ---- what comes next
    rounds_done = sum(1 for e in evals if e.get("stage") in ("post", "reeval"))
    next_label = _next_label(journey.get("next_eval_round") or rounds_done + 1)
    if below:
        codes = [shorts.get(c, c) for c in below]
        one = len(below) == 1
        if stage == "pre":
            title = f"Practise the {_plural(len(below), 'unit')} below target"
            text = (f"Practice works on {'it' if one else 'them'} first. The Post-Test opens when "
                    f"{'it reaches' if one else 'all of them reach'} target in Practice.")
        else:
            title = (f"{codes[0]} {names.get(below[0], '')} is still below target" if one
                     else f"{len(below)} units are still below target: {' and '.join(codes)}")
            text = (f"Practise {'it' if one else 'them'} until {'it reaches' if one else 'each reaches'} target in "
                    f"Practice. {next_label} then opens with just {'that unit' if one else 'those units'} "
                    f"({6 * len(below)} questions); every other unit keeps this result.")
        with st.container(key="gm_tr_next"):
            st.markdown(f'<div class="gm-tr-next"><div class="k">Next step</div><div class="t">{escape(title)}</div>'
                        f'<div class="s">{escape(text)}</div></div>', unsafe_allow_html=True)
            if st.button(f"Read the {' and '.join(codes)} materials" if len(codes) <= 2
                         else f"Read the materials for these {len(codes)} units",
                         key="gm_tr_read"):
                _leave_results("reading_materials")
            if st.button("Go to Practice", key="gm_tr_practice", type="primary"):
                _leave_results("practice")
    elif complete:
        with st.container(key="gm_tr_done"):
            st.markdown(f'<div class="gm-tr-next"><span class="chip">Training complete</span><div class="t">All '
                        f'{len(units)} units are at target</div><div class="s">This was your last evaluation: no unit is '
                        'below target any more. Data Analytics shows the whole path from the Pre-Test.</div></div>',
                        unsafe_allow_html=True)
            if st.button("See my learning record", key="gm_tr_record"):
                _leave_results("data_analytics")

    # ---- every question
    if review:
        rows = ""
        for q in review:
            state, text = (("ok", "Correct") if q.get("is_correct")
                           else (("bad", "Wrong") if q.get("answered") else ("skip", "Skipped")))
            rows += (f'<div class="r"><b>Q{q["question_number"]}</b><code>{escape(shorts.get(q.get("unit_code"), q.get("unit_code") or ""))}</code>'
                     f'<span>{escape(q.get("bloom_level") or "")}</span><i></i><em class="{state}">{text}</em></div>')
        with st.container(key="gm_tr_all"):
            with st.expander(f"All {len(review)} questions", expanded=False):
                st.markdown(f'<div class="gm-pf-all">{rows}</div>', unsafe_allow_html=True)


def show_test_history():
    """
    Show the user's test history across BOTH stages (Pre-Test and Post-Test).
    Each attempt is shown under its stage label with a detailed Question
    Review table in the same format as Practice Review (see
    components/practice.py::_render_practice_review) - Question No. / Unit /
    Question Knowledge Level / User Answer / Result.
    """
    # At most two entries in practice (Pre-Test + Post-Test); limit=10 is a
    # defensive ceiling. Attempts come back newest-first.
    history_result = get_quiz_history(limit=10)

    if history_result.get("success"):
        attempts = history_result.get("attempts", [])
        code_map = _get_code_map()

        st.subheader("Your Test History")

        if not attempts:
            st.info("No test attempt yet")
            return

        for attempt in attempts:
            stage_name = _stage_label(attempt.get("test_stage", "pre"), attempt.get("eval_round"))
            st.markdown(f"##### {stage_name}")
            col1, col2, col3 = st.columns(3)

            with col1:
                st.write(f"**Score:** {attempt.get('total_score')} points")

            with col2:
                st.write(f"**Correct:** {attempt.get('correct_answers')}/{attempt.get('total_questions')}")

            with col3:
                st.write(f"**Status:** {attempt.get('status', 'UNKNOWN')}")

            st.write(f"**Date:** {attempt.get('completed_at')}")

            review = attempt.get("review", [])
            if review:
                st.markdown("")
                st.markdown("###### Question Review")
                review_df = pd.DataFrame([
                    {
                        "Question No.": r["question_number"],
                        "Unit": code_map.get(r["unit_code"], r["unit_code"]),
                        "Question Knowledge Level": r["bloom_level"],
                        "Result": "✅ Correct" if r["is_correct"] else ("❌ Wrong" if r.get("answered", True) else "– Skipped"),
                    }
                    for r in review
                ])
                st.dataframe(review_df, use_container_width=True, hide_index=True)

            st.divider()
    else:
        st.error(f"Failed to load history: {history_result.get('error')}")


# ============================================================================
# EXECUTE TEST PAGE
# ============================================================================
# Call render_test_page directly (this executes when page is imported/exec'd)
render_test_page()
