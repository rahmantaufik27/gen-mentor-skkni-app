"""
Read-only learner and curriculum context shared by the Notes sheet header
(services/notebook_service.py) and the learning assistant
(services/tutor_service.py).

  units()                 the six units (code, short, name) + official SKKNI title
  elements(unit_code)     the unit's SKKNI elements with their KUK, in order
  role(user_id)           the learner's target role and SKKNI level
  unit_levels(user_id)    per unit: Test level, target, status
  question_bank()         every bank question with stem, options, key, Bloom level
  match_question(text)    the bank question a pasted text is, if any
  references(unit, q, k)  the unit's reference texts that best match a question
  slides(unit)            the unit's slide decks (title, url) to point learners to

Graph data changes rarely, so it is cached per process for a few minutes.
"""

import json
import os
import re
import time
from typing import Dict, List, Optional

from config.database import execute_query
from services.mastery_service import MasteryService, MASTERED
from services.neo4j_service import get_neo4j_service

GRAPH_DB = "fix-knowledge-question-base"
ACTIVE_ROLE, ACTIVE_LEVEL = "Assistant Web Developer", 4  # the one track with content (frontend data/skkni_ladder.py)
_TTL = 600
_CONFIG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "reflection_questions.json")
_cache: Dict[str, tuple] = {}

# common Indonesian / English words that say nothing about the topic
STOP = set("""yang untuk dengan dalam adalah dapat pada atau dari akan agar harus tidak juga lebih sesuai secara karena
setiap seperti sebagai bisa sudah belum kepada oleh saat tersebut sangat paling tepat ini itu dan apa apakah bagaimana
mengapa kenapa kapan dimana mana siapa berikut berikutnya the and for with that this what how why when which are is
was were be been you your can will dimaksud maksud jelaskan tolong saya kamu anda ada ke di""".split())


def _cached(key: str, loader):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < _TTL:
        return hit[1]
    value = loader()
    _cache[key] = (time.time(), value)
    return value


def words(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 3 and w not in STOP}


def truncated(code: str) -> str:
    """J.620100.005.02 -> J.620100.005 (the form mastery results use)."""
    return ".".join((code or "").split(".")[:3])


# ----------------------------------------------------------------------------- curriculum

def units() -> List[Dict]:
    def load():
        with open(_CONFIG, encoding="utf-8") as f:
            cfg = json.load(f)
        titles = {u.get("unit_code"): u.get("title") for u in get_neo4j_service().get_all_units()}
        return [{"code": u["code"], "short": u["short"], "name": u["name"], "title": titles.get(u["code"]) or u["name"]}
                for u in cfg.get("units", [])]
    return _cached("units", load)


def unit(code: str) -> Optional[Dict]:
    return next((u for u in units() if u["code"] == code), None)


def reflection_questions(keys) -> List[Dict]:
    """The Reflection questions with these keys (text, options, placeholder), in the given order."""
    def load():
        with open(_CONFIG, encoding="utf-8") as f:
            cfg = json.load(f)
        found = {}
        for step in cfg.get("steps", []):
            for q in step.get("questions", []):
                found[q.get("key")] = {"key": q.get("key"), "text": q.get("text"), "options": q.get("options") or [],
                                       "other_placeholder": q.get("other_placeholder") or ""}
        return found
    found = _cached("reflection_questions", load)
    return [found[k] for k in keys if k in found]


def elements(unit_code: str) -> List[Dict]:
    """[{"nomor": 1, "text": "...", "kuk": ["1.1 ...", ...]}], in SKKNI order."""
    def load():
        rows = get_neo4j_service()._run_query(
            """
            MATCH (:CompetencyUnit {kode: $k})-[:HAS_ELEMENT]->(e:ElementCompetency)
            OPTIONAL MATCH (e)-[:HAS_PERFORMANCE_CRITERION]->(pc:PerformanceCriterion)
            WITH e, pc ORDER BY pc.text
            RETURN e.nomor AS nomor, e.text AS text, collect(pc.text) AS kuk
            ORDER BY nomor, text
            """, {"k": unit_code}, purpose="skkni_elements", database=GRAPH_DB)
        out = []
        for i, r in enumerate(rows, 1):
            out.append({"nomor": int(r.get("nomor") or i), "text": r.get("text") or "",
                        "kuk": [k for k in (r.get("kuk") or []) if k]})
        return out
    return _cached("elements:" + unit_code, load)


