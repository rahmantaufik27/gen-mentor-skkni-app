"""
Material detail (Reading Materials -> one material).

  - Subtopics of the unit on the left (listed once per unit, shared). Each
    shows whether its material exists and the learner's "For you" state.
  - The selected subtopic on the right:
      * no material yet: one Generate button. It writes the shared material
        (once, for every learner) and then the learner's For you part.
      * material exists: the learner's "For you" box (why it matters for
        their role and goal, what to watch for from their Practice, one
        exercise at their level), written on request, saved, marked out of
        date after a new Test or Practice; then the shared material.
  - The slide deck below, as before.

Backed by /api/materials/* (utils/materials_api.py; For you:
backend/services/personal_material_service.py).
"""

import re
import time
from html import escape

import streamlit as st
import streamlit.components.v1 as components

from utils.materials_api import (
    generate_subtopic_material,
    get_all_materials,
    list_subtopics,
    material_source_id,
    get_subtopic_status,
    get_for_you,
    write_for_you,
)
from utils.notes_api import SOURCE_MATERIAL
from components.notes import render_save_button
from components.chatbot_widget import ask_about

_TTL = 60  # seconds the status / For you of a page visit are reused across clicks


def _to_embed_url(url: str) -> str:
    if not url:
        return url

    match = re.search(r"docs\.google\.com/(presentation|document|spreadsheets)/d/([^/]+)", url)
    if match:
        kind, file_id = match.group(1), match.group(2)
        return f"https://docs.google.com/{kind}/d/{file_id}/preview"

    match = re.search(r"drive\.google\.com/file/d/([^/]+)", url)
    if match:
        return f"https://drive.google.com/file/d/{match.group(1)}/preview"

    match = re.search(r"(?:youtube\.com/watch\?v=|youtu\.be/)([\w-]+)", url)
    if match:
        return f"https://www.youtube.com/embed/{match.group(1)}"

    return url


# ============================================================================
# cached reads (per session, short-lived; anything that writes clears them)
# ============================================================================

def _cached(key, loader):
    store = st.session_state.setdefault("md_cache", {})
    hit = store.get(key)
    if hit and time.time() - hit[0] < _TTL:
        return hit[1]
    value = loader()
    store[key] = (time.time(), value)
    return value


def _forget(*keys):
    store = st.session_state.setdefault("md_cache", {})
    for k in keys:
        store.pop(k, None)


def _status(unit_code):
    return _cached(("status", unit_code), lambda: get_subtopic_status(unit_code))


def _for_you(unit_code, idx):
    return _cached(("fy", unit_code, idx), lambda: get_for_you(unit_code, idx))


def _material(unit_code, competency_name, idx, title):
    # the shared material: a cache hit on the backend, no LLM call
    return _cached(("mat", unit_code, idx), lambda: generate_subtopic_material(unit_code, competency_name, idx, title))


# ============================================================================
# pieces
# ============================================================================

def _chips(has_base: bool, mine: str) -> str:
    base = ('<span class="b on">Material ready</span>' if has_base else '<span class="b">Not generated</span>')
    mine_html = {"ready": '<span class="m on">For you ✓</span>',
                 "old": '<span class="m old">For you: out of date</span>'}.get(mine, '<span class="m">For you: not yet</span>')
    return f'<div class="gm-md-chips">{base}{mine_html}</div>'


def _subtopic_nav(subtopics, base, mine, sel, sel_key):
    with st.container(key="gm_md_nav"):
        st.markdown('<div class="gm-md-nav-k">Subtopics</div>', unsafe_allow_html=True)
        for sub in subtopics:
            idx = sub.get("index")
            with st.container(key=f"gm_md_sub_{idx}{'_on' if idx == sel else ''}"):
                if st.button(f"{idx + 1}. {sub.get('title', f'Subtopik {idx + 1}')}", key=f"gm_md_pick_{idx}",
                             use_container_width=True):
                    st.session_state[sel_key] = idx
                    st.rerun()
                st.markdown(_chips(idx in base, mine.get(str(idx), "")), unsafe_allow_html=True)
        st.markdown('<div class="gm-md-nav-s">The material is the same for every learner and written once. '
                    '“For you” is a short part written for you.</div>', unsafe_allow_html=True)


