"""
Reflection Learning (Learning Path -> Reflection Learning): guided reflection.

Instead of seven blank text boxes, the learner:
  1. picks the unit they are reflecting on (the unit of the material they
     read last is suggested),
  2. goes through three short steps - Before / Take-away / Next - tapping
     options (st.pills; single or multi as the config says). Every option
     list ends with "Other..." which opens a free-text box,
  3. rates, at the end of the Before step, how sure they are that they can
     do each SKKNI element of the unit at work (1-5, self-efficacy; the
     previous rating is marked),
  4. sees their plan build up in the "My plan, so far" panel, with their
     confidence over time next to the unit's measured level and where the
     confidence does not match their Notes self-tests or Practice
     (GET /api/reflection/efficacy), and
  5. gets a follow-up next time: "you planned X, how did it go?".

The questions, options and units come from the backend config
(backend/data/reflection_questions.json). Each reflection is one entry in
user_reflections (one row per question, see reflection_service.py); it is
saved whenever the learner presses Continue / Save, so nothing is lost if
they leave halfway.

Answers live in st.session_state.refl_draft ({widget key: value}). Streamlit
forgets the value of a widget that isn't drawn (the steps not on screen), so
each widget is re-seeded from the draft when it comes back, and the draft is
updated from the widget right after it's drawn.
"""

from datetime import datetime
from html import escape

import streamlit as st

from utils.materials_api import get_all_materials, material_source_id
from utils.practice_api import get_read_material_ids
from utils.notebook_api import get_note_cues
from utils.learning_cycle import render_learning_cycle
from utils.reflection_api import (
    get_reflection_questions, list_reflections, save_reflection, set_reflection_followup, get_efficacy,
)

W = "rw_"                  # prefix of every reflection widget key
UNIT_KEY = W + "_unit"
PLAN_KEY = "reflect_immediate_application"
WHEN_KEY = "reflect_apply_when"
NEXT_KEY = "reflect_next_learning_action"
MOTIVATION_KEY = "reflect_motivation_rating"
EFFICACY_KEY = "self_efficacy"

CHECK_SVG = ('<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
             'stroke-width="2.6" aria-hidden="true"><path d="m5 12 4.5 4.5L19 7"/></svg>')


# ============================================================================
# helpers
# ============================================================================

def _draft() -> dict:
    return st.session_state.setdefault("refl_draft", {})


def _wk(key):
    """The widget's real key: the draft key plus a form version. Starting a new
    reflection or opening another one bumps the version, so every widget is
    new - the browser can't bring back the old selection."""
    return f"{key}__v{st.session_state.get('refl_ver', 0)}"


def _seed(key):
    """Give a widget back its value from the draft before it's drawn."""
    wk = _wk(key)
    if wk not in st.session_state and key in _draft():
        st.session_state[wk] = _draft()[key]


def _remember(key):
    _draft()[key] = st.session_state.get(_wk(key))


def _note_cues(unit_code) -> dict:
    """This unit's Cornell-sheet cues and the ones self-tested "not yet"
    (Notes page), fetched once per page visit."""
    data = st.session_state.get("refl_note_cues")
    if data is None:
        result = get_note_cues()
        data = result.get("units", {}) if result.get("success") else {}
        st.session_state.refl_note_cues = data
    return data.get(unit_code or "", {"cues": [], "not_yet": []})


def _questions(cfg):
    return [q for step in cfg.get("steps", []) for q in step.get("questions", [])]


def _efficacy_key(n) -> str:
    return f"{W}{EFFICACY_KEY}__e{n}"


def _unit_elements(cfg, unit_code) -> list:
    return next((u.get("elements") or [] for u in cfg.get("units", []) if u["code"] == unit_code), [])


def _ratings_of(ans) -> dict:
    """{element number (str): rating} from a draft answer ({"ratings"}) or a saved one ({"selected"})."""
    if not ans:
        return {}
    if ans.get("ratings"):
        return {str(k): int(v) for k, v in ans["ratings"].items() if v}
    return {str(x["element"]): int(x["rating"]) for x in ans.get("selected") or []
            if isinstance(x, dict) and "element" in x and "rating" in x}


def _last_ratings(unit_code) -> dict:
    """The ratings of the newest saved reflection on this unit other than the one being written."""
    current = st.session_state.get("refl_entry_id")
    for e in (st.session_state.get("refl_entries") or {}).get("entries", []):
        if e.get("unit_code") == unit_code and e["entry_id"] != current:
            ratings = _ratings_of((e.get("answers") or {}).get(EFFICACY_KEY))
            if ratings:
                return ratings
    return {}


