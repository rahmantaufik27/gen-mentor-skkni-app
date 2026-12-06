"""
Notes (Learning Path -> Notes): a Cornell notebook, one sheet per unit.

  - Rows: cue (a question, left) + note in the learner's own words (right),
    each tagged with where it came from (slides, practice question, chatbot,
    own note).
  - Summary at the bottom of each sheet (with an AI first draft).
  - Self-test mode: notes hidden, the learner recalls, reveals, and marks
    "I knew it" / "Not yet" (kept per row; Reflection reuses the "Not yet"s).
  - Explain this / Get a hint: an AI explanation per row. Rows from a
    practice question only ever get hints (the backend checks the reply
    against the answer key).
  - Inbox: everything bookmarked with the Save-to-Notes buttons in
    Materials, Practice and the chatbot lands here; giving it a cue
    ("File to sheet") turns it into a row.
  - Linked to Reflection: the 5R "Reflect" cell shows this unit's plan, the
    Review card asks how that plan went.
  - Modified Cornell header (from the dissertation's CNT template): the
    learner's role and level, the unit's official SKKNI goal with its
    elements and KUK (which elements already have a cue), "why it matters to
    me" (the learner's own answers, shared with Reflection), starter cues
    that tie the unit to their job, an element tag on each row, and the
    unit's reflection & action plan under the summary.

Backed by /api/notebook/* (utils/notebook_api.py). The page body is an
st.fragment, so clicks inside it don't rerun the whole learner hub.
"""

from datetime import datetime
from html import escape

import re

import streamlit as st

from utils.notebook_api import (
    get_notebook, add_card, update_card, delete_card, mark_card, explain_card,
    file_inbox_item, remove_inbox_item, save_summary, save_why, draft_summary, suggest_cues, invalidate_inbox_count,
)
from utils.reflection_api import list_reflections, set_reflection_followup
from utils.learning_cycle import render_learning_cycle

PLAN_KEY = "reflect_immediate_application"
WHEN_KEY = "reflect_apply_when"
NORMAL_MODES = {"a": "Explain simpler", "b": "Show an example", "c": "How it is used at work"}
GUARDED_MODES = {"a": "Hint", "b": "Similar example", "c": "Guiding questions"}
SOURCE_STYLE = {"material": "material", "question": "question", "chat": "chat", "discussion": "chat", "mine": "mine"}
FOLLOWUP = (("done", "Done it"), ("partly", "Partly"), ("notyet", "Not yet"))
# the CNT template's default cues: they tie the unit to what the learner knows and to their job
STARTERS = (
    "Apa yang sudah saya ketahui tentang unit ini?",
    "Bagaimana saya akan menerapkannya di pekerjaan saya?",
    "Mengapa ini penting untuk peran saya?",
)
AUTO = "auto"  # element select: let the app suggest one from the cue and note
_STOP = set("""yang untuk dengan dalam adalah dapat pada atau dari akan agar harus tidak juga lebih sesuai secara
karena setiap seperti sebagai bisa sudah belum kepada oleh saat tersebut sangat ini itu dan apa apakah bagaimana
mengapa kapan mana berikut telah the and for with that this what how why when which program membuat menggunakan
dibuat digunakan ditentukan saya kita""".split())

ICONS = {
    "material": '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5"/></svg>',
    "question": '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6v.6M12 17v.5"/></svg>',
    "chat": '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M4 5h16v11H9l-5 4z"/></svg>',
    "mine": '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16v4Z"/></svg>',
}


# ============================================================================
# data
# ============================================================================

def _data() -> dict:
    data = st.session_state.get("nb_data")
    if not data or not data.get("success"):
        data = get_notebook()
        st.session_state.nb_data = data
    return data


def _refresh():
    st.session_state.nb_data = None
    invalidate_inbox_count()


def _reflections() -> list:
    data = st.session_state.get("nb_refl")
    if data is None:
        result = list_reflections()
        data = result.get("entries", []) if result.get("success") else []
        st.session_state.nb_refl = data
    return data


def _answer_text(ans) -> str:
    if not ans:
        return ""
    parts = list(ans.get("selected") or [])
    if ans.get("other"):
        parts.append(ans["other"])
    return ", ".join(parts)


def _latest_plan(unit_code: str):
    """Newest reflection on this unit that has a plan: (entry, plan text)."""
    for entry in _reflections():
        if entry.get("unit_code") == unit_code:
            plan = _answer_text(entry.get("answers", {}).get(PLAN_KEY))
            if plan:
                when = _answer_text(entry.get("answers", {}).get(WHEN_KEY))
                return entry, plan + (f" ({when.lower()})" if when else "")
    return None, ""


def _date(iso, fmt="%d %b"):
    try:
        return datetime.fromisoformat(iso).strftime(fmt).lstrip("0")
    except (TypeError, ValueError):
        return ""


def _note_html(note: str) -> str:
    lines = [ln.strip(" -•\t") for ln in (note or "").splitlines() if ln.strip()]
    if not lines:
        return '<div class="gm-nb-empty-note">No note yet. Use Edit to write one.</div>'
    if len(lines) == 1:
        return f'<div class="gm-nb-note">{escape(lines[0])}</div>'
    return '<ul class="gm-nb-note">' + "".join(f"<li>{escape(ln)}</li>" for ln in lines) + "</ul>"


def _rerun_app(page: str):
    st.session_state.current_page = page
    st.rerun(scope="app")


# -- Modified Cornell header data ----------------------------------------------

def _goal(code: str) -> dict:
    """This unit's goal block from the backend: title, elements (with KUK), level, why, plan."""
    return ((_data().get("goals") or {}).get("units") or {}).get(code) or {}


def _elements(code: str) -> list:
    return _goal(code).get("elements") or []