_GEN_KEY = "md_generating"   # (unit_code, idx, started_at) while a Generate run is in progress
_GEN_STALE_S = 900           # a flag older than this was left by an interrupted run; ignore it


def _gen_steps(stage: int) -> str:
    """Two-step progress with a spinner on the active step and an indeterminate bar."""
    spin = '<span class="gm-md-spin" aria-hidden="true"></span>'
    one = (f'<div class="on">{spin}1 of 2 · Writing the material… about a minute</div>' if stage == 1
           else '<div class="done">✓ 1 of 2 · Material written</div>')
    two = (f'<div class="on">{spin}2 of 2 · Writing your “For you” part… about 20 seconds</div>' if stage == 2
           else '<div>2 of 2 · Your “For you” part</div>')
    return (f'<div class="gm-md-steps" role="status" aria-live="polite">{one}{two}'
            '<div class="gm-md-bar" aria-hidden="true"><i></i></div></div>')


def _generate_card(unit_code, competency_name, idx, title):
    flag = st.session_state.get(_GEN_KEY)
    if flag and time.time() - flag[2] > _GEN_STALE_S:
        st.session_state.pop(_GEN_KEY, None)
        flag = None
    running = bool(flag) and flag[:2] == (unit_code, idx)

    with st.container(key="gm_md_gen"):
        tag = '<span class="gm-md-tag run">Generating…</span>' if running else '<span class="gm-md-tag">Not generated yet</span>'
        st.markdown(f'{tag}<h2 class="gm-md-h2" lang="id">{escape(title)}</h2>'
                    '<p class="gm-md-p">Nobody has opened this subtopic yet. Generate writes the material from the '
                    'unit\'s reference texts, then a short “For you” part for you.</p>', unsafe_allow_html=True)
        progress = st.empty()
        if running:
            progress.markdown(_gen_steps(1), unsafe_allow_html=True)
        clicked = st.button("Generating…" if running else "Generate", key="gm_md_generate", type="primary",
                            disabled=running)
        st.markdown('<div class="gm-md-note">About a minute for the material (once, then every learner gets it at '
                    'once) and about 20 seconds for your part. You can keep this page open while it runs.</div>',
                    unsafe_allow_html=True)

    if clicked:
        # Re-render first so the button shows as disabled and the loader is visible,
        # then do the slow calls on that next run.
        st.session_state[_GEN_KEY] = (unit_code, idx, time.time())
        st.rerun()
    if not running:
        return

    try:
        result = generate_subtopic_material(unit_code, competency_name, idx, title)
        if result.get("success"):
            _forget(("mat", unit_code, idx), ("status", unit_code))
            progress.markdown(_gen_steps(2), unsafe_allow_html=True)
            fy = write_for_you(unit_code, idx)
            _forget(("fy", unit_code, idx), ("status", unit_code))
            if not fy.get("success"):
                st.session_state.md_error = fy.get("error", "Could not write your part.")
        else:
            st.session_state.md_error = result.get("error", "Could not generate the material.")
    finally:
        st.session_state.pop(_GEN_KEY, None)
    st.rerun()


def _basis_chips(basis: dict) -> str:
    chips = [f'<span class="role">{escape(basis.get("role") or "")}</span>']
    level, target = basis.get("level"), basis.get("target") or "C4"
    chips.append(f'<span class="lv">{escape(f"Level {level} → {target}" if level else f"Not tested yet · target {target}")}</span>')
    if basis.get("mistake_count"):
        n = basis["mistake_count"]
        date = basis.get("mistake_date") or ""
        try:
            date = time.strftime("%d %b", time.strptime(date, "%Y-%m-%d")).lstrip("0")
        except ValueError:
            pass
        chips.append(f'<span class="pr">{n} Practice mistake{"s" if n != 1 else ""} · {escape(date)}</span>')
    if basis.get("goal"):
        chips.append(f'<span class="gl">Goal: “{escape(basis["goal"])}”</span>')
    return '<div class="gm-md-basis"><b>Based on:</b>' + "".join(chips) + "</div>"


def _write(unit_code, idx, label):
    with st.spinner(label):
        result = write_for_you(unit_code, idx)
    _forget(("fy", unit_code, idx), ("status", unit_code))
    if not result.get("success"):
        st.session_state.md_error = result.get("error", "Could not write your part.")
    st.rerun()