def _efficacy(unit_code) -> dict:
    """GET /api/reflection/efficacy for the unit, once per unit until the next save."""
    cache = st.session_state.setdefault("refl_eff", {})
    if unit_code not in cache:
        cache[unit_code] = get_efficacy(unit_code)
    return cache[unit_code]


def _date(iso, fmt="%d %b %Y"):
    try:
        return datetime.fromisoformat(iso).strftime(fmt).lstrip("0")
    except (TypeError, ValueError):
        return "-"


def _suggested_unit(units):
    """Unit of the material the learner opened most recently, if any."""
    try:
        read = get_read_material_ids()
        if not read:
            return None
        by_id = {material_source_id(m): m.get("unit_code") for m in get_all_materials().get("materials", [])}
        latest = max(read.items(), key=lambda kv: kv[1] or "")[0]
        code = by_id.get(latest)
        return code if code in units else None
    except Exception:
        return None


def _clear_form():
    for key in [k for k in st.session_state.keys() if isinstance(k, str) and k.startswith(W)]:
        del st.session_state[key]
    st.session_state.refl_draft = {}
    st.session_state.refl_ver = st.session_state.get("refl_ver", 0) + 1
    st.session_state.refl_entry_id = None
    st.session_state.refl_editing = None
    st.session_state.refl_step = 0


def _load_entry(entry, cfg):
    """Put a saved reflection back into the widgets (Edit)."""
    _clear_form()
    other_label = cfg.get("other_label", "Other…")
    st.session_state.refl_entry_id = entry["entry_id"]
    st.session_state.refl_editing = entry["entry_id"]
    draft = _draft()
    units_by_code = {u["code"]: u for u in cfg.get("units", [])}
    if entry.get("unit_code"):
        draft[UNIT_KEY] = entry["unit_code"]
    for q in _questions(cfg):
        ans = entry.get("answers", {}).get(q["key"])
        if not ans:
            continue
        key = W + q["key"]
        if q["type"] == "rating":
            draft[key] = ans.get("number")
            continue
        if q["type"] == "efficacy":
            for n, rating in _ratings_of(ans).items():
                draft[_efficacy_key(n)] = rating
            continue
        selected = list(ans.get("selected") or [])
        if q.get("options_from_unit"):
            known = set(units_by_code.get(entry.get("unit_code"), {}).get("known", []))
            draft[key + "__notes"] = [v for v in selected if v not in known]
            selected = [v for v in selected if v in known]
        if ans.get("other") and q.get("other"):
            selected.append(other_label)
            draft[key + "__other"] = ans["other"]
        draft[key] = selected if q["type"] == "multi" else (selected[0] if selected else None)


def _collect(cfg):
    """{question_key: {"selected", "other", "number"}} from the widgets."""
    other_label = cfg.get("other_label", "Other…")
    answers = {}
    for q in _questions(cfg):
        key = W + q["key"]
        value = _draft().get(key)
        if q["type"] == "rating":
            answers[q["key"]] = {"number": value}
            continue
        if q["type"] == "efficacy":
            ratings = {}
            for e in _unit_elements(cfg, _draft().get(UNIT_KEY)):
                rating = _draft().get(_efficacy_key(e["nomor"]))
                if rating:
                    ratings[str(e["nomor"])] = int(rating)
            answers[q["key"]] = {"ratings": ratings}
            continue
        selected = list(value or []) if q["type"] == "multi" else ([value] if value else [])
        if q.get("options_from_unit"):
            selected += [v for v in (_draft().get(key + "__notes") or []) if v not in selected]
        other = ""
        if other_label in selected:
            selected.remove(other_label)
            other = (_draft().get(key + "__other") or "").strip()
        answers[q["key"]] = {"selected": selected, "other": other}
    return answers


def _is_answered(q, ans):
    if not ans:
        return False
    if q["type"] == "rating":
        return ans.get("number") is not None
    if q["type"] == "efficacy":
        return bool(_ratings_of(ans))
    return bool(ans.get("selected") or ans.get("other"))


def _answer_text(q, ans):
    """Readable answer for the plan panel / history."""
    if not _is_answered(q, ans):
        return None
    if q["type"] == "rating":
        labels = q.get("labels") or []
        n = int(ans["number"])
        return f"{n} / {q.get('max', 5)}" + (f" · {labels[n - 1]}" if 0 < n <= len(labels) else "")
    if q["type"] == "efficacy":
        ratings = _ratings_of(ans)
        avg = sum(ratings.values()) / len(ratings)
        return f"{avg:.1f} of 5 on average, {len(ratings)} element{'s' if len(ratings) != 1 else ''} rated"
    parts = list(ans.get("selected") or [])
    if ans.get("other"):
        parts.append(ans["other"])
    return ", ".join(parts)


