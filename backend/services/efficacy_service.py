"""
Self-efficacy over time (Reflection -> "How sure am I that I can do this at work?").

Each reflection on a unit can rate every SKKNI element of it from 1 (not yet)
to 5 (very confident), stored as the reflection's "self_efficacy" answer
(services/reflection_service.py). This service turns those answers into:

  points       per reflection: date, average and per-element ratings
  levels       the measured level of the unit at each of those dates (the
               latest Test result, or a later Practice result) and now
  elements     per element: latest and previous rating, the learner's Notes
               cues tagged with it and how they did in self-test, and wrong
               Practice answers that match its KUK
  calibration  up to three messages comparing confidence with what the learner
               has shown: "feels sure, not yet shown", "better than you think",
               "on track"

Read-only; it never changes any learner data.
"""

from datetime import datetime
from typing import Dict, List, Optional

from config.database import execute_query
from services import skkni_context as ctx
from services.reflection_service import ReflectionService

KEY = "self_efficacy"


def _when(value) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    try:
        return datetime.fromisoformat(str(value)).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


class EfficacyService:
    def __init__(self):
        self.reflection = ReflectionService()

    def _points(self, user_id: str, unit_code: str) -> List[Dict]:
        entries = (self.reflection.list_entries(user_id) or {}).get("entries", [])
        points = []
        for e in entries:
            ans = (e.get("answers") or {}).get(KEY)
            if e.get("unit_code") != unit_code or not ans:
                continue
            ratings = {int(x["element"]): int(x["rating"]) for x in ans.get("selected") or []
                       if isinstance(x, dict) and "element" in x and "rating" in x}
            if ratings:
                points.append({"entry_id": e["entry_id"], "date": e.get("created_at"), "ratings": ratings,
                               "avg": round(sum(ratings.values()) / len(ratings), 2)})
        return sorted(points, key=lambda p: p["date"] or "")

    @staticmethod
    def _level_events(user_id: str, unit_code: str) -> List[tuple]:
        """[(when, level, source)] for the unit, oldest first: each Test and Practice result."""
        short = ctx.truncated(unit_code)
        events = []
        for done_at, level, stage in execute_query(
                """SELECT a.completed_at, m.unit_mastery_level, a.test_stage FROM user_mastery_level m
                   JOIN quiz_attempts a ON a.id = m.attempt_id
                   WHERE a.user_id = %s AND m.unit_code = %s AND a.completed_at IS NOT NULL""",
                (user_id, short), fetch=True) or []:
            events.append((_when(done_at), level, "Test" if stage in (None, "pre") else "Evaluation"))
        for done_at, level in execute_query(
                """SELECT pa.completed_at, pau.unit_mastery_level FROM practice_attempt_units pau
                   JOIN practice_attempts pa ON pa.id = pau.practice_attempt_id
                   WHERE pa.user_id = %s AND pau.unit_code = %s""",
                (user_id, short), fetch=True) or []:
            events.append((_when(done_at), level, "Practice"))
        return sorted([e for e in events if e[0]], key=lambda e: e[0])

    @staticmethod
    def _level_at(events: List[tuple], when: Optional[datetime]) -> Optional[Dict]:
        latest = None
        for at, level, source in events:
            if when is None or at <= when:
                latest = {"level": level, "source": source}
        return latest

    @staticmethod
    def _evidence(user_id: str, unit_code: str) -> Dict[int, Dict]:
        """Per element: Notes cues tagged with it (and their last self-test), and Practice mistakes on it."""
        out: Dict[int, Dict] = {}
        for element_no, result in execute_query(
                "SELECT element_no, last_result FROM user_note_cards WHERE user_id = %s AND unit_code = %s AND element_no IS NOT NULL",
                (user_id, unit_code), fetch=True) or []:
            e = out.setdefault(int(element_no), {"cues": 0, "knew": 0, "notyet": 0, "mistakes": 0})
            e["cues"] += 1
            if result in ("knew", "notyet"):
                e[result] += 1
        for stem, chosen in execute_query(
                """SELECT question_text, chosen_text FROM practice_mistakes
                   WHERE user_id = %s AND unit_code = %s AND created_at > NOW() - INTERVAL '60 days'""",
                (user_id, unit_code), fetch=True) or []:
            kuk = (ctx.matching_kuk(unit_code, f"{stem} {chosen or ''}", k=1) or [None])[0]
            if kuk:
                e = out.setdefault(int(kuk.split(".")[0]), {"cues": 0, "knew": 0, "notyet": 0, "mistakes": 0})
                e["mistakes"] += 1
        return out

    @staticmethod
    def _calibrate(items: List[Dict]) -> List[Dict]:
        """Compare each element's latest rating with what the learner has shown; most useful first."""
        notes, unchecked = [], []
        for it in items:
            r, ev = it.get("rating"), it["evidence"]
            if r is None:
                continue
            short = it["text"]
            if r >= 4 and not ev["cues"] and not ev["mistakes"]:
                unchecked.append(it)  # confident, but nothing to check it against yet: one message for all
            elif r >= 4 and (ev["mistakes"] or ev["notyet"] > ev["knew"]):
                why = []
                if ev["mistakes"]:
                    why.append(f"you missed {ev['mistakes']} practice question(s) on it")
                if not ev["cues"]:
                    why.append("you have no cue on it yet")
                elif ev["notyet"] > ev["knew"]:
                    why.append(f"{ev['notyet']} of its cues were \"not yet\" in self-test")
                notes.append({"kind": "over", "rank": 0, "element": it["nomor"], "title": f"E{it['nomor']} {short}",
                              "text": f"You rate it {r}, but " + " and ".join(why) + ". Add a cue and self-test it."})
            elif r <= 2 and ev["knew"] >= 2 and ev["knew"] > ev["notyet"] and not ev["mistakes"]:
                notes.append({"kind": "under", "rank": 1, "element": it["nomor"], "title": f"E{it['nomor']} {short}",
                              "text": f"You rate it {r}, but you knew {ev['knew']} of {ev['cues']} cues in self-test."})
            elif r >= 3 and ev["knew"] >= 1 and ev["knew"] >= ev["notyet"] and not ev["mistakes"]:
                notes.append({"kind": "match", "rank": 2, "element": it["nomor"], "title": f"E{it['nomor']} {short}",
                              "text": f"You rate it {r} and knew {ev['knew']} of {ev['cues']} cues."})
        if unchecked:
            names = ", ".join(f"E{it['nomor']}" for it in unchecked)
            notes.append({"kind": "unchecked", "rank": 3, "element": unchecked[0]["nomor"],
                          "title": f"{names} · confident, not yet checked",
                          "text": "You have no Notes cue tagged with " + ("this element" if len(unchecked) == 1 else "these elements")
                                  + " yet. Add a cue for each in Notes and self-test it, to see whether the confidence holds."})
        return sorted(notes, key=lambda n: n["rank"])[:3]

    def overview(self, user_id: str, unit_code: str) -> Dict:
        if not ctx.unit(unit_code):
            return {"success": False, "error": "Unknown unit"}
        try:
            points = self._points(user_id, unit_code)
            events = self._level_events(user_id, unit_code)
            for p in points:
                p["level"] = self._level_at(events, _when(p["date"]))
            latest = points[-1]["ratings"] if points else {}
            previous = points[-2]["ratings"] if len(points) > 1 else {}
            evidence = self._evidence(user_id, unit_code)
            items = [{"nomor": e["nomor"], "text": e["text"], "rating": latest.get(e["nomor"]),
                      "previous": previous.get(e["nomor"]),
                      "evidence": evidence.get(e["nomor"], {"cues": 0, "knew": 0, "notyet": 0, "mistakes": 0})}
                     for e in ctx.elements(unit_code)]
            levels = ctx.unit_levels(user_id).get(unit_code) or {}
            return {"success": True, "points": points, "elements": items, "calibration": self._calibrate(items),
                    "current_level": self._level_at(events, None), "target": levels.get("target") or "C4"}
        except Exception as e:
            return {"success": False, "error": f"Could not load your confidence: {e}"}