def slides(unit_code: str) -> List[Dict]:
    def load():
        return [{"title": m.get("title"), "url": m.get("url")}
                for m in get_neo4j_service().get_all_materials()
                if m.get("unit_code") == unit_code and m.get("title")]
    return _cached("slides:" + unit_code, load)


def references(unit_code: str, query: str, k: int = 3, limit: int = 500) -> List[str]:
    """The unit's reference texts (knowledge graph) with the most words in common with the query."""
    texts = _cached("refs:" + unit_code, lambda: get_neo4j_service().get_existing_learning_materials(unit_code))
    q = words(query)
    if not q:
        return []
    scored = sorted(((len(q & words(t)), t) for t in texts), key=lambda x: -x[0])
    return [(t if len(t) <= limit else t[:limit].rsplit(" ", 1)[0] + " …") for score, t in scored[:k] if score > 0]


def matching_kuk(unit_code: str, text: str, k: int = 2) -> List[str]:
    """The KUK numbers ("2.2") whose wording best matches a text."""
    q = words(text)
    scored = []
    for e in elements(unit_code):
        for kuk in e["kuk"]:
            m = re.match(r"^\s*(\d+\.\d+)\s+(.*)$", kuk)
            if m:
                scored.append((len(q & words(m.group(2))), m.group(1)))
    scored.sort(key=lambda x: -x[0])
    return [num for score, num in scored[:k] if score >= 2]


# ----------------------------------------------------------------------------- learner

def role(user_id: str) -> Dict:
    rows = execute_query("SELECT target_role, target_level FROM users WHERE id::text = %s", (str(user_id),), fetch=True) or []
    r, lvl = (rows[0] if rows else (None, None))
    return {"name": r or ACTIVE_ROLE, "level": lvl or ACTIVE_LEVEL, "chosen": bool(r)}


def unit_levels(user_id: str) -> Dict[str, Dict]:
    """{full unit code: {"level": "C2" | None, "target": "C4", "status": "Mastered" | "Remedial" | None}}."""
    summary = MasteryService().get_user_mastery_summary(user_id)
    tested = bool(summary.get("success") and summary.get("has_attempts"))
    by_unit = {u.get("unit_code"): u for u in summary.get("units", [])} if tested else {}
    out = {}
    for u in units():
        row = by_unit.get(truncated(u["code"])) or {}
        out[u["code"]] = {"level": row.get("unit_mastery_level"), "target": row.get("target_level") or "C4",
                          "status": row.get("mastery_status") if tested else None}
    return out


def default_unit(user_id: str) -> str:
    """The unit to help with when the page doesn't say: the lowest Remedial unit, else the first unit."""
    levels = unit_levels(user_id)
    remedial = [(int(str(v["level"] or "C0")[1:] or 0), code) for code, v in levels.items()
                if v["status"] and v["status"] != MASTERED]
    return min(remedial)[1] if remedial else units()[0]["code"]


# ----------------------------------------------------------------------------- question bank

def key_of(record: Dict) -> Dict:
    """The correct option as {"letter", "text"} (a key given only as a letter takes its option's text)."""
    raw = (record.get("correct_answer_text") or "").strip()
    m = re.match(r"^\s*([A-Ea-e])(?:[\.\)]\s*(.*))?$", raw, re.S)
    if not m:
        return {"letter": None, "text": raw}
    letter, text = m.group(1).upper(), (m.group(2) or "").strip()
    if not text:
        for option in record.get("options") or []:
            o = re.match(r"^\s*([A-Ea-e])[\.\)]\s*(.*)$", option or "", re.S)
            if o and o.group(1).upper() == letter:
                text = o.group(2).strip()
    return {"letter": letter, "text": text}


