"""
Engagement page (My Profile -> Engagement).

Data: utils/engagement_api.get_engagement() (backend
services/engagement_service.py), fetched once per page visit and kept in
st.session_state.eg_data while the learner clicks around inside the page
(the page body is a fragment, so a click only reruns the page).

Sections, top to bottom:
  streak + weekly goal | next up for you
  study days (12-week calendar, click a day) | learning cycle balance
  badges (three levels each, computed from lifetime counts)
  where you stand (anonymous) | helping others

A study day is a day with real study (material, practice, test, notes,
reflection, discussion, assistant). Signing in alone doesn't count.
Styles: assets/css/main.css, section "Engagement".
"""

from datetime import date
from html import escape

import streamlit as st

from utils.engagement_api import get_engagement, set_weekly_goal

WD = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
GOALS = [3, 4, 5]
PERIODS = ["This week", "30 days", "12 weeks"]
BADGE_FILTERS = ["All", "Earned", "In progress"]
TIERS = ["Bronze", "Silver", "Gold"]
TIER_COLORS = [("#F6E5D6", "#8A4B1F", "#B8733D"), ("#E7ECF0", "#4B5A68", "#7D8C99"), ("#FFF1B8", "#6B4E00", "#E0A800")]
HEAT = ["#ECEBE4", "#CDE5EB", "#8CC3D0", "#3D97AC", "#0E6B85"]

# the five learning-cycle steps (Notes = cues written + self-tests)
STEPS = [
    ("read", "1", "Read", ("material", "materials")),
    ("practice", "2", "Practice", ("practice set", "practice sets")),
    ("notes", "3", "Notes", ("cue & test", "cues & tests")),
    ("reflect", "4", "Reflect", ("reflection", "reflections")),
    ("discuss", "5", "Discuss", ("post", "posts")),
]
TARGET_SHARE = {"read": 0.25, "practice": 0.25, "notes": 0.2, "reflect": 0.15, "discuss": 0.15}
# rows of the "selected day" panel
DAY_ROWS = [
    ("read", "1 Read", ("material", "materials")),
    ("practice", "2 Practice", ("practice set", "practice sets")),
    ("cue", "3 Notes", ("cue written", "cues written")),
    ("selftest", "3 Notes", ("self-test", "self-tests")),
    ("reflect", "4 Reflect", ("reflection", "reflections")),
    ("discuss", "5 Discuss", ("post", "posts")),
    ("test", "Test", ("test", "tests")),
    ("assist", "Assistant", ("question", "questions")),
]
STEP_CHIP = {"test": "Test", "read": "1 Read", "practice": "2 Practice", "notes": "3 Notes",
             "reflect": "4 Reflect", "discuss": "5 Discuss", "assist": "Assistant"}

ICONS = {
    "streak": "M12 3c1 3.5 5 5.5 5 10a5 5 0 0 1-10 0c0-2.5 1.5-4 2.5-5 .3 1.8 1.2 2.8 2.5 3.2C11.5 9 11 6 12 3z",
    "days": "M6 5h12a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2zM4 10h16M9 3v4M15 3v4",
    "mastery": "M12 4a8 8 0 1 1 0 16a8 8 0 1 1 0-16zM12 8a4 4 0 1 1 0 8a4 4 0 1 1 0-8zM12 11.2a.8.8 0 1 1 0 1.6a.8.8 0 1 1 0-1.6z",
    "read": "M4 5.5C6.5 4 9.5 4 12 5.5V20c-2.5-1.5-5.5-1.5-8 0zM20 5.5C17.5 4 14.5 4 12 5.5V20c2.5-1.5 5.5-1.5 8 0z",
    "practice": "M7 4h10a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3zM8 12l3 3 5-6",
    "notes": "M5 4h11l3 3v13H5zM9 9h6M9 13h6M9 17h3",
    "reflect": "M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0 0 12 3z",
    "help": "M3 5h11v8H7l-4 3zM17 9h4v8l-3-2h-6v-2",
    "assist": "M4 5h16v11H9l-5 4z",
}