def _save(cfg) -> bool:
    """Save the current form as this reflection (creates it on first save)."""
    unit = _draft().get(UNIT_KEY)
    answers = _collect(cfg)
    if not st.session_state.get("refl_entry_id") and not any(
            _is_answered(q, answers.get(q["key"])) for q in _questions(cfg)):
        return True  # nothing to save yet
    result = save_reflection(st.session_state.get("refl_entry_id"), unit, answers)
    if result.get("success"):
        st.session_state.refl_entry_id = result.get("entry_id")
        st.session_state.refl_entries = None  # reload the list
        st.session_state.refl_eff = {}  # and the confidence panel
        return True
    st.session_state.refl_flash = ("error", result.get("error", "Could not save your reflection."))
    return False


# ============================================================================
# pieces
# ============================================================================

def _render_question(q, cfg, unit_info):
    key = W + q["key"]
    other_label = cfg.get("other_label", "Other…")
    with st.container(key=f"gm_refl_q_{q['key']}"):
        head = ""
        if q.get("kicker"):
            head += f'<div class="gm-refl-kicker">{escape(q["kicker"])}</div>'
        cls = "gm-refl-qtext small" if not q.get("kicker") else "gm-refl-qtext"
        head += f'<div class="{cls}">{escape(q["text"])}'
        if q["type"] == "multi":
            head += ' <span class="gm-refl-pickany">Pick any</span>'
        head += "</div>"
        st.markdown(head, unsafe_allow_html=True)

        if q["type"] == "efficacy":
            _render_efficacy(q, unit_info)
            return

        if q["type"] == "rating":
            labels = q.get("labels") or []
            lo, hi = int(q.get("min", 1)), int(q.get("max", 5))
            _seed(key)
            st.pills(q["text"], list(range(lo, hi + 1)), selection_mode="single", key=_wk(key),
                     format_func=lambda n: f"{n} · {labels[n - lo]}" if n - lo < len(labels) else str(n),
                     label_visibility="collapsed")
            _remember(key)
            return

        notes = _note_cues((unit_info or {}).get("code"))
        if q.get("options_from_unit") and notes["cues"]:
            notes_key = key + "__notes"
            with st.container(key="gm_refl_fromnotes"):
                st.markdown(f'<div class="gm-refl-fromnotes-h">From your {escape(unit_info["short"])} notes · '
                            'cues you wrote</div>', unsafe_allow_html=True)
                _seed(notes_key)
                current = st.session_state.get(_wk(notes_key))
                if current:
                    st.session_state[_wk(notes_key)] = [v for v in current if v in notes["cues"]]
                st.pills("From your notes", notes["cues"], selection_mode="multi", key=_wk(notes_key),
                         label_visibility="collapsed")
                _remember(notes_key)
            st.markdown('<div class="gm-refl-qtext small">Or from the unit topics</div>', unsafe_allow_html=True)

        if q["key"] == "reflect_challenges_expected" and notes["not_yet"]:
            unsure = "Not sure I understood it"

            def _add_unsure():
                chosen_now = list(st.session_state.get(_wk(key)) or _draft().get(key) or [])
                if unsure not in chosen_now:
                    chosen_now.append(unsure)
                st.session_state[_wk(key)] = chosen_now
                _draft()[key] = chosen_now

            already = unsure in (st.session_state.get(_wk(key)) or _draft().get(key) or [])
            names = ", ".join(notes["not_yet"][:3]) + ("…" if len(notes["not_yet"]) > 3 else "")
            with st.container(key="gm_refl_notyet"):
                c1, c2 = st.columns([3, 1.3], vertical_alignment="center")
                with c1:
                    st.markdown(f'<div class="gm-refl-notyet"><b>From your self-test:</b> {len(notes["not_yet"])} '
                                f'cue(s) on your {escape(unit_info["short"])} sheet are still "Not yet": '
                                f'<i>{escape(names)}</i>.</div>', unsafe_allow_html=True)
                with c2:
                    st.button("Added as a challenge ✓" if already else "Add as a challenge",
                              key="gm_refl_add_unsure", on_click=_add_unsure, disabled=already,
                              use_container_width=True)

        options = list((unit_info or {}).get("known", [])) if q.get("options_from_unit") else list(q.get("options", []))
        if q.get("other"):
            options.append(other_label)
        _seed(key)
        # an option that is no longer offered (e.g. the unit changed) can't stay selected
        current = st.session_state.get(_wk(key))
        if q["type"] == "multi" and current:
            st.session_state[_wk(key)] = [v for v in current if v in options]
        elif q["type"] == "single" and current not in options:
            st.session_state.pop(_wk(key), None)

        value = st.pills(q["text"], options, selection_mode="multi" if q["type"] == "multi" else "single",
                         key=_wk(key), label_visibility="collapsed")
        _remember(key)
        chosen = value if isinstance(value, list) else ([value] if value else [])

        if other_label in chosen:
            _seed(key + "__other")
            st.text_input("Other (your own words)", key=_wk(key + "__other"),
                          placeholder=q.get("other_placeholder", "Type your own answer"))
            # no max_chars: its focus-only counter vanishes on blur, shifting the
            # page so the next click (Continue/Back) misses. The backend caps it at 500.
            _remember(key + "__other")
        hint = q.get("hint_if")
        if hint and hint.get("option") in chosen:
            st.markdown(f'<div class="gm-refl-hint">{escape(hint["text"])}</div>', unsafe_allow_html=True)