def _el_label(element: dict, width: int = 38) -> str:
    text = element.get("text") or ""
    return f"E{element['nomor']} · " + (text if len(text) <= width else text[:width].rsplit(" ", 1)[0] + "…")


def _words(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 4 and w not in _STOP}


def _suggest_element(text: str, elements: list):
    """The element whose wording (name counts double, then its KUK) best matches a cue and note."""
    words = _words(text)
    best, best_score = None, 0
    for e in elements:
        score = 2 * len(words & _words(e.get("text"))) + len(words & _words(" ".join(e.get("kuk") or [])))
        if score > best_score:
            best, best_score = e["nomor"], score
    return best if best_score >= 2 else None


def _element_select(code: str, key: str, current=AUTO, live_text: str = ""):
    """Element picker for a row. AUTO = suggest from the cue and note when saving (shown live below)."""
    elements = _elements(code)
    if not elements:
        return None
    by_no = {e["nomor"]: e for e in elements}
    options = [AUTO, None] + list(by_no)
    index = options.index(current) if current in options else 0

    def fmt(v):
        if v == AUTO:
            return "Suggest from my cue"
        return "No element" if v is None else _el_label(by_no[v], 60)
    choice = st.selectbox("SKKNI element this cue covers", options, index=index, key=key, format_func=fmt)
    if choice == AUTO:
        guess = _suggest_element(live_text, elements)
        st.caption(f"Suggested: {_el_label(by_no[guess], 60)}" if guess
                   else "No clear match yet: the row stays untagged until you pick one.")
    return choice


def _resolve_element(choice, code: str, text: str):
    return _suggest_element(text, _elements(code)) if choice == AUTO else choice


# ============================================================================
# dialogs
# ============================================================================

@st.dialog("File to sheet", width="large")
def _file_dialog(item: dict, units: list):
    st.markdown('<div class="gm-nb-dlg-h">What question does this answer?</div>', unsafe_allow_html=True)
    text = item.get("text") or ""
    hint = '<div class="gm-nb-dlg-src-hint">Scroll to read the whole item.</div>' if len(text) > 400 else ""
    st.markdown(f'<div class="gm-nb-dlg-src"><b>{escape(item["source_line"])}</b>'
                f'<div class="gm-nb-dlg-src-body" tabindex="0">{escape(text)}</div>{hint}</div>',
                unsafe_allow_html=True)
    codes = [u["code"] for u in units]
    by_code = {u["code"]: u for u in units}
    unit_key, cue_key, note_key = (f"nbf_unit_{item['id']}", f"nbf_cue_{item['id']}", f"nbf_note_{item['id']}")
    st.session_state.setdefault(unit_key, item.get("unit_code") if item.get("unit_code") in codes
                                else st.session_state.get("nb_unit"))
    st.session_state.setdefault(cue_key, item.get("suggested_cue", ""))

    if not item.get("unit_code"):
        st.markdown('<div class="gm-nb-dlg-label">Which unit\'s sheet? '
                    '<span>This item has no unit, so pick one.</span></div>', unsafe_allow_html=True)
    else:
        st.markdown('<div class="gm-nb-dlg-label">Sheet</div>', unsafe_allow_html=True)
    st.pills("Sheet", codes, key=unit_key, selection_mode="single", label_visibility="collapsed",
             format_func=lambda c: f"{by_code[c]['short']} · {by_code[c]['name']}")

    st.text_input("Cue: the question this answers", key=cue_key, placeholder="Write it as a question", max_chars=300)
    ai_key = f"nbf_ai_{item['id']}"
    if ai_key not in st.session_state:
        if st.button("✦ Suggest cues with AI", key=f"nbf_ai_btn_{item['id']}"):
            with st.spinner("Thinking of good questions… it can take a moment."):
                result = suggest_cues(item["id"])
            if result.get("success"):
                st.session_state[ai_key] = result["cues"]
            else:
                st.error(result.get("error", "Could not suggest cues."))
    suggestions = []
    for text in [item.get("suggested_cue")] + (item.get("alt_cues") or []) + st.session_state.get(ai_key, []):
        if text and text not in suggestions:
            suggestions.append(text)
    if suggestions:
        sugg_key = f"nbf_sugg_{item['id']}"

        def _use():
            if st.session_state.get(sugg_key):
                st.session_state[cue_key] = st.session_state[sugg_key]
        st.pills("Suggestions (tap to use)", suggestions, key=sugg_key, selection_mode="single", on_change=_use)
    # initial value via value= (a value put into session_state first is not shown by a text_area in a dialog)
    st.text_area("Note, in your own words", value=item.get("note_prefill", ""), key=note_key,
                 placeholder=item.get("note_placeholder", ""), height=110)
    st.caption("Keep it short; the original stays linked on the row."
               + (" For a practice question the answer is never filled in." if item["source_type"] == "question" else ""))
    picked_unit = st.session_state.get(unit_key)
    el_text = " ".join([st.session_state.get(cue_key, ""), st.session_state.get(note_key, ""), item["text"][:400]])
    element = _element_select(picked_unit, f"nbf_el_{item['id']}_{picked_unit}", live_text=el_text) if picked_unit else None

    left, mid, right = st.columns([1.3, 1, 1.2], gap="small")
    with left:
        if st.button("Remove from Inbox", key=f"nbf_drop_{item['id']}"):
            remove_inbox_item(item["id"])
            _refresh()
            st.rerun()
    with mid:
        if st.button("Later", key=f"nbf_later_{item['id']}", use_container_width=True):
            st.rerun()
    with right:
        if st.button("Add to sheet", key=f"nbf_add_{item['id']}", type="primary", use_container_width=True):
            unit = st.session_state.get(unit_key)
            result = file_inbox_item(item["id"], unit, st.session_state.get(cue_key, ""), st.session_state.get(note_key, ""),
                                     _resolve_element(element, unit, el_text) if unit else None)
            if result.get("success"):
                _refresh()
                st.session_state.nb_unit_next = unit
                st.session_state.nb_toast = "Filed on the sheet."
                st.rerun()
            st.error(result.get("error", "Could not file it."))


