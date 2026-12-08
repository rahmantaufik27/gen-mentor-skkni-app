"""
Service for computing and persisting per-unit mastery levels, and for
serving the mastery summary consumed by the My Profile dashboard.

The actual inference (how a unit's mastery level is derived from per-question
results) is delegated to a MasteryInferenceStrategy (see mastery_inference.py)
so it can be replaced later without changing persistence, the API contract,
or the dashboard.

Which strategy runs for a given user is decided by their inference_method
preference on the `users` table (see AuthenticationService.get_inference_method),
never by user_mastery_level. 'Manual' runs the rule-based strategy; 'DBN'
runs a per-unit Dynamic Bayesian Network (Forward Algorithm over
data/dbn_config.json's prior/transition/emission) - see resolve_strategy
below. resolve_strategy() is also called by PracticeService (Practice runs
the exact same Manual/DBN strategy over its own session data - see
services/practice_service.py::_save_practice_attempt - but never persists
to user_mastery_level). Both strategies consume the exact same per-unit
bloom_correctness data read from quiz_attempt_details, so this file's
query/persistence/Neo4j sync flow is identical regardless of which one runs.
resolve_strategy() returns one strategy object per call; every per-unit
inference goes through strategy.new_instance_for_unit(unit_code) first, so
DBN gets a fresh per-unit instance (see mastery_inference.py) and no
unit's observations/state can leak into another's.

DBN posterior across the learning loop: each session (Pre-Test, Practice,
Post-Test, re-evaluation) is one DBN time step per unit. The Pre-Test starts
from the configured prior; every later session predicts from the stored
posterior through the transition table, then updates with its answers - see
infer_dbn_posterior. Every step is appended to user_dbn_posterior_history
(migration 029) and the latest posterior per user and unit is kept in
user_dbn_posterior (migration 028) for the next session - see
save_dbn_posterior. The mastery label is the posterior's most probable state.

Adaptive recommendations between Tests: get_effective_remedial_units()
(built on get_practice_mastered_units_since_last_test()) is the single
shared source PracticeService, MaterialsService, and the Practice
Analytics dashboard all read to decide what's still worth recommending -
a unit is Remedial per the latest Test AND not yet demonstrated Mastered
in Practice since that Test. This never writes to user_mastery_level or
Neo4j - Test remains the sole OFFICIAL mastery authority; it's a read-only
refinement layered on top using only the existing
practice_attempts/practice_attempt_units/quiz_attempts tables.
"""

import json
import os
from typing import Dict, List, Optional, Tuple
from uuid import uuid4
from psycopg2.extras import Json
from config.database import execute_query
from services.mastery_inference import (
    MasteryInferenceStrategy,
    ManualMasteryInference,
    DBNMasteryInference,
    BLOOM_LEVELS,
    bloom_level_rank,
    observations_from_bloom_correctness,
)
from services.quiz_generator import QuizGenerator
from services.neo4j_service import get_neo4j_service
from services.auth_service import AuthenticationService, INFERENCE_METHOD_MANUAL, INFERENCE_METHOD_DBN

# Canonical mastery_status values written to user_mastery_level and returned by the API
MASTERED = "Mastered"
REMEDIAL = "Remedial"


def _truncate_unit_code(unit_code: str) -> str:
    """Reduce a full unit code (e.g. 'J.620100.010.01') to its 3-segment main code."""
    parts = unit_code.split(".")
    return ".".join(parts[:3]) if len(parts) >= 3 else unit_code


def _normalize_status(status: Optional[str]) -> str:
    """Normalize a mastery_status value (handles legacy 'MASTERED'/'REMEDIAL' rows)."""
    return MASTERED if (status or "").strip().upper() == "MASTERED" else REMEDIAL


