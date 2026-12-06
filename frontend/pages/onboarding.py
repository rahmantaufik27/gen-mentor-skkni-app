"""
Onboarding wizard - shown once right after a first login (see main.py,
which exec's this instead of pages/learner_profile.py while
st.session_state.onboarding_completed is False), and reachable again from
the "Onboarding" menu.

Layout: a navy side panel (brand, 5-step stepper, standard badges) next to
the step itself (step counter + progress bars + "Skip intro", the step, and
Back / Continue). Five steps, driven by st.session_state.onboarding_step:
  1. Welcome        - what GAMASKILL does, an example C1-C6 bar
  2. Career path    - the KKNI ladder as rising stairs (L2-L9, PON TIK 2025
                      roles); mark a current role and a goal; "Your path"
  3. Your competency units - the Level 4 milestone, one card per SKKNI unit
  4. How it works   - the loop: Placement Test -> learn the gap -> Post-Test
                      -> re-evaluation until no gap -> training complete
  5. Ready          - recap + start the Placement Test or open the dashboard

"Skip intro" jumps to step 5. Both buttons on step 5 call
utils/onboarding_api.py::complete_onboarding() with the chosen goal and hand
off into the learner hub.

NOTE: main.py handles authentication check, st.set_page_config(), and theme
injection - this code is exec'd by main.py, so don't duplicate those calls.
"""

from html import escape
import streamlit as st

from utils.brand import logo_mark, wordmark
from utils.theme import BRAND_TAGLINE
from utils.onboarding_api import complete_onboarding
from utils.materials_api import get_all_units
from data.skkni_ladder import (
    LEVELS, ACTIVE_LEVEL, ACTIVE_ROLE, get_roles_for_level, role_count_label,
)

STEPS = [
    ("Welcome", "What GAMASKILL does"),
    ("Career path", "Where you are, where you go"),
    ("Your competency units", "Competencies required by regulation"),
    ("How it works", "The loop until no gap remains"),
    ("Ready", "Start the Placement Test"),
]

# The six units under Assistant Web Developer, keyed by the "NNN" part of
# unit_code (J.620100.NNN.XX). The Indonesian titles come from Neo4j when
# the API answers; these are the fallback and the short English names.
UNITS = [
    ("005", "User interface", "Mengimplementasikan User Interface"),
    ("010", "Text, graphics & multimedia",
     "Menerapkan perintah eksekusi bahasa pemrograman berbasis teks, grafik, dan multimedia"),
    ("015", "Organise functions & files",
     "Menyusun fungsi, file atau sumber daya pemrograman yang lain dalam organisasi yang rapi"),
    ("016", "Coding guidelines", "Menulis kode dengan prinsip sesuai guidelines dan best practices"),
    ("017", "Structured programming", "Mengimplementasikan pemrograman terstruktur"),
    ("019", "Libraries & components", "Menggunakan library atau komponen pre-existing"),
]
UNIT_SHORTS = ", ".join(code for code, _, _ in UNITS)

st.markdown(
    """
    <style>
        [data-testid="collapsedControl"], [data-testid="stSidebarCollapsedControl"] { display: none !important; }
        section[data-testid="stSidebar"] { display: none !important; }
    </style>
    """,
    unsafe_allow_html=True,
)

for _key, _default in (
    ("onboarding_step", 1),
    ("onboarding_target_level", None),
    ("onboarding_target_role", None),
    # "Where are you now" - illustrative, separate from ACTIVE_LEVEL; None
    # until the learner marks one (then the stairs show L4 as "now").
    ("onboarding_current_level", None),
    ("onboarding_current_role", None),
):
    if _key not in st.session_state:
        st.session_state[_key] = _default


def _go(step: int):
    st.session_state.onboarding_step = step
    st.rerun()


def _first_name() -> str:
    return escape((st.session_state.get("user_name") or "there").split(" ")[0])


