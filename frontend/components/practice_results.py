"""
Practice results page with feedback (shown when a Practice session is
submitted; components/practice.py calls render_practice_results).

  - Summary: score, right/wrong per thinking level (Bloom C1-C6), and each
    covered unit's level from this practice against its target.
  - What the mistakes have in common: written by the AI once the page is
    shown (filled in last, so the rest of the page is there while it runs),
    or a rule-based line; hidden for fewer than 2 mistakes.
  - Feedback per wrong answer: the question with the learner's choice
    marked, then (on request, saved) what the answer suggests and one
    guiding question, plus the slides and KUK to look at again. The correct
    option is never shown. Recall-level items (C1, C2) get a fixed hint.
  - Next steps: re-read the slides of the unit with the most mistakes, put
    the mistakes in Notes, reflect, practice again.

Backed by /api/practice/feedback/* (utils/practice_api.py,
backend/services/practice_feedback_service.py).
"""

from datetime import datetime
from html import escape

import streamlit as st

from utils.practice_api import get_practice_pattern, get_mistake_feedback
from utils.notes_api import get_saved_source_ids, save_note, SOURCE_QUESTION
from utils.notebook_api import invalidate_inbox_count
from components.notes import render_save_button
from components.chatbot_widget import ask_about

LEVELS = (("C1", "Remember"), ("C2", "Understand"), ("C3", "Apply"), ("C4", "Analyse"), ("C5", "Evaluate"), ("C6", "Create"))
_CACHE = "pf_feedback"      # mistake id -> feedback (written during this visit)
_PATTERN = "pf_pattern"     # session id -> pattern result


def _lv(level) -> int:
    try:
        return int(str(level or "")[1:])
    except ValueError:
        return 0


def _snapshot(m: dict) -> str:
    return m["question_text"] + "\n\n" + "\n".join(f"- {o['letter']}. {o['text']}" for o in m.get("options") or [])


def _note_ref(m: dict) -> dict:
    return {"unit": m["unit_code"], "bloom_level": m["bloom"], "question_text": m["question_text"]}


# ============================================================================
# pieces
# ============================================================================

def _head(result: dict, mistakes: list, reset):
    units = sorted({(g.get("short"), g.get("name")) for g in (result.get("goal") or {}).values()})
    names = " and ".join(f'<code>{escape(s)}</code> {escape(n)}' for s, n in units) if len(units) <= 2 else \
        ", ".join(f'<code>{escape(s)}</code>' for s, _ in units)
    past = result.get("from_history")
    if past:
        try:
            when = datetime.fromisoformat(str(result.get("completed_at"))).strftime("%d %b %Y · %H:%M").lstrip("0")
        except (TypeError, ValueError):
            when = "earlier"
        kicker, title = f"Practice · {when}", "Past practice session"
    else:
        kicker, title = "Practice · finished", "Practice complete"
    left, right = st.columns([2.6, 2], vertical_alignment="bottom")
    with left:
        st.markdown(f'<div class="gm-pf-head"><div class="k">{escape(kicker)}</div><h1>{title}</h1>'
                    f'<div class="s">{result.get("total_questions", 0)} questions from your Remedial units: {names}</div></div>',
                    unsafe_allow_html=True)
    with right:
        with st.container(key="gm_pf_btns_head"):
            if st.button("Back to Learning Path", key="gm_pf_back"):
                reset("learning_path")
            if st.button("Back to your sessions" if past else "Practice again", key="gm_pf_again_top", type="primary"):
                reset(None)


