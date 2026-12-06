"""
Engagement page data (My Profile -> Engagement), in one call:
GET /api/engagement -> get_engagement().

A "study day" is a day with at least one of: a material opened, a Practice
set or Test finished, a note cue written, a note self-test, a reflection, a
Discussion post, or a question to the assistant. Signing in alone does not
count.

The page shows:
  days      the last 12 weeks, Monday to Sunday, ending with this week;
            per day a count for each kind of study (KINDS)
  streak    current and longest run of study days, last study day
  goal      the learner's weekly goal (study days per week, default 3)
  totals    lifetime counts per kind, for the badges (computed on the page;
            the counts only go up, so badges need no storage)
  units     the six units with the learner's Test result for each
  peer      anonymous standing: how many learners mastered 0..6 units and
            the share of learners who mastered each unit (counts only)
  help      the learner's part in Discussion + open questions in units they
            mastered
  next_up   up to 4 suggested actions, each with where it leads

Everything is read-only except the weekly goal (user_engagement_settings,
migrations/022_engagement.py). Every query is scoped to the learner's own
user_id; the peer part never returns anyone else's data.
"""

import json
import os
from datetime import date, timedelta
from typing import Dict, List, Optional

from config.database import execute_query
from services.learning_path_stats_service import (
    LearningPathStatsService, ACTIVITY_MATERIAL_VIEW, ACTIVITY_CHATBOT_PROMPT, ACTIVITY_NOTE_SELFTEST,
)
from services.mastery_service import MASTERED

KINDS = ("read", "practice", "test", "cue", "selftest", "reflect", "discuss", "assist")
WEEKS = 12
GOAL_DEFAULT = 3
PLAN_KEY = "reflect_immediate_application"   # "This week I will..." (see data/reflection_questions.json)
FOLLOWUP_KEY = "followup_status"
MAX_ACTIONS = 4

_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "reflection_questions.json")


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