def _render_efficacy(q, unit_info):
    """One 1-5 rating per SKKNI element of the unit; the previous rating is marked "last"."""
    elements = (unit_info or {}).get("elements") or []
    if not elements:
        st.markdown('<div class="gm-refl-qtext small">Pick the unit you are reflecting on to rate its elements.</div>',
                    unsafe_allow_html=True)
        return
    labels = q.get("labels") or []
    lo, hi = int(q.get("min", 1)), int(q.get("max", 5))
    last = _last_ratings(unit_info["code"])
    st.markdown('<div class="gm-refl-eff-sub">One answer per SKKNI element of this unit'
                + (' · <span class="ln">dashed</span> = your answer last time' if last else "") + '</div>',
                unsafe_allow_html=True)
    for e in elements:
        n = e["nomor"]
        key = _efficacy_key(n)
        prev = last.get(str(n))
        with st.container(key=f"gm_refl_eff_{n}_l{prev or 0}"):
            st.markdown(f'<div class="gm-refl-eff-el"><span class="n">E{n}</span><span class="t" lang="id">'
                        f'{escape(e.get("statement") or e.get("text") or "")}</span>'
                        + (f'<span class="last">last {prev}</span>' if prev else "") + '</div>', unsafe_allow_html=True)
            _seed(key)
            st.pills(f"E{n}: {e.get('statement') or ''}", list(range(lo, hi + 1)), selection_mode="single",
                     key=_wk(key), format_func=str, label_visibility="collapsed")
            _remember(key)
    legend = "".join(f"<span><b>{lo + i}</b> {escape(t)}</span>" for i, t in enumerate(labels))
    st.markdown(f'<div class="gm-refl-eff-legend">{legend}</div>', unsafe_allow_html=True)


