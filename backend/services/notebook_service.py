"""
Cornell notebook (Learning Path -> Notes).

One Cornell sheet per learner per unit:
  - rows (user_note_cards): cue on the left, note on the right;
  - a summary at the bottom (user_note_sheets);
  - self-test results per row (last_result: knew | notyet).

The Inbox is every bookmark (user_notes, saved with the existing
Save-to-Notes buttons in Materials, Practice and the chatbot) that no row
points at yet. Filing an Inbox item = giving it a cue, which creates a row.

AI help (explain_card / draft_summary) uses the same LLM as the chatbot.
Rows that came from a practice question are GUARDED: the prompt never
contains the correct answer, asks for hints only, and the reply is checked
against the answer key before it is shown (see _leaks_answer). Results are
cached in note_explanations.
"""

import json
import re
from datetime import datetime
from typing import Dict, List, Optional

from config.database import execute_query, execute_returning
from services.llm import LLMProviderError, get_llm_provider
from services.reflection_service import ReflectionService
from services import skkni_context as ctx

RESULTS = {"knew", "notyet"}
MODES = {"a", "b", "c"}
CUE_MAX, NOTE_MAX, SUMMARY_MAX = 300, 2000, 1500
RECALL_LEVELS = {"C1", "C2"}
WHY_KEYS = ("cue_job_application", "cue_role_importance")  # Reflection's "Before" step: where I'll use it, why it matters
PLAN_KEYS = ("reflect_immediate_application", "reflect_apply_when", "reflect_challenges_expected",
             "reflect_next_learning_action", "reflect_motivation_rating")
_KEEP = object()  # update_card: leave the element tag as it is

_NORMAL_TASKS = {
    "a": "Explain the idea in this note in simpler words, with one everyday analogy. 3 to 5 short sentences.",
    "b": "Give ONE short, concrete code example (JavaScript unless the note is clearly about another language) "
         "that illustrates the note, in a ``` code block, then one sentence on what to notice.",
    "c": "In 2 to 4 sentences, explain where a junior web developer uses this in real day-to-day work.",
}
_GUARDED_TASKS = {
    "a": "Give a HINT: name the concept this question tests and explain that concept in 3 to 5 short "
         "sentences, then suggest how to approach the question. Do not solve it.",
    "b": "Give ONE different, short example of the same concept (not the question itself), in a ``` code "
         "block with its result, then one sentence on what to notice. It must not be the question's code.",
    "c": "Write exactly 3 short numbered guiding questions that lead the learner to reason it out "
         "themselves. Do not answer them.",
}
_SYSTEM = (
    "You are the GAMASKILL tutor for learners working toward the Indonesian SKKNI Assistant Web "
    "Developer competencies. Be clear, friendly and brief (at most about 120 words). Answer in the same "
    "language as the learner's cue and note (usually Indonesian). Use plain text; code only in ``` blocks."
)
# Recall-level items (C1, C2) ask what a term means, so explaining the term IS the answer.
# Their hints are fixed templates that point to the material (see _recall_hint): in testing, the
# 4B model kept describing what the term does even when told not to.
_GUARDED_RULES = (
    " IMPORTANT: this note comes from a multiple-choice practice question the learner must still solve. "
    "Never say which option is correct, never quote or rank the options, never give the final answer or "
    "the output of the question's own code."
)
_KEY_RULE = (
    "\nFinish with one last line that starts with 'KEY:' followed by a single short sentence the learner "
    "could keep in their notes."
)


def _iso(value):
    return value.isoformat() if value else None


def _first_sentences(text: str, limit: int = 220) -> str:
    text = re.sub(r"[*_`#>]+", "", text or "").strip()
    parts = re.split(r"(?<=[.!?])\s+", text)
    out = ""
    for part in parts:
        if len(out) + len(part) > limit:
            break
        out = (out + " " + part).strip()
    return out or text[:limit].rstrip() + ("…" if len(text) > limit else "")


def _question_cue(question_text: str) -> str:
    """A short cue from a (often long, scenario-style) question: its last
    sentence that is a question, trimmed."""
    text = re.sub(r"\s+", " ", question_text or "").strip()
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    asked = [s for s in sentences if s.endswith("?")]
    cue = asked[-1] if asked else (sentences[-1] if sentences else "")
    return cue if len(cue) <= 120 else cue[:117].rstrip() + "…?"


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