def _summary(result: dict):
    total, right = result.get("total_questions", 0), result.get("correct_answers", 0)
    score, max_score = result.get("total_score", 0), result.get("max_possible_score", 0) or 1
    review = result.get("review") or []
    counts = {code: [0, 0, 0] for code, _ in LEVELS}  # correct, wrong, skipped
    for r in review:
        if r.get("bloom_level") in counts:
            answered = r.get("user_answer") not in (None, "", "-")
            counts[r["bloom_level"]][0 if r.get("is_correct") else (1 if answered else 2)] += 1
    top = max([sum(v) for v in counts.values()] + [1])
    any_skipped = any(v[2] for v in counts.values())
    bars = ""
    for code, name in LEVELS:
        ok, bad, skip = counts[code]
        n = ok + bad + skip
        bars += (f'<div class="lv"><b>{f"{ok} of {n}" if n else "–"}</b>'
                 f'<div class="bar" aria-hidden="true"><i class="skip" style="height:{skip / top * 100:.0f}%"></i>'
                 f'<i class="bad" style="height:{bad / top * 100:.0f}%"></i>'
                 f'<i class="ok" style="height:{ok / top * 100:.0f}%"></i></div>'
                 f'<span class="c">{code}</span><span class="n">{name}</span></div>')
    goal_rows = ""
    mastery = result.get("unit_mastery") or {}
    for short_code, g in sorted((result.get("goal") or {}).items(), key=lambda kv: kv[1].get("short", "")):
        level, target = mastery.get(short_code), g.get("target") or "C4"
        reached = _lv(level) >= _lv(target) > 0
        state = "ok" if reached else "todo"
        segs = "".join(f'<span class="{"on" if k <= _lv(level) else ""}{" tgt" if k == _lv(target) else ""}"></span>'
                       for k in range(1, 7))
        label = (f"{level} · target reached" if reached else f"{level} · target {target}") if level else f"No level yet · target {target}"
        goal_rows += (f'<div class="g {state}"><div class="t"><span><code>{escape(g["short"])}</code> {escape(g["name"])}</span>'
                      f'<b>{escape(label)}</b></div><div class="seg" aria-hidden="true">{segs}</div></div>')
    st.markdown(
        f'<section class="gm-pf-sum" aria-label="Summary">'
        f'<div class="p score"><div class="k">Score</div><div class="big"><b>{right}</b><span>of {total} correct</span></div>'
        f'<div class="s">{score} of {max_score} points ({score / max_score * 100:.0f}%). Harder levels count for more.</div></div>'
        f'<div class="p levels"><div class="h"><div class="k">By thinking level</div><div class="legend">'
        f'<span><i class="ok"></i>Correct</span><span><i class="bad"></i>Wrong</span>'
        + ('<span><i class="skip"></i>Skipped</span>' if any_skipped else "") + '</div></div>'
        f'<div class="grid">{bars}</div></div>'
        f'<div class="p goal"><div class="k">Against your goal</div>{goal_rows or "<div class=s>No unit level this time.</div>"}'
        f'<div class="s">Levels estimated from this practice. Only a Test evaluation changes your mastery.</div></div>'
        f'</section>', unsafe_allow_html=True)


def _pattern_html(text: str, kind: str, mistakes: list) -> str:
    chips = []
    by_level = {}
    for m in mistakes:
        by_level[m["bloom"]] = by_level.get(m["bloom"], 0) + 1
    if by_level:
        level, n = max(by_level.items(), key=lambda kv: (kv[1], kv[0]))
        if n >= 2:
            chips.append(f"{n} of {len(mistakes)} mistakes at {level} {dict(LEVELS).get(level, '')}")
    units = {m["unit_short"] for m in mistakes}
    if len(units) == 1:
        chips.append(f"All in {next(iter(units))}")
    who = "Written by GAMASKILL's AI from your answers" if kind == "ai" else "From your answers"
    return (f'<section class="gm-pf-pattern" aria-label="Pattern across your mistakes"><span class="ic" aria-hidden="true">'
            f'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#0B1C2E" stroke-width="2.2" '
            f'stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><circle cx="5" cy="6" r="2"/>'
            f'<circle cx="19" cy="6" r="2"/><circle cx="12" cy="20" r="2"/><path d="M6.6 7.3 10 10.2M17.4 7.3 14 10.2M12 15v3"/>'
            f'</svg></span><div class="b"><div class="h"><h2>What your mistakes have in common</h2><span>{who}</span></div>'
            f'<div class="t" lang="id">{escape(text)}</div>'
            f'<div class="chips">{"".join(f"<span>{escape(c)}</span>" for c in chips)}</div></div></section>')