def _render_confidence(cfg, unit_info):
    """Confidence in the unit over time (saved reflections, plus this one) against its measured level,
    and where the confidence does not match what the learner has shown."""
    data = _efficacy(unit_info["code"])
    if not data.get("success"):
        return
    current = st.session_state.get("refl_entry_id")
    points = [{"label": _date(p["date"], "%d %b"), "avg": p["avg"], "level": (p.get("level") or {}).get("level")}
              for p in data.get("points") or [] if p["entry_id"] != current]
    draft = _ratings_of((_collect(cfg).get(EFFICACY_KEY)))
    if draft:
        points.append({"label": "now", "avg": round(sum(draft.values()) / len(draft), 1),
                       "level": (data.get("current_level") or {}).get("level"), "now": True})
    points = points[-6:]
    n_el = len(unit_info.get("elements") or [])
    short = unit_info["short"]
    if not points:
        body = (f'<div class="gm-refl-conf-empty">Rate the {n_el} elements in the Before step to start your '
                'confidence line for this unit.</div>')
    else:
        width, x0, x1 = 360, 60, 330
        xs = [x0 + (x1 - x0) * i / (len(points) - 1) for i in range(len(points))] if len(points) > 1 else [(x0 + x1) / 2]
        ys = [140 - (p["avg"] - 1) * 30 for p in points]
        grid = "".join(f'<line x1="40" y1="{y}" x2="350" y2="{y}" class="{"base" if y == 140 else ""}"></line>'
                       for y in (20, 50, 80, 110, 140))
        ticks = "".join(f'<text x="30" y="{y + 4}" text-anchor="end">{v}</text>' for v, y in ((5, 20), (3, 80), (1, 140)))
        line = (f'<polyline points="{" ".join(f"{x:.0f},{y:.0f}" for x, y in zip(xs, ys))}"></polyline>'
                if len(points) > 1 else "")
        dots = "".join(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{6 if p.get("now") else 5}" class="{"now" if p.get("now") else ""}"></circle>'
                       for x, y, p in zip(xs, ys, points))
        labels = "".join(f'<text x="{x:.0f}" y="162" text-anchor="middle" class="d">{escape(p["label"])}</text>'
                         for x, p in zip(xs, points))
        first, latest = points[0], points[-1]
        aria = (f"Confidence from {first['avg']} to {latest['avg']} out of 5 over {len(points)} reflections"
                if len(points) > 1 else f"Confidence {latest['avg']} out of 5")
        cols = f"96px repeat({len(points)}, minmax(0, 1fr))"
        avg_row = "".join(f'<span class="{"now" if p.get("now") else ""}">{p["avg"]:.1f}</span>' for p in points)
        lvl_row = "".join(f'<span><b>{escape(p["level"] or "–")}</b></span>' for p in points)
        body = (f'<svg viewBox="0 0 {width} 170" role="img" aria-label="{escape(aria)}">{grid}{ticks}{line}{dots}{labels}</svg>'
                f'<div class="gm-refl-conf-tab" style="grid-template-columns:{cols}"><span class="k c">Confidence</span>{avg_row}'
                f'<span class="k l">Measured level</span>{lvl_row}</div>'
                f'<div class="gm-refl-conf-s">Measured level: from the Test, then from Practice. Target '
                f'{escape(data.get("target") or "C4")}.</div>')
    st.markdown(f'<section class="gm-refl-conf"><div class="h"><h3>My confidence in {escape(short)} over time</h3>'
                f'<span>average of {n_el} elements</span></div>{body}</section>', unsafe_allow_html=True)

    notes = data.get("calibration") or []
    if notes:
        kinds = {"over": "feels sure, not yet shown", "under": "better than you think", "match": "on track"}
        items = "".join(
            f'<div class="c {escape(c["kind"])}"><b>{escape(c["title"])}'
            + (f' · {kinds[c["kind"]]}' if c["kind"] in kinds else "") + f'.</b> {escape(c["text"])}</div>'
            for c in notes)
        st.markdown(f'<section class="gm-refl-cal"><h3>Does my confidence match what I can show?</h3>'
                    '<div class="s">Compared with your Notes self-tests on cues tagged with each element, and your '
                    f'Practice mistakes. From your last saved rating.</div><div class="list">{items}</div></section>',
                    unsafe_allow_html=True)


def _render_plan_panel(cfg, unit_info):
    answers = _collect(cfg)
    questions = _questions(cfg)
    answered = sum(1 for q in questions if _is_answered(q, answers.get(q["key"])))
    pct = round(100 * answered / max(len(questions), 1))

    rows = [("Reflecting on", f'{unit_info["code"]} · {unit_info["name"]}' if unit_info else None)]
    for q in questions:
        if q["key"] == WHEN_KEY:
            continue
        text = _answer_text(q, answers.get(q["key"]))
        if q["key"] == PLAN_KEY and text:
            when = _answer_text({"type": "single"}, answers.get(WHEN_KEY))
            text += f" ({when.lower()})" if when else ""
        rows.append((q.get("summary") or q["text"], text))

    items = "".join(
        f'<div class="gm-refl-plan-row"><div class="k">{escape(k)}</div>'
        + (f'<div class="v">{escape(v)}</div>' if v else '<div class="v empty">Not answered yet</div>')
        + "</div>"
        for k, v in rows)
    st.markdown(
        f"""<div class="gm-refl-plan">
<div class="gm-refl-plan-k">My plan, so far</div>
<div class="gm-refl-plan-sub">Builds itself from what you tap.</div>
<div class="gm-refl-plan-prog"><span>{answered} of {len(questions)} answered</span><span>{pct}%</span></div>
<div class="gm-refl-plan-bar"><i style="width:{pct}%"></i></div>
{items}
</div>""",
        unsafe_allow_html=True,
    )