def _finish_onboarding(next_page: str, target_role: str = None, target_level: int = None):
    """Persist onboarding completion, then hand off into the learner hub."""
    complete_onboarding(target_role, target_level)
    st.session_state.onboarding_completed = True
    st.session_state.current_page = next_page
    for key in ("onboarding_step", "onboarding_target_level", "onboarding_target_role",
                "onboarding_current_level", "onboarding_current_role", "onb_browse_level"):
        st.session_state.pop(key, None)
    st.rerun()


# ----------------------------------------------------------------------
# Chrome: side panel, step counter, nav
# ----------------------------------------------------------------------
def _render_side(step: int):
    rows = []
    for i, (title, sub) in enumerate(STEPS, start=1):
        state = "done" if i < step else ("now" if i == step else "")
        mark = "✓" if i < step else str(i)
        rows.append(
            f'<li class="{state}"><span class="gm-onb-dot">{mark}</span>'
            f'<span class="gm-onb-st"><b>{title}</b><span>{sub}</span></span></li>'
        )
    st.markdown(
        '<div class="gm-onb-side">'
        f'<div class="gm-onb-brand"><span class="gm-onb-mark">{logo_mark(44)}</span>'
        f'<span class="gm-onb-bt"><b>{wordmark()}</b><span>{BRAND_TAGLINE}</span></span></div>'
        f'<ol class="gm-onb-steps" aria-label="Onboarding steps">{"".join(rows)}</ol>'
        '<div class="gm-onb-std"><span class="gm-onb-std-k">Built on the national standard</span>'
        '<div><span>SKKNI · Kepmenaker 282/2016</span><span>BNSP-regulated</span><span>PON TIK 2025</span></div>'
        '</div></div>',
        unsafe_allow_html=True,
    )


def _render_topbar(step: int):
    bars = "".join(f'<i class="{"on" if i <= step else ""}"></i>' for i in range(1, len(STEPS) + 1))
    left, right = st.columns([5, 1.3], vertical_alignment="center")
    with left:
        st.markdown(
            f'<div class="gm-onb-top"><span>Step {step} of {len(STEPS)} · {STEPS[step - 1][0]}</span>'
            f'<div class="gm-onb-bars" aria-hidden="true">{bars}</div></div>',
            unsafe_allow_html=True,
        )
    with right:
        if step < len(STEPS):
            with st.container(key="gm_onb_skip"):
                if st.button("Skip intro", key="onb_skip", use_container_width=True):
                    _go(len(STEPS))


def _render_nav(step: int):
    with st.container(key="gm_onb_nav"):
        c1, _, c3 = st.columns([1, 2.5, 1.2])
        with c1:
            if step > 1 and st.button("← Back", key="onb_back", use_container_width=True):
                _go(step - 1)
        with c3:
            if step < len(STEPS) and st.button("Continue", key="onb_next", type="primary",
                                               use_container_width=True):
                _go(step + 1)


# ----------------------------------------------------------------------
# Step 1: welcome
# ----------------------------------------------------------------------
def _render_step_welcome():
    cells = "".join(
        f'<span class="{"hit" if lv <= 2 else ""}{" target" if lv == 4 else ""}">C{lv}</span>' for lv in range(1, 7)
    )
    cards = [
        ("01", "Placement Test", "36 questions, taken once. Finds your level, C1 to C6, on each of the six units."),
        ("02", "Learn only the gap", "Reading, Practice, Notes and Reflection focus on the units still below target."),
        ("03", "Check until no gap", "A Post-Test, then a short re-evaluation for any unit still below target."),
    ]
    card_html = "".join(
        f'<div class="gm-onb-card"><span class="gm-onb-num">{n}</span><b>{t}</b><span>{d}</span></div>'
        for n, t, d in cards
    )
    st.markdown(
        '<section class="gm-onb-sec">'
        f'<div class="gm-onb-head"><span class="gm-onb-kick">Welcome, {_first_name()}</span>'
        '<div role="heading" aria-level="1" class="gm-onb-h1 big">Know your level on every unit. <mark>Then close the gap.</mark></div>'
        '<p>GAMASKILL follows Indonesia\'s SKKNI competency standard. Instead of a fixed syllabus, it measures '
        'what you already know, gives you material and practice only for the units still below target, and '
        'checks again until none are left.</p></div>'
        f'<div class="gm-onb-cards">{card_html}</div>'
        '<div class="gm-onb-example"><div class="row"><b>How your level is shown</b><span class="ex">EXAMPLE</span></div>'
        '<div class="row"><span class="code">J.620100.017.02</span><span class="togo">2 levels to go</span></div>'
        f'<div class="gm-onb-cbar">{cells}</div>'
        '<span class="cap">Filled = the level you reached. Outlined = the target for your role.</span></div>'
        '</section>',
        unsafe_allow_html=True,
    )


