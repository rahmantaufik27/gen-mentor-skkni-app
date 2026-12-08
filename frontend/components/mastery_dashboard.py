"""
Data Analytics + Engagement pages - the performance/behavioral dashboards
that used to live under My Profile before it became a pure account-identity
page (see components/user_profile.py). Two public entry points:

  - render_data_analytics(): the proactive nudge banner + Test Analytics
    (Pre-Test/Practice/Post-Test tabs).
  - render_engagement(): the Engagement page, now in components/engagement.py
    (streak + weekly goal, study days, learning cycle balance, badges,
    anonymous peer standing); re-exported here for existing imports.

Test Analytics renders unconditionally from whatever the backend's
/api/quiz/mastery-summary endpoint returns - including the "never taken a
test" default state - so this component never needs to know how mastery is
computed. If the inference algorithm behind that endpoint changes later,
nothing here has to change.

Practice Analytics is backed by /api/practice/analytics (total completed
sessions + a per-unit Knowledge Level snapshot for each session - see
backend/services/practice_service.py::get_practice_analytics). It never
reads from quiz_attempts/user_mastery_level - Test remains the sole source
of mastery truth; this section only visualizes Practice's own history.
"""

from datetime import datetime

import streamlit as st

from utils.quiz_api import get_mastery_summary, get_unit_code_map
from utils.practice_api import get_learning_path_stats
from utils.theme import SUCCESS, ACCENT
from components.test_analytics_view import render_test_analytics
from components.engagement import render_engagement  # noqa: F401  (re-exported)

# Charts use the brand palette's success/accent colors so status coloring
# stays consistent with the rest of the UI (see utils/theme.py). Remedial
# uses ACCENT rather than PRIMARY - PRIMARY is the navy brand/nav color now,
# not an attention color, so it no longer reads as "needs work" next to
# Mastered's green the way the old red PRIMARY did.
STATUS_COLORS = {
    "Mastered": SUCCESS,
    "Remedial": ACCENT,
}

# Matches services/mastery_inference.py::BLOOM_LEVELS - kept as a small local
# mapping since the frontend never imports backend modules directly.
BLOOM_LEVELS = ["C1", "C2", "C3", "C4", "C5", "C6"]


def _level_rank(level) -> int:
    """Ordinal rank of a Bloom level (C1=1 ... C6=6); 0 if unset/unrecognized."""
    if not level:
        return 0
    try:
        return BLOOM_LEVELS.index(str(level).upper()) + 1
    except ValueError:
        return 0


def _get_code_map() -> dict:
    """Truncated -> full unit_code map (see utils/quiz_api.py::get_unit_code_map). Falls back to
    an empty map on failure so callers can always .get(code, code) without special-casing errors."""
    result = get_unit_code_map()
    return result.get("unit_codes", {}) if result.get("success") else {}


def render_data_analytics():
    """Render the Data Analytics page: Test Analytics (Pre-Test/Practice/
    Post-Test). The nudge banner that used to open this page now lives on
    My Profile's Overview tab instead - see render_nudge_banner below and
    components/user_profile.py."""
    code_map = _get_code_map()

    render_test_analytics(code_map)


def render_nudge_banner():
    """
    One context-aware banner - the first thing a user sees on login, on My
    Profile's Overview tab (see components/user_profile.py; My Profile is
    the post-login landing page, pages/learner_profile.py). Picks the
    single most relevant message instead of stacking several:

      1. Never done anything substantive yet -> point them at a first step.
      2. Away for a few days -> welcome back + resume prompt.
      3. Still has Remedial units -> nudge toward Practice.
      4. Otherwise (recently active, nothing Remedial) -> quiet positive
         reinforcement of their streak, or nothing at all with no streak.

    Deliberately measures "last substantive activity" from Materials/
    Chatbot/Practice/Test timestamps, NOT last_active_date/login - logging
    in to view this very page always counts as "active today" (see
    services/learning_path_stats_service.py::ACTIVITY_LOGIN), so a
    login-based signal would never actually detect a gap.
    """
    stats = get_learning_path_stats()
    if not stats.get("success"):
        return  # nudges are a nice-to-have; never block the dashboard on this

    substantive_dates = [
        stats.get("latest_material_activity"),
        stats.get("latest_chatbot_interaction"),
        stats.get("latest_practice_interaction"),
        stats.get("latest_test_interaction"),
    ]
    substantive_dates = [d for d in substantive_dates if d]

    mastery = get_mastery_summary()
    remedial_units = None
    has_completed_test = False
    if mastery.get("success"):
        remedial_units = len(mastery.get("effective_remedial_units", []))
        has_completed_test = bool(mastery.get("pre_test_completed") or mastery.get("post_test_completed"))

    if not substantive_dates:
        st.info(
            "👋 **Welcome!** Get started with a **Placement Test**, or browse **Reading Materials** "
            "for a quick first look."
        )
        return

    days_since = (datetime.now() - max(datetime.fromisoformat(d) for d in substantive_dates)).days

    if days_since >= 3:
        message = f"⏰ It's been **{days_since} days** since your last study session. "
        if remedial_units:
            message += (
                f"You still have **{remedial_units} unit(s)** to master - "
                "jump back into Practice or Reading Materials."
            )
        else:
            message += "Come back and keep your momentum going!"
        st.warning(
            message
        )
    elif remedial_units is not None and remedial_units > 0:
        st.info(
            f"🎯 You have **{remedial_units} unit(s)** still Remedial. "
            "Keep practicing to move them to Mastered."
        )
    else:
        streak = stats.get("current_streak_days", 0)
        if streak >= 2:
            if has_completed_test and remedial_units == 0:
                st.success(f"🔥 **{streak}-day streak!** No Practice recommendations remain. Great consistency.")
            else:
                st.success(f"🔥 **{streak}-day streak!** Great consistency, keep learning.")