@st.dialog("Add a cue and note", width="large")
def _add_dialog(unit: dict):
    st.markdown(f'<div class="gm-nb-dlg-label">Sheet: {escape(unit["code"])} · {escape(unit["name"])}</div>',
                unsafe_allow_html=True)
    cue = st.text_input("Cue: a question or keyword", key="nba_cue", max_chars=300,
                        placeholder="e.g. Kapan pakai switch, kapan if / else?")
    note = st.text_area("Note, in your own words", key="nba_note", height=120,
                        placeholder="Answer the cue in your own words. Short lines are fine.")
    element = _element_select(unit["code"], "nba_el", live_text=f"{cue} {note}")
    if st.button("Add to sheet", key="nba_add", type="primary"):
        result = add_card(unit["code"], cue, note, _resolve_element(element, unit["code"], f"{cue} {note}"))
        if result.get("success"):
            for k in ("nba_cue", "nba_note", "nba_el"):
                st.session_state.pop(k, None)
            _refresh()
            st.rerun()
        st.error(result.get("error", "Could not add it."))


@st.dialog("Edit note", width="large")
def _edit_dialog(card: dict):
    cue = st.text_input("Cue", value=card["cue"], key=f"nbe_cue_{card['id']}", max_chars=300)
    note = st.text_area("Note", value=card["note"], key=f"nbe_note_{card['id']}", height=140)
    element = _element_select(card["unit_code"], f"nbe_el_{card['id']}",
                              current=card.get("element_no") or AUTO, live_text=f"{cue} {note}")
    left, right = st.columns([1, 1.4], gap="small")
    with left:
        if st.button("Delete row", key=f"nbe_del_{card['id']}"):
            delete_card(card["id"])
            _refresh()
            st.rerun()
    with right:
        if st.button("Save", key=f"nbe_save_{card['id']}", type="primary", use_container_width=True):
            result = update_card(card["id"], cue, note, _resolve_element(element, card["unit_code"], f"{cue} {note}"))
            if result.get("success"):
                if result.get("explanations_cleared"):
                    # new cue: drop the old explanation and close its panel, so
                    # nothing calls the AI until the learner asks again
                    st.session_state.get("nb_ex_cache", {}).pop(card["id"], None)
                    st.session_state.setdefault("nb_explain", set()).discard(card["id"])
                _refresh()
                st.rerun()
            st.error(result.get("error", "Could not save."))


# ============================================================================
# pieces
# ============================================================================

def _cycle_strip():
    render_learning_cycle("notes")


def _five_r(unit: dict, sheet: dict, marks: dict):
    cards = sheet.get("cards", [])
    lines = sum(max(1, len([ln for ln in c["note"].splitlines() if ln.strip()])) for c in cards if c["note"].strip())
    tested = [c for c in cards if marks.get(c["id"]) or c.get("last_result")]
    words = len((sheet.get("summary") or "").split())
    entry, plan = _latest_plan(unit["code"])
    reviewed = sheet.get("last_reviewed_at")

    def state(done, part=False):
        return "done" if done else ("part" if part else "todo")

    cells = [
        ("Record", state(lines > 0), f"{lines} note line{'s' if lines != 1 else ''}" if lines else "Write or file your first note"),
        ("Reduce", state(len(cards) > 0), f"{len(cards)} cue{'s' if len(cards) != 1 else ''} pulled out" if cards else "Turn notes into questions"),
        ("Recite", state(cards and len(tested) == len(cards), bool(tested)),
         f"{len(tested)} of {len(cards)} cues self-tested" if cards else "Self-test from the cues"),
        ("Reflect", state(words >= 15 and bool(entry), words > 0 or bool(entry)),
         (f"{words}-word summary" if words else "No summary yet")),
        ("Review", state(bool(reviewed)), f"Last self-test {_date(reviewed)}" if reviewed else "Not self-tested yet"),
    ]
    cols = st.columns(5, gap="small")
    for col, (name, s, text) in zip(cols, cells):
        with col:
            mark = {"done": "✓", "part": "•"}.get(s, "")
            extra = ""
            if name == "Reflect" and plan:
                extra = f'<div class="x">Plan: {escape(plan)}</div>'
            st.markdown(f'<div class="gm-nb-r {s}"><div class="h"><span class="d">{mark}</span>{name}</div>'
                        f'<div class="t">{escape(text)}</div>{extra}</div>', unsafe_allow_html=True)
            if name == "Reflect":
                label = "Open my reflection →" if entry else "Write a reflection →"
                if st.button(label, key="gm_nb_to_refl"):
                    st.session_state.refl_unit_hint = unit["code"]
                    _rerun_app("reflection_learning")