# ----------------------------------------------------------------------
# Step 2: career path (rising stairs)
# ----------------------------------------------------------------------
def _marks():
    """(now_level, now_role, goal_level, goal_role) - each None until the learner marks it."""
    ss = st.session_state
    return (ss.onboarding_current_level, ss.onboarding_current_role,
            ss.onboarding_target_level, ss.onboarding_target_role)


def _label(level, role) -> str:
    return f"L{level} · {role}" if level and role else "Not chosen yet"


def _status(n: int, now_l, goal_l) -> str:
    if now_l and n == now_l:
        return "now"
    if goal_l and n == goal_l:
        return "goal"
    if now_l and goal_l and now_l < n < goal_l:
        return "way"
    return "past" if now_l and n < now_l else "later"


def _climb(now_l, goal_l) -> str:
    if not now_l:
        return "Mark your current role"
    if not goal_l:
        return "Pick a goal"
    up = goal_l - now_l
    if up > 0:
        return f"{up} level{'s' if up > 1 else ''} up"
    return "Goal is your current level" if up == 0 else "Goal is below your current level"


def _render_step_path():
    ss = st.session_state
    now_l, now_r, goal_l, goal_r = _marks()
    # No level is browsed (and no role preselected) until the learner taps a stair.
    browse = ss.get("onb_browse_level")

    st.markdown(
        '<div class="gm-onb-head"><div role="heading" aria-level="1" class="gm-onb-h1">Where are you now, and where do you want to go?</div>'
        '<p>Pick a level to see its roles, then mark your current role and your goal.</p></div>',
        unsafe_allow_html=True,
    )

    legend = "".join(
        f'<span><i class="{k}"></i>{t}</span>'
        for k, t in (("now", "You are here"), ("way", "On the way"), ("goal", "Your goal"),
                     ("past", "Already behind you"), ("later", "Later"))
    )
    with st.container(key="gm_onb_stairs"):
        st.markdown(
            f'<div class="gm-onb-stairs-head"><b>The KKNI ladder for digital product roles</b>'
            f'<div class="gm-onb-legend">{legend}</div></div>',
            unsafe_allow_html=True,
        )
        cols = st.columns(len(LEVELS), vertical_alignment="bottom")
        for col, n in zip(cols, LEVELS):
            status = _status(n, now_l, goal_l)
            flag = {"now": "You are here", "goal": "Your goal"}.get(status) or ("Open today" if n == ACTIVE_LEVEL else "")
            chosen = now_r if (now_r and n == now_l) else (goal_r if goal_l == n else None)
            name = escape(chosen) if chosen else role_count_label(n)
            height = 70 + (n - 2) * 31
            # As many name lines as the stair has room for under its "L4 + flag"
            # row (a flag usually wraps under the number, so budget a row for it).
            lines = max(1, (height - 46 - (20 if flag else 0)) // 15)
            sel = " sel" if n == browse else ""
            flag_cls = status if status in ("now", "goal") else "open"
            flag_html = f'<span class="gm-onb-flag {flag_cls}">{flag}</span>' if flag else ""
            with col:
                with st.container(key=f"gm_onb_st_{n}"):
                    st.markdown(
                        f'<div class="gm-onb-stair {status}{sel}" style="height:{height}px" title="{name}">'
                        f'<span class="top"><b>L{n}</b>{flag_html}</span>'
                        f'<span class="nm" style="-webkit-line-clamp:{lines}">{name}</span></div>',
                        unsafe_allow_html=True,
                    )
                    if st.button(f"Level {n}", key=f"onb_stair_{n}"):
                        ss.onb_browse_level = n
                        st.rerun()
        if now_l and goal_l:
            climb_note = f"From {_label(now_l, now_r)} to {_label(goal_l, goal_r)}. Each level opens after the one below it."
        else:
            climb_note = "Mark your current role and your goal to see how many levels you climb."
        st.markdown(
            f'<div class="gm-onb-climb"><span class="chip">{_climb(now_l, goal_l)}</span>'
            f'<span>{escape(climb_note)}</span></div>',
            unsafe_allow_html=True,
        )

    roles_col, path_col = st.columns([3, 2], gap="medium")
    with roles_col:
        _render_roles_panel(browse)
    with path_col:
        _render_path_card()


def _render_roles_panel(level):
    ss = st.session_state
    if not level:
        with st.container(key="gm_onb_roles"):
            st.markdown(
                '<div class="gm-onb-roles-head"><b>Pick a level on the ladder</b></div>'
                '<span class="gm-onb-hint">Tap any stair from L2 to L9 to see its roles. Start wherever you are '
                'today, then choose where you want to go.</span>',
                unsafe_allow_html=True,
            )
        return

    roles = get_roles_for_level(level)
    if level == ACTIVE_LEVEL:
        state, state_cls = "Available now", "open"
    elif level < ACTIVE_LEVEL:
        state, state_cls = "Below the open track", ""
    else:
        state, state_cls = f"Opens after Level {ACTIVE_LEVEL}", ""
    # Preselect the role already marked on this level, if any; otherwise nothing.
    marked = ss.onboarding_current_role if ss.onboarding_current_level == level else (
        ss.onboarding_target_role if ss.onboarding_target_level == level else None)
    index = roles.index(marked) if marked in roles else None

    with st.container(key="gm_onb_roles"):
        st.markdown(
            f'<div class="gm-onb-roles-head"><b>Level {level} · {role_count_label(level)}</b>'
            f'<span class="gm-onb-state {state_cls}">{state}</span></div>'
            '<span class="gm-onb-hint">Pick a role, then mark it as your current role or your goal.</span>',
            unsafe_allow_html=True,
        )
        role = st.radio("Roles at this level", roles, index=index, key=f"onb_role_radio_{level}",
                        label_visibility="collapsed")
        # A flex row via CSS, not st.columns: this panel already sits in a
        # column, and Streamlit allows only one level of column nesting.
        with st.container(key="gm_onb_marks"):
            with st.container(key="onb_mark_current_wrap"):
                if st.button("This is my current role", key="onb_mark_current", use_container_width=True,
                             disabled=role is None):
                    ss.onboarding_current_level, ss.onboarding_current_role = level, role
                    st.rerun()
            with st.container(key="onb_mark_goal_wrap"):
                if st.button("Set as my goal", key="onb_mark_goal", type="primary", use_container_width=True,
                             disabled=role is None):
                    ss.onboarding_target_level, ss.onboarding_target_role = level, role
                    st.rerun()


def _render_path_card():
    now_l, now_r, goal_l, goal_r = _marks()
    steps = []
    if not now_l:
        steps.append(("open", "Now", "Not chosen yet",
                      "Pick a level, choose a role, then This is my current role"))
        if goal_l:
            steps.append(("goal", "Goal", _label(goal_l, goal_r), "Where you want to go"))
    else:
        levels = list(range(now_l, goal_l + 1)) if goal_l and goal_l > now_l else \
            [now_l] + ([goal_l] if goal_l and goal_l != now_l else [])
        for i, n in enumerate(levels):
            kind = "now" if i == 0 else ("goal" if i == len(levels) - 1 else "way")
            if kind == "now":
                steps.append(("now", "Now", _label(now_l, now_r), "Your current role"))
            elif kind == "goal":
                sub = f"Opens after the level{'s' if n - now_l > 1 else ''} below it" if n > now_l \
                    else "A level below where you are"
                steps.append(("goal", "Goal", _label(goal_l, goal_r), sub))
            else:
                steps.append(("way", "On the way", f"L{n} · {role_count_label(n)}", "A level you pass on the way"))
    if not goal_l:
        steps.append(("open", "Goal", "Not chosen yet", "Pick a level, choose a role, then Set as my goal"))

    items = "".join(
        f'<li class="{kind}"><span class="rail"><i></i>{"<s></s>" if i < len(steps) - 1 else ""}</span>'
        f'<span class="txt"><span class="k">{kicker}</span><b>{escape(title)}</b><span class="s">{sub}</span></span></li>'
        for i, (kind, kicker, title, sub) in enumerate(steps)
    )
    st.markdown(
        '<div class="gm-onb-path">'
        f'<div class="hd"><span class="k">Your path</span><span class="chip">{_climb(now_l, goal_l)}</span></div>'
        f'<ol>{items}</ol>'
        '<span class="foot">Your goal is saved to My Profile → Account. To change it later, open Onboarding again '
        'from there.</span>'
        '</div>',
        unsafe_allow_html=True,
    )


# ----------------------------------------------------------------------
# Step 3: the six units
# ----------------------------------------------------------------------
def _render_step_units():
    result = get_all_units()
    live = {}
    if result.get("success"):
        for u in result.get("units", []):
            code = u.get("unit_code", "")
            parts = code.split(".")
            if len(parts) >= 3:
                live[parts[-2]] = (code, u.get("title") or "")

    bar = "".join(f'<i class="{"target" if lv == 4 else ""}"></i>' for lv in range(1, 7))
    cards = []
    for short, en, id_title in UNITS:
        code, title = live.get(short, (short, id_title))
        cards.append(
            f'<article class="gm-onb-unit"><div class="row"><span class="code">{escape(code)}</span>'
            f'<span class="tg">Target C4</span></div><b>{en}</b><span lang="id" class="id">{escape(title or id_title)}</span>'
            f'<div class="bar" aria-hidden="true">{bar}</div><span class="cap">Measured in the Placement Test</span></article>'
        )
    st.markdown(
        '<section class="gm-onb-sec">'
        f'<div class="gm-onb-head"><span class="gm-onb-kick">Your first milestone · Level {ACTIVE_LEVEL} · {ACTIVE_ROLE}</span>'
        '<div role="heading" aria-level="1" class="gm-onb-h1">Six SKKNI units, one target each</div>'
        f'<p>Every unit needs C4 (Analyse). The Placement Test fills these bars; finish all six and Level '
        f'{ACTIVE_LEVEL + 1} opens next.</p></div>'
        f'<div class="gm-onb-units">{"".join(cards)}</div></section>',
        unsafe_allow_html=True,
    )


# ----------------------------------------------------------------------
# Step 4: how it works (the loop)
# ----------------------------------------------------------------------
def _render_step_loop():
    tools = "".join(f"<span>{t}</span>" for t in ("1 Read", "2 Practice", "3 Notes", "4 Reflect", "5 Discuss"))
    st.markdown(
        '<section class="gm-onb-sec">'
        '<div class="gm-onb-head"><div role="heading" aria-level="1" class="gm-onb-h1">How you get every unit to target</div>'
        '<p>A loop, not a fixed course. You always see which units are done and which still need work.</p></div>'
        '<div class="gm-onb-flow">'
        '<div class="box navy"><span class="k">1 · ONCE</span><b>Placement Test</b>'
        '<span>36 questions. Your starting level on all six units.</span></div>'
        '<span class="arr" aria-hidden="true">→</span>'
        '<div class="box teal"><span class="k">2 · YOUR GAP ONLY</span><b>Learn and practise</b>'
        f'<div class="tools">{tools}</div>'
        '<span>Plus an assistant on every page that explains without giving away answers.</span></div>'
        '<span class="arr" aria-hidden="true">→</span>'
        '<div class="box navy"><span class="k">3 · WHEN PRACTICE IS AT TARGET</span><b>Post-Test</b>'
        '<span>All six units again, to confirm.</span></div></div>'
        '<div class="gm-onb-flow">'
        '<div class="box reeval"><span class="ic"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" '
        'stroke="#0B1C2E" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<path d="M3 12a9 9 0 0 1 15.5-6.2L21 8"></path><path d="M21 3v5h-5"></path>'
        '<path d="M21 12a9 9 0 0 1-15.5 6.2L3 16"></path><path d="M3 21v-5h5"></path></svg></span>'
        '<span class="tx"><b>4 · Re-evaluation, until no gap is left</b><span>A unit still below target goes back '
        'to Practice. When it reaches target there, a short re-evaluation checks just that unit (6 questions); '
        'every other unit keeps its result. As many rounds as you need.</span></span></div>'
        '<div class="box done"><span class="k">5 · DONE</span><b>Training complete</b>'
        '<span>All six units at target. Data Analytics keeps your whole path.</span></div></div>'
        '</section>',
        unsafe_allow_html=True,
    )


# ----------------------------------------------------------------------
# Step 5: ready
# ----------------------------------------------------------------------
def _render_step_ready():
    ss = st.session_state
    target_role, target_level = ss.onboarding_target_role, ss.onboarding_target_level
    goal = escape(_label(target_level, target_role)) if target_role else \
        "Not chosen yet <em>· you can set it later in My Profile → Account</em>"
    checks = [
        ("ok", "✓", f"<b>Track:</b> Level {ACTIVE_LEVEL} · {ACTIVE_ROLE}"),
        ("ok" if target_role else "", "✓" if target_role else "–", f"<b>Goal:</b> {goal}"),
        ("", str(len(UNITS)), f"<b>Units to measure:</b> {UNIT_SHORTS}"),
    ]
    rows = "".join(f'<li><span class="tick {c}">{m}</span><span>{t}</span></li>' for c, m, t in checks)

    left, right = st.columns([3, 2], gap="medium")
    with left:
        st.markdown(
            f'<div class="gm-onb-head"><div role="heading" aria-level="1" class="gm-onb-h1">You\'re all set, {_first_name()}</div>'
            '<p>One last step before your path is personal: the Placement Test.</p></div>'
            f'<ul class="gm-onb-checks">{rows}</ul>',
            unsafe_allow_html=True,
        )
    with right:
        with st.container(key="gm_onb_go"):
            stats = "".join(
                f'<div><b>{v}</b><span>{t}</span></div>'
                for v, t in (("36", "questions, 6 per unit"), ("No", "time limit"),
                             ("Once", "it is not retaken"), ("C1–C6", "one per level"))
            )
            st.markdown(
                '<span class="gm-onb-go-k">Next · Placement Test</span>'
                '<b class="gm-onb-go-t">Find your starting level</b>'
                f'<div class="gm-onb-stats">{stats}</div>',
                unsafe_allow_html=True,
            )
            if st.button("Start the Placement Test", key="onb_r_test", type="primary", use_container_width=True):
                _finish_onboarding("test", target_role, target_level)
            if st.button("Explore the dashboard first", key="onb_r_profile", use_container_width=True):
                _finish_onboarding("profile", target_role, target_level)


# ----------------------------------------------------------------------
# Page
# ----------------------------------------------------------------------
_step = min(len(STEPS), max(1, int(st.session_state.onboarding_step or 1)))
st.markdown('<span class="gm-onb-page"></span>', unsafe_allow_html=True)
_side, _main = st.columns([1, 2.9], gap="large")
with _side:
    _render_side(_step)
with _main:
    with st.container(key="gm_onb_main"):
        _render_topbar(_step)
        {
            1: _render_step_welcome,
            2: _render_step_path,
            3: _render_step_units,
            4: _render_step_loop,
            5: _render_step_ready,
        }[_step]()
        _render_nav(_step)
