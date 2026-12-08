"""
Learning Reflection service (guided reflection).

Questions come from data/reflection_questions.json: three steps (Before /
Take-away / Next), each question a set of tappable options (single or
multi), an optional "Other..." free-text answer, or a 1-5 rating.

Storage: ONE table, user_reflections, one row per (reflection entry,
question). A learner can keep many reflections; the rows of one share an
entry_id and a unit_code (see migrations/019_reflection_entries.py):
  selected_options  the options tapped (JSONB list)
  other_text        what was typed under "Other..."
  answer_text       readable version of both (for admin views/exports)
  answer_number     the 1-5 motivation rating
The follow-up on a plan ("did you do it?") is one more row of the entry,
question_key 'followup_status', answer_text done | partly | notyet.

Every query is scoped to user_id.
"""

import json
import os
import uuid
from typing import Dict, List, Optional

from config.database import execute_query

_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "reflection_questions.json",
)
FOLLOWUP_KEY = "followup_status"
OTHER_MAX = 500


def _iso(value):
    return value.isoformat() if value else None


class ReflectionService:
    """Config-backed reflection questions + per-user reflection entries."""

    def __init__(self, config_path: Optional[str] = None):
        self.config_path = config_path or _CONFIG_PATH
        self._config = None

    # -- Config ------------------------------------------------------------

    def _load_config(self) -> Dict:
        if self._config is None:
            with open(self.config_path, "r", encoding="utf-8") as f:
                self._config = json.load(f)
        return self._config

    def get_questions(self) -> Dict:
        """The guided-reflection config, with each unit's SKKNI elements as "I can..." statements for
        the self-efficacy question (one 1-5 rating per element)."""
        try:
            cfg = dict(self._load_config())
            cfg["units"] = [dict(u, elements=self._efficacy_items(u["code"])) for u in cfg.get("units", [])]
            return {"success": True, **cfg}
        except Exception as e:
            return {"success": False, "error": f"Failed to load reflection questions: {str(e)}"}

    @staticmethod
    def _efficacy_items(unit_code: str) -> List[Dict]:
        """[{"nomor", "text", "statement"}] for a unit: "Saya bisa ..." from the element's own words."""
        from services import skkni_context as ctx
        try:
            items = []
            for e in ctx.elements(unit_code):
                text = (e.get("text") or "").strip()
                items.append({"nomor": e["nomor"], "text": text,
                              "statement": "Saya bisa " + (text[:1].lower() + text[1:] if text else "")})
            return items
        except Exception:
            return []

    def _questions(self) -> Dict[str, Dict]:
        return {q["key"]: q for step in self._load_config().get("steps", []) for q in step.get("questions", [])}

    def _units(self) -> Dict[str, Dict]:
        return {u["code"]: u for u in self._load_config().get("units", [])}

    # -- Reading -----------------------------------------------------------

    def list_entries(self, user_id: str) -> Dict:
        """All of a learner's reflections, newest first:
        [{entry_id, unit_code, created_at, updated_at, followup_status,
          answers: {question_key: {selected, other, number, text}}}]"""
        try:
            rows = execute_query(
                """
                SELECT entry_id, unit_code, question_key, selected_options, other_text,
                       answer_text, answer_number, created_at, updated_at
                FROM user_reflections WHERE user_id = %s
                ORDER BY created_at
                """,
                (user_id,),
                fetch=True,
            ) or []
            entries: Dict[str, Dict] = {}
            for entry_id, unit_code, qkey, selected, other, text, number, created, updated in rows:
                e = entries.setdefault(str(entry_id), {
                    "entry_id": str(entry_id), "unit_code": unit_code, "answers": {},
                    "followup_status": None, "created_at": created, "updated_at": updated,
                })
                e["unit_code"] = e["unit_code"] or unit_code
                if created and (e["created_at"] is None or created < e["created_at"]):
                    e["created_at"] = created
                if updated and (e["updated_at"] is None or updated > e["updated_at"]):
                    e["updated_at"] = updated
                if qkey == FOLLOWUP_KEY:
                    e["followup_status"] = text
                    continue
                e["answers"][qkey] = {
                    "selected": selected if isinstance(selected, list) else [],
                    # rows from before the guided form only have answer_text
                    "other": other if other is not None else (text if not selected else None),
                    "number": number,
                    "text": text,
                }
            result = sorted(entries.values(), key=lambda e: e["created_at"] or 0, reverse=True)
            for e in result:
                e["created_at"], e["updated_at"] = _iso(e["created_at"]), _iso(e["updated_at"])
            return {"success": True, "entries": result}
        except Exception as e:
            return {"success": False, "error": f"Failed to load reflections: {str(e)}"}

    def _entry_owner(self, entry_id: str) -> Optional[str]:
        rows = execute_query("SELECT user_id FROM user_reflections WHERE entry_id = %s LIMIT 1", (entry_id,), fetch=True)
        return str(rows[0][0]) if rows else None

    # -- Writing -----------------------------------------------------------

    def save_entry(self, user_id: str, entry_id: Optional[str], unit_code: Optional[str], answers: Dict) -> Dict:
        """Create (entry_id None) or update one reflection. `answers` maps
        question_key -> {"selected": [...], "other": str, "number": int}; a
        question left empty is removed from the entry. Returns the entry_id."""
        try:
            questions, units = self._questions(), self._units()
            if unit_code and unit_code not in units:
                return {"success": False, "error": f"Unknown unit '{unit_code}'"}
            if not isinstance(answers, dict):
                return {"success": False, "error": "answers must be an object"}

            if entry_id:
                try:
                    entry_id = str(uuid.UUID(str(entry_id)))
                except ValueError:
                    return {"success": False, "error": "Invalid entry_id"}
                owner = self._entry_owner(entry_id)
                if owner and owner != str(user_id):
                    return {"success": False, "error": "This reflection belongs to another user."}
            else:
                entry_id = str(uuid.uuid4())

            rows, empty = [], []
            for qkey, question in questions.items():
                raw = answers.get(qkey) or {}
                qtype = question.get("type")
                if qtype == "efficacy":
                    # one 1-5 rating per SKKNI element of the unit: {"ratings": {"1": 4, ...}}
                    valid = {e["nomor"] for e in self._efficacy_items(unit_code)} if unit_code else set()
                    lo, hi = int(question.get("min", 1)), int(question.get("max", 5))
                    ratings = []
                    for k, v in (raw.get("ratings") or {}).items():
                        try:
                            n, r = int(k), int(v)
                        except (TypeError, ValueError):
                            continue
                        if n in valid and lo <= r <= hi:
                            ratings.append({"element": n, "rating": r})
                    if not ratings:
                        empty.append(qkey)
                        continue
                    ratings.sort(key=lambda x: x["element"])
                    avg = sum(x["rating"] for x in ratings) / len(ratings)
                    text = " · ".join(f"E{x['element']} {x['rating']}" for x in ratings)
                    rows.append((qkey, ratings, None, text, round(avg)))
                    continue
                if qtype == "rating":
                    number = raw.get("number")
                    if number in (None, ""):
                        empty.append(qkey)
                        continue
                    number = int(number)
                    lo, hi = int(question.get("min", 1)), int(question.get("max", 5))
                    if not lo <= number <= hi:
                        return {"success": False, "error": f"{question['text']}: must be {lo}-{hi}"}
                    rows.append((qkey, [], None, str(number), number))
                    continue

                allowed = list(question.get("options") or [])
                if question.get("options_from_unit"):
                    allowed = list((units.get(unit_code) or {}).get("known", []))
                    # plus the cues on the learner's own Cornell sheet for this unit
                    # (the Reflection page offers them as "From your notes")
                    allowed += [r[0] for r in execute_query(
                        "SELECT cue FROM user_note_cards WHERE user_id = %s AND unit_code = %s",
                        (user_id, unit_code), fetch=True) or []]
                selected = [s for s in (raw.get("selected") or []) if s in allowed]
                if qtype == "single":
                    selected = selected[:1]
                other = (raw.get("other") or "").strip()[:OTHER_MAX] if question.get("other") else ""
                if not selected and not other:
                    empty.append(qkey)
                    continue
                text = "; ".join(selected + ([f"Other: {other}"] if other else []))
                rows.append((qkey, selected, other or None, text, None))

            for qkey, selected, other, text, number in rows:
                execute_query(
                    """
                    INSERT INTO user_reflections
                        (user_id, entry_id, unit_code, question_key, selected_options, other_text, answer_text, answer_number)
                    VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s)
                    ON CONFLICT (entry_id, question_key) DO UPDATE SET
                        unit_code = EXCLUDED.unit_code, selected_options = EXCLUDED.selected_options,
                        other_text = EXCLUDED.other_text, answer_text = EXCLUDED.answer_text,
                        answer_number = EXCLUDED.answer_number, updated_at = NOW()
                    """,
                    (user_id, entry_id, unit_code, qkey, json.dumps(selected), other, text, number),
                )
            if empty:
                execute_query(
                    "DELETE FROM user_reflections WHERE user_id = %s AND entry_id = %s AND question_key = ANY(%s)",
                    (user_id, entry_id, empty),
                )
            # keep the unit on every row of the entry (incl. a follow-up row)
            execute_query("UPDATE user_reflections SET unit_code = %s WHERE user_id = %s AND entry_id = %s",
                          (unit_code, user_id, entry_id))
            return {"success": True, "entry_id": entry_id, "answered": len(rows)}
        except Exception as e:
            return {"success": False, "error": f"Failed to save reflection: {str(e)}"}

    def set_followup(self, user_id: str, entry_id: str, status: str) -> Dict:
        """Record how a past plan went: done | partly | notyet."""
        options = self._load_config().get("followup_options", {})
        if status not in options:
            return {"success": False, "error": "status must be one of " + ", ".join(options)}
        try:
            owner = self._entry_owner(entry_id)
            if owner != str(user_id):
                return {"success": False, "error": "Reflection not found"}
            unit = execute_query("SELECT unit_code FROM user_reflections WHERE entry_id = %s LIMIT 1", (entry_id,), fetch=True)
            execute_query(
                """
                INSERT INTO user_reflections (user_id, entry_id, unit_code, question_key, answer_text)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (entry_id, question_key) DO UPDATE SET answer_text = EXCLUDED.answer_text, updated_at = NOW()
                """,
                (user_id, entry_id, unit[0][0] if unit else None, FOLLOWUP_KEY, status),
            )
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": f"Failed to save follow-up: {str(e)}"}