class NotebookService:
    def __init__(self, neo4j_service=None):
        self._neo4j = neo4j_service
        self._reflection = ReflectionService()

    # -- units -------------------------------------------------------------

    def units(self) -> List[Dict]:
        cfg = self._reflection.get_questions()
        return [{"code": u["code"], "short": u["short"], "name": u["name"]} for u in cfg.get("units", [])]

    def _unit_codes(self):
        return {u["code"] for u in self.units()}

    # -- reading -----------------------------------------------------------

    def _cards(self, user_id: str, unit_code: Optional[str] = None) -> List[Dict]:
        rows = execute_query(
            """
            SELECT c.id, c.unit_code, c.cue, c.note, c.source_type, c.source_label, c.source_ref,
                   c.source_note_id, c.last_result, c.last_tested_at, c.created_at, c.updated_at, n.source_id,
                   c.element_no
            FROM user_note_cards c LEFT JOIN user_notes n ON n.id = c.source_note_id
            WHERE c.user_id = %s AND (%s::text IS NULL OR c.unit_code = %s)
            ORDER BY c.unit_code, c.position, c.created_at
            """,
            (user_id, unit_code, unit_code), fetch=True) or []
        return [{
            "id": str(r[0]), "unit_code": r[1], "cue": r[2], "note": r[3], "source_type": r[4],
            "source_label": r[5], "source_ref": r[6] or {}, "has_source": r[7] is not None,
            "last_result": r[8], "last_tested_at": _iso(r[9]), "created_at": _iso(r[10]), "updated_at": _iso(r[11]),
            "source_id": r[12], "element_no": r[13],
        } for r in rows]

    def _inbox(self, user_id: str) -> List[Dict]:
        rows = execute_query(
            """
            SELECT n.id, n.source_type, n.source_id, n.title, n.snapshot_text, n.source_ref, n.created_at
            FROM user_notes n
            WHERE n.user_id = %s
              AND NOT EXISTS (SELECT 1 FROM user_note_cards c WHERE c.source_note_id = n.id)
            ORDER BY n.created_at DESC
            """,
            (user_id,), fetch=True) or []
        now = datetime.now()
        items = []
        for note_id, s_type, s_id, title, snapshot, ref, created in rows:
            ref = ref or {}
            unit = ref.get("unit_code") or ref.get("unit")
            if s_type == "question":
                question = ref.get("question_text") or snapshot.split("\n")[0]
                cue = _question_cue(question)
                alts = []
                note, placeholder = "", "What tripped you up? (the answer itself stays hidden)"
                label = f"Practice question · {ref.get('bloom_level', '')}".strip(" ·")
                source_line = "From Practice"
                text = question
            elif s_type == "material":
                name = ref.get("title") or title or "this material"
                cue, alts = f"Apa poin utama {name}?", [f"Apa yang saya pelajari dari {name}?"]
                note, placeholder = "", "The one or two points you want to keep from it"
                label = f"{name} · {ref.get('type', 'material')}"
                source_line = f"From Reading Materials · {name}"
                text = snapshot
            elif s_type == "chat":
                prompt = (ref.get("prompt") or "").strip()
                cue = prompt[:120] if prompt else ""
                alts = []
                note, placeholder = _first_sentences(snapshot), "Shorten the answer in your own words"
                label = "Chatbot answer"
                source_line = f'From the chatbot · your question: "{prompt[:90]}"' if prompt else "From the chatbot"
                text = _first_sentences(snapshot, 320)
            elif s_type == "discussion":
                thread = (ref.get("thread_title") or "").strip()
                cue = thread[:120] if thread.endswith("?") else ""
                alts = [] if cue else ([f"{thread[:100]}?"] if thread else [])
                note, placeholder = _first_sentences(snapshot), "Shorten the answer in your own words"
                label = "Discussion answer"
                source_line = f'From Discussion · "{thread[:90]}"' if thread else "From Discussion"
                text = _first_sentences(snapshot, 320)
            else:  # an old free note
                cue, alts = "", []
                note, placeholder = snapshot[:NOTE_MAX], "Your note"
                label = title or "My note"
                source_line = "From your old free notes"
                text = snapshot
            days = (now - created).days if created else 0
            items.append({
                "id": str(note_id), "source_type": s_type, "source_id": s_id, "unit_code": unit,
                "label": label, "text": text, "source_line": source_line,
                "suggested_cue": cue, "alt_cues": alts, "note_prefill": note, "note_placeholder": placeholder,
                "created_at": _iso(created), "age_days": days, "url": ref.get("url"),
            })
        return items

    def get_notebook(self, user_id: str) -> Dict:
        try:
            cards = self._cards(user_id)
            sheets_rows = execute_query(
                "SELECT unit_code, summary, last_reviewed_at FROM user_note_sheets WHERE user_id = %s",
                (user_id,), fetch=True) or []
            sheets: Dict[str, Dict] = {u["code"]: {"cards": [], "summary": "", "last_reviewed_at": None}
                                       for u in self.units()}
            for code, summary, reviewed in sheets_rows:
                sheets.setdefault(code, {"cards": []})
                sheets[code].update({"summary": summary or "", "last_reviewed_at": _iso(reviewed)})
            # AI explanations already generated for these rows: shown with the row
            # every time, without asking the LLM again
            saved = {}
            for card_id, mode, content, key_line in execute_query(
                    """SELECT e.card_id::text, e.mode, e.content, e.key_line FROM note_explanations e
                       JOIN user_note_cards c ON c.id = e.card_id WHERE c.user_id = %s ORDER BY e.mode""",
                    (user_id,), fetch=True) or []:
                saved.setdefault(card_id, {})[mode] = {"text": content, "key_line": key_line or ""}
            for card in cards:
                card["explanations"] = saved.get(card["id"], {})
                sheets.setdefault(card["unit_code"], {"cards": [], "summary": "", "last_reviewed_at": None})
                sheets[card["unit_code"]]["cards"].append(card)
            return {"success": True, "units": self.units(), "sheets": sheets, "inbox": self._inbox(user_id),
                    "goals": self.goals(user_id)}
        except Exception as e:
            return {"success": False, "error": f"Failed to load notebook: {e}"}

    def inbox_count(self, user_id: str) -> Dict:
        """How many saved items still wait for a cue (the sidebar badge)."""
        try:
            rows = execute_query(
                """SELECT COUNT(*) FROM user_notes n WHERE n.user_id = %s
                   AND NOT EXISTS (SELECT 1 FROM user_note_cards c WHERE c.source_note_id = n.id)""",
                (user_id,), fetch=True)
            return {"success": True, "count": rows[0][0] if rows else 0}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def suggest_cues(self, user_id: str, note_id: str) -> Dict:
        """Up to 3 AI-written cues (questions) for an Inbox item. For a saved
        practice question the cues are about the concept it tests, never its
        answer (the answer key is not in the prompt)."""
        item = next((i for i in self._inbox(user_id) if i["id"] == str(note_id)), None)
        if not item:
            return {"success": False, "error": "That Inbox item no longer exists."}
        if item["source_type"] == "question":
            what = ("a multiple-choice practice question the learner saved. Write cues about the CONCEPT it "
                    "tests; never hint at which option is correct")
        elif item["source_type"] == "material":
            what = "a slide deck title the learner saved; write cues about what such a lesson would cover"
        elif item["source_type"] == "chat":
            what = "an answer from the course chatbot the learner saved"
        else:
            what = "a free-form note the learner wrote"
        messages = [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": (
                f"Unit: {item.get('unit_code') or 'unknown'}. This is {what}:\n\"\"\"\n{item['text'][:1200]}\n\"\"\"\n\n"
                "Task: write exactly 3 different short cue questions (each under 12 words) for the left column of "
                "a Cornell note, in the same language as the content (Indonesian if unsure). Each must be a real "
                "question ending with '?'. One per line, no numbering, nothing else.")},
        ]
        try:
            reply = re.sub(r"<think>.*?</think>", "", self._llm(messages), flags=re.S)
        except LLMProviderError as e:
            return {"success": False, "error": str(e)}
        cues = []
        for line in reply.splitlines():
            line = re.sub(r"^\s*(?:[-*•]|\d+[\.\)])\s*", "", line).strip().strip('"').strip()
            if line.endswith("?") and 5 <= len(line) <= CUE_MAX and line not in cues:
                cues.append(line)
        if not cues:
            return {"success": False, "error": "The AI didn't come up with usable cues. Please try again."}
        return {"success": True, "cues": cues[:3]}

    def cue_summary(self, user_id: str) -> Dict:
        """Per unit: the row cues and the ones last self-tested 'notyet'
        (used by the Reflection page)."""
        try:
            out: Dict[str, Dict] = {}
            for c in self._cards(user_id):
                unit = out.setdefault(c["unit_code"], {"cues": [], "not_yet": []})
                unit["cues"].append(c["cue"])
                if c["last_result"] == "notyet":
                    unit["not_yet"].append(c["cue"])
            return {"success": True, "units": out}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # -- writing -----------------------------------------------------------

    def _own_card(self, user_id: str, card_id: str) -> Optional[Dict]:
        rows = execute_query(
            "SELECT id FROM user_note_cards WHERE id::text = %s AND user_id = %s", (str(card_id), user_id), fetch=True)
        return {"id": str(rows[0][0])} if rows else None

    def _next_position(self, user_id: str, unit_code: str) -> int:
        rows = execute_query("SELECT COALESCE(MAX(position), 0) FROM user_note_cards WHERE user_id = %s AND unit_code = %s",
                             (user_id, unit_code), fetch=True)
        return (rows[0][0] if rows else 0) + 1

    def _clean(self, unit_code, cue, note):
        if unit_code not in self._unit_codes():
            return None, "Pick a unit for this note."
        cue = (cue or "").strip()
        if not cue:
            return None, "Write the cue: the question this note answers."
        return (unit_code, cue[:CUE_MAX], (note or "").strip()[:NOTE_MAX]), None

    @staticmethod
    def _element_no(unit_code: str, value) -> Optional[int]:
        """A valid element number of the unit, else None (untagged)."""
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        return number if number in {e["nomor"] for e in ctx.elements(unit_code)} else None

    def add_card(self, user_id: str, unit_code: str, cue: str, note: str, element_no=None, starter: bool = False) -> Dict:
        """A row the learner writes; starter=True for one of the sheet's starter cues (labelled as such)."""
        values, error = self._clean(unit_code, cue, note)
        if error:
            return {"success": False, "error": error}
        unit_code, cue, note = values
        rows = execute_returning(
            """INSERT INTO user_note_cards (user_id, unit_code, cue, note, source_type, source_label, position, element_no)
               VALUES (%s, %s, %s, %s, 'mine', %s, %s, %s) RETURNING id""",
            (user_id, unit_code, cue, note, "Starter cue" if starter else "My note",
             self._next_position(user_id, unit_code), self._element_no(unit_code, element_no)))
        return {"success": True, "card_id": str(rows[0][0])}

    def file_inbox_item(self, user_id: str, note_id: str, unit_code: str, cue: str, note: str, element_no=None) -> Dict:
        values, error = self._clean(unit_code, cue, note)
        if error:
            return {"success": False, "error": error}
        unit_code, cue, note = values
        rows = execute_query(
            "SELECT source_type, source_id, title, source_ref FROM user_notes WHERE id::text = %s AND user_id = %s",
            (str(note_id), user_id), fetch=True)
        if not rows:
            return {"success": False, "error": "That Inbox item no longer exists."}
        s_type, s_id, title, ref = rows[0]
        ref = dict(ref or {})
        if s_type == "question":
            ref["question_id"] = s_id
            label = f"Practice question · {ref.get('bloom_level', '')}".strip(" ·")
        elif s_type == "material":
            label = f"{ref.get('title') or title or 'Material'} · {ref.get('type', 'material')}"
        elif s_type == "chat":
            label = "Chatbot answer"
        elif s_type == "discussion":
            label = "Discussion answer"
        else:
            label = title or "My note"
        try:
            created = execute_returning(
                """INSERT INTO user_note_cards
                       (user_id, unit_code, cue, note, source_type, source_note_id, source_label, source_ref, position, element_no)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s) RETURNING id""",
                (user_id, unit_code, cue, note, "mine" if s_type == "note" else s_type, str(note_id), label,
                 json.dumps(ref), self._next_position(user_id, unit_code), self._element_no(unit_code, element_no)))
        except Exception:
            return {"success": False, "error": "This item is already on a sheet."}
        return {"success": True, "card_id": str(created[0][0])}

    def update_card(self, user_id: str, card_id: str, cue: str, note: str, element_no=_KEEP) -> Dict:
        if not self._own_card(user_id, card_id):
            return {"success": False, "error": "Note not found"}
        if element_no is not _KEEP:
            unit_code = execute_query("SELECT unit_code FROM user_note_cards WHERE id::text = %s AND user_id = %s",
                                      (str(card_id), user_id), fetch=True)[0][0]
            execute_query("UPDATE user_note_cards SET element_no = %s WHERE id::text = %s AND user_id = %s",
                          (self._element_no(unit_code, element_no), str(card_id), user_id))
        cue = (cue or "").strip()
        if not cue:
            return {"success": False, "error": "The cue can't be empty."}
        old = execute_query("SELECT cue FROM user_note_cards WHERE id::text = %s AND user_id = %s",
                            (str(card_id), user_id), fetch=True)
        execute_query(
            "UPDATE user_note_cards SET cue = %s, note = %s, updated_at = NOW() WHERE id::text = %s AND user_id = %s",
            (cue[:CUE_MAX], (note or "").strip()[:NOTE_MAX], str(card_id), user_id))
        # Saved AI explanations are about the cue (the question). Editing only the
        # note - e.g. adding your own words - keeps them, so no new LLM call. A
        # different cue makes them wrong, so they go; the learner asks again.
        cue_changed = not old or _norm(old[0][0]) != _norm(cue)
        if cue_changed:
            execute_query("DELETE FROM note_explanations WHERE card_id::text = %s", (str(card_id),))
        return {"success": True, "explanations_cleared": cue_changed}

    def delete_card(self, user_id: str, card_id: str) -> Dict:
        execute_query("DELETE FROM user_note_cards WHERE id::text = %s AND user_id = %s", (str(card_id), user_id))
        return {"success": True}

    def remove_inbox_item(self, user_id: str, note_id: str) -> Dict:
        execute_query(
            """DELETE FROM user_notes n WHERE n.id::text = %s AND n.user_id = %s
               AND NOT EXISTS (SELECT 1 FROM user_note_cards c WHERE c.source_note_id = n.id)""",
            (str(note_id), user_id))
        return {"success": True}

    def mark_card(self, user_id: str, card_id: str, result: str) -> Dict:
        if result not in RESULTS:
            return {"success": False, "error": "result must be knew or notyet"}
        rows = execute_returning(
            """UPDATE user_note_cards SET last_result = %s, last_tested_at = NOW()
               WHERE id::text = %s AND user_id = %s RETURNING unit_code""",
            (result, str(card_id), user_id))
        if not rows:
            return {"success": False, "error": "Note not found"}
        execute_query(
            """INSERT INTO user_note_sheets (user_id, unit_code, last_reviewed_at) VALUES (%s, %s, NOW())
               ON CONFLICT (user_id, unit_code) DO UPDATE SET last_reviewed_at = NOW()""",
            (user_id, rows[0][0]))
        # one event per self-test (the card itself only keeps the latest), for the Engagement page
        execute_query(
            """INSERT INTO user_activity (id, user_id, activity_type, metadata)
               VALUES (gen_random_uuid(), %s, 'note_selftest', %s)""",
            (user_id, json.dumps({"card_id": str(card_id), "unit_code": rows[0][0], "result": result})))
        return {"success": True}

    def save_summary(self, user_id: str, unit_code: str, summary: str) -> Dict:
        if unit_code not in self._unit_codes():
            return {"success": False, "error": "Unknown unit"}
        execute_query(
            """INSERT INTO user_note_sheets (user_id, unit_code, summary, updated_at) VALUES (%s, %s, %s, NOW())
               ON CONFLICT (user_id, unit_code) DO UPDATE SET summary = EXCLUDED.summary, updated_at = NOW()""",
            (user_id, unit_code, (summary or "").strip()[:SUMMARY_MAX]))
        return {"success": True}

    # -- AI help -----------------------------------------------------------

    def _llm(self, messages: List[Dict[str, str]]) -> str:
        return get_llm_provider().chat(messages)

    @staticmethod
    def _split_key(text: str):
        lines = text.strip().splitlines()
        key = ""
        if lines and lines[-1].strip().upper().startswith("KEY:"):
            key = lines.pop().split(":", 1)[1].strip()
        return "\n".join(lines).strip(), key

    @staticmethod
    def _leaks_answer(reply: str, answer: Optional[Dict]) -> bool:
        """True if the reply names the correct option (letter) or quotes its text."""
        if not answer:
            return False
        letter, text = answer.get("letter"), answer.get("text") or ""
        low = reply.lower()
        if letter and re.search(
                r"(jawaban|answer|opsi|option|pilihan|choice)[^.\n]{0,40}\b(adalah|is|ialah|=|:)?\s*\(?" + letter.lower() + r"\)?(\b|\.)",
                low):
            return True
        if letter and re.search(r"(^|\s)\(?" + letter.lower() + r"\)?\s*(adalah|is)\s+(yang\s+)?(benar|correct|tepat)", low):
            return True
        norm_text = _norm(text)
        return len(norm_text) >= 12 and norm_text in _norm(reply)

    def _answer_key(self, card: Dict) -> Optional[Dict]:
        qid = (card.get("source_ref") or {}).get("question_id") or card.get("source_id")
        if not qid or self._neo4j is None:
            return None
        try:
            record = self._neo4j.get_question_with_answer(qid)
        except Exception:
            return None
        if not record or not record.get("correct_answer_text"):
            return None
        raw = record["correct_answer_text"].strip()
        match = re.match(r"^\s*([A-Ea-e])(?:[\.\)]\s*(.*))?$", raw, re.S)
        if not match:
            return {"letter": None, "text": raw}
        letter, text = match.group(1).upper(), (match.group(2) or "").strip()
        if not text:  # the key is just "D": take the text from the option list
            for option in record.get("options") or []:
                m = re.match(r"^\s*([A-Ea-e])[\.\)]\s*(.*)$", option or "", re.S)
                if m and m.group(1).upper() == letter:
                    text = m.group(2).strip()
        return {"letter": letter, "text": text, "options": record.get("options") or []}

    def explain_card(self, user_id: str, card_id: str, mode: str) -> Dict:
        if mode not in MODES:
            return {"success": False, "error": "Unknown mode"}
        card = next((c for c in self._cards(user_id) if c["id"] == str(card_id)), None)
        if not card:
            return {"success": False, "error": "Note not found"}
        guarded = card["source_type"] == "question"

        cached = execute_query("SELECT content, key_line FROM note_explanations WHERE card_id::text = %s AND mode = %s",
                               (card["id"], mode), fetch=True)
        if cached:
            return {"success": True, "text": cached[0][0], "key_line": cached[0][1] or "", "guarded": guarded, "cached": True}

        try:
            if guarded:
                ref = card.get("source_ref") or {}
                text = self.guarded_reply(card["unit_code"], card["cue"], card["note"], ref.get("question_text"),
                                          ref.get("bloom_level"), mode, self._answer_key(card))
                key = ""
            else:
                parts = [f"Unit: {card['unit_code']}", f"Learner's cue (question): {card['cue']}"]
                if card["note"]:
                    parts.append(f"Learner's note: {card['note']}")
                messages = [
                    {"role": "system", "content": _SYSTEM},
                    {"role": "user", "content": "\n".join(parts) + "\n\nTask: " + _NORMAL_TASKS[mode] + _KEY_RULE},
                ]
                reply = re.sub(r"<think>.*?</think>", "", self._llm(messages), flags=re.S).strip()
                text, key = self._split_key(reply)
        except LLMProviderError as e:
            return {"success": False, "error": str(e)}
        execute_query(
            """INSERT INTO note_explanations (card_id, mode, content, key_line) VALUES (%s, %s, %s, %s)
               ON CONFLICT (card_id, mode) DO UPDATE SET content = EXCLUDED.content, key_line = EXCLUDED.key_line""",
            (card["id"], mode, text, key))
        return {"success": True, "text": text, "key_line": key, "guarded": guarded, "cached": False}

    def guarded_reply(self, unit_code: str, cue: str, note: str, question_text: Optional[str], bloom: Optional[str],
                      mode: str, answer: Optional[Dict]) -> str:
        """A hint about a practice question that never gives its answer: the options and key are
        withheld from the prompt, the rules forbid naming the answer (and, for recall-level items,
        defining the asked term), and the reply is checked against the key, rewritten once, then
        replaced by a fixed hint. answer may carry "options" (the question's options, never sent to the
        model): then a reply that points at the correct option in other words also counts as a leak
        (skkni_context.points_to). Used by Notes and by the learning assistant."""
        if (bloom or "").upper() in RECALL_LEVELS:
            return self._recall_hint(unit_code, question_text or cue, bloom, mode)
        parts = [f"Unit: {unit_code}", f"Learner's cue (question): {cue}"]
        if note:
            parts.append(f"Learner's note: {note}")
        if question_text:
            parts.append(f"The practice question (options deliberately left out): {question_text}")
        task = _GUARDED_TASKS.get(mode, _GUARDED_TASKS["a"])
        messages = [
            {"role": "system", "content": _SYSTEM + _GUARDED_RULES},
            {"role": "user", "content": "\n".join(parts) + "\n\nTask: " + task},
        ]
        def leaks(text):
            return self._leaks_answer(text, answer) or bool(
                answer and answer.get("options") and ctx.points_to(text, question_text or cue, answer["options"], answer.get("text")))
        reply = re.sub(r"<think>.*?</think>", "", self._llm(messages), flags=re.S).strip()
        if leaks(reply):
            messages.append({"role": "assistant", "content": reply})
            messages.append({"role": "user", "content": "That gives the answer away. Rewrite it as a hint "
                                                        "only, without naming or describing the correct option."})
            reply = re.sub(r"<think>.*?</think>", "", self._llm(messages), flags=re.S).strip()
            if leaks(reply):
                reply = ("Pecah soalnya dulu: apa yang sebenarnya ditanyakan, dan konsep apa yang dipakai? "
                         "Lalu uji setiap pilihan dengan contoh kecil buatanmu sendiri, dan coret yang tidak "
                         "sesuai dengan konsep itu. Kalau masih ragu, baca ulang materi unit ini.")
        return reply

    @staticmethod
    def _asked_term(question: str) -> tuple:
        """(term, True) when a recall question asks what a term means ("Apa yang dimaksud dengan
        pernyataan Break?" -> "Break"); ("", False) for other recall questions (facts, reasons, lists)."""
        text = re.sub(r"\s+", " ", question or "").strip()
        m = re.search(r"(?:apa (?:yang )?(?:dimaksud|maksud) (?:dengan|dari)|pengertian(?: dari)?|definisi(?: dari)?|"
                      r"apa itu|what is meant by|what is)\s+(.+?)\s*\?*\s*$", text, re.I)
        if not m:
            return "", False
        term = re.sub(r"^(?:sebuah|suatu|pernyataan|perintah|istilah|konsep|fungsi)\s+", "", m.group(1).strip(" \"'"),
                      flags=re.I)
        term = re.split(r"\s+(?:dalam|pada|di)\s+(?:konteks|sistem|desain|pemrograman|bahasa)\b", term, 1, flags=re.I)[0]
        if len(term.split()) > 6 or re.match(r"(?i)perbedaan|hubungan|alasan|tujuan", term):
            return "", False
        return term.strip(" \"'"), True

    def _recall_hint(self, unit_code: str, question: str, bloom: Optional[str], mode: str) -> str:
        """Hint for a recall question (C1, C2) without the LLM. Its answer is a fact or a meaning from the
        material, so any explanation would give it away: the hint names where it is covered (slide decks,
        the matching KUK) and asks the learner to retrieve it themselves and write it in their own words."""
        term, is_def = self._asked_term(question)
        decks = [d["title"] for d in ctx.slides(unit_code)]
        where = (" atau ".join(f"slide {t}" for t in decks[:3])) if decks else "materi unit ini di Reading Materials"
        kuk = ctx.matching_kuk(unit_code, question, k=1)
        kuk_text = next((k for e in ctx.elements(unit_code) for k in e["kuk"] if kuk and k.startswith(kuk[0] + " ")), "")
        part = f' (KUK {kuk_text})' if kuk_text else ""
        level = (bloom or "C1").upper()
        if not is_def:
            if mode == "b":
                return (f"Ini soal {('mengingat' if level == 'C1' else 'memahami')} ({level}): contoh yang mirip pun akan "
                        f"membuka jawabannya. Coba latihan mengingat: tanpa melihat materi, tulis semua yang kamu ingat "
                        f"tentang topik soal ini, lalu cocokkan dengan {where}{part}.")
            if mode == "c":
                return (f"1. Kata kunci apa di soal ini yang menunjukkan topiknya?\n"
                        f"2. Di bagian mana {where} membahas topik itu{part}?\n"
                        f"3. Setelah membacanya, bagaimana kamu menjawabnya dengan kata-katamu sendiri?")
            return (f"Ini soal {('mengingat' if level == 'C1' else 'memahami')} ({level}): jawabannya ada langsung di materi, "
                    f"jadi tidak saya sebutkan di sini. Baca bagian yang membahasnya di {where}{part}, tulis jawabannya "
                    f"dengan kata-katamu sendiri sebagai catatan, lalu coba soalnya lagi di Practice.")
        if mode == "b":
            return (f"Ini soal mengingat ({level}). Contoh langsung tentang \"{term}\" akan langsung memberi jawabannya, "
                    f"jadi coba sendiri: tulis program kecil yang memakai \"{term}\", jalankan, lalu catat apa yang "
                    f"kamu lihat. Bandingkan dengan istilah lain yang dibahas di {where}.")
        if mode == "c":
            return (f"1. Di bagian mana {where} membahas \"{term}\"?\n"
                    f"2. Tulis contoh kecil yang memakai \"{term}\", lalu jalankan. Apa yang kamu lihat?\n"
                    f"3. Dengan kata-katamu sendiri: apa yang membedakan \"{term}\" dari istilah lain di bagian itu?")
        return (f"Ini soal mengingat ({level}): yang ditanyakan adalah arti \"{term}\", dan arti itulah jawabannya, "
                f"jadi tidak saya jelaskan di sini. Cari \"{term}\" di {where}. Setelah membacanya, tulis artinya "
                f"dengan kata-katamu sendiri sebagai catatan, lalu coba soalnya lagi di Practice.")

    # -- Modified Cornell header: goal, role, why it matters, action plan ---

    @staticmethod
    def _answer_line(ans: Optional[Dict]) -> str:
        if not ans:
            return ""
        parts = list(ans.get("selected") or [])
        if ans.get("other"):
            parts.append(ans["other"])
        return ", ".join(parts)

    def goals(self, user_id: str) -> Dict:
        """Per unit: the official SKKNI goal (title, elements with KUK), the learner's level, their own
        "why it matters" answers and latest action plan (both from Reflection), plus their role."""
        levels = ctx.unit_levels(user_id)
        entries = (self._reflection.list_entries(user_id) or {}).get("entries", [])  # newest first
        out = {}
        for u in ctx.units():
            code = u["code"]
            mine = [e for e in entries if e.get("unit_code") == code]
            why_entry = next((e for e in mine if any(e["answers"].get(k) for k in WHY_KEYS)), None)
            plan_entry = next((e for e in mine if e["answers"].get(PLAN_KEYS[0])), None)
            why = None
            if why_entry:
                a = why_entry["answers"]
                why = {"entry_id": why_entry["entry_id"], "date": why_entry.get("created_at"),
                       "where": self._answer_line(a.get(WHY_KEYS[0])), "why": self._answer_line(a.get(WHY_KEYS[1])),
                       "answers": {k: a.get(k) for k in WHY_KEYS}}
            plan = None
            if plan_entry:
                a = plan_entry["answers"]
                when = self._answer_line(a.get(PLAN_KEYS[1]))
                plan = {"entry_id": plan_entry["entry_id"], "date": plan_entry.get("created_at"),
                        "apply": self._answer_line(a.get(PLAN_KEYS[0])) + (f" ({when.lower()})" if when else ""),
                        "challenges": self._answer_line(a.get(PLAN_KEYS[2])),
                        "next": self._answer_line(a.get(PLAN_KEYS[3])),
                        "motivation": (a.get(PLAN_KEYS[4]) or {}).get("number"),
                        "followup": plan_entry.get("followup_status")}
            out[code] = {"title": u["title"], "elements": ctx.elements(code), "level": levels.get(code), "why": why, "plan": plan}
        return {"role": ctx.role(user_id), "units": out, "why_questions": ctx.reflection_questions(WHY_KEYS)}

    def save_why(self, user_id: str, unit_code: str, answers: Dict) -> Dict:
        """Save "where I'll use it" / "why it matters" into the learner's latest reflection on the unit
        (keeping its other answers), or start a reflection with just these two."""
        if unit_code not in self._unit_codes():
            return {"success": False, "error": "Unknown unit"}
        clean = {k: answers.get(k) for k in WHY_KEYS if isinstance(answers.get(k), dict)}
        entries = (self._reflection.list_entries(user_id) or {}).get("entries", [])
        latest = next((e for e in entries if e.get("unit_code") == unit_code), None)
        merged = dict(latest["answers"]) if latest else {}
        merged.update(clean)
        result = self._reflection.save_entry(user_id, latest["entry_id"] if latest else None, unit_code, merged)
        return {"success": bool(result.get("success")), "entry_id": result.get("entry_id"), "error": result.get("error")}

    def draft_summary(self, user_id: str, unit_code: str) -> Dict:
        cards = self._cards(user_id, unit_code)
        if not cards:
            return {"success": False, "error": "Add a few notes to this sheet first."}
        unit = next((u for u in self.units() if u["code"] == unit_code), {"name": unit_code})
        lines = "\n".join(f"- {c['cue']}: {c['note'][:200]}" for c in cards[:15])
        messages = [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": f"Unit {unit_code} ({unit['name']}). The learner's Cornell notes "
                                        f"(cue: note):\n{lines}\n\nTask: write a first-draft summary of this unit "
                                        "in 2 to 3 sentences, using only what is in these notes. The learner will "
                                        "rewrite it in their own words."},
        ]
        try:
            text = re.sub(r"<think>.*?</think>", "", self._llm(messages), flags=re.S).strip()
            return {"success": True, "text": text}
        except LLMProviderError as e:
            return {"success": False, "error": str(e)}
