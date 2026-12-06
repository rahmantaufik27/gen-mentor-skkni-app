"""
My Profile page - the post-login landing page (see pages/learner_profile.py).

Two tabs (a segmented control styled as tabs, so "Edit profile" can switch to
Account):
  - Overview: a welcome card, the one next step, the path (Placement Test ->
    learn and practice -> Post-Test), the six units with their Bloom level
    against the target, this week (streak / study days / badges), links to the
    other pages, and About GAMASKILL.
  - Account: profile (photo, name, read-only verified email), career target
    and password.

Data: utils/engagement_api.get_engagement() (next step, units with levels,
test stages, study days, badges - backend services/engagement_service.py)
and utils/profile_api.get_profile() (identity). Email is deliberately not
editable here (it's the login identifier; changing it safely needs its own
re-verification flow). Styles: assets/css/main.css, section "My Profile".
"""

import time
from datetime import date, datetime
from html import escape

import streamlit as st

from utils.profile_api import (
    get_profile, update_profile, change_password, upload_profile_photo, delete_profile_photo, profile_photo_url,
)
from utils.engagement_api import get_engagement
from utils.theme import avatar_initials
from components.engagement import go_to, badge_list

# The one SKKNI role with content today (data/skkni_ladder.py::ACTIVE_ROLE / ACTIVE_LEVEL).
ACTIVE_ROLE_LABEL = "Assistant Web Developer"
ACTIVE_LEVEL = 4
LADDER_LEVELS = [2, 3, 4, 5, 6, 7, 8, 9]
PHOTO_MAX_BYTES = 5 * 1024 * 1024  # the backend's request limit (app.py MAX_CONTENT_LENGTH)
TABS = ["Overview", "Account"]
WD = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

ABOUT_TEXT = (
    "GAMASKILL (Gateway for Adaptive Mastery and Advancement of Skills) follows Indonesia's SKKNI competency "
    "standard for programming. The Placement Test measures your level in six units on Bloom's scale (C1 to C6). "
    "Units below their target are Remedial: Reading Materials, Practice, Notes, Reflection and Discussion help you "
    "raise them, with the assistant ready to explain along the way. The Post-Test then confirms your progress."
)

LINKS = [
    ("learning_path", "Learning Path", "Materials, Practice, Notes, Reflection, Discussion"),
    ("data_analytics", "Data Analytics", "Your Test and Practice results"),
    ("engagement", "Engagement", "Streak, weekly goal and badges"),
    ("test", "Test", None),  # text depends on where the learner is
]
ICONS = {
    "learning_path": "M4 5.5C6.5 4 9.5 4 12 5.5V20c-2.5-1.5-5.5-1.5-8 0zM20 5.5C17.5 4 14.5 4 12 5.5V20c2.5-1.5 5.5-1.5 8 0z",
    "data_analytics": "M5 20V10M10 20V4M15 20v-7M20 20v-4",
    "engagement": "M4 16l5-5 4 4 7-7M14 8h6v6",
    "test": "M7 4h10a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3zM8 12l3 3 5-6",
    "role": "M4 8h16v11H4zM9 8V5h6v3",
    "check": "m5 12 5 5 9-10",
}


def _svg(path: str, size: int = 16, color: str = "currentColor", width: float = 2.2) -> str:
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="{color}" '
            f'stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            f'<path d="{path}"/></svg>')


def _d(iso):
    try:
        return datetime.fromisoformat(iso[:19]).date() if iso else None
    except ValueError:
        return None


def _day(d: date) -> str:
    return f"{d.day} {MON[d.month - 1]} {d.year}"


def _short(d: date) -> str:
    return f"{WD[d.weekday()]} {d.day} {MON[d.month - 1]}"


def _level_num(label, default=0) -> int:
    try:
        return int(str(label)[1:])
    except (TypeError, ValueError):
        return default


