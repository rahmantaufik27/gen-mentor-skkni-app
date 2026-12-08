"""
Dedicated Neo4j module: owns the driver connection, all Cypher queries, and
synchronization from PostgreSQL (the source of truth) into the Neo4j
knowledge graph used for recommendations.

This connects to two EXISTING knowledge graphs. The configured database
(normally "neo4j") contains learner mastery and recommendations:

    (:Unit {kode, title})
      -[:HAS_CONCEPT]->(:Concept {text})            <- reading materials
           -[:HAS_LEVEL]->(:Level {name})

The "fix-knowledge-question-base" database contains the canonical question bank,
read through CompetencyUnit/ElementCompetency/PerformanceCriterion and
EvaluationQuestion/AnswerOption/CorrectAnswer nodes. This module does NOT
create parallel question nodes; it reads that graph directly. It also adds
only what doesn't already exist in the configured database: User nodes and
the (User)-[:MASTERY]->(Unit) relationship.

Design notes:
- Neo4j stores ONLY the current knowledge graph for recommendations.
  PostgreSQL remains the source of truth for users, quiz attempts, and
  history - nothing here is ever read back into Postgres.
- Every write uses MERGE so re-running a sync is always safe (no duplicate
  nodes/relationships).
- Every method degrades gracefully: if Neo4j is unreachable or a query
  fails, it's logged and a safe default ([]/False) is returned instead of
  raising, so a Neo4j outage can never break registration or the quiz flow
  (both remain fully backed by PostgreSQL).
- Every query and, for recommendation queries, the returned recommendations
  are logged to logs/neo4j.log for debugging/verification (see _run_query).
"""

import logging
import os
import random
import re
from collections import defaultdict
from logging.handlers import RotatingFileHandler
from typing import Dict, List, Optional

from neo4j import GraphDatabase
from neo4j.exceptions import Neo4jError, ServiceUnavailable

from config.neo4j_config import Neo4jConfig

logging.getLogger("root").setLevel(logging.WARNING)
logging.getLogger("runtime").setLevel(logging.WARNING)

BLOOM_LEVELS = ["C1", "C2", "C3", "C4", "C5", "C6"]

# Parses a Concept.text value like:
#   "Pertemuan 01 [presentation] - https://drive.google.com/file/d/.../view"
# into (title, type, url).
_CONCEPT_TEXT_RE = re.compile(r"^(?P<title>.*?)\s*\[(?P<type>[^\]]*)\]\s*-\s*(?P<url>\S+)\s*$")


def _bloom_rank(level: Optional[str]) -> int:
    """Ordinal rank of a Bloom level (C1=1 ... C6=6); 0 if unset/unrecognized."""
    if not level:
        return 0
    try:
        return BLOOM_LEVELS.index(level.upper()) + 1
    except ValueError:
        return 0


def _parse_concept_text(text: str) -> Dict[str, str]:
    """Split a Concept node's free-text field into title/type/url."""
    match = _CONCEPT_TEXT_RE.match(text or "")
    if match:
        return {"title": match.group("title"), "type": match.group("type"), "url": match.group("url")}
    return {"title": text or "", "type": "", "url": ""}