def _explain_panel(card: dict):
    guarded = card["source_type"] == "question"
    modes = GUARDED_MODES if guarded else NORMAL_MODES
    cache = st.session_state.setdefault("nb_ex_cache", {})
    with st.container(key=f"gm_nb_ex_{card['id']}"):
        title = "GAMASKILL hint · answer hidden" if guarded else "GAMASKILL explains"
        header = st.empty()  # filled below, once we know which modes are saved
        mode_key = f"nb_exmode_{card['id']}"
        st.session_state.setdefault(mode_key, "a")
        mode = st.pills("Mode", list(modes), key=mode_key, selection_mode="single",
                        format_func=lambda m: modes[m], label_visibility="collapsed") or "a"
        result = cache.get(card["id"], {}).get(mode)
        if result is None:
            with st.spinner("GAMASKILL is thinking… on this computer it can take a minute."):
                result = explain_card(card["id"], mode)
            if result.get("success"):
                cache.setdefault(card["id"], {})[mode] = result
        saved_modes = [m for m in modes if m in cache.get(card["id"], {})]
        saved_tag = (f'<span class="gm-nb-ex-saved">Saved · {len(saved_modes)} of {len(modes)}</span>'
                     if saved_modes else "")
        header.markdown(f'<div class="gm-nb-ex-h">{title}{saved_tag}</div>', unsafe_allow_html=True)
        if not result.get("success"):
            st.error(result.get("error", "Could not get an explanation."))
            return
        st.markdown(result["text"])
        if guarded:
            st.markdown('<div class="gm-nb-guard"><b>Answer not shown.</b> This note comes from a practice question, '
                        'so GAMASKILL explains the idea and gives hints, never the correct option. Work it out, '
                        'then try the question again in Practice.</div>', unsafe_allow_html=True)
            if st.button("Try the question again", key=f"gm_nb_retry_{card['id']}"):
                _rerun_app("practice")
        elif result.get("key_line") and result["key_line"] not in card["note"]:
            if st.button("＋ Add the key line to my notes", key=f"gm_nb_keep_{card['id']}_{mode}"):
                update_card(card["id"], card["cue"], (card["note"] + "\n" + result["key_line"]).strip())
                _refresh()  # same cue: the saved explanation stays (no new AI call)
                st.rerun(scope="fragment")
        st.caption("Generated by GAMASKILL's AI from your note and saved with it. Check it against the material.")


def _row(card: dict, testing: bool, marks: dict):
    cid = card["id"]
    with st.container(key=f"gm_nb_row_{cid}"):
        left, right = st.columns([1, 2.1], gap="small")
        with left:
            kind = SOURCE_STYLE.get(card["source_type"], "mine")
            css = "starter" if card.get("source_label") == "Starter cue" else kind
            link = ""
            url = (card.get("source_ref") or {}).get("url")
            if url:
                link = f' <a href="{escape(url)}" target="_blank" rel="noopener">open</a>'
            element = next((e for e in _elements(card["unit_code"]) if e["nomor"] == card.get("element_no")), None)
            el_chip = (f'<span class="gm-nb-el" title="{escape(element["text"])}">{escape(_el_label(element, 30))}</span>'
                       if element else '<span class="gm-nb-el none">No element yet</span>')
            st.markdown(f'<div class="gm-nb-cue" lang="id">{escape(card["cue"])}</div>'
                        f'<div class="gm-nb-tags"><span class="gm-nb-src {css}">{ICONS.get(kind, "")}'
                        f'{escape(card.get("source_label") or "My note")}</span>{el_chip}{link}</div>',
                        unsafe_allow_html=True)
        with right:
            if not testing:
                st.markdown(_note_html(card["note"]), unsafe_allow_html=True)
                open_ = st.session_state.setdefault("nb_explain", set())
                # a row of buttons (not st.columns: a row is already inside two levels of columns)
                with st.container(key=f"gm_nb_btns_w_{cid}"):
                    if cid in open_:
                        label = "Hide explanation"
                    elif card["source_type"] == "question":
                        label = "Get a hint (no answer)"
                    else:
                        label = "Explain this"
                    if st.button(label, key=f"gm_nb_exbtn_{cid}"):
                        open_.symmetric_difference_update({cid})
                        st.rerun(scope="fragment")
                    if st.button("Edit", key=f"gm_nb_edit_{cid}"):
                        _edit_dialog(card)
                if cid in open_:
                    _explain_panel(card)
                return

            revealed = st.session_state.setdefault("nb_revealed", set())
            hints = st.session_state.setdefault("nb_hints", set())
            if cid not in revealed:
                st.markdown('<div class="gm-nb-hidden">Think of the answer, then reveal it.</div>', unsafe_allow_html=True)
                if cid in hints:
                    words = card["note"].split()
                    start = " ".join(words[:4]) + ("…" if len(words) > 4 else "")
                    st.markdown(f'<div class="gm-nb-hint" lang="id">Starts with: <b>{escape(start or "(no note)")}</b></div>',
                                unsafe_allow_html=True)
                with st.container(key=f"gm_nb_btns_t_{cid}"):
                    if st.button("Reveal", key=f"gm_nb_reveal_{cid}", type="primary"):
                        revealed.add(cid)
                        st.rerun(scope="fragment")
                    if cid not in hints and card["note"].strip():
                        if st.button("Need a hint?", key=f"gm_nb_hint_{cid}"):
                            hints.add(cid)
                            st.rerun(scope="fragment")
            else:
                st.markdown(_note_html(card["note"]), unsafe_allow_html=True)
                mark = marks.get(cid)
                if mark:
                    label = "Knew it" if mark == "knew" else "Not yet: review again"
                    st.markdown(f'<span class="gm-nb-mark {mark}">{label}</span>', unsafe_allow_html=True)
                else:
                    with st.container(key=f"gm_nb_btns_m_{cid}"):
                        for res, label in (("knew", "I knew it"), ("notyet", "Not yet")):
                            if st.button(label, key=f"gm_nb_mark_{res}_{cid}"):
                                if mark_card(cid, res).get("success"):
                                    marks[cid] = res
                                st.rerun(scope="fragment")


def _level_num(level) -> int:
    m = re.match(r"^[Cc](\d)$", str(level or ""))
    return int(m.group(1)) if m else 0