def _avatar(user: dict, size: int) -> str:
    """The uploaded photo, else the initials circle."""
    style = f"width:{size}px;height:{size}px;font-size:{round(size * 0.34)}px"
    if user.get("profile_photo_path"):
        src = profile_photo_url(user["id"], st.session_state.get("user_photo_v"))
        return f'<img class="gm-pf-avatar" style="{style}" src="{escape(src)}" alt="">'
    return f'<span class="gm-pf-avatar" style="{style}" aria-hidden="true">{escape(avatar_initials(user.get("full_name")))}</span>'


def _nav(page: str):
    st.session_state.current_page = page
    st.rerun()


# ============================================================================
# entry point
# ============================================================================

def render_profile_landing():
    """My Profile: the Overview and Account tabs."""
    if st.session_state.get("pf_tab_next") in TABS:
        st.session_state.pf_tab = st.session_state.pop("pf_tab_next")
    if st.session_state.get("pf_tab") not in TABS:
        st.session_state.pf_tab = "Overview"

    st.markdown('<div class="gm-pf-page"></div>', unsafe_allow_html=True)
    flash = st.session_state.pop("pf_flash", None)
    if flash:
        (st.success if flash[0] == "ok" else st.error)(flash[1])

    with st.container(key="gm_pf_tabs"):
        st.segmented_control("My Profile", TABS, key="pf_tab", on_change=_keep_tab, label_visibility="collapsed")

    result = get_profile()
    if not result.get("success"):
        st.error(f"Could not load your profile: {result.get('error', 'Unknown error')}")
        return
    user = result.get("user", {})
    if st.session_state.pf_tab == "Account":
        _account(user)
    else:
        _overview(user)


def _keep_tab():
    if st.session_state.get("pf_tab") not in TABS:  # clicked the open tab again: stay on it
        st.session_state.pf_tab = st.session_state.get("pf_tab_last", "Overview")
    st.session_state.pf_tab_last = st.session_state.pf_tab


# ============================================================================
# overview
# ============================================================================

def _overview(user: dict):
    eng = get_engagement()
    if not eng.get("success"):
        st.error(f"Could not load your progress: {eng.get('error', 'Unknown error')}")
        return
    today = _d(eng["today"]) or date.today()
    first = (user.get("full_name") or st.session_state.get("user_name") or "there").split()[0]

    left, right = st.columns([2, 3], gap="medium")
    with left:
        _welcome(user, eng, first, today)
    with right:
        _next_step(eng, today)
    _path(eng)
    _units(eng)
    left, right = st.columns([2, 3], gap="medium")
    with left:
        _this_week(eng)
    with right:
        _go_links(eng)
    with st.expander("About GAMASKILL"):
        st.markdown(ABOUT_TEXT)


def _welcome(user: dict, eng: dict, first: str, today: date):
    s = eng["streak"]
    last = _d(s.get("last_active"))
    joined = _d(user.get("created_at"))
    if not last:
        line = "Signed up today" if joined == today else "No study days yet"
    elif last == today:
        line = "Studied today"
    elif (today - last).days == 1:
        line = f"Last studied yesterday, {_short(last)}"
    else:
        line = f"Last studied {_short(last)}"
    role = user.get("target_role") or ACTIVE_ROLE_LABEL
    level = user.get("target_level") or ACTIVE_LEVEL
    greeting = f"Welcome to GAMASKILL, {first}" if not s["active_days_total"] else f"Good to see you, {first}"
    with st.container(key="gm_pf_card_me"):
        st.markdown(
            f'<div class="gm-pf-me">{_avatar(user, 64)}<div><h2>{escape(greeting)}</h2>'
            f'<span>{escape(line)}</span></div></div>'
            f'<div class="gm-pf-chips"><span class="role">{_svg(ICONS["role"], 14)}{escape(role)}</span>'
            f'<span class="lvl">SKKNI level {escape(str(level))}</span>'
            f'<span class="since">{"Member since " + _day(joined) if joined else ""}</span></div>',
            unsafe_allow_html=True)
        if st.button("Edit profile", key="gm_pf_edit"):
            st.session_state.pf_tab_next = "Account"
            st.rerun()