def _feedback_html(m: dict, fb: dict) -> str:
    if fb.get("kind") == "recall":
        return (f'<div class="gm-pf-recall"><b>Recall question ({escape(m["bloom"])}) · answer hidden</b>'
                f'<div lang="id">{escape(fb.get("suggests") or "")}</div>'
                '<span>For remember and understand questions the meaning is the answer, so feedback points to the '
                'material instead of explaining it.</span></div>')
    links = "".join(f'<a href="{escape(s["url"])}" target="_blank" rel="noopener">Slide {escape(s["title"])}</a>'
                    if s.get("url") else f'<span class="sl">Slide {escape(s["title"])}</span>' for s in m.get("slides") or [])
    if m.get("kuk"):
        links += f'<span class="kuk" title="{escape(m.get("kuk_text") or "")}">KUK {escape(m["kuk"])}</span>'
    try_html = (f'<div class="try"><div class="k">Try this before you look again</div>'
                f'<div lang="id">{escape(fb["try"])}</div></div>') if fb.get("try") else ""
    return (f'<div class="gm-pf-fb"><div class="top"><b>GAMASKILL feedback · answer hidden</b>'
            f'<span>Saved with this practice</span></div>'
            f'<div class="sec"><div class="k">What your answer suggests</div><div lang="id">{escape(fb.get("suggests") or "")}</div></div>'
            + (f'<div class="sec"><div class="k">Look again at</div><div class="links">{links}</div></div>' if links else "")
            + try_html + '</div>')


def _mistake(m: dict, expanded: bool, saved_ids: set):
    fb = st.session_state.setdefault(_CACHE, {}).get(m["id"]) or m.get("feedback")
    kuk = f" · KUK {m['kuk']}" if m.get("kuk") else ""
    stem = " ".join(m["question_text"].split())
    label = f"**Q{m['number']}** · {m['unit_short']} · {m['bloom']} {m['bloom_name']}{kuk} — {stem[:70]}{'…' if len(stem) > 70 else ''}"
    with st.container(key=f"gm_pf_m_{m['id']}"):
        with st.expander(label.replace("$", "\\$"), expanded=expanded):
            opts = ""
            for o in m.get("options") or []:
                chosen = o["letter"] == m.get("chosen_letter")
                opts += (f'<div class="o{" chosen" if chosen else ""}"><span class="l">{escape(o["letter"])}</span>'
                         f'<span class="x" lang="id">{escape(o["text"])}</span>'
                         + ('<span class="y">✕ Your answer</span>' if chosen else "") + '</div>')
            st.markdown(f'<div class="gm-pf-q" lang="id">{escape(m["question_text"])}</div><div class="gm-pf-opts">{opts}</div>',
                        unsafe_allow_html=True)
            if fb:
                st.markdown(_feedback_html(m, fb), unsafe_allow_html=True)
            else:
                with st.container(key=f"gm_pf_get_{m['id']}"):
                    if st.button("Get feedback on this mistake", key=f"gm_pf_getbtn_{m['id']}", type="primary"):
                        with st.spinner("Reading the question, your answer and the unit's material… about 20 seconds."):
                            result = get_mistake_feedback(m["id"])
                        if result.get("success"):
                            st.session_state[_CACHE][m["id"]] = result["feedback"]
                            st.rerun()
                        st.error(result.get("error") or "Could not write feedback.")
                    st.markdown('<div class="gm-pf-get-s">Written by the AI on this server. Saved, so it opens '
                                'instantly next time.</div>', unsafe_allow_html=True)
            with st.container(key=f"gm_pf_btns_m_{m['id']}"):
                if m.get("question_id"):
                    render_save_button(SOURCE_QUESTION, str(m["question_id"]), _snapshot(m),
                                       title=f"{m['unit_code']} · {m['bloom']}", source_ref=_note_ref(m),
                                       saved_ids=saved_ids, key=f"gm_pf_note_{m['id']}", use_container_width=False)
                if st.button("Ask the assistant about it", key=f"gm_pf_ask_{m['id']}"):
                    ask_about(_snapshot(m), label=f"Help me with practice question {m['number']} "
                                                  f"(my answer: {m.get('chosen_letter') or '-'})")
                    st.rerun()