# ============================================================================
# helpers
# ============================================================================

def _plural(n: int, words) -> str:
    return f"{n} {words[0] if n == 1 else words[1]}"


def _d(iso: str) -> date:
    return date.fromisoformat(iso[:10])


def _short(d: date) -> str:
    return f"{WD[d.weekday()][:3]} {d.day} {MON[d.month - 1]}"


def _range(a: date, b: date) -> str:
    if a == b:
        return f"{b.day} {MON[b.month - 1]}"
    if a.month == b.month:
        return f"{a.day}–{b.day} {MON[b.month - 1]}"
    return f"{a.day} {MON[a.month - 1]} – {b.day} {MON[b.month - 1]}"


def _step_count(day: dict, step: str) -> int:
    return day.get("cue", 0) + day.get("selftest", 0) if step == "notes" else day.get(step, 0)


def _go(action: dict):
    """Open the page an action points to (with its unit / mode where the page supports it).
    Also used by My Profile (components/user_profile.py) as go_to."""
    page, unit = action.get("page"), action.get("unit_code")
    if page == "chat":
        st.session_state["chatbot_widget_open"] = True
        st.rerun()
    if page == "notes":
        if unit:
            st.session_state.nb_unit_next = unit
        if action.get("mode"):
            st.session_state.nb_mode_next = action["mode"]
    elif page == "reflection_learning":
        st.session_state.refl_view_next = "form"  # the check-in shows at the top of the form
        if unit:
            st.session_state.refl_unit_hint = unit
    elif page == "discussion":
        if unit:
            st.session_state.disc_unit_next = unit
        st.session_state.disc_view = "list"
        if action.get("filter"):
            st.session_state.disc_filter = action["filter"]
    st.session_state.current_page = page
    st.rerun()


# ============================================================================
# entry point
# ============================================================================

def render_engagement():
    data = get_engagement()
    if not data.get("success"):
        st.error(f"Could not load your engagement data: {data.get('error', 'Unknown error')}")
        return
    st.session_state.eg_data = data
    _engagement_fragment()


@st.fragment
def _engagement_fragment():
    data = st.session_state.get("eg_data") or {}
    if not data.get("days"):
        st.error("Could not load your engagement data. Please reload the page.")
        return
    flash = st.session_state.pop("eg_flash", None)
    if flash:
        st.error(flash)

    st.markdown('<div class="gm-eg-page"></div>', unsafe_allow_html=True)
    top_l, top_r = st.columns([3, 2], gap="medium")
    with top_l:
        _hero(data)
    with top_r:
        _next_up(data)
    mid_l, mid_r = st.columns([3, 2], gap="medium")
    with mid_l:
        _study_days(data)
    with mid_r:
        _balance(data)
    _badges(data)
    low_l, low_r = st.columns([3, 2], gap="medium")
    with low_l:
        _peer(data)
    with low_r:
        _helping(data)


# ============================================================================
# streak + weekly goal
# ============================================================================

def _save_goal():
    data = st.session_state.get("eg_data") or {}
    value = st.session_state.get("gm_eg_goal")
    current = (data.get("goal") or {}).get("days", 3)
    if not value:  # clicked the chosen one again: keep it
        st.session_state.gm_eg_goal = f"{current} days"
        return
    result = set_weekly_goal(int(value.split()[0]))
    if result.get("success"):
        data["goal"] = result["goal"]
    else:
        st.session_state.gm_eg_goal = f"{current} days"
        st.session_state.eg_flash = f"Could not save your weekly goal: {result.get('error', 'Unknown error')}"