def _next_step(eng: dict, today: date):
    actions = eng.get("next_up") or []
    s = eng["streak"]
    last = _d(s.get("last_active"))
    if not s["active_days_total"]:
        kicker = "Your first step"
    elif last and (today - last).days >= 3:
        kicker = f"Welcome back · {(today - last).days} days since you last studied"
    else:
        kicker = "Pick up where you left off"
    action = actions[0] if actions else None
    units = {u["code"]: u for u in eng.get("units", [])}
    cta = action["cta"] if action else "Open Learning Path"
    if action and action["step"] == "practice" and action.get("unit_code") in units:
        u = units[action["unit_code"]]
        target = _level_num(u.get("target"), 4)
        gap = target - (u.get("level") or 0)
        title = f'{u["short"]} {u["name"]} is at {u.get("level_label") or "C1"}'
        text = (f'{gap} level{"s" if gap != 1 else ""} to go before it counts as Mastered. '
                + ("A short practice set today also keeps your streak going." if s["current"] and not s["active_today"]
                   else "A short practice set is the quickest way up."))
        cta = f'Practice {u["short"]}'
    elif action:
        title, text = action["title"], action.get("sub", "")
        if action["step"] == "test" and not eng.get("has_test"):
            title, cta = "Take the Placement Test", "Start the Placement Test"
            text = ("It measures your starting level in all six units, so your path skips what you already know "
                    "and starts on what needs work.")
    else:
        kicker, title = "All caught up", "Nothing urgent right now"
        text = "Keep your weekly goal going with a material or a practice set."
    with st.container(key="gm_pf_card_next"):
        st.markdown(f'<div class="gm-pf-next"><div class="k">{escape(kicker)}</div><div class="t">{escape(title)}</div>'
                    f'<div class="x">{escape(text)}</div></div>', unsafe_allow_html=True)
        with st.container(key="gm_pf_nextbtns"):
            if st.button(cta, key="gm_pf_next_go"):
                if action:
                    go_to(action)
                _nav("learning_path")
            if st.button("See all suggestions", key="gm_pf_next_more"):
                _nav("engagement")