def _build_logger() -> logging.Logger:
    """Dedicated logger writing to backend/logs/neo4j.log (rotated at 2MB, 3 backups)."""
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    log_dir = os.path.join(backend_dir, "logs")
    os.makedirs(log_dir, exist_ok=True)

    logger = logging.getLogger("neo4j_service")
    logger.setLevel(logging.INFO)
    if not logger.handlers:  # avoid duplicate handlers if the module is reloaded
        handler = RotatingFileHandler(
            os.path.join(log_dir, "neo4j.log"), maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        logger.addHandler(handler)
    return logger


logger = _build_logger()


class Neo4jService:
    """Owns the Neo4j driver, query execution/logging, and sync/recommendation queries."""

    def __init__(self, config: Optional[Neo4jConfig] = None):
        self._driver = None  # created lazily, reused for the life of the process
        self._params = None
        try:
            self._params = (config or Neo4jConfig()).get_connection_params()
        except Exception as e:
            # Missing/invalid neo4j.ini must not take down the app - Postgres-backed
            # features (auth, quiz, mastery) keep working; Neo4j sync just no-ops.
            logger.warning("Neo4j config unavailable, integration disabled: %s", str(e))

    @property
    def kg_database(self) -> str:
        """Database with the knowledge graph and question bank (`kg_database` in neo4j.ini)."""
        return (self._params or {}).get("kg_database") or "fix-knowledge-question-base"

    def _get_driver(self):
        if self._driver is None:
            self._driver = GraphDatabase.driver(
                self._params["uri"], auth=(self._params["user"], self._params["password"])
            )
        return self._driver

    def close(self):
        if self._driver is not None:
            self._driver.close()
            self._driver = None

    def _run_query(
        self, cypher: str, params: Optional[Dict] = None, purpose: str = "", database: Optional[str] = None
    ) -> List[Dict]:
        """
        Execute a Cypher query against the configured database, logging the
        query/params and the result. Never raises - returns [] on any error
        (including a missing config) so callers can always degrade gracefully.
        """
        if self._params is None:
            return []

        params = params or {}
        single_line_cypher = " ".join(cypher.split())
        try:
            driver = self._get_driver()
            with driver.session(database=database or self._params["database"]) as session:
                result = session.run(cypher, params)
                records = [record.data() for record in result]
            logger.info("[%s] query=%s params=%s -> %d record(s)", purpose, single_line_cypher, params, len(records))
            if purpose.startswith("recommend"):
                logger.info("[%s] recommendations=%s", purpose, records)
            return records
        except (ServiceUnavailable, Neo4jError, Exception) as e:
            logger.warning("[%s] query failed: %s | query=%s params=%s", purpose, str(e), single_line_cypher, params)
            return []

    # ------------------------------------------------------------------
    # Sync: PostgreSQL (source of truth) -> Neo4j (knowledge graph)
    # ------------------------------------------------------------------

    def sync_user(self, user_id: str, full_name: str = "", email: str = "") -> bool:
        """Create the User node if it doesn't exist yet (requirement: on registration)."""
        records = self._run_query(
            """
            MERGE (u:User {id: $user_id})
            ON CREATE SET u.full_name = $full_name, u.email = $email, u.created_at = datetime()
            ON MATCH SET u.full_name = $full_name, u.email = $email
            RETURN u.id AS id
            """,
            {"user_id": user_id, "full_name": full_name, "email": email},
            purpose="sync_user",
        )
        return len(records) > 0

    def sync_mastery(
        self, user_id: str, unit_code: str, knowledge_level: Optional[str], mastery_status: str,
        target_level: Optional[str] = None,
    ) -> bool:
        """
        Create/update (User)-[:MASTERY]->(Unit) after a quiz attempt.
        Uses MERGE on the relationship so re-syncing never creates duplicates -
        it just updates the existing relationship's properties.

        Args:
            unit_code: the FULL unit code (e.g. 'J.620100.005.02'), matching
                the existing Unit.kode property in the knowledge graph -
                NOT the 3-segment code used internally by Postgres.
        """
        records = self._run_query(
            """
            MERGE (u:User {id: $user_id})
            MERGE (unit:Unit {kode: $unit_code})
            MERGE (u)-[m:MASTERY]->(unit)
            SET m.knowledge_level = $knowledge_level,
                m.mastery_status = $mastery_status,
                m.target_level = $target_level,
                m.updated_at = datetime()
            RETURN m.knowledge_level AS knowledge_level
            """,
            {
                "user_id": user_id,
                "unit_code": unit_code,
                "knowledge_level": knowledge_level,
                "mastery_status": mastery_status,
                "target_level": target_level,
            },
            purpose="sync_mastery",
        )
        return len(records) > 0

    # ------------------------------------------------------------------
    # Recommendations (read-only, consumed by MaterialsService/QuizService)
    # ------------------------------------------------------------------

    def get_all_units(self) -> List[Dict]:
        """Every Unit node's code + title (static, not user-specific) - used
        wherever the frontend needs a human-readable label for a unit_code
        instead of the bare code (e.g. the Discussion page's unit picker)."""
        records = self._run_query(
            "MATCH (unit:Unit) RETURN unit.kode AS unit_code, unit.title AS title ORDER BY unit.kode",
            purpose="list_units",
        )
        return [{"unit_code": r.get("unit_code"), "title": r.get("title")} for r in records]

    def get_all_materials(self) -> List[Dict]:
        """All reading materials (Concept nodes) in the graph, for the 'All Materials' browse view."""
        records = self._run_query(
            """
            MATCH (unit:Unit)-[:HAS_CONCEPT]->(c:Concept)
            RETURN c.text AS text, unit.kode AS unit_code, unit.title AS competency_name
            ORDER BY unit.kode, c.text
            """,
            purpose="list_materials",
        )
        materials = []
        for r in records:
            parsed = _parse_concept_text(r.get("text"))
            materials.append({
                **parsed,
                "unit_code": r.get("unit_code"),
                "competency_name": r.get("competency_name"),
            })
        return materials

    def _query_completeknowledgebase_questions(
        self, unit_codes: Optional[List[str]] = None, purpose: str = "list_test_questions"
    ) -> List[Dict]:
        """Read question records and answer data from fix-knowledge-question-base."""
        return self._run_query(
            """
            MATCH (cu:CompetencyUnit)-[:HAS_ELEMENT]->(:ElementCompetency)
                  -[:HAS_PERFORMANCE_CRITERION]->(:PerformanceCriterion)
                  -[:ASSESSED_BY]->(q:EvaluationQuestion)
            WHERE $unit_codes IS NULL OR cu.kode IN $unit_codes
            WITH DISTINCT cu, q
            OPTIONAL MATCH (q)-[:HAS_ANSWER_OPTION]->(option:AnswerOption)
            WITH cu, q, option
            ORDER BY cu.kode, q.bloom_level, q.soal, option.text
            WITH cu, q, collect(DISTINCT option.text) AS options
            OPTIONAL MATCH (q)-[:HAS_CORRECT_ANSWER]->(answer:CorrectAnswer)
                 WITH cu, q, options, collect(DISTINCT answer.text) AS correct_answers
            RETURN elementId(q) AS question_id, q.soal AS question_text,
                     q.bloom_level AS bloom_level,
                   cu.kode AS unit_code, options,
                     coalesce(head(correct_answers), q.jawaban) AS correct_answer_text
            ORDER BY unit_code, bloom_level, question_text
            """,
            {"unit_codes": unit_codes},
            purpose=purpose,
            database=self.kg_database,
        )

    def get_question_with_answer(self, question_id: str) -> Optional[Dict]:
        """One question from the bank by its id (elementId), WITH its correct
        answer - for server-side checks only (the Notes hint guard makes sure
        an LLM explanation never gives this answer away). Never forward
        correct_answer_text to the client."""
        records = self._run_query(
            """
            MATCH (q:EvaluationQuestion) WHERE elementId(q) = $qid
            OPTIONAL MATCH (q)-[:HAS_ANSWER_OPTION]->(option:AnswerOption)
            WITH q, collect(DISTINCT option.text) AS options
            OPTIONAL MATCH (q)-[:HAS_CORRECT_ANSWER]->(answer:CorrectAnswer)
            WITH q, options, collect(DISTINCT answer.text) AS correct_answers
            RETURN q.soal AS question_text, q.bloom_level AS bloom_level, options,
                   coalesce(head(correct_answers), q.jawaban) AS correct_answer_text
            """,
            {"qid": question_id},
            purpose="note_hint_guard",
            database=self.kg_database,
        )
        return records[0] if records else None

    def get_all_test_questions(self) -> List[Dict]:
        """Return the complete question bank for the Test generator."""
        return self._query_completeknowledgebase_questions()

    def get_existing_learning_materials(self, unit_code: str) -> List[str]:
        """Reference materials in fix-knowledge-question-base for one competency
        unit, deduplicated - the same LearningMaterial text is frequently
        reachable through more than one ElementCompetency/KnowledgeAndSkill/
        Concept path (that's the graph structure, not bad data), so the raw
        query result is full of exact-duplicate rows of the same text. Left
        undeduplicated, MaterialsService.generate_learning_material's
        character-budget cutoff saw mostly repeats of whichever text came
        first and never reached the rest of the unit's real reference
        material. Order is preserved (first occurrence, i.e. still
        effectively lm.urutan order)."""
        records = self._run_query(
            """
            MATCH (cu:CompetencyUnit {kode: $kode})
                  -[:HAS_ELEMENT]->(:ElementCompetency)
                  -[:HAS_KNOWLEDGE_AND_SKILL]->(:KnowledgeAndSkill)
                  -[:DERIVED_INTO]->(:Concept)
                  -[:HAS_LEARNING_MATERIAL]->(lm:LearningMaterial)
            RETURN lm.text AS text, lm.urutan AS urutan
            ORDER BY lm.urutan
            """,
            {"kode": unit_code},
            purpose="generate_learning_material_examples",
            database=self.kg_database,
        )
        seen = set()
        unique_texts = []
        for record in records:
            text = record.get("text")
            if text and text not in seen:
                seen.add(text)
                unique_texts.append(text)
        return unique_texts

    def get_recommended_materials(self, user_id: str) -> List[Dict]:
        """
        Materials (Concept nodes) for units the user's MASTERY relationship
        marks Remedial, prioritized by lowest knowledge_level first
        (furthest behind).
        """
        records = self._run_query(
            """
            MATCH (u:User {id: $user_id})-[m:MASTERY]->(unit:Unit)-[:HAS_CONCEPT]->(c:Concept)
            WHERE m.mastery_status = 'Remedial'
            RETURN c.text AS text, unit.kode AS unit_code,
                   m.mastery_status AS mastery_status, m.knowledge_level AS unit_mastery_level,
                   m.target_level AS target_level
            """,
            {"user_id": user_id},
            purpose="recommend_materials",
        )
        materials = []
        for r in records:
            parsed = _parse_concept_text(r.get("text"))
            materials.append({
                **parsed,
                "unit_code": r.get("unit_code"),
                "mastery_status": r.get("mastery_status"),
                "unit_mastery_level": r.get("unit_mastery_level"),
                "target_level": r.get("target_level"),
            })
        materials.sort(key=lambda m: (_bloom_rank(m.get("unit_mastery_level")), m.get("unit_code") or ""))
        return materials

    def get_recommended_questions(self, user_id: str) -> List[Dict]:
        """
        Questions (Evaluation nodes) for Remedial units, across the FULL
        C1-C6 Bloom range for every such unit - never capped at
        target_level. target_level (from knowledge_target.json, synced
        onto the MASTERY relationship's target_level property by
        MasteryService) is only the MASTERY THRESHOLD used elsewhere to
        decide Mastered vs Remedial (and may change) - it is not a ceiling
        on which Knowledge Levels Practice can assess. Capping the range
        here would make it structurally impossible for the DBN to ever
        place posterior mass above that cap (no evidence above it could
        ever be observed), so every unit's own DBN
        (services/mastery_inference.py::DBNMasteryInference) gets a real
        chance to estimate anywhere across its full C1-C6 hidden-state
        space. Options are included as plain text.

        Randomized per call: when a unit has multiple candidate questions
        at the same Bloom level, one is chosen at random (mirrors
        QuizGenerator.generate_quiz()'s random.choice(available) pattern)
        so repeated Practice attempts surface different questions instead
        of the same fixed set every time.

        Recommended UNIT order is preserved across attempts despite the
        randomization: units are ordered by the user's CURRENT
        knowledge_level for that unit (weakest first), then unit_code -
        never by the individual question's own Bloom level. Within a
        unit, its own selected questions are ordered sequentially C1 -> C6.

        Includes correct_answer_text (the raw "<letter>. <text>" jawaban) for
        internal server-side use only (see services/practice_service.py,
        which checks Practice submissions against it) - QuizService.
        get_recommended_questions() explicitly whitelists fields and does
        not forward it to the public API.
        """
        mastery_records = self._run_query(
            """
            MATCH (u:User {id: $user_id})-[m:MASTERY]->(unit:Unit)
            WHERE m.mastery_status = 'Remedial'
            RETURN unit.kode AS unit_code, m.mastery_status AS mastery_status,
                   m.target_level AS target_level, coalesce(m.knowledge_level, 'C1') AS current_level
            """,
            {"user_id": user_id},
            purpose="recommend_question_units",
        )
        if not mastery_records:
            return []

        mastery_by_unit = {record.get("unit_code"): record for record in mastery_records}
        records = self._query_completeknowledgebase_questions(
            list(mastery_by_unit), purpose="recommend_questions"
        )
        for record in records:
            mastery = mastery_by_unit.get(record.get("unit_code"), {})
            record.update({
                "mastery_status": mastery.get("mastery_status"),
                "target_level": mastery.get("target_level"),
                "current_level": mastery.get("current_level") or "C1",
            })

        # Group candidates by unit, then by Bloom level (C1-C6, uncapped),
        # tracking each unit's current_level for the final sort.
        current_level_by_unit: Dict[str, str] = {}
        candidates_by_unit_level: Dict[str, Dict[str, List[Dict]]] = defaultdict(lambda: defaultdict(list))
        for r in records:
            unit_code = r.get("unit_code") or ""
            bloom_level = (r.get("bloom_level") or "").upper()
            current_level_by_unit[unit_code] = r.get("current_level") or "C1"
            candidates_by_unit_level[unit_code][bloom_level].append(r)

        selected: List[Dict] = []
        for unit_code, by_level in candidates_by_unit_level.items():
            for bloom_level, candidates in by_level.items():
                selected.append(random.choice(candidates))

        selected.sort(key=lambda r: (
            _bloom_rank(current_level_by_unit.get(r.get("unit_code") or "")),
            r.get("unit_code") or "",
            _bloom_rank(r.get("bloom_level")),
        ))
        return selected


_singleton: Optional[Neo4jService] = None


def get_neo4j_service() -> Neo4jService:
    """Process-wide singleton so the app reuses one Neo4j driver/connection pool."""
    global _singleton
    if _singleton is None:
        _singleton = Neo4jService()
    return _singleton
