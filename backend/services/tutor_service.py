"""
Learning assistant (the chat bubble on every learner page), pedagogical version.

A reply
  * knows the learner's role, the unit they are working on and their level in it;
  * is based on the unit's reference texts in the knowledge graph when they match the question,
    and points to the unit's KUK and slide decks;
  * ends with one short question that checks understanding ("Check yourself").

A practice/test question from the bank, pasted into the chat, is never answered: the assistant gives a
level-aware hint instead, through the same guard as Notes (NotebookService.guarded_reply). The learner
can then ask for a similar example or guiding questions on that question.

The guard holds for the whole conversation. A bank question is recognised in any of the learner's turns,
also from its options alone (skkni_context.questions_in). Once one has been pasted, every later reply of
the grounded tutor is told not to reveal its answer and is checked against the key and options of every
such question (letter, key text, bare letter, and skkni_context.points_to); a reply that reveals one is
rewritten once and otherwise replaced by a fixed hint.

It never reads the learner's answers to tests or practice.
"""

import re
from typing import Dict, List, Optional

from services import skkni_context as ctx
from services.llm import LLMProviderError, get_llm_provider
from services.notebook_service import NotebookService, _question_cue

MAX_TURNS = 8
GUARD_MODES = {"hint": "a", "example": "b", "guide": "c"}
_CHECK = re.compile(r"^\s*(?:\*\*)?\s*(?:cek|check|cek pemahaman|check yourself)\s*(?:\*\*)?\s*:\s*(.+)$", re.I)
_PASTED_RULE = (
    "\n\nIMPORTANT: earlier in this conversation the learner pasted a practice question from the course bank. "
    "They must still answer it themselves. Never state, confirm, rule out or hint at which of its options is "
    "correct, not by letter and not in other words. Help with the underlying concept instead.")
_REWRITE = ("That gives the answer away. Rewrite it as help with the concept only, without naming, confirming "
            "or describing the correct option.")
_DECLINE = ("Aku tidak bisa memberi tahu pilihan yang benar untuk soal latihan ini, karena kamu masih perlu "
            "menjawabnya sendiri. Coba pecah soalnya: konsep apa yang diuji, dan apa yang membedakan setiap "
            "pilihan? Uji setiap pilihan dengan contoh kecil buatanmu, lalu coret yang tidak sesuai. Kalau masih "
            "ragu, minta aku menjelaskan konsepnya.")


def _split_check(raw: str):
    """(body, check question) of a grounded reply: the last 'CEK:' line is the check."""
    lines, check = raw.splitlines(), ""
    for i in range(len(lines) - 1, -1, -1):
        m = _CHECK.match(lines[i])
        if m:
            check = m.group(1).strip().strip("*").strip()
            lines = lines[:i] + lines[i + 1:]
            break
    return "\n".join(lines).strip(), check


def _reveals_any(parts, questions: List[Dict]) -> bool:
    """Each part is checked on its own: words added by another part can hide a reply that points
    to the key (skkni_context.points_to compares shares of words)."""
    pieces = []
    for part in parts:
        if part:
            pieces.append(part)
            pieces += [p for p in re.split(r"\n\s*\n", part) if p.strip() and p.strip() != part.strip()]
    return any(_reveals(piece, questions) for piece in pieces)


def _reveals(text: str, questions: List[Dict]) -> bool:
    """True if a reply gives away the answer of one of the questions pasted in the conversation."""
    clean = re.sub(r"[*_`]+", "", text or "")
    for q in questions:
        key = q.get("key") or {}
        letter = (key.get("letter") or "").upper()
        if NotebookService._leaks_answer(clean, key):
            return True
        if letter and re.match(r"^\s*\(?" + letter + r"\)?(?:[\.\):]|\s*$)", clean.strip()):
            return True
        if ctx.points_to(clean, q["stem"], q["options"], key.get("text")):
            return True
    return False