def _for_you_box(unit_code, idx, title):
    res = _for_you(unit_code, idx)
    fy = res.get("for_you") if res.get("success") else None
    with st.container(key="gm_md_fy"):
        if not fy:
            st.markdown('<span class="gm-md-tag fy">For you · not written yet</span>'
                        '<div class="gm-md-fy-s">A short part for you: why this matters for your role, what to watch '
                        'for from your Practice, and one exercise at your level.</div>', unsafe_allow_html=True)
            if st.button("Write it for me · ~20 s", key="gm_md_write", type="primary"):
                _write(unit_code, idx, "Writing your part… about 20 seconds.")
            return
        c, basis = fy.get("content") or {}, fy.get("basis") or {}
        if fy.get("stale"):
            st.markdown('<div class="gm-md-stale">Written before your latest Test or Practice: your level or mistakes '
                        'have changed since.</div>', unsafe_allow_html=True)
            if st.button("Update for my level · ~20 s", key="gm_md_update", type="primary"):
                _write(unit_code, idx, "Updating your part… about 20 seconds.")
        written = (fy.get("created_at") or "")[:10]
        try:
            written = time.strftime("%d %b", time.strptime(written, "%Y-%m-%d")).lstrip("0")
        except ValueError:
            pass
        st.markdown(f'<span class="gm-md-tag fy">For you · {escape(written)}</span>'
                    f'<h2 class="gm-md-h2" lang="id">{escape(title)}, untukmu</h2>' + _basis_chips(basis),
                    unsafe_allow_html=True)
        hide_key = f"md_fy_hidden_{unit_code}_{idx}"
        with st.container(key="gm_md_btns_fytop"):
            if st.button("Show" if st.session_state.get(hide_key) else "Hide", key="gm_md_fy_toggle"):
                st.session_state[hide_key] = not st.session_state.get(hide_key)
                st.rerun()
            if st.button("Rewrite", key="gm_md_rewrite"):
                _write(unit_code, idx, "Rewriting your part… about 20 seconds.")
        if st.session_state.get(hide_key):
            return
        watch_label = "Watch for this · from your Practice" if c.get("from_practice") else "Watch for this"
        st.markdown(
            '<div class="gm-md-fy-grid" lang="id">'
            f'<div class="c why"><b>Why it matters for you</b><span>{escape(c.get("why") or "")}</span></div>'
            f'<div class="c watch"><b>{watch_label}</b><span>{escape(c.get("watch") or "")}</span></div>'
            f'<div class="c task"><b>Practice at your level · {escape(c.get("task_level") or "")} '
            f'{escape(c.get("task_level_name") or "")}</b><span>{escape(c.get("task") or "")}</span></div></div>'
            '<div class="gm-md-fy-foot">Saved for you. Marked out of date after your next Test or Practice if your '
            'level or mistakes change.</div>', unsafe_allow_html=True)
        with st.container(key="gm_md_btns_fy"):
            snapshot = (f"For you · {title}\n\nWhy it matters: {c.get('why', '')}\n\nWatch for: {c.get('watch', '')}\n\n"
                        f"Exercise ({c.get('task_level', '')}): {c.get('task', '')}")
            render_save_button(SOURCE_MATERIAL, f"foryou|{unit_code}|{idx}", snapshot, title=f"For you · {title}",
                               source_ref={"title": f"For you · {title}", "type": "for you", "unit_code": unit_code},
                               key=f"gm_md_fy_note_{idx}", use_container_width=False)
            if st.button("Ask the assistant", key="gm_md_fy_ask"):
                ask_about(f"Bantu saya mengerjakan latihan ini dari materi \"{title}\" tanpa memberi jawabannya "
                          f"langsung: {c.get('task', '')}", label="Help me with my For you exercise")
                st.rerun()