def _sheet_header(unit: dict, role: dict, goal: dict):
    lv = goal.get("level") or {}
    target = lv.get("target") or "C4"
    if lv.get("level"):
        mastered = lv.get("status") == "Mastered"
        level_chip = (f'<span class="gm-nb-chip lv{" ok" if mastered else ""}">Your level {escape(lv["level"])} · '
                      f'target {escape(target)}</span>')
    else:
        level_chip = f'<span class="gm-nb-chip lv none">Not tested yet · target {escape(target)}</span>'
    role_chip = ""
    if role.get("name"):
        level_part = f" · SKKNI L{role['level']}" if role.get("level") else ""
        role_chip = ('<span class="gm-nb-chip role"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" '
                     'stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" '
                     'aria-hidden="true"><path d="M4 8h16v11H4zM9 8V5h6v3"/></svg>'
                     f'{escape(role["name"] + level_part)}</span>')
    st.markdown(f'<div class="gm-nb-sheet-h"><div><div class="k">Cornell sheet</div>'
                f'<div class="t"><code>{escape(unit["code"])}</code> · {escape(unit["name"])}</div></div>'
                f'<div class="gm-nb-chips">{role_chip}{level_chip}</div></div>', unsafe_allow_html=True)


def _goal_block(unit: dict, cards: list, goal: dict, why_questions: list):
    """CNT top section: the official SKKNI goal (elements + KUK, with cue coverage) and, beside it,
    why the unit matters to the learner plus their progress to the target level."""
    elements = goal.get("elements") or []
    counts = {}
    for c in cards:
        if c.get("element_no"):
            counts[c["element_no"]] = counts.get(c["element_no"], 0) + 1
    covered = sum(1 for e in elements if counts.get(e["nomor"]))
    with st.container(key="gm_nb_goal"):
        st.markdown(f'<div class="gm-nb-goal-h"><h2>Learning goal &amp; targeted skill</h2>'
                    f'<span>{covered} of {len(elements)} elements have a cue</span></div>' if elements else
                    '<div class="gm-nb-goal-h"><h2>Learning goal &amp; targeted skill</h2></div>',
                    unsafe_allow_html=True)
        left, right = st.columns([3, 2], gap="medium")
        with left:
            rows = []
            for e in elements:
                n = counts.get(e["nomor"], 0)
                badge = (f'<span class="b on">{n} cue{"s" if n != 1 else ""}</span>' if n
                         else '<span class="b">no cue yet</span>')
                kuk = "".join(f"<li>{escape(k)}</li>" for k in e.get("kuk") or [])
                rows.append(f'<details class="gm-nb-elem"><summary><span class="n">{e["nomor"]}</span>'
                            f'<span class="x" lang="id">{escape(e["text"])}</span>{badge}</summary>'
                            f'<ul lang="id">{kuk or "<li>No KUK listed.</li>"}</ul></details>')
            st.markdown('<div class="gm-nb-goal-l"><div class="k">Official goal · SKKNI</div>'
                        f'<div class="g" lang="id">{escape(goal.get("title") or unit["name"])}</div>'
                        + "".join(rows) +
                        ('<div class="s">Open an element to see its KUK (performance criteria). Tag a row with its '
                         'element in Edit.</div>' if elements else ""), unsafe_allow_html=True)
        with right:
            _why_box(unit, goal, why_questions)


def _why_box(unit: dict, goal: dict, why_questions: list):
    code = unit["code"]
    why = goal.get("why")
    edit_key, ver_key = f"nb_why_edit_{code}", f"nb_why_ver_{code}"
    editing = bool(st.session_state.get(edit_key)) or not why
    with st.container(key="gm_nb_why"):
        st.markdown('<div class="gm-nb-why-k">Why it matters to me</div>', unsafe_allow_html=True)
        if why and st.button("Cancel" if editing else "Edit", key="gm_nb_why_edit"):
            st.session_state[edit_key] = not editing
            st.rerun(scope="fragment")
        if not editing:
            st.markdown(f'<div class="gm-nb-why"><div><b>Where I\'ll use it at work</b>'
                        f'<div lang="id">{escape(why.get("where") or "Not answered yet")}</div></div>'
                        f'<div><b>Why it matters for my role</b>'
                        f'<div lang="id">{escape(why.get("why") or "Not answered yet")}</div></div>'
                        f'<div class="f">From your reflection, {_date(why.get("date"))} · the same answers appear in '
                        f'Reflection</div></div>', unsafe_allow_html=True)
        else:
            st.markdown('<div class="gm-nb-why-p">' + ("Update your answers. They are saved to your reflection on "
                        "this unit too." if why else "Two short answers make this unit yours. They are saved to "
                        "your reflection on this unit too.") + '</div>', unsafe_allow_html=True)
            ver = st.session_state.get(ver_key, 0)
            answers = {}
            for q in why_questions:
                prev = ((why or {}).get("answers") or {}).get(q["key"]) or {}
                selected = st.multiselect(q["text"], q["options"], key=f"nb_why_{code}_{q['key']}_s{ver}",
                                          default=[o for o in prev.get("selected") or [] if o in q["options"]],
                                          placeholder="Choose one or more")
                other = st.text_input("In my own words", value=prev.get("other") or "", max_chars=300,
                                      key=f"nb_why_{code}_{q['key']}_o{ver}", placeholder=q.get("other_placeholder") or "")
                answers[q["key"]] = {"selected": selected, "other": other.strip()}
            if st.button("Save (also fills your reflection)", key="gm_nb_why_save", type="primary"):
                if not any(a["selected"] or a["other"] for a in answers.values()):
                    st.error("Answer at least one of the two questions.")
                else:
                    result = save_why(code, answers)
                    if result.get("success"):
                        st.session_state.pop(edit_key, None)
                        st.session_state[ver_key] = ver + 1
                        st.session_state.nb_refl = None
                        st.session_state.refl_entries = None
                        st.session_state.nb_toast = "Saved here and in your reflection."
                        _refresh()
                        st.rerun(scope="fragment")
                    st.error(result.get("error") or "Could not save.")
        lv = goal.get("level") or {}
        level, target = _level_num(lv.get("level")), _level_num(lv.get("target") or "C4")
        bars = "".join(f'<span class="{"on" if k <= level else ""}{" tgt" if k == target else ""}"></span>'
                       for k in range(1, 7))
        text = f'{escape(lv["level"])} of {escape(lv.get("target") or "C4")}' if level else "Take the Test to see it"
        st.markdown(f'<div class="gm-nb-prog"><div class="h"><span>Progress to target</span><span>{text}</span></div>'
                    f'<div class="bar" aria-hidden="true">{bars}</div></div>', unsafe_allow_html=True)