def _render_followup(entries, cfg, units):
    """'Last time you planned X - how did it go?' for the newest open plan."""
    current = st.session_state.get("refl_entry_id")
    pending = next((e for e in entries
                    if e["entry_id"] != current and not e.get("followup_status")
                    and _is_answered({"type": "multi"}, e["answers"].get(PLAN_KEY))), None)
    if not pending:
        return
    plan = _answer_text({"type": "multi"}, pending["answers"][PLAN_KEY])
    when = _answer_text({"type": "single"}, pending["answers"].get(WHEN_KEY))
    unit = units.get(pending.get("unit_code"))
    unit_line = f'{pending["unit_code"]} · {unit["name"]}' if unit else "Earlier reflection"
    with st.container(key="gm_refl_followup"):
        st.markdown(
            f'<div class="gm-refl-fu-k">Before you start · {_date(pending["created_at"], "%d %b")} plan</div>'
            f'<div class="gm-refl-fu-t">You planned to <mark>{escape(plan.lower())}</mark>'
            f'{" (" + escape(when.lower()) + ")" if when else ""}. How did it go?</div>'
            f'<div class="gm-refl-fu-u">{escape(unit_line)}</div>',
            unsafe_allow_html=True)
        options = cfg.get("followup_options", {})
        ordered = [(s, options[s]) for s in ("done", "partly", "notyet") if s in options]  # the API sorts keys
        cols = st.columns([1, 1, 1, 2.2], gap="small")
        for col, (status, label) in zip(cols, ordered):
            with col:
                if st.button(label, key=f"gm_refl_fu_{status}", use_container_width=True):
                    result = set_reflection_followup(pending["entry_id"], status)
                    st.session_state.refl_entries = None
                    st.session_state.refl_flash = (
                        ("ok", "Thanks - noted.") if result.get("success")
                        else ("error", result.get("error", "Could not save that.")))
                    st.rerun(scope="fragment")


def _render_stepper(cfg):
    step = st.session_state.refl_step
    cols = st.columns(len(cfg["steps"]), gap="small")
    for i, (col, s) in enumerate(zip(cols, cfg["steps"])):
        with col:
            mark = "✓" if step > i else str(i + 1)
            if st.button(f"{mark}  {s['label']}", key=f"gm_refl_step_{i}", help=s["sub"],
                         type="primary" if step == i else "secondary", use_container_width=True):
                if _save(cfg):
                    st.session_state.refl_step = i
                st.rerun(scope="fragment")


def _render_done(cfg, entries):
    answers = _collect(cfg)
    next_q = next(q for q in _questions(cfg) if q["key"] == NEXT_KEY)
    chosen = (answers.get(NEXT_KEY) or {}).get("selected") or []
    target = next(((c, next_q.get("pages", {})[c]) for c in chosen if c in next_q.get("pages", {})), None)
    count = sum(1 for e in entries if e.get("unit_code") and e.get("unit_code") == _draft().get(UNIT_KEY))
    nth = {1: "1st", 2: "2nd", 3: "3rd"}.get(count, f"{count}th")
    lead = f"Your {nth} reflection on this unit. " if count else ""
    with st.container(key="gm_refl_done"):
        st.markdown(
            f'<div class="gm-refl-done-h"><span class="ic">{CHECK_SVG.format(s=22)}</span><div>'
            f'<div class="t">Reflection saved</div>'
            f'<div class="s">{lead}Next time, we\'ll start by asking how your plan went.</div>'
            f'</div></div>', unsafe_allow_html=True)
        c1, c2, c3 = st.columns([1.3, 1, 1], gap="small")
        with c1:
            if target and st.button(f"Go to: {target[0]}", key="gm_refl_go", type="primary", use_container_width=True):
                st.session_state.current_page = target[1]
                if target[1] == "notes":
                    st.session_state.nb_unit_next = _draft().get(UNIT_KEY)
                    st.session_state.nb_mode_next = "selftest"
                    st.session_state.nb_revealed, st.session_state.nb_hints, st.session_state.nb_marks = set(), set(), {}
                _clear_form()
                st.rerun(scope="app")
        with c2:
            if st.button("Edit answers", key="gm_refl_edit_again", use_container_width=True):
                st.session_state.refl_step = 0
                st.rerun(scope="fragment")
        with c3:
            if st.button("New reflection", key="gm_refl_new_after", use_container_width=True):
                _clear_form()
                st.rerun(scope="fragment")