class TutorService:
    def __init__(self, notebook_service):
        self.notebook = notebook_service

    # -------------------------------------------------------------------- context

    def context(self, user_id: str) -> Dict:
        """What the assistant knows about the learner, for the panel's context strip."""
        try:
            levels = ctx.unit_levels(user_id)
            return {"success": True, "role": ctx.role(user_id), "default_unit": ctx.default_unit(user_id),
                    "units": [dict(u, **(levels.get(u["code"]) or {})) for u in ctx.units()]}
        except Exception as e:
            return {"success": False, "error": f"Could not load the assistant's context: {e}"}

    # -------------------------------------------------------------------- replies

    def reply(self, user_id: str, messages: List[Dict], unit_code: Optional[str] = None,
              page: Optional[str] = None, guard: Optional[Dict] = None) -> Dict:
        conversation = [{"role": m["role"], "content": str(m.get("content") or "").strip()}
                        for m in (messages or []) if isinstance(m, dict) and m.get("role") in ("user", "assistant")
                        and str(m.get("content") or "").strip()][-MAX_TURNS:]
        try:
            # a follow-up on a question the assistant is already guarding (Similar example / Guiding questions)
            if guard and guard.get("question_id"):
                q = next((x for x in ctx.question_bank() if x["id"] == guard["question_id"]), None)
                if q:
                    return self._guarded(q, guard.get("mode") or "hint")
            if not conversation or conversation[-1]["role"] != "user":
                return {"success": False, "error": "Please type a message to start the conversation."}
            last = conversation[-1]["content"]
            q = ctx.match_question(last)
            if q:
                return self._guarded(q, "hint")
            pasted = ctx.questions_in([m["content"] for m in conversation[:-1] if m["role"] == "user"])
            unit = ctx.unit(unit_code or "") or ctx.unit(ctx.default_unit(user_id))
            return self._grounded(user_id, conversation, unit, page, pasted)
        except LLMProviderError as e:
            return {"success": False, "error": str(e)}
        except Exception as e:
            return {"success": False, "error": f"The assistant is unavailable right now: {e}"}

    def _guarded(self, q: Dict, mode: str) -> Dict:
        mode = mode if mode in GUARD_MODES else "hint"
        text = self.notebook.guarded_reply(q["unit"], _question_cue(q["stem"]), "", q["stem"], q["bloom"],
                                           GUARD_MODES[mode], dict(q["key"], options=q["options"]))
        u = ctx.unit(q["unit"]) or {}
        return {"success": True, "reply": text, "guarded": True, "mode": mode,
                "recall": (q["bloom"] or "").upper() in ("C1", "C2"),
                "question": {"id": q["id"], "unit": q["unit"], "short": u.get("short") or q["unit"], "bloom": q["bloom"]}}

    def _grounded(self, user_id: str, conversation: List[Dict], unit: Dict, page: Optional[str],
                  pasted: Optional[List[Dict]] = None) -> Dict:
        code = unit["code"]
        role = ctx.role(user_id)
        level = ctx.unit_levels(user_id).get(code) or {}
        level_text = (f"current level {level['level']}, target {level['target']}" if level.get("level")
                      else "not tested yet")
        elements = "; ".join(f"{e['nomor']}. {e['text']}" for e in ctx.elements(code))
        asked = " ".join(m["content"] for m in conversation if m["role"] == "user")[-600:]
        refs = ctx.references(code, asked, k=3)
        system = (
            f"You are the GAMASKILL learning assistant, a patient tutor for adults training toward the Indonesian "
            f"SKKNI competencies for the role {role['name']} (SKKNI level {role['level']}). The learner is working on "
            f"unit {code} \"{unit['title']}\" ({level_text})"
            + (f", on the {page} page" if page else "") + f". The unit's elements: {elements}.\n"
            "Teach, don't just tell: explain clearly and briefly (at most about 150 words), connect the idea to the "
            "learner's work where it helps, and use a short code example in a ``` block when it makes things clearer. "
            "Base your answer on the COURSE REFERENCE below when it covers the question; if it does not, say so in "
            "one short sentence and answer from general knowledge. Never solve or pick the options of practice or "
            "test questions: give a hint instead. Answer in the learner's language (usually Indonesian). "
            "End with one last line that starts with 'CEK:' followed by one short question that checks whether the "
            "learner understood."
            + ("\n\nCOURSE REFERENCE (unit " + code + "):\n" + "\n".join(f"[{i}] {t}" for i, t in enumerate(refs, 1))
               if refs else "\n\n(No course reference matched this question.)")
            + (_PASTED_RULE if pasted else "")
        )
        messages = [{"role": "system", "content": system}] + conversation
        raw = re.sub(r"<think>.*?</think>", "", get_llm_provider().chat(messages), flags=re.S).strip()
        body, check = _split_check(raw)
        if pasted and _reveals_any((raw, body, check), pasted):
            messages += [{"role": "assistant", "content": raw}, {"role": "user", "content": _REWRITE}]
            raw = re.sub(r"<think>.*?</think>", "", get_llm_provider().chat(messages), flags=re.S).strip()
            body, check = _split_check(raw)
            if _reveals_any((raw, body, check), pasted):
                q = pasted[0]
                u = ctx.unit(q["unit"]) or {}
                return {"success": True, "reply": _DECLINE, "guarded": True, "mode": "hint",
                        "recall": (q["bloom"] or "").upper() in ("C1", "C2"),
                        "question": {"id": q["id"], "unit": q["unit"], "short": u.get("short") or q["unit"],
                                     "bloom": q["bloom"]}}
        if not body:   # the model returned only its check line
            body, check = (check, "") if check else ("Maaf, coba tanyakan lagi dengan kalimat lain.", "")
        return {"success": True, "reply": body, "check": check, "guarded": False,
                "unit": {"code": code, "short": unit["short"], "name": unit["name"]},
                "sources": {"kuk": ctx.matching_kuk(code, asked + " " + body), "slides": ctx.slides(code)[:2],
                            "grounded": bool(refs)}}