def _material_card(unit_code, competency_name, idx, title):
    result = _material(unit_code, competency_name, idx, title)
    with st.container(key="gm_md_mat"):
        st.markdown(f'<div class="gm-md-mat-h"><div><span class="gm-md-tag">Material · the same for every learner</span>'
                    f'<h2 class="gm-md-h2" lang="id">{escape(title)}</h2></div>'
                    '<span class="s">Generated once from the unit\'s reference texts</span></div>', unsafe_allow_html=True)
        if not result.get("success", True) or not result.get("material"):
            st.error(result.get("error", "Could not load the material."))
            return
        text = result["material"]
        blocks = [b for b in re.split(r"\n\s*\n", text) if b.strip()]
        full_key = f"md_full_{unit_code}_{idx}"
        show_all = st.session_state.get(full_key) or len(blocks) <= 3
        with st.container(key="gm_md_mat_body"):
            st.markdown(text if show_all else "\n\n".join(blocks[:3]))
            if len(blocks) > 3:
                if st.button("Show less" if st.session_state.get(full_key) else "Show the full material", key="gm_md_full"):
                    st.session_state[full_key] = not st.session_state.get(full_key)
                    st.rerun()


# ============================================================================
# page
# ============================================================================

def render_material_detail():
    if st.button("← Reading Materials", key="material_detail_back"):
        if "material_id" in st.query_params:
            del st.query_params["material_id"]
        st.session_state.current_page = "reading_materials"
        st.rerun()

    material_id = st.query_params.get("material_id", "")
    if not material_id:
        st.warning("No material was selected.")
        return

    with st.spinner("Loading material..."):
        result = get_all_materials()
    if not result.get("success"):
        st.error(f"Failed to load material: {result.get('error', 'Unknown error')}")
        return
    material = next((item for item in result.get("materials", []) if material_source_id(item) == material_id), None)
    if material is None:
        st.error("This material could not be found.")
        return

    unit_code = material.get("unit_code", "")
    competency_name = material.get("competency_name", "")
    st.markdown(f'<div class="gm-md-page"></div><div class="gm-md-head"><div class="k"><code>{escape(unit_code or "-")}</code> · '
                f'{escape(competency_name or "")}</div><h1>{escape(material.get("title", "Untitled"))}</h1></div>',
                unsafe_allow_html=True)

    error = st.session_state.pop("md_error", None)
    if error:
        st.error(error)

    can_generate = bool(unit_code and unit_code != "-" and competency_name)
    status = _status(unit_code) if can_generate else {}
    subtopics = (status.get("subtopics") if status.get("success") else None) or []
    if not subtopics:
        with st.container(key="gm_md_list"):
            st.markdown('<div class="gm-md-p">The subtopics of this unit have not been listed yet. Listing them takes '
                        'about 20 seconds, once for every learner.</div>', unsafe_allow_html=True)
            if st.button("Show subtopics", key="list_subtopics_btn", type="primary", disabled=not can_generate):
                with st.spinner("Listing the subtopics…"):
                    sub_result = list_subtopics(unit_code, competency_name)
                if sub_result.get("success"):
                    _forget(("status", unit_code))
                    st.rerun()
                st.error(sub_result.get("error", "Could not list the subtopics."))
    else:
        base = set(status.get("base") or [])
        mine = status.get("mine") or {}
        sel_key = f"md_sel_{material_id}"
        if st.session_state.get(sel_key) not in {s.get("index") for s in subtopics}:
            st.session_state[sel_key] = next((s["index"] for s in subtopics if s["index"] in base), subtopics[0]["index"])
        sel = st.session_state[sel_key]
        title = next((s.get("title") for s in subtopics if s["index"] == sel), f"Subtopik {sel + 1}")

        left, right = st.columns([1, 2.5], gap="medium")
        with left:
            _subtopic_nav(subtopics, base, mine, sel, sel_key)
        with right:
            if sel not in base:
                _generate_card(unit_code, competency_name, sel, title)
            else:
                _for_you_box(unit_code, sel, title)
                _material_card(unit_code, competency_name, sel, title)

    url = material.get("url", "")
    if url:
        st.markdown(f'<div class="gm-md-slides-h"><h2>Slides · {escape(material.get("title", ""))}</h2>'
                    f'<a href="{escape(url)}" target="_blank" rel="noopener">Open in a new tab</a></div>',
                    unsafe_allow_html=True)
        components.iframe(_to_embed_url(url), height=600, scrolling=True)
    else:
        st.info("This material does not have a viewable URL yet.")