def _render_form(cfg, entries):
    units = {u["code"]: u for u in cfg.get("units", [])}
    hint = st.session_state.pop("refl_unit_hint", None)
    if hint in units and not st.session_state.get("refl_entry_id"):
        _draft()[UNIT_KEY] = hint
        st.session_state.pop(_wk(UNIT_KEY), None)
    if UNIT_KEY not in _draft() and not st.session_state.get("refl_entry_id"):
        st.session_state.refl_suggested = _suggested_unit(units)
        _draft()[UNIT_KEY] = st.session_state.refl_suggested

    # Banner only when an older reflection was opened with Edit, not for the
    # new one being saved step by step.
    current = next((e for e in entries if e["entry_id"] == st.session_state.get("refl_editing")), None)
    if current and st.session_state.refl_step < len(cfg["steps"]):
        c1, c2 = st.columns([3, 1], vertical_alignment="center")
        with c1:
            st.markdown(f'<div class="gm-refl-editing">Editing your reflection from <b>{_date(current["created_at"])}</b>. '
                        f'Changes are saved to it.</div>', unsafe_allow_html=True)
        with c2:
            if st.button("Start a new one", key="gm_refl_new_top", use_container_width=True):
                _clear_form()
                st.rerun(scope="fragment")
    elif st.session_state.refl_step == 0:
        _render_followup(entries, cfg, units)

    # -- which unit ------------------------------------------------------
    with st.container(key="gm_refl_unit"):
        tag = ""
        if st.session_state.get("refl_suggested") and _draft().get(UNIT_KEY) == st.session_state.refl_suggested:
            tag = '<span class="gm-refl-tag">Suggested from your recent reading</span>'
        st.markdown(f'<div class="gm-refl-unit-h">I\'m reflecting on {tag}</div>', unsafe_allow_html=True)
        _seed(UNIT_KEY)
        st.pills("Unit", list(units), selection_mode="single", key=_wk(UNIT_KEY),
                 format_func=lambda c: f"{units[c]['short']} · {units[c]['name']}", label_visibility="collapsed")
        _remember(UNIT_KEY)
    unit_info = units.get(_draft().get(UNIT_KEY))

    left, right = st.columns([2.15, 1], gap="medium")
    with left:
        step = st.session_state.refl_step
        if step >= len(cfg["steps"]):
            _render_done(cfg, entries)
        else:
            _render_stepper(cfg)
            with st.container(key="gm_refl_card"):
                for i, q in enumerate(cfg["steps"][step]["questions"]):
                    if i and not q.get("inline") and q.get("kicker"):
                        st.markdown('<div class="gm-refl-sep"></div>', unsafe_allow_html=True)
                    _render_question(q, cfg, unit_info)

            last = step == len(cfg["steps"]) - 1
            b1, b2, _, b3 = st.columns([1, 1.2, 0.6, 1.6], gap="small")
            with b1:
                if step > 0 and st.button("← Back", key="gm_refl_back", use_container_width=True):
                    if _save(cfg):
                        st.session_state.refl_step = step - 1
                    st.rerun(scope="fragment")
            with b2:
                if st.button("Skip this step", key="gm_refl_skip", use_container_width=True):
                    if _save(cfg):
                        st.session_state.refl_step = step + 1
                    st.rerun(scope="fragment")
            with b3:
                if st.button("Save reflection" if last else "Continue →", key="gm_refl_next",
                             type="primary", use_container_width=True):
                    if not unit_info:
                        st.session_state.refl_flash = ("error", "Pick the unit you're reflecting on first.")
                    elif _save(cfg):
                        st.session_state.refl_step = step + 1
                    st.rerun(scope="fragment")
            st.markdown('<div class="gm-refl-savenote">Your answers are saved each time you press Continue.</div>',
                        unsafe_allow_html=True)
    with right:
        _render_plan_panel(cfg, unit_info)
        if unit_info and any(q["type"] == "efficacy" for q in _questions(cfg)):
            _render_confidence(cfg, unit_info)