def question_bank() -> List[Dict]:
    def load():
        rows = get_neo4j_service()._query_completeknowledgebase_questions(None)
        out = []
        for r in rows:
            if not r.get("question_text"):
                continue
            opts = r.get("options") or []
            out.append({"id": r["question_id"], "unit": r.get("unit_code"), "bloom": r.get("bloom_level"),
                        "stem": r["question_text"], "options": [str(o) for o in opts],
                        "key": key_of(r), "stem_words": words(r["question_text"]),
                        "option_words": [words(re.sub(r"^\s*[A-Ea-e][\.\)]\s*", "", str(o))) for o in opts]})
        return out
    return _cached("bank", load)


def _bigrams(text: str) -> set:
    toks = [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 3 and w not in STOP]
    return set(zip(toks, toks[1:]))


def points_to(reply: str, stem: str, options: List, key_text: str, chosen_text: str = None) -> bool:
    """True if a hint points at the correct option in other words. Two rules:

    * word pairs: it repeats at least two word pairs only the correct option has (not the question,
      not another option), more than for any other option. Catches keys that differ from a wrong
      option only in order ("form after choosing" vs "choosing before the form").
    * leaning: it holds at least half (and 2+) of the words that set the correct option apart from
      the other options, question words included, and clearly more than for any other option. Catches
      questions whose stem already says the answer, where the hint restates it.

    chosen_text: the learner's own (wrong) answer, which feedback is meant to discuss, so it is left
    out of the comparison."""
    def clean(o):
        return re.sub(r"^\s*[A-Ea-e][\.\)]\s*", "", (o.get("text") if isinstance(o, dict) else str(o)) or "").strip()
    texts = [clean(o) for o in options or []]
    key = (key_text or "").strip()
    key_i = next((i for i, t in enumerate(texts) if t == key), None)
    if key_i is None or len(texts) < 2:
        return False
    chosen_i = next((i for i, t in enumerate(texts) if chosen_text and t == chosen_text.strip()), None)
    rivals = [i for i in range(len(texts)) if i not in (key_i, chosen_i)]

    said, stem_pairs = _bigrams(reply), _bigrams(stem)

    def pair_hits(i):
        others = set().union(*[_bigrams(t) for j, t in enumerate(texts) if j != i])
        return len((_bigrams(texts[i]) - stem_pairs - others) & said)
    key_pairs = pair_hits(key_i)
    if key_pairs >= 2 and key_pairs > max([pair_hits(i) for i in rivals] + [0]):
        return True

    option_words = [words(t) for t in texts]
    common = set.intersection(*option_words) if option_words else set()
    reply_words = words(reply)

    def lean(i):
        own = option_words[i] - common
        return (len(own & reply_words) / len(own), len(own & reply_words)) if own else (0.0, 0)
    key_share, key_n = lean(key_i)
    rival_share = max([lean(i)[0] for i in rivals] + [0.0])
    return key_n >= 2 and key_share >= 0.5 and key_share >= 1.5 * rival_share


def match_question(text: str) -> Optional[Dict]:
    """The bank question a learner pasted, if any: its options are there (2+ of them) with half of the
    stem, a long stem is there almost word for word, or the options are there without their stem (all
    but at most one of 3+ options). A short concept question in the learner's own words is not a match."""
    msg = words(text)
    if len(msg) < 4:
        return None
    best, best_score = None, 0.0
    for q in question_bank():
        stem = q["stem_words"]
        if not stem:
            continue
        stem_cov = len(stem & msg) / len(stem)
        options = [ow for ow in q["option_words"] if ow]
        opts_there = sum(1 for ow in options if len(ow & msg) / len(ow) >= 0.7)
        by_stem = (opts_there >= 2 and stem_cov >= 0.5) or (len(stem) >= 6 and stem_cov >= 0.8)
        by_options = len(options) >= 3 and opts_there >= len(options) - 1
        if by_stem or by_options:
            score = stem_cov + 0.1 * opts_there
            if score > best_score:
                best, best_score = q, score
    return best


def questions_in(texts: List[str]) -> List[Dict]:
    """The bank questions pasted anywhere in a conversation (most recent first, no repeats)."""
    found, seen = [], set()
    for text in reversed(texts or []):
        q = match_question(text)
        if q and q["id"] not in seen:
            found.append(q)
            seen.add(q["id"])
    return found