def _hero(data: dict):
    s, days = data["streak"], data["days"]
    today = _d(data["today"])
    goal = data["goal"]["days"]
    week, last_week = days[-7:], days[-14:-7]
    week_active = sum(1 for d in week if d["total"])
    last_week_active = sum(1 for d in last_week if d["total"])
    left = sum(1 for d in week if d["future"]) + (0 if s["active_today"] else 1)  # days still open this week
    never = not s["active_days_total"]

    if never:
        sub1, sub2, nudge = "No streak yet.", "Your first study day starts one.", "Study today to start your streak."
    else:
        last = _d(s["last_active"])
        last_txt = "today" if last == today else (f"yesterday, {_short(last)}" if (today - last).days == 1 else _short(last))
        sub1 = f'Longest: {_plural(s["longest"], ("day", "days"))} ({_range(_d(s["longest_start"]), _d(s["longest_end"]))})'
        sub2 = f"Last active: {last_txt}"
        if s["active_today"]:
            nudge = f'You studied today. Come back tomorrow to make it {s["current"] + 1}.'
        elif s["current"]:
            nudge = f'Study today to make it {s["current"] + 1}.'
        else:
            nudge = "Study today to start a new streak."

    if never:
        goal_msg = "Weeks run Monday to Sunday. Study today to get your first day."
    elif week_active >= goal:
        goal_msg = "Goal reached for this week. Anything more is a bonus."
    elif goal - week_active <= left:
        need = goal - week_active
        goal_msg = (f'{_plural(need, ("more day", "more days"))} to reach your goal'
                    + (", and today is the last day of this week." if left == 1 else f", with {left} days left this week."))
    else:
        goal_msg = f"This week can end at {week_active + left} of {goal} at most. A fresh week starts on Monday."

    dots = []
    for i, d in enumerate(week):
        dd = _d(d["date"])
        cls = "done" if d["total"] else ("today" if dd == today else ("future" if d["future"] else "miss"))
        check = ('<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#0B1C2E" stroke-width="3" '
                 'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12 5 5 9-10"/></svg>') if d["total"] else ""
        dots.append(f'<div class="dot"><span class="box {cls}" title="{_short(dd)}">{check}</span>'
                    f'<span class="lab{" now" if dd == today else ""}">{"Today" if dd == today else WD[i][:3]}</span></div>')

    flame = "#FFC600" if s["current"] else "#6E8196"
    with st.container(key="gm_eg_card_hero"):
        # streak and "this week" side by side; they wrap onto two rows when the card is narrow (CSS)
        with st.container(key="gm_eg_herorow"):
            st.markdown(
                f'<div class="gm-eg-streak"><span class="ic"><svg width="34" height="34" viewBox="0 0 24 24" fill="none" '
                f'stroke="{flame}" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><path d="{ICONS["streak"]}"/></svg></span>'
                f'<div><div class="num"><b>{s["current"]}</b><span>day streak</span></div>'
                f'<div class="sub">{escape(sub1)}<br>{escape(sub2)}</div><div class="nudge">{escape(nudge)}</div></div></div>',
                unsafe_allow_html=True)
            with st.container(key="gm_eg_weekbox"):
                st.markdown(
                    f'<div class="gm-eg-week"><div class="top"><div><div class="k">This week</div>'
                    f'<div class="h">{week_active} of {goal} days</div></div>'
                    f'<div class="last">{"" if never else "Last week: " + _plural(last_week_active, ("day", "days"))}</div></div>'
                    f'<div class="dots">{"".join(dots)}</div></div>',
                    unsafe_allow_html=True)
                with st.container(key="gm_eg_goalrow"):
                    st.markdown('<span class="gm-eg-goal-k">Weekly goal</span>', unsafe_allow_html=True)
                    if st.session_state.get("gm_eg_goal") not in [f"{g} days" for g in GOALS]:
                        st.session_state.gm_eg_goal = f"{goal} days" if goal in GOALS else "3 days"
                    st.segmented_control("Weekly goal", [f"{g} days" for g in GOALS], key="gm_eg_goal",
                                         on_change=_save_goal, label_visibility="collapsed")
                st.markdown(f'<div class="gm-eg-goal-msg">{escape(goal_msg)}</div>', unsafe_allow_html=True)
        st.markdown('<div class="gm-eg-foot">A day counts when you read, practice, use Notes, reflect, post in '
                    'Discussion or ask the assistant. Signing in alone does not count. Missing a day ends a streak, '
                    'but not your weekly goal.</div>', unsafe_allow_html=True)


# ============================================================================
# next up
# ============================================================================