class MasteryService:
    """Computes/persists per-unit mastery levels and reads back dashboard summaries."""

    def __init__(self, inference_strategy: Optional[MasteryInferenceStrategy] = None):
        self.inference_strategy = inference_strategy or ManualMasteryInference()
        self.targets, self.full_unit_codes = self._load_targets()

    def _load_targets(self) -> tuple:
        """
        Load from knowledge_target.json:
        - targets: truncated unit_code (3-segment, matches Postgres) -> target_level
        - full_unit_codes: truncated unit_code -> full unit_code (4-segment, matches
          the Unit.kode property already used by the Neo4j knowledge graph)
        """
        backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(backend_dir, "data", "knowledge_target.json")
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        targets = {}
        full_unit_codes = {}
        for unit in data.get("units", []):
            truncated = _truncate_unit_code(unit["unit_code"])
            targets[truncated] = unit["target_level"]
            full_unit_codes[truncated] = unit["unit_code"]
        return targets, full_unit_codes

    def get_unit_code_map(self) -> Dict[str, str]:
        """
        Truncated (3-segment, Postgres-internal) -> full (4-segment, e.g.
        'J.620100.005.02') unit_code, for every unit in knowledge_target.json.
        Static/global (not user-specific) - the single source of truth the
        frontend uses to display full unit codes consistently everywhere,
        without changing what's actually stored internally (see
        _truncate_unit_code - Postgres/Neo4j sync/dashboards keep using the
        truncated code; only display is affected).
        """
        return dict(self.full_unit_codes)

    def resolve_strategy(self, user_id: str) -> MasteryInferenceStrategy:
        """
        Load the user's inference_method preference from the users table
        (requirement: read from users, never from user_mastery_level) and
        resolve it to the strategy that actually runs. Public: also called
        by PracticeService so Practice runs the identical Manual/DBN
        strategy Test does.

        'Manual' -> ManualMasteryInference (rule-based). 'DBN' ->
        DBNMasteryInference (per-unit Forward Algorithm - see
        mastery_inference.py). If DBN's config can't be loaded, or the
        preference is unset/unrecognized, falls back to the default
        strategy passed to __init__ (Manual) so quiz completion always
        keeps working.

        The returned object is a single strategy instance shared across
        every unit in the caller's loop - callers MUST call
        new_instance_for_unit(unit_code) on it before inferring each unit
        so DBN gets proper per-unit isolation (see
        mastery_inference.py::MasteryInferenceStrategy.new_instance_for_unit).
        """
        try:
            user_inference_method = AuthenticationService.get_inference_method(user_id)
        except Exception as e:
            print(f"Warning: Failed to load inference_method for user {user_id}: {str(e)}")
            user_inference_method = None

        print(f"Inference method for user {user_id}: {user_inference_method or '(unset, using default)'}")

        if user_inference_method == INFERENCE_METHOD_MANUAL:
            return ManualMasteryInference()
        if user_inference_method == INFERENCE_METHOD_DBN:
            try:
                return DBNMasteryInference()
            except Exception as e:
                print(f"Warning: Failed to initialize DBN inference for user {user_id}, falling back to default: {str(e)}")
                return self.inference_strategy
        # Unset/unrecognized preference - fall back to the default strategy.
        return self.inference_strategy

    def compute_and_save_unit_mastery(self, attempt_id: str, user_id: str, only_tested: bool = False) -> List[Dict]:
        """
        Derive each unit's mastery level from quiz_attempt_details for this
        attempt, compare against knowledge_target.json, and persist one
        user_mastery_level row per unit.

        Returns:
            Per-unit results: unit_code, unit_score, unit_mastery_level,
            target_level, mastery_status.
        """
        strategy = self.resolve_strategy(user_id)
        # DBN posterior source for this attempt: the Pre-Test starts from the
        # prior; a Post-Test or re-evaluation continues from the stored posterior.
        posterior_source = (
            self._posterior_source_for_attempt(attempt_id)
            if isinstance(strategy, DBNMasteryInference) else None
        )

        rows = execute_query(
            "SELECT unit_code, bloom_level, is_correct FROM quiz_attempt_details WHERE attempt_id = %s",
            (attempt_id,),
            fetch=True
        ) or []

        by_unit: Dict[str, Dict[str, bool]] = {}
        for unit_code, bloom_level, is_correct in rows:
            by_unit.setdefault(unit_code, {})[bloom_level.upper()] = bool(is_correct)

        results = []
        for unit_code, target_level in self.targets.items():
            if only_tested and unit_code not in by_unit:
                continue  # a re-evaluation tests some units only; the others keep their earlier result
            bloom_correctness = by_unit.get(unit_code, {})
            # Fresh per-unit instance (see new_instance_for_unit) - required
            # for DBN so each unit runs its own isolated DBN; a no-op for
            # Manual, which is stateless.
            unit_strategy = strategy.new_instance_for_unit(unit_code)
            dbn_step = None
            if isinstance(unit_strategy, DBNMasteryInference):
                observations = observations_from_bloom_correctness(bloom_correctness)
                dbn_step = self.infer_dbn_posterior(
                    unit_strategy, user_id, unit_code, observations, posterior_source,
                )
                unit_mastery_level = unit_strategy.label_from_posterior(dbn_step and dbn_step["posterior"])
            else:
                unit_mastery_level = unit_strategy.infer_unit_mastery_level(bloom_correctness)
            unit_score = sum(
                QuizGenerator.BLOOM_SCORES.get(level, 0)
                for level, correct in bloom_correctness.items() if correct
            )
            # Mastered iff the learner's highest correct Bloom level meets or
            # exceeds this unit's required target_level from knowledge_target.json
            mastery_status = (
                MASTERED if bloom_level_rank(unit_mastery_level) >= bloom_level_rank(target_level)
                else REMEDIAL
            )

            execute_query(
                """
                INSERT INTO user_mastery_level
                (id, attempt_id, user_id, unit_code, unit_score, mastery_status, unit_mastery_level)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    str(uuid4()), attempt_id, user_id, unit_code,
                    unit_score, mastery_status, unit_mastery_level
                )
            )
            if dbn_step is not None:
                self.save_dbn_posterior(
                    user_id, unit_code, dbn_step, observations, posterior_source, attempt_id,
                    unit_strategy.config_fingerprint,
                )

            # Best-effort sync to the Neo4j knowledge graph: (User)-[:MASTERY]->(Unit),
            # MERGEd so re-syncing the same user+unit updates rather than duplicates.
            # PostgreSQL above is already committed and remains the source of truth.
            # Uses the FULL unit code (Unit.kode in the existing knowledge graph),
            # not the truncated code used internally by Postgres.
            try:
                full_unit_code = self.full_unit_codes.get(unit_code, unit_code)
                get_neo4j_service().sync_mastery(
                    user_id, full_unit_code, unit_mastery_level, mastery_status, target_level
                )
            except Exception as e:
                print(f"Warning: Failed to sync mastery for {unit_code} to Neo4j: {str(e)}")

            results.append({
                "unit_code": unit_code,
                "unit_score": unit_score,
                "unit_mastery_level": unit_mastery_level,
                "target_level": target_level,
                "mastery_status": mastery_status
            })

        return results

    @staticmethod
    def _posterior_source_for_attempt(attempt_id: str) -> str:
        """'pre' for a Pre-Test attempt; 'post' for the Post-Test and its re-evaluation rounds."""
        rows = execute_query(
            "SELECT test_stage FROM quiz_attempts WHERE id = %s", (attempt_id,), fetch=True
        ) or []
        stage = (rows[0][0] if rows else None) or "pre"
        return "pre" if stage == "pre" else "post"

    @staticmethod
    def load_dbn_posterior(user_id: str, unit_code: str) -> Optional[Dict[str, float]]:
        """The latest stored C1-C6 posterior for this user and unit, or None if there is none."""
        try:
            rows = execute_query(
                "SELECT posterior FROM user_dbn_posterior WHERE user_id = %s AND unit_code = %s",
                (user_id, unit_code), fetch=True,
            ) or []
        except Exception as e:
            print(f"Warning: Failed to load DBN posterior for user {user_id} unit {unit_code}: {str(e)}")
            return None
        if not rows or not rows[0][0]:
            return None
        posterior = rows[0][0]
        if isinstance(posterior, str):
            posterior = json.loads(posterior)
        return {state: float(posterior.get(state, 0.0)) for state in BLOOM_LEVELS}

    def infer_dbn_posterior(
        self, unit_strategy: DBNMasteryInference, user_id: str, unit_code: str,
        observations: List[Tuple[str, bool]], source: str,
    ) -> Optional[Dict]:
        """
        One DBN step for one unit and session (DBNMasteryInference.filter_session:
        previous_posterior, belief, likelihood, posterior), or None without
        observations. The single place deciding where the step starts: the
        configured prior for the Pre-Test (source 'pre'); otherwise predict
        from the posterior stored by the previous session. If nothing is
        stored yet (e.g. the Pre-Test ran under Manual, or before the table
        existed) it falls back to the prior so mastery inference keeps working.
        """
        if not observations:
            return None
        previous = None
        if source != "pre":
            previous = self.load_dbn_posterior(user_id, unit_code)
            if previous is None:
                print(f"Warning: no stored DBN posterior for user {user_id} unit {unit_code} "
                      f"({source}) - starting from the prior")
        return unit_strategy.filter_session(observations, previous)

    @staticmethod
    def save_dbn_posterior(
        user_id: str, unit_code: str, step: Dict, observations: List[Tuple[str, bool]],
        source: str, source_id: str, config_fingerprint: str,
    ) -> None:
        """
        Append this DBN step to user_dbn_posterior_history and make its
        posterior the latest one in user_dbn_posterior, in one statement
        (both or neither). Best effort: a failure is logged, never raised.
        """
        def vector(values):
            return None if values is None else Json({state: values[state] for state in BLOOM_LEVELS})

        try:
            execute_query(
                """
                WITH history AS (
                    INSERT INTO user_dbn_posterior_history
                    (user_id, unit_code, source, source_id, observations, previous_posterior,
                     belief, likelihood, posterior, config_fingerprint)
                    VALUES (%(user_id)s, %(unit_code)s, %(source)s, %(source_id)s, %(observations)s,
                            %(previous_posterior)s, %(belief)s, %(likelihood)s, %(posterior)s,
                            %(config_fingerprint)s)
                )
                INSERT INTO user_dbn_posterior
                (user_id, unit_code, posterior, source, source_id, config_fingerprint, updated_at)
                VALUES (%(user_id)s, %(unit_code)s, %(posterior)s, %(source)s, %(source_id)s,
                        %(config_fingerprint)s, NOW())
                ON CONFLICT (user_id, unit_code) DO UPDATE SET
                    posterior = EXCLUDED.posterior, source = EXCLUDED.source,
                    source_id = EXCLUDED.source_id, config_fingerprint = EXCLUDED.config_fingerprint,
                    updated_at = EXCLUDED.updated_at
                """,
                {
                    "user_id": user_id, "unit_code": unit_code, "source": source, "source_id": source_id,
                    "observations": Json([{"level": level, "correct": bool(correct)}
                                          for level, correct in observations]),
                    "previous_posterior": vector(step["previous_posterior"]),
                    "belief": vector(step["belief"]),
                    "likelihood": vector(step["likelihood"]),
                    "posterior": vector(step["posterior"]),
                    "config_fingerprint": config_fingerprint,
                },
            )
        except Exception as e:
            print(f"Warning: Failed to save DBN posterior for user {user_id} unit {unit_code}: {str(e)}")

    def get_user_mastery_summary(self, user_id: str) -> Dict:
        """
        Build the My Profile mastery dashboard payload for a user.

        Always returns all units from knowledge_target.json, defaulting any
        unit missing from the latest attempt to unit_score=0 / Remedial, so
        the dashboard renders unconditionally even for a user who has never
        taken a quiz.
        """
        attempt_rows = execute_query(
            """
            SELECT id, completed_at, passed FROM quiz_attempts
            WHERE user_id = %s
            ORDER BY completed_at DESC NULLS LAST, started_at DESC
            LIMIT 1
            """,
            (user_id,),
            fetch=True
        )
        latest_attempt = attempt_rows[0] if attempt_rows else None

        total_attempts_rows = execute_query(
            "SELECT COUNT(*) FROM quiz_attempts WHERE user_id = %s",
            (user_id,),
            fetch=True
        )
        total_attempts = total_attempts_rows[0][0] if total_attempts_rows else 0

        # Each unit's current result is the one from the latest completed evaluation that tested it:
        # a re-evaluation tests only the units still below target, and the others keep their result.
        unit_rows_by_code: Dict[str, Dict] = {}
        if latest_attempt:
            mastery_rows = execute_query(
                """
                SELECT DISTINCT ON (m.unit_code) m.unit_code, m.unit_score, m.unit_mastery_level, m.mastery_status
                FROM user_mastery_level m JOIN quiz_attempts a ON a.id = m.attempt_id
                WHERE a.user_id = %s AND a.completed_at IS NOT NULL
                ORDER BY m.unit_code, a.completed_at DESC
                """,
                (user_id,),
                fetch=True
            ) or []
            for unit_code, unit_score, unit_mastery_level, mastery_status in mastery_rows:
                unit_rows_by_code[unit_code] = {
                    "unit_score": unit_score,
                    "unit_mastery_level": unit_mastery_level,
                    "mastery_status": _normalize_status(mastery_status)
                }

        units = []
        for unit_code, target_level in self.targets.items():
            row = unit_rows_by_code.get(unit_code)
            if row:
                units.append({
                    "unit_code": unit_code,
                    "unit_score": row["unit_score"],
                    "unit_mastery_level": row["unit_mastery_level"],
                    "target_level": target_level,
                    "mastery_status": row["mastery_status"]
                })
            else:
                units.append({
                    "unit_code": unit_code,
                    "unit_score": 0,
                    "unit_mastery_level": None,
                    "target_level": target_level,
                    "mastery_status": REMEDIAL
                })

        current_status = "PASS" if (latest_attempt and units and all(
            u["mastery_status"] == MASTERED for u in units)) else "FAIL"

        # Adaptive set for the Practice Analytics dashboard's "Currently
        # Recommended" (also the shared basis for get_effective_remedial_units()
        # below, used by PracticeService/MaterialsService) - computed inline
        # from the `units` list already built above (no extra Test query),
        # deliberately kept separate from units[].mastery_status, which
        # stays Test-only so Test Analytics is never affected by Practice.
        test_remedial_units = {u["unit_code"] for u in units if u["mastery_status"] == REMEDIAL}
        effective_remedial_units = (
            sorted(test_remedial_units - self.get_practice_mastered_units_since_last_test(user_id))
            if latest_attempt else []
        )

        # Pre-Test / Post-Test progression state. The Post-Test unlocks only
        # once the Pre-Test is done AND every Practice recommendation is
        # cleared (no effective_remedial_units left) - see QuizService and
        # utils/gating.py, which both read these flags rather than
        # re-deriving the rule.
        # After the Post-Test, a unit still below target goes back to Practice; once Practice brings
        # every such unit to target, a re-evaluation of just those units opens. The cycle repeats until
        # no gap is left (the model's iterative learning and feedback loop).
        completed_stages = self._completed_test_stages(user_id)
        pre_test_completed = "pre" in completed_stages
        post_test_completed = "post" in completed_stages
        post_test_available = pre_test_completed and not post_test_completed and not effective_remedial_units
        gap_units = sorted(test_remedial_units) if latest_attempt else []
        reeval_available = post_test_completed and bool(gap_units) and not effective_remedial_units
        training_complete = post_test_completed and not gap_units
        rounds_done = self._evaluation_rounds_done(user_id)
        if not pre_test_completed:
            next_test_stage = "pre"
        elif post_test_available:
            next_test_stage = "post"
        elif reeval_available:
            next_test_stage = "reeval"
        else:
            next_test_stage = None

        return {
            "success": True,
            "has_attempts": latest_attempt is not None,
            "total_attempts": total_attempts,
            "latest_attempt_date": latest_attempt[1].isoformat() if (latest_attempt and latest_attempt[1]) else None,
            "current_status": current_status,
            "units": units,
            "effective_remedial_units": effective_remedial_units,
            "pre_test_completed": pre_test_completed,
            "post_test_completed": post_test_completed,
            "post_test_available": post_test_available,
            "reeval_available": reeval_available,
            "training_complete": training_complete,
            "gap_units": gap_units,
            "next_eval_round": rounds_done + 1 if next_test_stage in ("post", "reeval") else None,
            "next_test_stage": next_test_stage,
        }

    def _evaluation_rounds_done(self, user_id: str) -> int:
        """Completed evaluations after the Pre-Test (the Post-Test is round 1)."""
        rows = execute_query(
            """SELECT COUNT(*) FROM quiz_attempts
               WHERE user_id = %s AND completed_at IS NOT NULL AND test_stage IN ('post', 'reeval')""",
            (user_id,), fetch=True) or [(0,)]
        return int(rows[0][0] or 0)

    def get_evaluation_journey(self, user_id: str) -> Dict:
        """Every completed evaluation in order (Pre-Test, Post-Test, re-evaluations) with the level of
        each unit it tested, the current state of each unit, and what comes next. Backs the Test page."""
        try:
            summary = self.get_user_mastery_summary(user_id)
            attempts = execute_query(
                """SELECT id, test_stage, eval_round, completed_at FROM quiz_attempts
                   WHERE user_id = %s AND completed_at IS NOT NULL ORDER BY completed_at""",
                (user_id,), fetch=True) or []
            evaluations = []
            for attempt_id, stage, eval_round, done_at in attempts:
                rows = execute_query(
                    "SELECT unit_code, unit_mastery_level, mastery_status FROM user_mastery_level WHERE attempt_id = %s",
                    (attempt_id,), fetch=True) or []
                units = {u: {"level": lv, "status": _normalize_status(st)} for u, lv, st in rows}
                evaluations.append({
                    "stage": stage or "pre", "round": eval_round, "date": done_at.isoformat() if done_at else None,
                    "units": units, "at_target": sum(1 for v in units.values() if v["status"] == MASTERED),
                })
            practice_mastered = self.get_practice_mastered_units_since_last_test(user_id)
            practice_levels = self.practice_levels_since_last_test(user_id)
            from services import skkni_context as ctx
            names = {ctx.truncated(x["code"]): x for x in ctx.units()}
            current = []
            for u in summary.get("units", []):
                code = u["unit_code"]
                meta = names.get(code) or {}
                current.append(dict(u, practice_level=practice_levels.get(code),
                                    practice_reached=code in practice_mastered,
                                    short=meta.get("short") or code.split(".")[-1], name=meta.get("name") or code))
            return {"success": True, "evaluations": evaluations, "units": current, "record": self._learning_record(user_id),
                    "gap_units": summary.get("gap_units", []),
                    "next_test_stage": summary.get("next_test_stage"),
                    "next_eval_round": summary.get("next_eval_round"),
                    "training_complete": summary.get("training_complete", False),
                    "effective_remedial_units": summary.get("effective_remedial_units", [])}
        except Exception as e:
            return {"success": False, "error": f"Failed to load the evaluation journey: {str(e)}"}

    @staticmethod
    def _learning_record(user_id: str) -> Dict:
        """What the learner did between evaluations: practice sessions, Notes cues (and how many were
        known in self-test), reflections, and average confidence in the first and latest reflection."""
        def count(sql):
            rows = execute_query(sql, (user_id,), fetch=True) or [[0, 0]]
            return rows[0]
        practice = count("SELECT COUNT(*) FROM practice_attempts WHERE user_id = %s")[0]
        cues, known = count("SELECT COUNT(*), COUNT(*) FILTER (WHERE last_result = 'knew') FROM user_note_cards WHERE user_id = %s")
        reflections = count("SELECT COUNT(DISTINCT entry_id) FROM user_reflections WHERE user_id = %s")[0]
        averages = []
        for (selected,) in execute_query(
                """SELECT selected_options FROM user_reflections WHERE user_id = %s AND question_key = 'self_efficacy'
                   ORDER BY created_at""", (user_id,), fetch=True) or []:
            ratings = [int(x["rating"]) for x in (selected or []) if isinstance(x, dict) and "rating" in x]
            if ratings:
                averages.append(round(sum(ratings) / len(ratings), 1))
        return {"practice_sessions": practice, "cues": cues, "cues_known": known, "reflections": reflections,
                "confidence_first": averages[0] if averages else None,
                "confidence_last": averages[-1] if averages else None}

    def _completed_test_stages(self, user_id: str) -> set:
        """Set of test_stage values ('pre'/'post') the user has a COMPLETED
        attempt for. Backs the Pre-Test/Post-Test progression gating."""
        rows = execute_query(
            """
            SELECT DISTINCT test_stage FROM quiz_attempts
            WHERE user_id = %s AND completed_at IS NOT NULL
            """,
            (user_id,),
            fetch=True,
        ) or []
        return {(stage or "pre") for (stage,) in rows}

    def get_test_analytics_by_stage(self, user_id: str) -> Dict:
        """
        Per-stage Test Analytics for the dashboard: for each of 'pre' and
        'post', the latest completed attempt's status/date/score and its own
        per-unit Knowledge Level snapshot (from user_mastery_level, keyed by
        that attempt). Returns a stage -> payload map so the dashboard can
        show Pre-Test and Post-Test results side by side while reusing the
        exact same rendering for each.

        Each stage payload:
            {completed_at, status ("PASS"/"FAIL"), score, units: [
                {unit_code, unit_score, unit_mastery_level, target_level,
                 mastery_status}]}
        A stage the user hasn't taken yet is None.
        """
        try:
            stages: Dict[str, Optional[Dict]] = {"pre": None, "post": None}
            for stage in ("pre", "post"):
                attempt_rows = execute_query(
                    """
                    SELECT id, completed_at, passed, score FROM quiz_attempts
                    WHERE user_id = %s AND test_stage = %s AND completed_at IS NOT NULL
                    ORDER BY completed_at DESC
                    LIMIT 1
                    """,
                    (user_id, stage),
                    fetch=True,
                )
                if not attempt_rows:
                    continue
                attempt_id, completed_at, passed, score = attempt_rows[0]

                mastery_rows = execute_query(
                    """
                    SELECT unit_code, unit_score, unit_mastery_level, mastery_status
                    FROM user_mastery_level
                    WHERE attempt_id = %s
                    """,
                    (attempt_id,),
                    fetch=True,
                ) or []
                rows_by_code = {
                    unit_code: (unit_score, unit_mastery_level, _normalize_status(mastery_status))
                    for unit_code, unit_score, unit_mastery_level, mastery_status in mastery_rows
                }

                units = []
                for unit_code, target_level in self.targets.items():
                    row = rows_by_code.get(unit_code)
                    if row:
                        unit_score, unit_mastery_level, mastery_status = row
                    else:
                        unit_score, unit_mastery_level, mastery_status = 0, None, REMEDIAL
                    units.append({
                        "unit_code": unit_code,
                        "unit_score": unit_score,
                        "unit_mastery_level": unit_mastery_level,
                        "target_level": target_level,
                        "mastery_status": mastery_status,
                    })

                answer_rows = execute_query(
                    """
                    SELECT COUNT(*), COALESCE(SUM(CASE WHEN is_correct THEN 1 ELSE 0 END), 0)
                    FROM quiz_attempt_details
                    WHERE attempt_id = %s
                    """,
                    (attempt_id,),
                    fetch=True,
                ) or [(0, 0)]
                total_questions, correct_answers = answer_rows[0]

                stages[stage] = {
                    "completed_at": completed_at.isoformat() if completed_at else None,
                    "status": "PASS" if passed else "FAIL",
                    "score": float(score) if score is not None else 0,
                    "total_questions": int(total_questions or 0),
                    "correct_answers": int(correct_answers or 0),
                    "units": units,
                }

            return {"success": True, "stages": stages}
        except Exception as e:
            return {"success": False, "error": f"Failed to load test analytics: {str(e)}"}

    @staticmethod
    def practice_levels_since_last_test(user_id: str) -> Dict[str, str]:
        """{truncated unit_code: level} from each unit's latest Practice after the latest completed
        Test (a unit not practised since then is left out)."""
        rows = execute_query(
            """SELECT DISTINCT ON (pau.unit_code) pau.unit_code, pau.unit_mastery_level
               FROM practice_attempt_units pau JOIN practice_attempts pa ON pa.id = pau.practice_attempt_id
               WHERE pa.user_id = %s AND pa.completed_at > COALESCE(
                   (SELECT MAX(completed_at) FROM quiz_attempts WHERE user_id = %s AND completed_at IS NOT NULL),
                   '-infinity'::timestamp)
               ORDER BY pau.unit_code, pa.completed_at DESC""",
            (user_id, user_id), fetch=True) or []
        return {unit_code: level for unit_code, level in rows}

    def get_practice_mastered_units_since_last_test(self, user_id: str) -> set:
        """
        Truncated unit_codes the learner has demonstrated Mastered-level
        performance for IN PRACTICE (per the SAME Mastered/Remedial rule
        as Test - inferred level >= target_level) since their latest
        completed Test. Read-only: never writes to user_mastery_level or
        Neo4j - Test remains the sole OFFICIAL source of truth (see module
        docstring). A unit's inclusion here is dropped the moment a newer
        Test exists, since Test's fresh Neo4j sync then reflects that
        unit's true current status directly.
        """
        try:
            latest_test_rows = execute_query(
                "SELECT MAX(completed_at) FROM quiz_attempts WHERE user_id = %s AND completed_at IS NOT NULL",
                (user_id,),
                fetch=True,
            )
            latest_test_at = latest_test_rows[0][0] if latest_test_rows else None

            rows = execute_query(
                """
                SELECT pa.completed_at, pau.unit_code, pau.unit_mastery_level
                FROM practice_attempts pa
                JOIN practice_attempt_units pau ON pau.practice_attempt_id = pa.id
                WHERE pa.user_id = %s
                ORDER BY pa.completed_at DESC
                """,
                (user_id,),
                fetch=True,
            ) or []

            mastered_since_test: set = set()
            seen_units: set = set()
            for completed_at, unit_code, unit_mastery_level in rows:
                if unit_code in seen_units:
                    continue  # only the most recent Practice record per unit matters
                seen_units.add(unit_code)
                if latest_test_at and completed_at <= latest_test_at:
                    continue  # a Test has happened since - defer entirely to Neo4j's fresh status
                target = self.targets.get(unit_code)
                if target and bloom_level_rank(unit_mastery_level) >= bloom_level_rank(target):
                    mastered_since_test.add(unit_code)
            return mastered_since_test
        except Exception as e:
            print(f"Warning: Failed to compute practice-mastered units for user {user_id}: {str(e)}")
            return set()

    def get_effective_remedial_units(self, user_id: str) -> List[str]:
        """
        Truncated unit_codes that are Remedial per the Test AND not yet
        Practice-Mastered since that Test - the adaptive recommendation
        set driving Practice, Reading Materials, and the Practice Analytics
        dashboard's "Currently Recommended". The one-time Test (see
        QuizService.start_quiz - a Test can never be retaken) is the fixed
        baseline; from the first Practice session onward, this set narrows
        as units are demonstrated Mastered in Practice, for the rest of
        the user's lifetime (there is no "next Test" to reset it).

        Public entry point for other services (MaterialsService,
        PracticeService) - delegates to get_user_mastery_summary(), which
        computes this same set inline while building the dashboard payload,
        so there's exactly one implementation and no duplicate queries.

        Returns:
            Sorted list of truncated unit_codes (empty if the user has
            never completed a Test, or if every unit is already covered).
        """
        summary = self.get_user_mastery_summary(user_id)
        return summary.get("effective_remedial_units", [])
