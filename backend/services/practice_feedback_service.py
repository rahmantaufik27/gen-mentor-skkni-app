"""
Feedback after a Practice session (Practice -> results page).

When a session is completed, every question the learner answered wrong is
stored (practice_mistakes, migrations/024_practice_feedback.py), because the
session itself only lives in memory. Then:

  * pattern(session)   what the mistakes have in common: 2-3 sentences by the
                       AI when there are 2+ mistakes and at least one above
                       recall level, a rule-based line when they are all
                       recall-level, nothing for fewer than 2.
  * item(mistake)      feedback on one mistake: what the chosen answer
                       suggests (the likely misconception) and one guiding
                       question. Written on request and saved.

The correct option is never shown. The model is not given it, nor the other
options; the reply is checked against the answer key (quoted, named by
letter, or paraphrased), rewritten once, then replaced by a fixed hint.
Recall-level items (C1, C2) get a fixed hint without the AI: for them the
meaning is the answer (same rule as Notes and the learning assistant).
"""

import re
from typing import Dict, List

from psycopg2.extras import Json

from config.database import execute_query
from services import skkni_context as ctx
from services.llm import LLMProviderError, get_llm_provider
from services.notebook_service import NotebookService, RECALL_LEVELS

BLOOM_NAMES = {"C1": "Remember", "C2": "Understand", "C3": "Apply", "C4": "Analyse", "C5": "Evaluate", "C6": "Create"}

_ITEM_SYSTEM = (
    "You are the GAMASKILL tutor. An adult learner training for the Indonesian SKKNI competencies answered ONE "
    "practice question wrong. You are given the question and the learner's (wrong) answer only; you are NOT told the "
    "correct answer. Give formative feedback:\n"
    "1. What the learner's answer suggests they think, and why it does not fit what the question asks (the likely "
    "misconception), in 2 or 3 short sentences.\n"
    "2. One open guiding question that helps them reason about the question again. It must not offer "
    "alternatives to pick from (no 'A or B?') and must not contain the answer.\n"
    "Never state, guess, name or describe the correct answer, and never say which option is right. Do not mention "
    "other options. Write in Indonesian, plainly and kindly, addressing the learner as 'kamu'. Use exactly this format:\n"
    "JAWABANMU: <the 2-3 sentences>\n"
    "COBA: <the one guiding question>"
)
_PATTERN_SYSTEM = (
    "You are the GAMASKILL tutor. Below are the practice questions an adult learner answered wrong, each with its "
    "thinking level (Bloom C1-C6) and the learner's wrong answer. You are NOT told the correct answers. In 2 or 3 "
    "short sentences, say what these mistakes have in common (a thinking habit or a concept), then give one concrete "
    "tip for the next practice. Never state or describe a correct answer. Write in Indonesian, addressing the "
    "learner as 'kamu'. Plain text, no list, no heading."
)