def _path(eng: dict):
    t, units = eng.get("tests") or {}, eng.get("units", [])
    at_target = sum(1 for u in units if u.get("status") == "Mastered" or u.get("practice_ok"))
    blocking = [u["short"] for u in units if u["code"] in set(t.get("blocking") or [])]
    names = ", ".join(blocking[:-1]) + (" and " if len(blocking) > 1 else "") + (blocking[-1] if blocking else "")

    def stage(n, title, chip, text, state, bar=None):
        dot = _svg(ICONS["check"], 16, "#fff", 3) if state == "done" else str(n)
        barh = f'<div class="bar"><i style="width:{bar:.0f}%"></i></div>' if bar is not None else ""
        return (f'<div class="st {state}"><div class="h"><span class="dot">{dot}</span><b>{title}</b>'
                f'<span class="chip">{escape(chip)}</span></div><div class="x">{escape(text)}</div>{barh}</div>')

    pre = _d(t.get("pre_date"))
    post = _d(t.get("post_date"))
    if not t.get("pre_done"):
        stages = [stage(1, "Placement Test", "Start here", "Measures your starting level in all six units. You take it once.", "now"),
                  stage(2, "Learn and practice", "Next", "Reading, Practice, Notes, Reflection and Discussion, focused on the units that need work.", "later"),
                  stage(3, "Post-Test", "Later", "Opens when Practice brings every unit up to its target.", "later")]
    elif t.get("post_done") and t.get("training_complete"):
        stages = [stage(1, "Placement Test", f"Done {pre.day} {MON[pre.month - 1]}" if pre else "Done", "Measured your starting level in all six units.", "done"),
                  stage(2, "Learn and practice", "Done", "Every unit reached its target in Practice.", "done"),
                  stage(3, "Post-Test", f"Done {post.day} {MON[post.month - 1]}" if post else "Done", "You finished the path. Your results are in Data Analytics.", "done")]
    elif t.get("post_done"):
        # Post-Test taken, some units still below target: Practice them, then a re-evaluation of just those
        ready = t.get("reeval_available")
        nxt = t.get("next_label") or "The re-evaluation"
        stages = [stage(1, "Placement Test", f"Done {pre.day} {MON[pre.month - 1]}" if pre else "Done", "Measured your starting level in all six units.", "done"),
                  stage(2, "Learn and practice", "Done" if ready else "Now",
                        "The units below target reached it in Practice." if ready
                        else f"{at_target} of {len(units)} units at target. Practise {names} to bring {'it' if len(blocking) == 1 else 'them'} up.",
                        "done" if ready else "now", None if ready else at_target / max(len(units), 1) * 100),
                  stage(3, "Post-Test, then re-evaluation", f"{nxt} open" if ready else f"{nxt} locked",
                        f"Post-Test done. Take {nxt} now: it checks only the units that were below target." if ready
                        else f"Post-Test done. {nxt} opens when Practice brings {names} up to target.",
                        "now" if ready else "later")]
    else:
        ready = t.get("post_available")
        stages = [stage(1, "Placement Test", f"Done {pre.day} {MON[pre.month - 1]}" if pre else "Done", "Measured your starting level in all six units.", "done"),
                  stage(2, "Learn and practice", "Done" if ready else "Now",
                        f"{at_target} of {len(units)} units at target. Reading, Practice, Notes, Reflection and Discussion raise the rest."
                        if not ready else "Every unit reached its target in Practice.",
                        "done" if ready else "now", None if ready else at_target / max(len(units), 1) * 100),
                  stage(3, "Post-Test", "Open" if ready else "Locked",
                        "Take it now to confirm your progress." if ready else f"Opens when Practice brings {names} up to target.",
                        "now" if ready else "later")]
    with st.container(key="gm_pf_path"):
        st.markdown('<div class="gm-pf-h"><h3>Your path</h3><span>Three stages. You are on the highlighted one.</span></div>'
                    f'<div class="gm-pf-stages">{"".join(stages)}</div>', unsafe_allow_html=True)


def _units(eng: dict):
    units = eng.get("units", [])
    with st.container(key="gm_pf_units"):
        st.markdown(
            '<div class="gm-pf-h row"><div><h3>Your six units</h3><span>Your level from the Test on Bloom\'s scale '
            '(C1 to C6). A unit is Mastered at its target, C4.</span></div><div class="gm-pf-legend" aria-hidden="true">'
            '<span><i style="background:#1C7A4D"></i>Mastered</span><span><i style="background:#0E7490"></i>On target in Practice</span>'
            '<span><i style="background:#E0A800"></i>Remedial</span><span><i class="tl"></i>Target</span></div></div>',
            unsafe_allow_html=True)
        for row in range(0, len(units), 3):
            cols = st.columns(3, gap="small")
            for col, u in zip(cols, units[row:row + 3]):
                with col, st.container(key=f"gm_pf_unit_{u['short']}"):
                    nxt = (eng.get("tests") or {}).get("next_label") or "Post-Test"
                    _unit_card(u, eng.get("has_test"), f"the {nxt}" if nxt == "Post-Test" else nxt)


