"""
"For you": a short personal part on top of a shared subtopic material
(Reading Materials -> a material -> a subtopic). Option B of point 4.

The subtopic material itself stays shared (generated once for every learner,
services/materials_service.py, generated_subtopic_materials). On request,
each learner gets three short items written for them and saved
(personal_materials, migrations/025_personal_materials.py):

  why     why the subtopic matters for their role and their own goal
          (Reflection's "Where will I use this at work?")
  watch   the concept they mixed up in Practice (their wrong answers in this
          unit that touch this subtopic), or a common pitfall at their level
  task    one small hands-on exercise one Bloom level above theirs (capped at
          the target)

What it was written from (level, target, the mistakes used, role, goal) is
saved as its basis. When that changes (a new Test or Practice), the part is
shown as out of date and can be updated. Practice questions are never quoted
and their answers never given: the text is checked against each mistake's
key (skkni_context.points_to) like Practice feedback.
"""

import hashlib
import re
from typing import Dict, List, Optional

from psycopg2.extras import Json

from config.database import execute_query
from services import skkni_context as ctx
from services.llm import LLMProviderError, get_llm_provider
from services.materials_service import _PLAN_VERSION as PLAN_VERSION
from services.notebook_service import NotebookService, WHY_KEYS
from services.practice_feedback_service import BLOOM_NAMES
from services.reflection_service import ReflectionService

_SYSTEM = (
    "You are the GAMASKILL tutor. Write a short personal add-on for ONE subtopic of a course, for one adult learner "
    "training toward the Indonesian SKKNI competencies. The shared course material is given; do not repeat or "
    "summarise it. Write in Indonesian, plainly, addressing the learner as 'kamu'. Write exactly three labelled "
    "lines and nothing else:\n"
    "PENTING: <1-2 sentences: why this subtopic matters for the learner's role and their own goal>\n"
    "PERHATIKAN: <1-2 sentences: {watch_rule}>\n"
    "LATIHAN: <one small hands-on exercise at Bloom level {level} ({level_name}), doable in 10-15 minutes with a "
    "browser, XAMPP or a code editor on their own computer (no links or outside websites); do not give its solution>"
)
_WATCH_MISTAKES = ("the concept the learner mixed up in Practice (listed below) and what to look for in the "
                   "material; never quote the practice question and never say which answer is right")
_WATCH_PITFALL = "a common mistake learners at this level make in this subtopic, and what to look for in the material"
_FALLBACK_WATCH = ("Baca materi di bawah sambil mencari konsep yang membuatmu salah di Practice, lalu tulis intinya "
                   "dengan kata-katamu sendiri di Notes.")