def _clean(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()


def _parse_option(text: str) -> Dict:
    m = re.match(r"^\s*([A-Ea-e])[\.\)]\s*(.*)$", str(text or ""), re.S)
    return {"letter": m.group(1).upper(), "text": m.group(2).strip()} if m else {"letter": "", "text": str(text or "")}


class PracticeFeedbackService:

    # ------------------------------------------------------------------ store

    def record(self, user_id: str, session_id: str, questions: List[Dict], answers: List[Dict]) -> List[Dict]:
        """Store the session's wrong answers (skipped questions are not mistakes to explain) and return
        them as shown to the learner. Recall-level items get their fixed hint right away."""
        by_index = {a["question_index"]: a for a in answers}
        for idx, q in enumerate(questions):
            a = by_index.get(idx)
            if not a or a.get("is_correct"):
                continue
            chosen = next((o for o in q.get("options") or [] if o.get("id") == a.get("selected_answer")), None)
            key = next((o for o in q.get("options") or [] if o.get("id") == q.get("correct_option_id")), None)
            recall = (q.get("bloom_level") or "").upper() in RECALL_LEVELS
            row = {"unit_code": q.get("unit_code"), "bloom_level": q.get("bloom_level"),
                   "question_text": q.get("question_text"), "chosen_letter": a.get("selected_answer")}
            feedback = self._recall_feedback(row) if recall else None
            execute_query(
                """INSERT INTO practice_mistakes (session_id, user_id, question_number, question_id, unit_code,
                       bloom_level, question_text, options, chosen_letter, chosen_text, answer_key, feedback, feedback_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CASE WHEN %s THEN NOW() END)
                   ON CONFLICT (session_id, question_number) DO NOTHING""",
                (session_id, user_id, idx + 1, q.get("question_id"), q.get("unit_code"), q.get("bloom_level"),
                 q.get("question_text") or "", Json([{"letter": o.get("id"), "text": o.get("text")} for o in q.get("options") or []]),
                 a.get("selected_answer"), (chosen or {}).get("text"), (key or {}).get("text"),
                 Json(feedback) if feedback else None, bool(feedback)))
        return self._mistakes(user_id, session_id)

    def _rows(self, user_id: str, session_id: str = None, mistake_id: str = None) -> List[Dict]:
        rows = execute_query(
            """SELECT id, session_id, question_number, question_id, unit_code, bloom_level, question_text, options,
                      chosen_letter, chosen_text, answer_key, feedback
               FROM practice_mistakes
               WHERE user_id = %s AND (%s::text IS NULL OR session_id = %s) AND (%s::text IS NULL OR id::text = %s)
               ORDER BY question_number""",
            (user_id, session_id, session_id, mistake_id, mistake_id), fetch=True) or []
        keys = ("id", "session_id", "question_number", "question_id", "unit_code", "bloom_level", "question_text",
                "options", "chosen_letter", "chosen_text", "answer_key", "feedback")
        return [dict(zip(keys, r), id=str(r[0])) for r in rows]

    def _public(self, row: Dict) -> Dict:
        """A mistake as the browser gets it: everything except the answer key."""
        code = row["unit_code"]
        u = ctx.unit(code) or {}
        kuk_no = (ctx.matching_kuk(code, row["question_text"] + " " + (row.get("chosen_text") or ""), k=1) or [None])[0]
        kuk_text = next((k for e in ctx.elements(code) for k in e["kuk"] if kuk_no and k.startswith(kuk_no + " ")), "")
        bloom = (row.get("bloom_level") or "").upper()
        return {
            "id": row["id"], "number": row["question_number"], "question_id": row.get("question_id"),
            "unit_code": code, "unit_short": u.get("short") or code, "unit_name": u.get("name") or "",
            "bloom": bloom, "bloom_name": BLOOM_NAMES.get(bloom, ""), "recall": bloom in RECALL_LEVELS,
            "question_text": row["question_text"], "options": row.get("options") or [],
            "chosen_letter": row.get("chosen_letter"), "kuk": kuk_no, "kuk_text": kuk_text,
            "slides": ctx.slides(code)[:2], "feedback": row.get("feedback"),
        }

    def _mistakes(self, user_id: str, session_id: str) -> List[Dict]:
        return [self._public(r) for r in self._rows(user_id, session_id)]

    def get(self, user_id: str, session_id: str) -> Dict:
        rows = execute_query("SELECT text, kind FROM practice_patterns WHERE session_id = %s AND user_id = %s",
                             (session_id, user_id), fetch=True) or []
        return {"success": True, "mistakes": self._mistakes(user_id, session_id),
                "pattern": {"text": rows[0][0], "kind": rows[0][1]} if rows else None}

    # ------------------------------------------------------------------ guard

    @staticmethod
    def _gives_away(reply: str, row: Dict) -> bool:
        """The reply quotes or names the correct option, or points at it in other words: it repeats word
        pairs only the correct option has (skkni_context.points_to), or holds at least half of the words
        only the correct option has (not in the question, not in the learner's answer)."""
        key_text = row.get("answer_key") or ""
        if not key_text:
            return False
        letter = next((o.get("letter") for o in row.get("options") or [] if o.get("text") == key_text), None)
        if NotebookService._leaks_answer(reply, {"letter": letter, "text": key_text}):
            return True
        if ctx.points_to(reply, row.get("question_text"), row.get("options") or [], key_text, row.get("chosen_text")):
            return True
        own = ctx.words(key_text) - ctx.words(row.get("question_text")) - ctx.words(row.get("chosen_text"))
        return len(own) >= 3 and len(own & ctx.words(reply)) / len(own) >= 0.5

    # ------------------------------------------------------------------ one mistake

    @staticmethod
    def _recall_feedback(row: Dict) -> Dict:
        code = row["unit_code"]
        decks = [d["title"] for d in ctx.slides(code)]
        where = " atau ".join(f"slide {t}" for t in decks[:2]) if decks else "materi unit ini di Reading Materials"
        kuk = (ctx.matching_kuk(code, row["question_text"], k=1) or [None])[0]
        level = (row.get("bloom_level") or "C1").upper()
        kind = "mengingat" if level == "C1" else "memahami"
        return {"kind": "recall", "suggests": (
            f"Ini soal {kind} ({level}): jawabannya ada langsung di materi, jadi tidak saya jelaskan di sini. "
            f"Jawabanmu ({row.get('chosen_letter') or '-'}) belum sesuai dengan yang dijelaskan materi. Baca lagi "
            f"bagian yang membahasnya di {where}" + (f" (KUK {kuk})" if kuk else "") + ", tulis jawabannya dengan "
            "kata-katamu sendiri sebagai catatan, lalu coba soalnya lagi."), "try": ""}

    @staticmethod
    def _parse_item(text: str) -> Dict:
        m1 = re.search(r"JAWABANMU\s*:\s*(.+?)(?=\n\s*COBA\s*:|\Z)", text, re.S | re.I)
        m2 = re.search(r"COBA\s*:\s*(.+)", text, re.S | re.I)
        suggests = (m1.group(1) if m1 else re.split(r"\n\s*COBA\s*:", text, flags=re.I)[0]).strip()
        return {"kind": "ai", "suggests": suggests.strip("* "), "try": (m2.group(1).strip().strip("* ") if m2 else "")}

    def item(self, user_id: str, mistake_id: str) -> Dict:
        rows = self._rows(user_id, mistake_id=mistake_id)
        if not rows:
            return {"success": False, "error": "That practice question was not found."}
        row = rows[0]
        if row.get("feedback"):
            return {"success": True, "feedback": row["feedback"], "cached": True}
        if (row.get("bloom_level") or "").upper() in RECALL_LEVELS:
            feedback = self._recall_feedback(row)
        else:
            u = ctx.unit(row["unit_code"]) or {}
            bloom = (row.get("bloom_level") or "").upper()
            messages = [
                {"role": "system", "content": _ITEM_SYSTEM},
                {"role": "user", "content": (
                    f"Unit: {row['unit_code']} {u.get('title') or ''}\n"
                    f"Thinking level: {bloom} ({BLOOM_NAMES.get(bloom, '')})\n"
                    f"Question: {row['question_text']}\n"
                    f"The learner's answer (wrong): {row.get('chosen_letter')}. {row.get('chosen_text') or ''}")},
            ]
            try:
                reply = _clean(get_llm_provider().chat(messages))
                if self._gives_away(reply, row):
                    messages += [{"role": "assistant", "content": reply},
                                 {"role": "user", "content": "That gives the correct answer away. Rewrite it in the same "
                                                             "format without stating or describing the correct answer."}]
                    reply = _clean(get_llm_provider().chat(messages))
            except LLMProviderError as e:
                return {"success": False, "error": str(e)}
            if self._gives_away(reply, row):
                feedback = {"kind": "fallback", "suggests": (
                    f"Jawabanmu ({row.get('chosen_letter')}) belum menjawab apa yang sebenarnya ditanyakan. Baca lagi "
                    "soalnya pelan-pelan dan tandai kata kerjanya: apa yang diminta, dan dengan kriteria apa?"),
                    "try": "Sebelum melihat pilihan lagi, tulis dulu jawabanmu sendiri dalam satu kalimat. Pilihan mana "
                           "yang paling dekat dengan itu, dan mengapa?"}
            else:
                feedback = self._parse_item(reply)
        execute_query("UPDATE practice_mistakes SET feedback = %s, feedback_at = NOW() WHERE id::text = %s AND user_id = %s",
                      (Json(feedback), mistake_id, user_id))
        return {"success": True, "feedback": feedback, "cached": False}

    # ------------------------------------------------------------------ the session's pattern

    def pattern(self, user_id: str, session_id: str) -> Dict:
        saved = execute_query("SELECT text, kind FROM practice_patterns WHERE session_id = %s AND user_id = %s",
                              (session_id, user_id), fetch=True) or []
        if saved:
            return {"success": True, "text": saved[0][0], "kind": saved[0][1], "cached": True}
        rows = self._rows(user_id, session_id)
        if len(rows) < 2:
            return {"success": True, "text": None, "kind": "none"}
        above = [r for r in rows if (r.get("bloom_level") or "").upper() not in RECALL_LEVELS]
        if not above:
            units = sorted({(ctx.unit(r["unit_code"]) or {}).get("short") or r["unit_code"] for r in rows})
            text, kind = (f"Semua kesalahanmu ada di soal mengingat dan memahami (C1–C2) unit {', '.join(units)}: istilah "
                          "dan konsep dasarnya belum melekat. Baca ulang slide unit itu, lalu tulis arti setiap istilah "
                          "dengan kata-katamu sendiri di Notes dan uji dirimu dengan Self-test."), "rule"
        else:
            lines = "\n".join(
                f"- {(r.get('bloom_level') or '').upper()}: {r['question_text'][:300]} | learner's wrong answer: "
                f"{r.get('chosen_text') or r.get('chosen_letter')}" for r in rows[:8])
            messages = [{"role": "system", "content": _PATTERN_SYSTEM}, {"role": "user", "content": lines}]
            try:
                text = _clean(get_llm_provider().chat(messages))
                if any(self._gives_away(text, r) for r in rows):
                    messages += [{"role": "assistant", "content": text},
                                 {"role": "user", "content": "That gives a correct answer away. Rewrite it without "
                                                             "stating or describing any correct answer."}]
                    text = _clean(get_llm_provider().chat(messages))
            except LLMProviderError as e:
                return {"success": False, "error": str(e)}
            kind = "ai"
            if not text or any(self._gives_away(text, r) for r in rows):
                levels = sorted({(r.get("bloom_level") or "").upper() for r in above})
                text, kind = (f"Kesalahanmu paling banyak di soal level {', '.join(levels)}: soal yang meminta kamu "
                              "menerapkan atau menilai, bukan sekadar mengingat. Di latihan berikutnya, tulis dulu "
                              "apa yang diminta soal dan kriteria yang akan kamu pakai sebelum membaca pilihan."), "rule"
        execute_query("INSERT INTO practice_patterns (session_id, user_id, text, kind) VALUES (%s, %s, %s, %s) "
                      "ON CONFLICT (session_id) DO NOTHING", (session_id, user_id, text, kind))
        return {"success": True, "text": text, "kind": kind, "cached": False}

    # ------------------------------------------------------------------ history

    def history(self, user_id: str, limit: int = 20) -> Dict:
        """The learner's practice sessions, newest first, with what was kept of each, and the units the
        next session will cover."""
        rows = execute_query(
            """SELECT a.id, a.session_id, a.completed_at, a.total_questions, a.correct_answers, a.result IS NOT NULL,
                      COALESCE(m.n, 0), COALESCE(m.with_fb, 0), p.session_id IS NOT NULL
               FROM practice_attempts a
               LEFT JOIN (SELECT session_id, COUNT(*) n, COUNT(feedback) with_fb FROM practice_mistakes
                          WHERE user_id = %s GROUP BY session_id) m ON m.session_id = a.session_id
               LEFT JOIN practice_patterns p ON p.session_id = a.session_id AND p.user_id = %s
               WHERE a.user_id = %s ORDER BY a.completed_at DESC LIMIT %s""",
            (user_id, user_id, user_id, limit), fetch=True) or []
        levels: Dict[str, Dict[str, str]] = {}
        if rows:
            for attempt_id, unit_code, level in execute_query(
                    "SELECT practice_attempt_id, unit_code, unit_mastery_level FROM practice_attempt_units "
                    "WHERE practice_attempt_id = ANY(%s::uuid[])", ([str(r[0]) for r in rows],), fetch=True) or []:
                levels.setdefault(str(attempt_id), {})[unit_code] = level
        units = {ctx.truncated(u["code"]): u for u in ctx.units()}
        sessions = []
        for attempt_id, sid, done_at, total, correct, kept, n_mistakes, with_fb, has_pattern in rows:
            per_unit = levels.get(str(attempt_id)) or {}
            shorts = {c: (units.get(c) or {}).get("short") or c.split(".")[-1] for c in per_unit}
            sessions.append({
                "session_id": sid, "completed_at": done_at.isoformat() if done_at else None,
                "total_questions": total, "correct_answers": correct,
                "units": sorted(shorts.values()),
                "levels": {shorts[c]: lv for c, lv in sorted(per_unit.items(), key=lambda kv: shorts[kv[0]])},
                "kept": bool(sid and kept), "mistakes": n_mistakes, "with_feedback": with_fb,
                "has_pattern": bool(has_pattern),
            })
        return {"success": True, "sessions": sessions, "next": self.next_units(user_id)}

    @staticmethod
    def next_units(user_id: str) -> List[Dict]:
        """Units the next practice session covers (below target), with their level: from Practice since
        the latest Test, else from that Test."""
        from services.mastery_service import MasteryService
        summary = MasteryService().get_user_mastery_summary(user_id)
        gap = set(summary.get("effective_remedial_units") or [])
        if not gap:
            return []
        latest = MasteryService.practice_levels_since_last_test(user_id)  # else the latest Test level
        tested = {u.get("unit_code"): u for u in summary.get("units") or []}
        out = []
        for u in ctx.units():
            short_code = ctx.truncated(u["code"])
            if short_code in gap:
                t = tested.get(short_code) or {}
                out.append({"code": u["code"], "short": u["short"], "name": u["name"],
                            "level": latest.get(short_code) or t.get("unit_mastery_level"),
                            "target": t.get("target_level") or "C4"})
        return out

    def session(self, user_id: str, session_id: str) -> Dict:
        """A past session's results page: the kept result plus its mistakes (with any feedback) and pattern."""
        rows = execute_query("SELECT result, completed_at FROM practice_attempts WHERE user_id = %s AND session_id = %s",
                             (user_id, session_id), fetch=True) or []
        if not rows or not rows[0][0]:
            return {"success": False, "error": "This practice session was not kept."}
        result, done_at = rows[0]
        kept = self.get(user_id, session_id)
        return dict(result, success=True, mistakes=kept["mistakes"], pattern=kept["pattern"],
                    completed_at=done_at.isoformat() if done_at else None)

    # ------------------------------------------------------------------ against the goal

    @staticmethod
    def goal(user_id: str, unit_codes) -> Dict[str, Dict]:
        """Per unit in the session (truncated codes, as unit_mastery has them): name, Test level and target."""
        levels = ctx.unit_levels(user_id)
        wanted = {ctx.truncated(c) for c in unit_codes}
        out = {}
        for u in ctx.units():
            short_code = ctx.truncated(u["code"])
            if short_code in wanted:
                lv = levels.get(u["code"]) or {}
                out[short_code] = {"code": u["code"], "short": u["short"], "name": u["name"],
                                   "test_level": lv.get("level"), "target": lv.get("target") or "C4"}
        return out