def _next_steps(result: dict, mistakes: list, saved_ids: set, reset):
    goal = result.get("goal") or {}
    focus = None
    if mistakes:
        count = {}
        for m in mistakes:
            count[m["unit_code"]] = count.get(m["unit_code"], 0) + 1
        focus_code = max(count, key=lambda c: count[c])
        focus = next((m for m in mistakes if m["unit_code"] == focus_code), None)
    with st.container(key="gm_pf_next"):
        title = f"Close the gap in {focus['unit_short']}" if focus else "No mistakes this time"
        st.markdown(f'<div class="gm-pf-nx-k">Next steps</div><div class="gm-pf-nx-t">{escape(title)}</div>',
                    unsafe_allow_html=True)
        if focus:
            n_focus = sum(1 for m in mistakes if m["unit_code"] == focus["unit_code"])
            kuks = sorted({m["kuk"] for m in mistakes if m["unit_code"] == focus["unit_code"] and m.get("kuk")})
            slides = focus.get("slides") or []
            st.markdown(f'<div class="gm-pf-nx-i"><b>1. Re-read the {escape(focus["unit_short"])} slides</b>'
                        f'<span>{n_focus} of your {len(mistakes)} mistakes are in this unit'
                        + (f' (KUK {", ".join(kuks)})' if kuks else "") + '.</span></div>', unsafe_allow_html=True)
            if slides:
                with st.container(key="gm_pf_btns_slides"):
                    for s in slides:
                        if s.get("url"):
                            st.link_button(f"Slide {s['title']}", s["url"])
            unsaved = [m for m in mistakes if m.get("question_id") and str(m["question_id"]) not in saved_ids]
            st.markdown('<div class="gm-pf-nx-i"><b>2. Put your mistakes in Notes</b><span>They land in your Notes Inbox; '
                        'give each a cue on its unit\'s sheet and self-test it later.</span></div>', unsafe_allow_html=True)
            if st.button(f"Add all {len(unsaved)} to Notes" if unsaved else "All mistakes are in your Notes",
                         key="gm_pf_addall", disabled=not unsaved):
                added = sum(1 for m in unsaved if save_note(SOURCE_QUESTION, str(m["question_id"]), _snapshot(m),
                                                            title=f"{m['unit_code']} · {m['bloom']}",
                                                            source_ref=_note_ref(m)).get("success"))
                invalidate_inbox_count()
                st.toast(f"{added} mistake{'s' if added != 1 else ''} saved to your Notes Inbox.")
                st.rerun()
            st.markdown(f'<div class="gm-pf-nx-i"><b>3. Reflect for 2 minutes</b><span>What tripped you up, and what '
                        f'you\'ll try next. Opens on unit {escape(focus["unit_short"])}.</span></div>', unsafe_allow_html=True)
            if st.button("Write a reflection", key="gm_pf_reflect"):
                st.session_state.refl_unit_hint = focus["unit_code"]
                st.session_state.refl_view_next = "form"
                reset("reflection_learning")
        below = [g for k, g in goal.items() if _lv((result.get("unit_mastery") or {}).get(k)) < _lv(g.get("target") or "C4")]
        st.markdown(f'<div class="gm-pf-nx-i"><b>{"4. " if focus else ""}Practice again</b><span>'
                    + (f'{len(below)} unit{"s are" if len(below) != 1 else " is"} still below target. New questions, '
                       'same units.' if below else 'Every unit reached its target here. An evaluation on the Test page makes it count.')
                    + '</span></div>', unsafe_allow_html=True)
        if st.button("Practice again", key="gm_pf_again", use_container_width=True):
            reset(None)