def _clean(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()


def _lv(level) -> int:
    m = re.match(r"^[Cc](\d)$", str(level or ""))
    return int(m.group(1)) if m else 0


class PersonalMaterialService:
    def __init__(self, materials_service):
        self.materials = materials_service
        self.reflection = ReflectionService()

    # ------------------------------------------------------------------ basis

    def _goal(self, user_id: str, unit_code: str) -> str:
        """The learner's "where I'll use it at work" for the unit (latest reflection that has it)."""
        entries = (self.reflection.list_entries(user_id) or {}).get("entries", [])
        entry = next((e for e in entries if e.get("unit_code") == unit_code and e["answers"].get(WHY_KEYS[0])), None)
        return NotebookService._answer_line(entry["answers"].get(WHY_KEYS[0])) if entry else ""

    def _mistakes(self, user_id: str, unit_code: str, title: str, material: str) -> List[Dict]:
        """The learner's recent wrong Practice answers in this unit that touch this subtopic: they share a
        word with the subtopic's title and 3+ with its material, or 7+ with the material alone (a unit's
        subtopics share much vocabulary, so the material alone is a weak signal)."""
        rows = execute_query(
            """SELECT id::text, question_text, options, chosen_text, answer_key, created_at
               FROM practice_mistakes WHERE user_id = %s AND unit_code = %s
               AND created_at > NOW() - INTERVAL '60 days' ORDER BY created_at DESC LIMIT 12""",
            (user_id, unit_code), fetch=True) or []
        title_words, topic = ctx.words(title), ctx.words(title + " " + material[:4000])
        out = []
        for mid, stem, options, chosen, key, created in rows:
            said = ctx.words(stem + " " + (chosen or ""))
            shared = len(said & topic)
            if (said & title_words and shared >= 3) or shared >= 7:
                out.append({"id": mid, "stem": stem, "options": options or [], "chosen": chosen or "", "key": key or "",
                            "date": created.date().isoformat() if created else None})
        return out[:4]

    def _learner(self, user_id: str, unit_code: str) -> Dict:
        """What every subtopic's basis shares: level in the unit, role, goal (read once per request)."""
        return {"level": ctx.unit_levels(user_id).get(unit_code) or {}, "role": ctx.role(user_id)["name"],
                "goal": self._goal(user_id, unit_code)}

    def _basis(self, user_id: str, unit_code: str, subtopic_title: str, material: str, learner: Dict = None):
        learner = learner or self._learner(user_id, unit_code)
        level = learner["level"]
        mistakes = self._mistakes(user_id, unit_code, subtopic_title, material)
        basis = {
            "level": level.get("level"), "target": level.get("target") or "C4", "status": level.get("status"),
            "role": learner["role"], "goal": learner["goal"],
            "mistakes": [m["id"] for m in mistakes], "mistake_count": len(mistakes),
            "mistake_date": max((m["date"] for m in mistakes if m["date"]), default=None),
        }
        key_src = f"{basis['level']}|{basis['target']}|{','.join(sorted(basis['mistakes']))}|{basis['goal']}"
        return basis, hashlib.sha1(key_src.encode("utf-8")).hexdigest()[:16], mistakes

    def _material(self, unit_code: str, subtopic_index: int) -> Optional[Dict]:
        return self.materials._get_cached_subtopic_material(unit_code, subtopic_index)

    # ------------------------------------------------------------------ read

    def _stored(self, user_id: str, unit_code: str, subtopic_index: Optional[int] = None) -> Dict[int, Dict]:
        rows = execute_query(
            """SELECT subtopic_index, content, basis, basis_key, created_at, subtopic_title FROM personal_materials
               WHERE user_id = %s AND unit_code = %s AND (%s::int IS NULL OR subtopic_index = %s)""",
            (user_id, unit_code, subtopic_index, subtopic_index), fetch=True) or []
        return {r[0]: {"content": r[1], "basis": r[2], "basis_key": r[3],
                       "created_at": r[4].isoformat() if r[4] else None, "title": r[5]} for r in rows}

    def _is_stale(self, user_id: str, unit_code: str, row: Dict, material: Dict, learner: Dict = None) -> bool:
        """Out of date when the learner's basis changed, or when the shared material it was written
        for was replaced under another title (a newer subtopic planner, see materials_service)."""
        title = material.get("topic") or ""
        if row.get("title") and title and row["title"] != title:
            return True
        _, key, _ = self._basis(user_id, unit_code, title, material["material"], learner)
        return key != row["basis_key"]

    def status(self, user_id: str, unit_code: str) -> Dict:
        """For the subtopic list: the cached subtopic titles (None if nobody listed them yet), which
        subtopics have their shared material, and this learner's For you per subtopic: ready | old."""
        subtopics = self.materials._get_cached_subtopics(unit_code)
        base = [r[0] for r in (execute_query(
            "SELECT subtopic_index FROM generated_subtopic_materials WHERE unit_code = %s AND plan_version = %s",
            (unit_code, PLAN_VERSION), fetch=True) or [])]
        mine = {}
        stored = self._stored(user_id, unit_code)
        learner = self._learner(user_id, unit_code) if stored else None
        for idx, row in stored.items():
            material = self._material(unit_code, idx)
            if material:
                mine[str(idx)] = "old" if self._is_stale(user_id, unit_code, row, material, learner) else "ready"
        return {"success": True, "subtopics": subtopics, "base": sorted(base), "mine": mine}

    def get(self, user_id: str, unit_code: str, subtopic_index: int) -> Dict:
        row = self._stored(user_id, unit_code, subtopic_index).get(subtopic_index)
        if not row:
            return {"success": True, "for_you": None}
        material = self._material(unit_code, subtopic_index)
        stale = bool(material) and self._is_stale(user_id, unit_code, row, material)
        return {"success": True, "for_you": dict(row, stale=stale, basis_key=None)}

    # ------------------------------------------------------------------ write

    @staticmethod
    def _parse(text: str) -> Dict:
        def part(label, nxt):
            m = re.search(label + r"\s*:\s*(.+?)(?=\n\s*(?:" + nxt + r")\s*:|\Z)", text, re.S | re.I)
            return (m.group(1).strip().strip("*").strip() if m else "")
        return {"why": part("PENTING", "PERHATIKAN|LATIHAN"), "watch": part("PERHATIKAN", "LATIHAN|PENTING"),
                "task": part("LATIHAN", "PENTING|PERHATIKAN")}

    @staticmethod
    def _gives_away(text: str, mistakes: List[Dict]) -> bool:
        for m in mistakes:
            letter = next((o.get("letter") for o in m["options"] if o.get("text") == m["key"]), None)
            if NotebookService._leaks_answer(text, {"letter": letter, "text": m["key"]}) or \
                    ctx.points_to(text, m["stem"], m["options"], m["key"], m["chosen"]):
                return True
        return False

    def write(self, user_id: str, unit_code: str, subtopic_index: int) -> Dict:
        material = self._material(unit_code, subtopic_index)
        if not material:
            return {"success": False, "error": "Generate the material for this subtopic first."}
        title = material.get("topic") or f"Subtopik {subtopic_index + 1}"
        basis, key, mistakes = self._basis(user_id, unit_code, material.get("topic") or "", material["material"])
        lv, target = _lv(basis["level"]), _lv(basis["target"]) or 4
        task_lv = min(max(lv + 1, 2), max(target, 2)) if lv < target else target
        task_level = f"C{task_lv}"
        u = ctx.unit(unit_code) or {}
        system = _SYSTEM.format(watch_rule=_WATCH_MISTAKES if mistakes else _WATCH_PITFALL,
                                level=task_level, level_name=BLOOM_NAMES.get(task_level, ""))
        lines = [f"Unit: {unit_code} {u.get('title') or ''}", f"Subtopic: {title}",
                 f"Learner's role: {basis['role']}",
                 f"Learner's level in this unit: {basis['level'] or 'not tested yet'}, target {basis['target']}",
                 f"Learner's goal (where they will use it at work): {basis['goal'] or 'not given'}"]
        if mistakes:
            lines.append("Practice questions the learner answered wrong (the correct answers are not given):")
            lines += [f"- {m['stem'][:300]} | learner's wrong answer: {m['chosen'][:200]}" for m in mistakes]
        lines.append("Shared course material (excerpt):\n" + material["material"][:2500])
        messages = [{"role": "system", "content": system}, {"role": "user", "content": "\n".join(lines)}]
        try:
            text = _clean(get_llm_provider().chat(messages))
            if self._gives_away(text, mistakes):
                messages += [{"role": "assistant", "content": text},
                             {"role": "user", "content": "That gives away the answer of a practice question. Rewrite "
                                                         "all three lines without stating or describing it."}]
                text = _clean(get_llm_provider().chat(messages))
        except LLMProviderError as e:
            return {"success": False, "error": str(e)}
        content = self._parse(text)
        if not (content["why"] and content["task"]):
            return {"success": False, "error": "The AI's answer could not be read. Please try again."}
        if self._gives_away(" ".join(content.values()), mistakes):
            content["watch"] = _FALLBACK_WATCH
        content.update({"title": title, "task_level": task_level, "task_level_name": BLOOM_NAMES.get(task_level, ""),
                        "from_practice": bool(mistakes)})
        execute_query(
            """INSERT INTO personal_materials (user_id, unit_code, subtopic_index, subtopic_title, content, basis, basis_key)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (user_id, unit_code, subtopic_index) DO UPDATE SET subtopic_title = EXCLUDED.subtopic_title,
                   content = EXCLUDED.content, basis = EXCLUDED.basis, basis_key = EXCLUDED.basis_key, created_at = NOW()""",
            (user_id, unit_code, subtopic_index, title, Json(content), Json(basis), key))
        return self.get(user_id, unit_code, subtopic_index)