def _render_history(cfg, entries):
    units = {u["code"]: u for u in cfg.get("units", [])}
    questions = {q["key"]: q for q in _questions(cfg)}
    statuses = cfg.get("followup_options", {})
    if not entries:
        st.info("No reflections yet. Your saved reflections will appear here.")
        return

    left, right = st.columns([2.15, 1], gap="medium")
    with left:
        for e in entries:
            a = e.get("answers", {})
            unit = units.get(e.get("unit_code"))
            plan = _answer_text(questions[PLAN_KEY], a.get(PLAN_KEY))
            when = _answer_text(questions[WHEN_KEY], a.get(WHEN_KEY))
            status = e.get("followup_status")
            if status:
                pill = f'<span class="gm-refl-st {status}">{escape(statuses.get(status, status))}</span>'
            elif plan:
                pill = '<span class="gm-refl-st open">Check-in pending</span>'
            else:
                pill = ""
            facts = "".join(
                f'<div><div class="k">{escape(label)}</div><div class="v">{escape(val)}</div></div>'
                for label, val in (
                    ("Watch out for", _answer_text(questions["reflect_challenges_expected"], a.get("reflect_challenges_expected"))),
                    ("Next step", _answer_text(questions[NEXT_KEY], a.get(NEXT_KEY))),
                    ("Motivation", _answer_text(questions[MOTIVATION_KEY], a.get(MOTIVATION_KEY))),
                    ("Confidence", _answer_text(questions[EFFICACY_KEY], a.get(EFFICACY_KEY))
                     if EFFICACY_KEY in questions else None),
                ) if val)
            plan_html = (f'This week I will <b>{escape(plan.lower())}</b>'
                         f'{" (" + escape(when.lower()) + ")" if when else ""}.' if plan
                         else '<span class="muted">No plan written in this reflection.</span>')
            with st.container(key=f"gm_refl_h_{e['entry_id']}"):
                st.markdown(
                    f'<div class="gm-refl-h-top"><div class="l"><b>{_date(e["created_at"])}</b>'
                    + (f'<code>{escape(e["unit_code"])}</code><span>{escape(unit["name"])}</span>' if unit
                       else '<span>No unit (older reflection)</span>')
                    + f'</div>{pill}</div><div class="gm-refl-h-plan">{plan_html}</div>'
                    + (f'<div class="gm-refl-h-facts">{facts}</div>' if facts else ""),
                    unsafe_allow_html=True)
                if st.button("Edit", key=f"gm_refl_h_edit_{e['entry_id']}"):
                    _load_entry(e, cfg)
                    st.session_state.refl_view_next = "form"
                    st.rerun(scope="fragment")

    with right:
        rated = [e for e in reversed(entries) if (e["answers"].get(MOTIVATION_KEY) or {}).get("number")][-8:]
        if rated:
            bars = "".join(
                f'<div class="b"><span>{n}</span><i class="{"hi" if n >= 4 else ""}" style="height:{round(n / 5 * 96)}px"></i>'
                f'<em>{_date(e["created_at"], "%d %b")}</em></div>'
                for e in rated for n in [int(e["answers"][MOTIVATION_KEY]["number"])])
            st.markdown(f'<div class="gm-refl-trend"><div class="k">Motivation over time</div>'
                        f'<div class="s">Out of 5, per reflection</div><div class="bars">{bars}</div></div>',
                        unsafe_allow_html=True)
        checked = [e for e in entries if e.get("followup_status")]
        if checked:
            followed = sum(1 for e in checked if e["followup_status"] in ("done", "partly"))
            st.markdown(
                f'<div class="gm-refl-follow"><div class="k">Plans followed through</div>'
                f'<div class="n">{followed} of {len(checked)}</div>'
                f'<div class="s">checked plans done or partly done</div></div>', unsafe_allow_html=True)


# ============================================================================
# page
# ============================================================================

def render_reflection_learning():
    st.session_state.refl_entries = None  # fresh list whenever the page is opened
    st.session_state.refl_note_cues = None  # and fresh cues from the Notes page
    st.session_state.refl_eff = {}  # and fresh evidence for the confidence panel
    _reflection_fragment()


@st.fragment
def _reflection_fragment():
    st.session_state.setdefault("refl_step", 0)
    st.session_state.setdefault("refl_entry_id", None)
    # The view switch is a widget; other code asks for a view via refl_view_next,
    # applied here before the widget is drawn.
    if st.session_state.get("refl_unit_hint"):  # opened from the Notes page: show the form
        st.session_state.refl_view_next = "form"
    if "refl_view_next" in st.session_state:
        st.session_state.gm_refl_view_switch = st.session_state.pop("refl_view_next")
    st.session_state.setdefault("gm_refl_view_switch", "form")

    # The question config is static: fetch it once per session (fewer calls per click).
    cfg = st.session_state.get("refl_cfg_v2")  # v2: with the self-efficacy question and unit elements
    if not cfg:
        cfg = get_reflection_questions()
        if cfg.get("success"):
            st.session_state.refl_cfg_v2 = cfg
    if not cfg.get("success"):
        st.error(f"Failed to load reflection questions: {cfg.get('error', 'Unknown error')}")
        return
    listed = st.session_state.get("refl_entries")
    if not listed or not listed.get("success"):
        listed = list_reflections()
        st.session_state.refl_entries = listed
    entries = listed.get("entries", []) if listed.get("success") else []

    st.markdown('<div class="gm-refl-page"></div>', unsafe_allow_html=True)
    render_learning_cycle("reflection_learning")
    top_l, top_r = st.columns([2.3, 1.7], vertical_alignment="center")
    with top_l:
        st.markdown('<div class="gm-refl-intro">About 2 minutes. Tap what fits you; '
                    'choose <b>Other…</b> to write your own words.</div>', unsafe_allow_html=True)
    with top_r:
        view = st.segmented_control(
            "View", ["form", "history"], key="gm_refl_view_switch", label_visibility="collapsed",
            format_func=lambda v: "New reflection" if v == "form" else f"My reflections ({len(entries)})") or "form"

    flash = st.session_state.pop("refl_flash", None)
    if flash:
        (st.success if flash[0] == "ok" else st.error)(flash[1])
    if not listed.get("success"):
        st.warning(f"Couldn't load your earlier reflections: {listed.get('error', 'unknown error')}")

    if view == "history":
        _render_history(cfg, entries)
    else:
        _render_form(cfg, entries)