def _all_questions(result: dict):
    review = result.get("review") or []
    rows = ""
    for r in review:
        answered = r.get("user_answer") not in (None, "", "-")
        state, text = ("ok", "Correct") if r.get("is_correct") else (("bad", "Wrong") if answered else ("skip", "Skipped"))
        unit = (r.get("unit_code") or "").split(".")[-1]
        rows += (f'<div class="r"><b>Q{r["question_number"]}</b><code>{escape(unit)}</code><span>{escape(r.get("bloom_level") or "")}</span>'
                 f'<i></i><em class="{state}">{text}</em></div>')
    with st.container(key="gm_pf_all"):
        with st.expander(f"All {len(review)} questions", expanded=len(review) <= 10):
            st.markdown(f'<div class="gm-pf-all">{rows}</div>', unsafe_allow_html=True)


# ============================================================================
# page
# ============================================================================

def render_practice_results(result: dict, reset):
    """result: the /complete response; reset(page or None): leave the results (None = new practice)."""
    mistakes = result.get("mistakes") or []
    st.markdown('<div class="gm-pf-page"></div>', unsafe_allow_html=True)
    _head(result, mistakes, reset)
    _summary(result)
    session = result.get("feedback_session")
    pattern_slot = st.empty() if session and len(mistakes) >= 2 else None
    cached = st.session_state.setdefault(_PATTERN, {}).get(session) if session else None
    if pattern_slot is not None and cached and cached.get("text"):
        pattern_slot.markdown(_pattern_html(cached["text"], cached.get("kind"), mistakes), unsafe_allow_html=True)

    saved_ids = get_saved_source_ids(SOURCE_QUESTION)
    left, right = st.columns([2.2, 1], gap="medium")
    with left:
        if mistakes:
            st.markdown(f'<div class="gm-pf-mh"><h2>Feedback on your {len(mistakes)} mistake{"s" if len(mistakes) != 1 else ""}</h2>'
                        '<span>The correct option stays hidden: these questions can come back in Practice and in '
                        'your evaluations.</span></div>', unsafe_allow_html=True)
            first = next((m["id"] for m in mistakes if not m.get("recall")), mistakes[0]["id"])
            for m in mistakes:
                _mistake(m, m["id"] == first, saved_ids)
            st.markdown('<div class="gm-pf-foot">Feedback is written from the question and your answer; the AI is not '
                        'given the correct option, and every reply is checked so it never names or describes it.</div>',
                        unsafe_allow_html=True)
        elif result.get("review"):
            st.markdown('<div class="gm-pf-none"><b>No wrong answers.</b> Every question you answered was right. '
                        'Skipped questions are listed on the right.</div>', unsafe_allow_html=True)
    with right:
        _next_steps(result, mistakes, saved_ids, reset)
        _all_questions(result)

    # last: the AI pattern (the rest of the page is already on screen while it is written)
    if pattern_slot is not None and not cached:
        with pattern_slot.container():
            st.markdown('<section class="gm-pf-pattern loading"><div class="b"><div class="h"><h2>What your mistakes have '
                        'in common</h2><span>GAMASKILL is reading your answers… about 20 seconds</span></div></div></section>',
                        unsafe_allow_html=True)
        res = get_practice_pattern(session)
        st.session_state[_PATTERN][session] = res if res.get("success") else {"text": None}
        if res.get("success") and res.get("text"):
            pattern_slot.markdown(_pattern_html(res["text"], res.get("kind"), mistakes), unsafe_allow_html=True)
        else:
            pattern_slot.empty()