def _unit_card(u: dict, has_test: bool, next_eval: str = "the Post-Test"):
    target = _level_num(u.get("target"), 4)
    level = u.get("level") or 0
    if not has_test:
        status, cls, color = "Not tested yet", "none", "#EEEDE6"
        text, cta, page = "Shows after the Placement Test", "Preview", "reading_materials"
    elif u.get("status") == "Mastered":
        status, cls, color = "Mastered", "ok", "#1C7A4D"
        text = f'{u.get("level_label")} · {"above" if level > target else "at"} target'
        cta, page = "Read more", "reading_materials"
    elif u.get("practice_ok"):
        status, cls, color = "On target in Practice", "prac", "#0E7490"
        text, cta, page = f'{u.get("level_label")} in the Test · ready for {next_eval}', "Read more", "reading_materials"
    else:
        status, cls, color = "Remedial", "rem", "#E0A800"
        gap = target - level
        text, cta, page = f'{u.get("level_label") or "C1"} · {gap} level{"s" if gap != 1 else ""} to go', "Practice", "practice"
    cells = "".join(
        f'<span style="background:{color if k <= level else "#EEEDE6"}"{" class=t" if k == target else ""}></span>'
        for k in range(1, 7))
    labels = "".join(f'<span{" class=t" if k == target else ""}>C{k}</span>' for k in range(1, 7))
    st.markdown(
        f'<div class="gm-pf-unit"><div class="top"><div><code>{escape(u["short"])}</code><b>{escape(u["name"])}</b></div>'
        f'<span class="chip {cls}">{status}</span></div><div class="cells" aria-hidden="true">{cells}</div>'
        f'<div class="labs" aria-hidden="true">{labels}</div><div class="lv">{escape(text)}</div></div>',
        unsafe_allow_html=True)
    if st.button(cta, key=f"gm_pf_ugo_{u['short']}"):
        _nav(page)


def _this_week(eng: dict):
    s, days = eng["streak"], eng["days"]
    week_active = sum(1 for d in days[-7:] if d["total"])
    goal = (eng.get("goal") or {}).get("days", 3)
    badges = badge_list(eng)
    stats = [(str(s["current"]), "day streak"), (f"{week_active} of {goal}", "study days"),
             (f'{sum(1 for b in badges if b["level"])} of {len(badges)}', "badges")]
    with st.container(key="gm_pf_card_week"):
        st.markdown('<div class="gm-pf-h"><h3>This week</h3></div><div class="gm-pf-week">'
                    + "".join(f"<div><b>{v}</b><span>{k}</span></div>" for v, k in stats) + "</div>",
                    unsafe_allow_html=True)
        if st.button("Open Engagement", key="gm_pf_week_go"):
            _nav("engagement")


def _go_links(eng: dict):
    t = eng.get("tests") or {}
    test_text = ("Take the Placement Test" if not t.get("pre_done") else "The Post-Test is open" if t.get("post_available")
                 else f"{t.get('next_label') or 'The re-evaluation'} is open" if t.get("reeval_available")
                 else "Your results are in Data Analytics" if t.get("training_complete")
                 else f"{t.get('next_label') or 'The re-evaluation'} opens after Practice" if t.get("post_done")
                 else "The Post-Test opens after Practice")
    with st.container(key="gm_pf_card_goto"):
        st.markdown('<div class="gm-pf-h"><h3>Go to</h3></div>', unsafe_allow_html=True)
        for row in range(0, len(LINKS), 2):
            cols = st.columns(2, gap="small")
            for col, (page, title, text) in zip(cols, LINKS[row:row + 2]):
                with col, st.container(key=f"gm_pf_link_{page}"):
                    st.markdown(
                        f'<div class="gm-pf-link"><span class="ic">{_svg(ICONS[page], 18, "#FFC600")}</span>'
                        f'<span class="tx"><b>{title}</b><span>{escape(text or test_text)}</span></span>'
                        f'{_svg("m9 6 6 6-6 6", 16, "#6B6F76", 2.4)}</div>', unsafe_allow_html=True)
                    # the whole card is this button (stretched over it by CSS); its label is the page name
                    if st.button(title, key=f"gm_pf_linkbtn_{page}"):
                        _nav(page)


# ============================================================================
# account
# ============================================================================

def _account(user: dict):
    left, right = st.columns([3, 2], gap="medium")
    with left:
        with st.container(key="gm_pf_box_profile"):
            st.markdown('<div class="gm-pf-h"><h3>Profile</h3><span>How you appear in Discussion and on your '
                        'account.</span></div>', unsafe_allow_html=True)
            _photo(user)
            _identity(user)
    with right:
        _career(user)
        _password()