def _next_up(data: dict):
    actions = data.get("next_up") or []
    with st.container(key="gm_eg_card_next"):
        st.markdown('<div class="gm-eg-h"><h3>Next up for you</h3>'
                    '<span>Picked from your tests, notes, reflections and Discussion</span></div>',
                    unsafe_allow_html=True)
        if not actions:
            st.markdown('<div class="gm-eg-none">You are all caught up. Keep your weekly goal going with a '
                        'material or a practice set.</div>', unsafe_allow_html=True)
        for i, a in enumerate(actions):
            # a flex row (CSS): text takes the room, the button keeps its own width
            with st.container(key=f"gm_eg_act_{i}"):
                st.markdown(
                    f'<div class="gm-eg-act"><span class="chip">{escape(STEP_CHIP.get(a["step"], a["step"]))}</span>'
                    f'<b>{escape(a["title"])}</b><span class="sub">{escape(a.get("sub", ""))}</span></div>',
                    unsafe_allow_html=True)
                if st.button(a["cta"], key=f"gm_eg_go_{i}"):
                    _go(a)


# ============================================================================
# study days (calendar)
# ============================================================================

def _pick_day(iso: str):
    st.session_state.eg_sel = iso


def _study_days(data: dict):
    days = data["days"]
    today = _d(data["today"])
    past = [d for d in days if not d["future"]]
    if st.session_state.get("eg_sel") not in {d["date"] for d in past}:
        active = [d for d in past if d["total"]]
        st.session_state.eg_sel = (active[-1] if active else past[-1])["date"]
    sel = st.session_state.eg_sel

    with st.container(key="gm_eg_card_days"):
        legend = "".join(f'<i style="background:{c}"></i>' for c in HEAT)
        st.markdown(
            '<div class="gm-eg-h row"><div><h3>Study days</h3><span>The last 12 weeks. Click a day to see what you did.</span></div>'
            f'<div class="gm-eg-legend" aria-hidden="true">Less {legend} More</div></div>',
            unsafe_allow_html=True)
        # calendar and day panel side by side; the panel wraps below when the card is narrow (CSS)
        with st.container(key="gm_eg_heatrow"):
            with st.container(key="gm_eg_grid"):
                st.markdown('<span class="gm-eg-gl"></span>', unsafe_allow_html=True)
                for lab in ["Mon", "", "Wed", "", "Fri", "", "Sun"]:
                    st.markdown(f'<span class="gm-eg-gl">{lab}</span>', unsafe_allow_html=True)
                for w in range(len(days) // 7):
                    week = days[w * 7:(w + 1) * 7]
                    month = next((MON[_d(d["date"]).month - 1] for d in week if _d(d["date"]).day == 1), "")
                    st.markdown(f'<span class="gm-eg-gm">{month}</span>', unsafe_allow_html=True)
                    for d in week:
                        dd = _d(d["date"])
                        if d["future"]:
                            st.markdown('<span class="gm-eg-fut"></span>', unsafe_allow_html=True)
                            continue
                        level = min(d["total"], 4)
                        key = (f"gm_eg_d{level}{'_sel' if d['date'] == sel else ''}{'_today' if dd == today else ''}"
                               f"_{d['date'].replace('-', '')}")
                        st.button(str(dd.day), key=key, on_click=_pick_day, args=(d["date"],))
            day = next(d for d in days if d["date"] == sel)
            dd = _d(sel)
            rows = "".join(f'<div class="r"><b>{lab}</b><span>{_plural(day[k], words)}</span></div>'
                           for k, lab, words in DAY_ROWS if day.get(k))
            if day["total"]:
                body = f'<div class="tot">{_plural(day["total"], ("action", "actions"))}</div>{rows}'
            else:
                body = f'<div class="empty">{"Nothing yet today." if dd == today else "No study on this day."}</div>'
            st.markdown(
                f'<div class="gm-eg-daypanel"><div class="k">Selected day</div>'
                f'<div class="date">{WD[dd.weekday()]}, {dd.day} {MON[dd.month - 1]}{" (today)" if dd == today else ""}</div>'
                f'{body}</div>', unsafe_allow_html=True)

        s = data["streak"]
        active_days = sum(1 for d in past if d["total"])
        per_wd = [0] * 7
        for d in past:
            per_wd[_d(d["date"]).weekday()] += d["total"]
        best_wd = WD[per_wd.index(max(per_wd))] if any(per_wd) else "–"
        longest = (f'{_plural(s["longest"], ("day", "days"))} ({_range(_d(s["longest_start"]), _d(s["longest_end"]))})'
                   if s["longest"] else "–")
        stats = [("Active days", f"{active_days} of {len(past)}"), ("Most active day", best_wd), ("Longest streak", longest)]
        st.markdown('<div class="gm-eg-stats">' + "".join(
            f'<div><span>{k}</span><b>{escape(v)}</b></div>' for k, v in stats) + '</div>', unsafe_allow_html=True)


# ============================================================================
# learning cycle balance
# ============================================================================

def _keep_period():
    if not st.session_state.get("gm_eg_period"):
        st.session_state.gm_eg_period = st.session_state.get("eg_period_last", "30 days")
    st.session_state.eg_period_last = st.session_state.gm_eg_period


def _balance(data: dict):
    past = [d for d in data["days"] if not d["future"]]
    never = not data["streak"]["active_days_total"]
    with st.container(key="gm_eg_card_bal"):
        st.session_state.setdefault("gm_eg_period", "30 days")
        period = st.session_state.gm_eg_period or "30 days"
        window = {"This week": data["days"][-7:], "30 days": past[-30:], "12 weeks": past}[period]
        window = [d for d in window if not d["future"]]
        phrase = {"This week": "this week", "30 days": "the last 30 days", "12 weeks": "the last 12 weeks"}[period]

        st.markdown(f'<div class="gm-eg-h"><h3>Learning cycle balance</h3>'
                    f'<span>How often you used each step in {phrase}</span></div>', unsafe_allow_html=True)
        st.segmented_control("Period", PERIODS, key="gm_eg_period", on_change=_keep_period, label_visibility="collapsed")

        sums = {step: sum(_step_count(d, step) for d in window) for step, *_ in STEPS}
        total = sum(sums.values())
        top = max(sums.values()) or 1
        weakest = min(STEPS, key=lambda s: sums[s[0]] / TARGET_SHARE[s[0]])[0] if total else None
        rows = "".join(
            f'<div class="r{" quiet" if step == weakest else ""}"><span class="chip"><code>{n}</code> {label}</span>'
            f'<span class="bar"><i style="width:{sums[step] / top * 100:.1f}%"></i></span>'
            f'<span class="v"><b>{sums[step]}</b> {words[0] if sums[step] == 1 else words[1]}</span></div>'
            for step, n, label, words in STEPS)
        assist = sum(d.get("assist", 0) for d in window)
        tests = sum(d.get("test", 0) for d in window)
        st.markdown(
            f'<div class="gm-eg-bal">{rows}</div>'
            f'<div class="gm-eg-note">Also in {phrase}: {_plural(assist, ("question", "questions"))} to the assistant'
            f'{", " + _plural(tests, ("test", "tests")) if tests else ""}. These support every step, so they are not '
            f'part of the balance.</div>', unsafe_allow_html=True)

        cues = sum(d.get("cue", 0) for d in window)
        selftests = sum(d.get("selftest", 0) for d in window)
        tips = {
            "read": ("Read is your quietest step", "Start each unit with its material, so practice questions do not "
                     "feel like guessing.", "Open Reading Materials", {"page": "reading_materials"}),
            "practice": ("You read more than you practice", "A short practice set right after reading shows what "
                         "actually stuck.", "Start a practice set", {"page": "practice"}),
            "notes": (("Your notes are rarely self-tested", "Cover the answer and try to recall it. That is what makes "
                       "notes worth keeping.", "Self-test my notes", {"page": "notes", "mode": "selftest"})
                      if cues and not selftests else
                      ("Notes is your quietest step", "Write a cue (a question) for something you just read, then "
                       "test yourself on it later.", "Open Notes", {"page": "notes"})),
            "reflect": ("Reflect is your quietest step", "Three minutes after a practice set helps you notice what "
                        "to change next time.", "Write a reflection", {"page": "reflection_learning"}),
            "discuss": ("Discuss is your quietest step", "Answer one question in a unit you have mastered. Explaining "
                        "it is a strong check of your own understanding.", "Open Discussion",
                        {"page": "discussion", "filter": "open"}),
        }
        if weakest:
            title, text, cta, target = tips[weakest]
        elif never:
            title, text, cta, target = ("Start with step 1, Read", "Open the first material of a unit. Practice, Notes, "
                                        "Reflect and Discuss build on it.", "Open Reading Materials", {"page": "reading_materials"})
        else:
            title, text, cta, target = ("Nothing in this period yet", "Pick up where you left off with a material or a "
                                        "practice set.", "Open Reading Materials", {"page": "reading_materials"})
        with st.container(key="gm_eg_tip"):
            st.markdown(f'<div class="gm-eg-tip"><b>{title}.</b> {text}</div>', unsafe_allow_html=True)
            if st.button(cta, key="gm_eg_tip_go"):
                _go(target)


# ============================================================================
# badges
# ============================================================================

def _badge_list(data: dict) -> list:
    t, s = data["totals"], data["streak"]
    mastered = sum(1 for u in data["units"] if u.get("status") == "Mastered")
    n_units = len(data["units"]) or 6
    defs = [
        ("streak", "Steady Streak", "Longest streak", s["longest"], (3, 7, 30), ("day", "days")),
        ("days", "Committed Learner", "Different days you studied", s["active_days_total"], (10, 30, 60), ("study day", "study days")),
        ("mastery", "Unit Mastery", "Units mastered", mastered, (1, 3, n_units), ("unit", "units")),
        ("read", "Curious Mind", "Materials opened", t.get("read", 0), (10, 25, 50), ("material", "materials")),
        ("practice", "Practice Pro", "Practice sets completed", t.get("practice", 0), (10, 25, 50), ("practice set", "practice sets")),
        ("notes", "Note Keeper", "Note cues self-tested", t.get("selftest", 0), (5, 15, 40), ("self-test", "self-tests")),
        ("reflect", "Reflective Learner", "Reflections written", t.get("reflect", 0), (3, 10, 25), ("reflection", "reflections")),
        ("help", "Helping Hand", "Answers given in Discussion", t.get("answers", 0), (1, 5, 15), ("answer", "answers")),
        ("assist", "Chatty Learner", "Questions to the assistant", t.get("assist", 0), (10, 25, 50), ("question", "questions")),
    ]
    out = []
    for key, name, what, v, tiers, words in defs:
        level = sum(1 for x in tiers if v >= x)
        prev = tiers[level - 1] if level else 0
        prog = 1.0 if level == 3 else max(0.0, min(1.0, (v - prev) / (tiers[level] - prev)))
        if level == 3:
            nxt = "All three levels earned"
        elif key == "streak":
            nxt = f"Reach a {tiers[level]}-day streak for {TIERS[level]}"
        else:
            nxt = f"{_plural(tiers[level] - v, ('more ' + words[0], 'more ' + words[1]))} for {TIERS[level]}"
        out.append({"key": key, "name": name, "what": what, "v": v, "tiers": tiers, "level": level,
                    "prog": prog, "next": nxt})
    return out


# shared with My Profile (components/user_profile.py)
go_to = _go
badge_list = _badge_list


def _badge_card(b: dict) -> str:
    level = b["level"]
    bg, fg = (TIER_COLORS[level - 1][0], TIER_COLORS[level - 1][1]) if level else ("#F1F1EC", "#8A8D92")
    segs, labs = "", ""
    for k in range(3):
        width = 100 if level > k else (b["prog"] * 100 if level == k else 0)
        segs += f'<span><i style="width:{width:.1f}%;background:{TIER_COLORS[k][2]}"></i></span>'
        labs += f'<span>{TIERS[k]} {b["tiers"][k]}</span>'
    return (
        f'<div class="gm-eg-badge{" got" if level else ""}{" gold" if level == 3 else ""}">'
        f'<span class="ic" style="background:{bg}"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" '
        f'stroke="{fg if level else "#9A9DA3"}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
        f'aria-hidden="true"><path d="{ICONS[b["key"]]}"/></svg></span>'
        f'<div class="body"><div class="t"><b>{b["name"]}</b>'
        f'<span class="lv" style="background:{bg};color:{fg}">{TIERS[level - 1] if level else "Not yet"}</span></div>'
        f'<div class="w">{b["what"]}: <b>{b["v"]}</b></div>'
        f'<div class="segs" aria-hidden="true">{segs}</div><div class="labs">{labs}</div>'
        f'<div class="n">{b["next"]}</div></div></div>')


def _keep_filter():
    if not st.session_state.get("gm_eg_bfilter"):  # clicked the chosen one again: keep it
        st.session_state.gm_eg_bfilter = st.session_state.get("eg_bfilter_last", "All")
    st.session_state.eg_bfilter_last = st.session_state.gm_eg_bfilter


def _badges(data: dict):
    badges = _badge_list(data)
    earned = sum(1 for b in badges if b["level"])
    levels = sum(b["level"] for b in badges)
    with st.container(key="gm_eg_card_badges"):
        h1, h2 = st.columns([3, 1.3], vertical_alignment="bottom")
        with h1:
            st.markdown(f'<div class="gm-eg-h"><h3>Badges</h3><span>{earned} of {len(badges)} badges earned · '
                        f'{levels} of {len(badges) * 3} levels</span></div>', unsafe_allow_html=True)
        with h2:
            st.session_state.setdefault("gm_eg_bfilter", "All")
            st.segmented_control("Show badges", BADGE_FILTERS, key="gm_eg_bfilter", label_visibility="collapsed",
                                 on_change=_keep_filter)
        flt = st.session_state.get("gm_eg_bfilter") or "All"

        open_ = [b for b in badges if b["level"] < 3]
        if open_:
            spot = max(open_, key=lambda b: b["prog"]) if any(b["prog"] for b in open_) else open_[0]
            text = spot["next"].rsplit(" for ", 1)[0]
            st.markdown(
                f'<div class="gm-eg-spot"><span class="k">Closest next</span>'
                f'<span class="t"><b>{spot["name"]} · {TIERS[spot["level"]]}</b> · {escape(text)}</span>'
                f'<span class="bar"><i style="width:{spot["prog"] * 100:.1f}%"></i></span></div>',
                unsafe_allow_html=True)
        shown = [b for b in badges if flt == "All" or (b["level"] > 0 if flt == "Earned" else b["level"] < 3)]
        if shown:
            st.markdown('<div class="gm-eg-badges">' + "".join(_badge_card(b) for b in shown) + '</div>',
                        unsafe_allow_html=True)
        else:
            st.markdown('<div class="gm-eg-none">No badges here yet.</div>', unsafe_allow_html=True)


# ============================================================================
# where you stand (anonymous) + helping others
# ============================================================================

def _peer(data: dict):
    p, units = data["peer"], data["units"]
    with st.container(key="gm_eg_card_peer"):
        st.markdown(
            '<div class="gm-eg-h row"><div><h3>Where you stand</h3><span>Compared with the other learners in this program. '
            'No names, and only you see your position.</span></div><span class="gm-eg-anon">'
            '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" '
            'aria-hidden="true"><path d="M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3"/></svg>Anonymous</span></div>',
            unsafe_allow_html=True)
        if not data.get("has_test") or p["learners"] < 2:
            msg = ("<b>Shows after your placement test.</b> It compares how many units you have mastered with the other "
                   "learners, so everyone is measured the same way.") if not data.get("has_test") else \
                  "<b>Unlocks when more learners have taken the placement test.</b> Until then there is no one to compare with."
            st.markdown(f'<div class="gm-eg-locked"><span class="ic"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" '
                        f'stroke="#6B6F76" stroke-width="2" aria-hidden="true"><path d="M5 20V10M10 20V4M15 20v-7M20 20v-4"/>'
                        f'</svg></span><div>{msg}</div></div>', unsafe_allow_html=True)
            return
        mine, total = p["mastered"], len(units)
        if mine and p["below_pct"]:
            head = (f'You have mastered <b>{mine} of {total} units</b>, more than <b>{p["below_pct"]}%</b> of the '
                    f'{p["learners"]} learners who took the placement test. The average is {p["average"]}.')
        elif mine:
            head = f'You have mastered <b>{mine} of {total} units</b>. The average among the {p["learners"]} learners is {p["average"]}.'
        else:
            head = (f'You have not mastered a unit yet. The average among the {p["learners"]} learners is '
                    f'{p["average"]}. Practice, then an evaluation on the Test page, moves units to Mastered.')
        dist = p["distribution"] or [0] * (total + 1)
        top = max(dist) or 1
        cols = "".join(
            f'<div class="c{" you" if k == mine else ""}">{"<em>You</em>" if k == mine else ""}<span>{n}</span>'
            f'<i style="height:{max(2, round(n / top * 96))}px"></i></div>' for k, n in enumerate(dist))
        labels = "".join(f"<span>{k}</span>" for k in range(len(dist)))
        rows = "".join(
            f'<div class="u"><div class="t"><span><code>{escape(u["short"])}</code> {escape(u["name"])}</span>'
            f'<span class="st {"ok" if u.get("status") == "Mastered" else "rem"}">You: {escape(u.get("status") or "–")}</span></div>'
            f'<div class="b"><span class="bar"><i style="width:{p["unit_pct"].get(u["code"], 0):.0f}%"></i></span>'
            f'<span class="pct">{p["unit_pct"].get(u["code"], 0):.0f}%</span></div></div>'
            for u in units)
        st.markdown(
            f'<div class="gm-eg-peerhead">{head}</div><div class="gm-eg-peer">'
            f'<div class="hist"><div class="cols">{cols}</div><div class="labels">{labels}</div>'
            f'<div class="cap">Units mastered (bars = number of learners)</div></div>'
            f'<div class="units"><div class="k">Learners who mastered each unit</div>{rows}</div></div>',
            unsafe_allow_html=True)


def _helping(data: dict):
    h = data["help"]
    mastered = [u for u in data["units"] if u.get("status") == "Mastered"]
    stats = [(h["answers"], "Answer given" if h["answers"] == 1 else "Answers given"),
             (h["best"], "Marked best answer"),
             (h["helpful"], "Found helpful by peers"),
             (h["questions"], "Question asked" if h["questions"] == 1 else "Questions asked")]
    with st.container(key="gm_eg_card_help"):
        st.markdown(
            '<div class="gm-eg-h"><h3>Helping others</h3><span>Your part in Discussion. Explaining something is a strong '
            'check that you understand it.</span></div><div class="gm-eg-helpstats">'
            + "".join(f'<div><b>{v}</b><span>{k}</span></div>' for v, k in stats) + '</div>',
            unsafe_allow_html=True)
        with st.container(key="gm_eg_helpbox"):
            target = None
            if h["open_units"]:
                u = h["open_units"][0]
                n = u["count"]
                text = (f'{_plural(n, ("question", "questions"))} in {escape(u["short"])} {escape(u["name"])} still '
                        f'{"needs" if n == 1 else "need"} an answer. You mastered this unit.')
                target, cta = {"page": "discussion", "unit_code": u["code"], "filter": "open"}, "Help a peer"
            elif mastered:
                text = "No open questions in your mastered units right now. Check back later, or share a tip in Discussion."
                target, cta = {"page": "discussion"}, "Open Discussion"
            else:
                text = ("When you master a unit, open questions from peers in that unit show up here, "
                        "so you know where you can help.")
            st.markdown(f'<div class="gm-eg-helptext">{text}</div>', unsafe_allow_html=True)
            if target and st.button(cta, key="gm_eg_help_go"):
                _go(target)