def _starters(unit: dict, cards: list):
    used = {c["cue"].strip() for c in cards}
    with st.container(key="gm_nb_starters"):
        st.markdown('<div class="gm-nb-st-k">Starter cues</div>', unsafe_allow_html=True)
        with st.container(key="gm_nb_btns_starters"):
            for i, text in enumerate(STARTERS):
                done = text in used
                if st.button(("✓ " if done else "＋ ") + text, key=f"gm_nb_starter_{i}", disabled=done):
                    result = add_card(unit["code"], text, "", starter=True)
                    if result.get("success"):
                        _refresh()
                        st.session_state.nb_edit_next = result.get("card_id")
                        st.rerun(scope="fragment")
                    st.error(result.get("error", "Could not add it."))
        st.markdown('<div class="gm-nb-st-s">Tap one to add it as a row, then answer it in your own words. They link '
                    'your experience and your job to this unit.</div>', unsafe_allow_html=True)


def _plan_block(unit: dict, goal: dict):
    """CNT bottom section: the unit's reflection & action plan, mirrored from Reflection."""
    plan = goal.get("plan")
    with st.container(key="gm_nb_plan"):
        sub = (f"From your reflection, {_date(plan.get('date'))} · edit it in Reflection" if plan
               else "Not written yet")
        st.markdown(f'<div class="gm-nb-plan-h"><div class="k">Reflection &amp; action plan</div>'
                    f'<div class="s">{escape(sub)}</div></div>', unsafe_allow_html=True)
        if plan:
            motivation = plan.get("motivation")
            try:
                motivation = int(motivation)
            except (TypeError, ValueError):
                motivation = 0
            dots = "".join(f'<span class="{"on" if k <= motivation else ""}">{k}</span>' for k in range(1, 6))
            cells = [("Immediate application", plan.get("apply")), ("Challenges expected", plan.get("challenges")),
                     ("Next learning action", plan.get("next"))]
            html = "".join(f'<div class="c"><b>{label}</b><div lang="id">{escape(value or "Not answered")}</div></div>'
                           for label, value in cells)
            html += (f'<div class="c"><b>Motivation</b><div class="dots" aria-label="Motivation {motivation} of 5">'
                     f'{dots}</div></div>')
            st.markdown(f'<div class="gm-nb-plan">{html}</div>', unsafe_allow_html=True)
        else:
            st.markdown('<div class="gm-nb-plan-empty">No action plan for this unit yet. After a few notes, a '
                        '2-minute reflection turns them into a plan: what you\'ll apply, what may get in the way, '
                        'what to learn next and how motivated you are.</div>', unsafe_allow_html=True)
        if st.button("Update in Reflection" if plan else "Write a reflection", key="gm_nb_plan_refl"):
            st.session_state.refl_unit_hint = unit["code"]
            _rerun_app("reflection_learning")


def _summary(unit: dict, sheet: dict):
    # The box's text lives in its own store and is passed as value=: a text_area here ignores a
    # value preset through st.session_state[key] (it rendered empty while the summary was saved).
    # A new AI draft bumps the widget version, so the box starts again from the draft.
    code = unit["code"]
    text_key, ver_key = f"nb_summary_text_{code}", f"nb_summary_ver_{code}"
    pending = st.session_state.pop("nb_summary_pending", None)
    if pending and pending[0] == code:
        st.session_state[text_key] = pending[1]
        st.session_state[ver_key] = st.session_state.get(ver_key, 0) + 1
    st.session_state.setdefault(text_key, sheet.get("summary", ""))
    key = f"nb_summary_{code}_{st.session_state.get(ver_key, 0)}"

    def _save():
        text = st.session_state.get(key, "")
        st.session_state[text_key] = text
        save_summary(code, text)
        if st.session_state.get("nb_data", {}).get("sheets", {}).get(code) is not None:
            st.session_state.nb_data["sheets"][code]["summary"] = text

    with st.container(key="gm_nb_summary"):
        words = len((st.session_state.get(key, st.session_state[text_key]) or "").split())
        st.markdown(f'<div class="gm-nb-sum-h"><div><div class="k">Summary</div>'
                    f'<div class="t">This unit in 2–3 sentences, in my own words</div></div>'
                    f'<span class="w{" over" if words > 60 else ""}">{words} / 60 words</span></div>',
                    unsafe_allow_html=True)
        st.text_area("Summary", value=st.session_state[text_key], key=key, height=110,
                     label_visibility="collapsed", on_change=_save,
                     placeholder="What is this unit really about? Write it as if explaining to a new colleague.")
        c1, c2 = st.columns([1.25, 2], gap="small", vertical_alignment="center")
        with c1:
            if st.button("✦ Draft from my notes", key="gm_nb_draft", disabled=not sheet.get("cards")):
                with st.spinner("Drafting… on this computer it can take a minute."):
                    result = draft_summary(unit["code"])
                if result.get("success"):
                    st.session_state.nb_summary_pending = (unit["code"], result["text"])
                    save_summary(unit["code"], result["text"])
                    _refresh()
                    st.rerun(scope="fragment")
                st.error(result.get("error", "Could not draft a summary."))
        with c2:
            st.caption("Saved when you click outside the box. The draft is a start: rewrite it in your words.")