class EngagementService:
    def __init__(self, stats_service: Optional[LearningPathStatsService] = None):
        # reuses the stats service's mastery (Test results) and peer benchmark
        self.stats = stats_service or LearningPathStatsService()
        self._unit_cfg: Optional[List[Dict]] = None

    # -- helpers -------------------------------------------------------------

    def _units(self) -> List[Dict]:
        """The six units (full code, short code, name), same list as Reflection/Discussion."""
        if self._unit_cfg is None:
            with open(_CONFIG_PATH, encoding="utf-8") as f:
                cfg = json.load(f)
            self._unit_cfg = [{"code": u["code"], "short": u["short"], "name": u["name"]} for u in cfg.get("units", [])]
        return self._unit_cfg

    @staticmethod
    def _truncated(code: str) -> str:
        """J.620100.005.02 -> J.620100.005 (the form mastery results use)."""
        return ".".join((code or "").split(".")[:3])

    def _per_day(self, user_id: str) -> Dict[date, Dict[str, int]]:
        """{date: {kind: count}} over the learner's whole history."""
        rows = execute_query(
            """
            SELECT d, kind, COUNT(*) FROM (
                SELECT occurred_at::date AS d,
                       CASE activity_type WHEN %s THEN 'read' WHEN %s THEN 'assist' ELSE 'selftest' END AS kind
                  FROM user_activity
                 WHERE user_id = %s AND activity_type IN (%s, %s, %s)
                UNION ALL
                SELECT completed_at::date, 'practice' FROM practice_attempts
                 WHERE user_id = %s AND completed_at IS NOT NULL
                UNION ALL
                SELECT completed_at::date, 'test' FROM quiz_attempts
                 WHERE user_id = %s AND completed_at IS NOT NULL
                UNION ALL
                SELECT created_at::date, 'cue' FROM user_note_cards WHERE user_id = %s
                UNION ALL
                SELECT MIN(created_at)::date, 'reflect' FROM user_reflections
                 WHERE user_id = %s AND question_key <> %s
                 GROUP BY COALESCE(entry_id::text, created_at::date::text)
                UNION ALL
                SELECT created_at::date, 'discuss' FROM unit_discussion_posts WHERE user_id = %s
            ) AS study
            WHERE d IS NOT NULL
            GROUP BY d, kind
            """,
            (ACTIVITY_MATERIAL_VIEW, ACTIVITY_CHATBOT_PROMPT, user_id,
             ACTIVITY_MATERIAL_VIEW, ACTIVITY_CHATBOT_PROMPT, ACTIVITY_NOTE_SELFTEST,
             user_id, user_id, user_id, user_id, FOLLOWUP_KEY, user_id),
            fetch=True,
        ) or []
        per_day: Dict[date, Dict[str, int]] = {}
        for d, kind, n in rows:
            per_day.setdefault(d, {})[kind] = int(n)
        return per_day

    @staticmethod
    def _streaks(dates: List[date], today: date) -> Dict:
        if not dates:
            return {"current": 0, "longest": 0, "longest_start": None, "longest_end": None,
                    "last_active": None, "active_today": False, "active_days_total": 0}
        date_set = set(dates)
        current, cursor = 0, today if today in date_set else today - timedelta(days=1)
        while cursor in date_set:
            current += 1
            cursor -= timedelta(days=1)
        ascending = sorted(date_set)
        longest, run, end = 1, 1, ascending[0]
        for prev, cur in zip(ascending, ascending[1:]):
            run = run + 1 if (cur - prev).days == 1 else 1
            if run > longest:
                longest, end = run, cur
        return {
            "current": current, "longest": longest,
            "longest_start": (end - timedelta(days=longest - 1)).isoformat(), "longest_end": end.isoformat(),
            "last_active": ascending[-1].isoformat(), "active_today": today in date_set,
            "active_days_total": len(date_set),
        }

    def _goal(self, user_id: str) -> Dict:
        rows = execute_query("SELECT weekly_goal_days FROM user_engagement_settings WHERE user_id = %s",
                             (user_id,), fetch=True) or []
        return {"days": int(rows[0][0]) if rows else GOAL_DEFAULT, "set": bool(rows)}

    def _help(self, user_id: str, mastered_codes: List[str]) -> Dict:
        mine = execute_query(
            """SELECT COUNT(*) FILTER (WHERE parent_post_id IS NOT NULL),
                      COUNT(*) FILTER (WHERE parent_post_id IS NOT NULL AND is_best_answer),
                      COUNT(*) FILTER (WHERE parent_post_id IS NULL AND kind = 'question')
               FROM unit_discussion_posts WHERE user_id = %s""",
            (user_id,), fetch=True) or [(0, 0, 0)]
        helpful = execute_query(
            """SELECT COUNT(*) FROM discussion_helpful h JOIN unit_discussion_posts p ON p.id = h.post_id
               WHERE p.user_id = %s AND h.user_id <> %s""",
            (user_id, user_id), fetch=True) or [(0,)]
        open_by_unit: Dict[str, int] = {}
        if mastered_codes:
            # questions by others in units I mastered: no best answer yet, and I haven't answered
            rows = execute_query(
                """SELECT q.unit_code, COUNT(*) FROM unit_discussion_posts q
                   WHERE q.parent_post_id IS NULL AND q.kind = 'question' AND q.user_id <> %s
                     AND q.unit_code = ANY(%s)
                     AND NOT EXISTS (SELECT 1 FROM unit_discussion_posts r
                                     WHERE r.parent_post_id = q.id AND (r.is_best_answer OR r.user_id = %s))
                   GROUP BY q.unit_code""",
                (user_id, mastered_codes, user_id), fetch=True) or []
            open_by_unit = {code: int(n) for code, n in rows}
        answers, best, questions = (int(v or 0) for v in mine[0])
        return {"answers": answers, "best": best, "questions": questions, "helpful": int(helpful[0][0] or 0),
                "open_by_unit": open_by_unit, "open_total": sum(open_by_unit.values())}

    def _pending_plan(self, user_id: str, today: date) -> Optional[Dict]:
        """The newest reflection (from before today) whose plan has no check-in yet."""
        rows = execute_query(
            """SELECT entry_id, MIN(created_at), MAX(unit_code),
                      MAX(answer_text) FILTER (WHERE question_key = %s),
                      BOOL_OR(question_key = %s)
               FROM user_reflections WHERE user_id = %s AND entry_id IS NOT NULL
               GROUP BY entry_id ORDER BY MIN(created_at) DESC LIMIT 1""",
            (PLAN_KEY, FOLLOWUP_KEY, user_id), fetch=True) or []
        if not rows:
            return None
        entry_id, created, unit_code, plan, checked = rows[0]
        if checked or not (plan or "").strip() or not created or created.date() >= today:
            return None
        plan = " ".join(plan.split())
        return {"entry_id": str(entry_id), "unit_code": unit_code, "created_at": created.isoformat(),
                "plan": plan if len(plan) <= 90 else plan[:87].rstrip() + "…"}

    def _untested_cards(self, user_id: str) -> Dict[str, int]:
        rows = execute_query(
            """SELECT unit_code, COUNT(*) FROM user_note_cards
               WHERE user_id = %s AND last_tested_at IS NULL GROUP BY unit_code""",
            (user_id,), fetch=True) or []
        return {code: int(n) for code, n in rows}

    def _inbox_count(self, user_id: str) -> int:
        rows = execute_query(
            """SELECT COUNT(*) FROM user_notes n WHERE n.user_id = %s
               AND NOT EXISTS (SELECT 1 FROM user_note_cards c WHERE c.source_note_id = n.id)""",
            (user_id,), fetch=True) or [(0,)]
        return int(rows[0][0] or 0)

    def _next_up(self, user_id: str, today: date, units: List[Dict], has_test: bool,
                 totals: Dict[str, int], help_: Dict, tests: Dict) -> List[Dict]:
        by_code = {u["code"]: u for u in units}
        label = lambda code: f'{by_code[code]["short"]} {by_code[code]["name"]}' if code in by_code else "a unit"
        acts: List[Dict] = []
        if not has_test:
            acts.append({"step": "test", "title": "Take the placement test",
                         "sub": "It finds the units you already know, so you can skip them.",
                         "cta": "Start", "page": "test"})
        if tests.get("post_available"):
            acts.append({"step": "test", "title": "The Post-Test is open",
                         "sub": "Practice brought every unit up to its target. The Post-Test confirms it.",
                         "cta": "Start", "page": "test"})
        elif tests.get("reeval_available"):
            acts.append({"step": "test", "title": f"Re-evaluation {tests.get('next_round') or ''} is open".replace("  ", " "),
                         "sub": "Practice brought the units that were below target up to it. The re-evaluation "
                                "checks just those units.",
                         "cta": "Start", "page": "test"})
        plan = self._pending_plan(user_id, today)
        if plan:
            created = date.fromisoformat(plan["created_at"][:10])
            acts.append({"step": "reflect", "title": "Check in on your plan",
                         "sub": f'“{plan["plan"]}”, from {created.strftime("%a %d %b")}',
                         "cta": "Check in", "page": "reflection_learning", "unit_code": plan["unit_code"]})
        untested = self._untested_cards(user_id)
        if untested:
            n, top = sum(untested.values()), max(untested, key=untested.get)
            acts.append({"step": "notes", "title": f'{_plural(n, "note cue", "note cues")} not self-tested yet',
                         "sub": ("Mostly from " if len(untested) > 1 else "In ") + label(top),
                         "cta": "Self-test", "page": "notes", "unit_code": top, "mode": "selftest"})
        inbox = self._inbox_count(user_id)
        if inbox:
            acts.append({"step": "notes", "title": f'{_plural(inbox, "saved item", "saved items")} waiting in your Notes inbox',
                         "sub": "Give each one a cue, so it becomes a note you can test yourself on.",
                         "cta": "Open inbox", "page": "notes"})
        if help_["open_total"]:
            top = max(help_["open_by_unit"], key=help_["open_by_unit"].get)
            n = help_["open_by_unit"][top]
            short = by_code[top]["short"] if top in by_code else top
            acts.append({"step": "discuss", "title": f'{_plural(n, "question", "questions")} in {short} '
                                                     f'{"needs" if n == 1 else "need"} an answer',
                         "sub": "You mastered this unit, so you can help.",
                         "cta": "Help", "page": "discussion", "unit_code": top})
        # units Practice still recommends: Remedial in the Test and not yet cleared in Practice; lowest level first
        remedial = [u for u in units if has_test and u.get("status") and u["status"] != MASTERED and not u.get("practice_ok")]
        if remedial:
            u = min(remedial, key=lambda x: x.get("level") or 0)
            where = f'now {u["level_label"]}, target {u["target"]}' if u.get("level_label") else "keep practicing it"
            acts.append({"step": "practice", "title": f'{u["short"]} is still Remedial',
                         "sub": f'{u["name"]} · {where}', "cta": "Practice", "page": "practice",
                         "unit_code": u["code"]})
        if not totals["read"]:
            acts.append({"step": "read", "title": "Read your first material",
                         "sub": "Start with the unit you most want to master.", "cta": "Read", "page": "reading_materials"})
        if not totals["assist"]:
            acts.append({"step": "assist", "title": "Ask the assistant anything",
                         "sub": "The chat bubble at the bottom right explains any material.", "cta": "Open chat", "page": "chat"})
        return acts[:MAX_ACTIONS]

    # -- public --------------------------------------------------------------

    def get_engagement(self, user_id: str) -> Dict:
        try:
            today = date.today()
            per_day = self._per_day(user_id)
            totals = {k: 0 for k in KINDS}
            for counts in per_day.values():
                for k, n in counts.items():
                    totals[k] += n

            monday = today - timedelta(days=today.weekday())
            start = monday - timedelta(weeks=WEEKS - 1)
            days = []
            for i in range(WEEKS * 7):
                d = start + timedelta(days=i)
                counts = per_day.get(d, {})
                entry = {"date": d.isoformat(), "future": d > today}
                entry.update({k: counts.get(k, 0) for k in KINDS})
                entry["total"] = sum(counts.values())
                days.append(entry)

            # the learner's Test result per unit (None before the placement test): status and
            # Bloom level (C1..C6) against the unit's target; practice_ok = Remedial in the Test
            # but already at target in Practice since then (it no longer blocks the Post-Test)
            summary = self.stats.mastery_service.get_user_mastery_summary(user_id)
            has_test = bool(summary.get("success") and summary.get("has_attempts"))
            by_unit = {u.get("unit_code"): u for u in summary.get("units", [])} if has_test else {}
            still_remedial = set(summary.get("effective_remedial_units") or [])
            units = []
            for u in self._units():
                row = by_unit.get(self._truncated(u["code"])) or {}
                level = row.get("unit_mastery_level")
                units.append(dict(
                    u, status=row.get("mastery_status"),
                    level=int(level[1:]) if isinstance(level, str) and level[1:].isdigit() else None,
                    level_label=level, target=row.get("target_level") or self.stats.mastery_service.targets.get(self._truncated(u["code"])),
                    practice_ok=bool(row) and row.get("mastery_status") != MASTERED and self._truncated(u["code"]) not in still_remedial,
                ))
            mastered_codes = [u["code"] for u in units if u["status"] == MASTERED]
            by_code = {self._truncated(u["code"]): u for u in units}
            stage_rows = execute_query(
                """SELECT test_stage, MIN(completed_at) FROM quiz_attempts
                   WHERE user_id = %s AND completed_at IS NOT NULL GROUP BY test_stage""",
                (user_id,), fetch=True) or []
            stage_dates = {stage: when.isoformat() for stage, when in stage_rows if when}
            tests = {
                "pre_done": bool(summary.get("pre_test_completed")), "pre_date": stage_dates.get("pre"),
                "post_done": bool(summary.get("post_test_completed")), "post_date": stage_dates.get("post"),
                "post_available": bool(summary.get("post_test_available")),
                "reeval_available": bool(summary.get("reeval_available")),
                "next_round": summary.get("next_eval_round"),
                "next_label": "Post-Test" if not summary.get("post_test_completed") else
                              f"Re-evaluation {self.stats.mastery_service._evaluation_rounds_done(user_id) + 1}",
                "training_complete": bool(summary.get("training_complete")),
                # what still blocks the Post-Test, in the page's own unit codes
                "blocking": [by_code[c]["code"] for c in sorted(still_remedial) if c in by_code],
            }

            peer = self.stats.get_peer_benchmark(user_id)
            learners = peer.get("peer_total_learners", 0)
            dist = peer.get("peer_mastered_distribution", [])
            mine = len(mastered_codes)
            below = sum(dist[:mine]) if dist else 0
            unit_pct = peer.get("peer_unit_mastery_pct") or {}

            help_ = self._help(user_id, mastered_codes)
            open_units = [{"code": u["code"], "short": u["short"], "name": u["name"], "count": help_["open_by_unit"][u["code"]]}
                          for u in units if u["code"] in help_["open_by_unit"]]
            open_units.sort(key=lambda u: -u["count"])

            return {
                "success": True,
                "today": today.isoformat(),
                "days": days,
                "streak": self._streaks(list(per_day), today),
                "goal": self._goal(user_id),
                "totals": dict(totals, answers=help_["answers"]),
                "has_test": has_test,
                "tests": tests,
                "units": units,
                "peer": {
                    "learners": learners,
                    "distribution": dist,
                    "average": peer.get("peer_avg_mastered_units", 0),
                    "mastered": mine,
                    "below_pct": round(below * 100 / learners) if learners else None,
                    "unit_pct": {u["code"]: unit_pct.get(self._truncated(u["code"]), 0.0) for u in units},
                },
                "help": {k: help_[k] for k in ("answers", "best", "questions", "helpful", "open_total")}
                        | {"open_units": open_units},
                "next_up": self._next_up(user_id, today, units, has_test, totals, help_, tests),
            }
        except Exception as e:
            return {"success": False, "error": f"Failed to load engagement: {str(e)}"}

    def set_weekly_goal(self, user_id: str, days) -> Dict:
        try:
            days = int(days)
        except (TypeError, ValueError):
            return {"success": False, "error": "days must be a number from 1 to 7"}
        if not 1 <= days <= 7:
            return {"success": False, "error": "days must be a number from 1 to 7"}
        try:
            execute_query(
                """INSERT INTO user_engagement_settings (user_id, weekly_goal_days, updated_at) VALUES (%s, %s, NOW())
                   ON CONFLICT (user_id) DO UPDATE SET weekly_goal_days = EXCLUDED.weekly_goal_days, updated_at = NOW()""",
                (user_id, days))
            return {"success": True, "goal": {"days": days, "set": True}}
        except Exception as e:
            return {"success": False, "error": f"Failed to save the weekly goal: {str(e)}"}