def _photo(user: dict):
    has_photo = bool(user.get("profile_photo_path"))
    with st.container(key="gm_pf_photorow"):
        st.markdown(_avatar(user, 96), unsafe_allow_html=True)
        with st.container(key="gm_pf_photobtns"):
            if st.button("Upload new photo", key="gm_pf_photo_up"):
                st.session_state.pf_photo_open = not st.session_state.get("pf_photo_open", False)
                st.rerun()
            if has_photo and st.button("Remove photo", key="gm_pf_photo_rm"):
                res = delete_profile_photo()
                if res.get("success"):
                    st.session_state.user_photo = None
                    st.session_state.pf_flash = ("ok", "Photo removed.")
                else:
                    st.session_state.pf_flash = ("error", f"Could not remove the photo: {res.get('error', 'error')}")
                st.rerun()
            st.markdown('<span class="gm-pf-hint">PNG or JPG, up to 5 MB. A square photo works best.</span>',
                        unsafe_allow_html=True)
    if st.session_state.get("pf_photo_open"):
        with st.container(key="gm_pf_drop"):
            uploaded = st.file_uploader("Upload a new photo", type=["png", "jpg", "jpeg"], key="profile_photo_uploader",
                                        label_visibility="collapsed")
            if uploaded is not None and uploaded.size > PHOTO_MAX_BYTES:
                st.error("That photo is larger than 5 MB. Please choose a smaller one.")
            elif uploaded is not None and st.button("Save photo", key="gm_pf_photo_save"):
                res = upload_profile_photo(uploaded.getvalue(), uploaded.name, uploaded.type or "image/jpeg")
                if res.get("success"):
                    st.session_state.user_photo = res.get("filename")
                    st.session_state.user_photo_v = int(time.time())  # the header and this page load the new file
                    st.session_state.pf_photo_open = False
                    st.session_state.pf_flash = ("ok", "Photo updated.")
                else:
                    st.session_state.pf_flash = ("error", f"Could not upload the photo: {res.get('error', 'error')}")
                st.rerun()


def _identity(user: dict):
    joined = _d(user.get("created_at"))
    with st.form("profile_identity_form", border=False):
        c1, c2 = st.columns(2, gap="medium")
        with c1:
            full_name = st.text_input("Full name", value=user.get("full_name", ""))
        with c2:
            verified = (f'<span class="gm-pf-verified">{_svg(ICONS["check"], 12, "currentColor", 3)}Verified</span>'
                        if user.get("email_verified") else "")
            st.markdown(f'<div class="gm-pf-label">Email {verified}</div>', unsafe_allow_html=True)
            st.text_input("Email", value=user.get("email", ""), disabled=True, label_visibility="collapsed")
            st.markdown('<span class="gm-pf-hint">You sign in with this address, so it can\'t be changed here.</span>',
                        unsafe_allow_html=True)
        with st.container(key="gm_pf_savebar"):
            submitted = st.form_submit_button("Save changes")
            st.markdown(f'<span class="gm-pf-hint">{"Member since " + _day(joined) if joined else ""}</span>',
                        unsafe_allow_html=True)
    if submitted:
        name = full_name.strip()
        if not name:
            st.session_state.pf_flash = ("error", "Your name can't be empty.")
        elif name == (user.get("full_name") or "").strip():
            st.session_state.pf_flash = ("ok", "Nothing to save: your name is unchanged.")
        else:
            res = update_profile(name)
            if res.get("success"):
                st.session_state.user_name = name  # the header chip reads this
                st.session_state.pf_flash = ("ok", "Profile updated.")
            else:
                st.session_state.pf_flash = ("error", f"Could not update your profile: {res.get('error', 'error')}")
        st.rerun()