def _review_card(unit: dict, sheet: dict, marks: dict):
    cards = sheet.get("cards", [])
    not_yet = [c for c in cards if (marks.get(c["id"]) or c.get("last_result")) == "notyet"]
    reviewed = sheet.get("last_reviewed_at")
    if cards:
        title = f"Can you still answer these {len(cards)} cues?"
        text = "Cover the notes and answer from the questions alone. "
        text += (f"{len(not_yet)} cue(s) were \"not yet\" last time." if not_yet
                 else (f"Last self-test: {_date(reviewed)}." if reviewed else "You haven't self-tested this sheet yet."))
    else:
        title, text = "Nothing to review yet", "Add a few cues first; the self-test uses them as questions."
    with st.container(key="gm_nb_review"):
        st.markdown(f'<div class="gm-nb-rv-k">Review</div><div class="gm-nb-rv-t">{escape(title)}</div>'
                    f'<div class="gm-nb-rv-s">{escape(text)}</div>', unsafe_allow_html=True)
        if cards and st.button("Start self-test", key="gm_nb_start_test", use_container_width=True):
            st.session_state.nb_mode_next = "selftest"
            st.session_state.nb_revealed, st.session_state.nb_hints = set(), set()
            st.session_state.nb_marks = {}
            st.rerun(scope="fragment")

        entry, plan = _latest_plan(unit["code"])
        if entry and not entry.get("followup_status"):
            st.markdown(f'<div class="gm-nb-fu-k">From your reflection · {_date(entry.get("created_at"))}</div>'
                        f'<div class="gm-nb-fu-t">You planned to <mark>{escape(plan.lower())}</mark>. How did it go?</div>',
                        unsafe_allow_html=True)
            with st.container(key="gm_nb_btns_fu"):
                for status, label in FOLLOWUP:
                    if st.button(label, key=f"gm_nb_fu_{status}"):
                        if set_reflection_followup(entry["entry_id"], status).get("success"):
                            st.session_state.nb_refl = None
                            st.session_state.refl_entries = None
                            st.session_state.nb_toast = "Noted on your reflection."
                        st.rerun(scope="fragment")


def _inbox_card(inbox: list, units: list, current_unit: str):
    with st.container(key="gm_nb_inbox"):
        st.markdown(f'<div class="gm-nb-ib-h"><div><div class="k">Inbox</div><div class="t">Saved, not on a sheet yet</div></div>'
                    f'<span class="n">{len(inbox)}</span></div>'
                    '<div class="gm-nb-ib-s">Everything you bookmark in Materials, Practice and the chatbot lands here '
                    'first. Give it a cue (the question it answers) and it moves onto its unit\'s sheet.</div>',
                    unsafe_allow_html=True)
        if not inbox:
            st.markdown('<div class="gm-nb-ib-done">All saved items are filed. Nice.</div>', unsafe_allow_html=True)
            return
        # this unit's items first, then the rest, newest first
        ordered = sorted(inbox, key=lambda i: i.get("unit_code") != current_unit)  # stable: newest first within
        for item in ordered[:8]:
            stale = item.get("age_days", 0) >= 7
            age = (f"{item['age_days']} days · still waiting" if stale
                   else ("Saved today" if item.get("age_days", 0) == 0 else f"Saved {item['age_days']} day(s) ago"))
            unit = item.get("unit_code") or "no unit"
            with st.container(key=f"gm_nb_ib_{item['id']}"):
                st.markdown(f'<div class="gm-nb-ib-item{" stale" if stale else ""}">'
                            f'<div class="m"><span><code>{escape(unit)}</code> · {escape(item["label"])}</span>'
                            f'<span class="a">{escape(age)}</span></div>'
                            f'<div class="x" lang="id">{escape(item["text"][:220])}</div></div>', unsafe_allow_html=True)
                iid = item["id"]
                if st.session_state.get("nb_confirm_drop") == iid:
                    # second step: deleting also removes the bookmark, so ask first
                    st.markdown('<div class="gm-nb-ib-confirm">Remove this from your Inbox? '
                                'The saved item is deleted.</div>', unsafe_allow_html=True)
                    with st.container(key=f"gm_nb_btns_ibc_{iid}"):
                        if st.button("Remove", key=f"gm_nb_dropyes_{iid}"):
                            remove_inbox_item(iid)
                            st.session_state.pop("nb_confirm_drop", None)
                            _refresh()
                            st.session_state.nb_toast = "Removed from your Inbox."
                            st.rerun(scope="app")  # full rerun so the sidebar badge updates too
                        if st.button("Cancel", key=f"gm_nb_dropno_{iid}"):
                            st.session_state.pop("nb_confirm_drop", None)
                            st.rerun(scope="fragment")
                else:
                    with st.container(key=f"gm_nb_btns_ib_{iid}"):
                        if st.button("Add a cue →", key=f"gm_nb_file_{iid}"):
                            _file_dialog(item, units)
                        if st.button(":material/delete:", key=f"gm_nb_trash_{iid}", help="Remove from Inbox"):
                            st.session_state.nb_confirm_drop = iid
                            st.rerun(scope="fragment")
        if len(ordered) > 8:
            st.caption(f"and {len(ordered) - 8} more")


# ============================================================================
# page
# ============================================================================

def render_notebook():
    # fresh data whenever the page itself is opened (not on clicks inside it)
    st.session_state.nb_data = None
    st.session_state.nb_refl = None
    st.session_state.nb_ex_init = False  # re-open saved AI explanations
    _notebook_fragment()


@st.fragment
def _notebook_fragment():
    data = _data()
    if not data.get("success"):
        st.error(f"Couldn't load your notebook: {data.get('error', 'unknown error')}")
        return
    units = data.get("units", [])
    sheets = data.get("sheets", {})
    inbox = data.get("inbox", [])
    by_code = {u["code"]: u for u in units}
    marks = st.session_state.setdefault("nb_marks", {})

    # Saved AI explanations: open them under their rows when the page is
    # opened, filled from the stored text (no LLM call).
    if not st.session_state.get("nb_ex_init"):
        open_ = st.session_state.setdefault("nb_explain", set())
        cache = st.session_state.setdefault("nb_ex_cache", {})
        for sheet_ in sheets.values():
            for card_ in sheet_.get("cards", []):
                stored = card_.get("explanations") or {}
                if not stored:
                    continue
                open_.add(card_["id"])
                for mode_, ex in stored.items():
                    cache.setdefault(card_["id"], {})[mode_] = {
                        "success": True, "text": ex["text"], "key_line": ex.get("key_line", ""),
                        "guarded": card_["source_type"] == "question", "cached": True}
                st.session_state.setdefault(f"nb_exmode_{card_['id']}", sorted(stored)[0])
        st.session_state.nb_ex_init = True

    toast = st.session_state.pop("nb_toast", None)
    if toast:
        st.toast(toast)

    # requested unit / mode (from Reflection, filing, Start self-test)
    if st.session_state.get("nb_unit_next") in by_code:
        st.session_state.nb_unit_pick = st.session_state.pop("nb_unit_next")
    if st.session_state.get("nb_mode_next"):
        st.session_state.nb_mode_switch = st.session_state.pop("nb_mode_next")
    if st.session_state.get("nb_unit_pick") not in by_code and st.session_state.get("nb_unit") in by_code:
        st.session_state.nb_unit_pick = st.session_state.nb_unit
    if st.session_state.get("nb_unit_pick") not in by_code:
        with_cards = [c for c in by_code if sheets.get(c, {}).get("cards")]
        st.session_state.nb_unit_pick = with_cards[0] if with_cards else (units[0]["code"] if units else None)
    st.session_state.setdefault("nb_mode_switch", "write")

    st.markdown('<div class="gm-nb-page"></div>', unsafe_allow_html=True)
    _cycle_strip()

    top_l, top_r = st.columns([2.4, 1.2], vertical_alignment="center")
    with top_l:
        st.markdown('<div class="gm-nb-intro">One Cornell sheet per unit: questions on the left, answers in your '
                    'own words on the right, a summary at the bottom.</div>', unsafe_allow_html=True)
    with top_r:
        mode = st.segmented_control("Mode", ["write", "selftest"], key="nb_mode_switch", label_visibility="collapsed",
                                    format_func=lambda m: "✎ Write" if m == "write" else "◉ Self-test") or "write"
    testing = mode == "selftest"

    code = st.session_state.nb_unit_pick
    unit = by_code.get(code)
    sheet = sheets.get(code, {"cards": [], "summary": ""})

    with st.container(key="gm_nb_units"):
        st.pills("Unit", list(by_code), key="nb_unit_pick", selection_mode="single", label_visibility="collapsed",
                 format_func=lambda c: f"{by_code[c]['short']} · {by_code[c]['name']} · {len(sheets.get(c, {}).get('cards', []))}")
    code = st.session_state.nb_unit_pick or code
    unit = by_code.get(code)
    sheet = sheets.get(code, {"cards": [], "summary": ""})
    st.session_state.nb_unit = code
    if not unit:
        return

    _five_r(unit, sheet, marks)

    goals = data.get("goals") or {}
    goal = (goals.get("units") or {}).get(code) or {}

    # a starter cue was just added: open it for writing
    edit_next = st.session_state.pop("nb_edit_next", None)
    if edit_next:
        new_card = next((c for c in sheet.get("cards", []) if c["id"] == edit_next), None)
        if new_card:
            _edit_dialog(new_card)

    left, right = st.columns([2.3, 1], gap="medium")
    with left:
        cards = sheet.get("cards", [])
        with st.container(key="gm_nb_sheet"):
            _sheet_header(unit, goals.get("role") or {}, goal)
            if not testing:
                _goal_block(unit, cards, goal, goals.get("why_questions") or [])
            if testing and cards:
                checked = [c for c in cards if marks.get(c["id"])]
                known = [c for c in checked if marks[c["id"]] == "knew"]
                st.markdown(f'<div class="gm-nb-test-bar"><span>Answers are hidden. Read each question, answer it in '
                            f'your head, then reveal it and be honest. Cues you mark "Not yet" are suggested in your '
                            f'next Reflection.</span><b>{len(checked)} of {len(cards)} checked · {len(known)} known</b></div>',
                            unsafe_allow_html=True)
            st.markdown('<div class="gm-nb-cols"><div>Cues · questions &amp; keywords</div>'
                        '<div>Notes · key points &amp; applications, in my own words</div></div>', unsafe_allow_html=True)
            if not testing:
                _starters(unit, cards)
            if cards:
                for card in cards:
                    _row(card, testing, marks)
            elif testing:
                st.markdown('<div class="gm-nb-empty"><div class="t">Nothing to self-test yet</div>'
                            '<div class="s">Switch to Write and add a few cues first.</div></div>', unsafe_allow_html=True)
            else:
                st.markdown('<div class="gm-nb-empty"><div class="t">This sheet is still empty</div>'
                            '<div class="s">Start with a starter cue above, or save a slide, a practice question or '
                            'a chat answer with the bookmark button and give it a cue from the Inbox.</div></div>',
                            unsafe_allow_html=True)
            if not testing:
                if st.button("＋ Add a cue and note", key="gm_nb_add"):
                    _add_dialog(unit)
            _summary(unit, sheet)
            if not testing:
                _plan_block(unit, goal)
    with right:
        _review_card(unit, sheet, marks)
        _inbox_card(inbox, units, code)