def _career(user: dict):
    chosen = bool(user.get("target_role"))
    role = user.get("target_role") or ACTIVE_ROLE_LABEL
    level = user.get("target_level") or ACTIVE_LEVEL
    steps = "".join(f'<span class="{"on" if lv == level else ("past" if lv < level else "")}"></span>' for lv in LADDER_LEVELS)
    labels = "".join(f'<span class="{"on" if lv == level else ""}">L{lv}</span>' for lv in LADDER_LEVELS)
    track = f"Level {ACTIVE_LEVEL}, {ACTIVE_ROLE_LABEL}"
    if not chosen:
        note = (f"Not chosen yet. Your six units come from {track}, the track with learning content today. "
                "You can pick your target in Onboarding.")
    elif level == ACTIVE_LEVEL:
        note = f"Your six units come from {track}, the track with learning content today."
    else:
        note = (f"Your six units come from {track}, the track with learning content today. "
                "Other levels are shown in Onboarding as a preview.")
    with st.container(key="gm_pf_box_career"):
        st.markdown(
            '<div class="gm-pf-h"><h3>Career target</h3><span>Your goal, chosen in Onboarding.</span></div>'
            f'<div class="gm-pf-role"><span class="ic">{_svg(ICONS["role"], 20, "#FFC600")}</span>'
            f'<div><b>{escape(role)}</b><span>SKKNI level {escape(str(level))} · Digital Product Development</span></div></div>'
            f'<div class="gm-pf-ladder" aria-hidden="true"><div class="steps">{steps}</div><div class="labs">{labels}</div></div>'
            f'<div class="gm-pf-hint">{note}</div>', unsafe_allow_html=True)
        if st.button("Review in Onboarding", key="gm_pf_onboarding"):
            _nav("onboarding")


@st.fragment
def _password():
    """Its own fragment, so the checklist updates as each field is left without
    reloading the page (and a click right after typing isn't lost)."""
    with st.container(key="gm_pf_box_password"):
        st.markdown('<div class="gm-pf-h"><h3>Password</h3><span>Type your current password, then the new one '
                    'twice.</span></div>', unsafe_allow_html=True)
        st.text_input("Current password", type="password", key="pf_pw_cur", autocomplete="current-password")
        st.text_input("New password", type="password", key="pf_pw_new", autocomplete="new-password")
        st.text_input("New password again", type="password", key="pf_pw_new2", autocomplete="new-password")
        cur, new, new2 = (st.session_state.get(k, "") for k in ("pf_pw_cur", "pf_pw_new", "pf_pw_new2"))
        rules = [(len(new) >= 8, "At least 8 characters"),
                 (bool(new) and new != cur, "Different from your current password"),
                 (bool(new) and new == new2, "Both new passwords match")]
        st.markdown('<ul class="gm-pf-rules">' + "".join(
            f'<li class="{"ok" if ok else ""}">{_svg(ICONS["check"], 14, "currentColor", 3) if ok else "<i></i>"}{text}</li>'
            for ok, text in rules) + "</ul>", unsafe_allow_html=True)
        st.button("Update password", key="gm_pf_pw_go", on_click=_save_password)
        msg = st.session_state.pop("pf_pw_msg", None)
        if msg:
            (st.success if msg[0] == "ok" else st.error)(msg[1])


def _save_password():
    cur, new, new2 = (st.session_state.get(k, "") for k in ("pf_pw_cur", "pf_pw_new", "pf_pw_new2"))
    if not cur or not new:
        st.session_state.pf_pw_msg = ("error", "Fill in your current password and the new one.")
    elif len(new) < 8:
        st.session_state.pf_pw_msg = ("error", "The new password needs at least 8 characters.")
    elif new == cur:
        st.session_state.pf_pw_msg = ("error", "The new password must be different from the current one.")
    elif new != new2:
        st.session_state.pf_pw_msg = ("error", "The two new passwords don't match.")
    else:
        res = change_password(cur, new)
        if res.get("success"):
            for k in ("pf_pw_cur", "pf_pw_new", "pf_pw_new2"):
                st.session_state[k] = ""
            st.session_state.pf_pw_msg = ("ok", "Password updated.")
        else:
            st.session_state.pf_pw_msg = ("error", f"Could not change your password: {res.get('error', 'error')}")
