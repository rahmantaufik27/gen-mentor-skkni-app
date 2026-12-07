"""
Pluggable strategies for inferring a unit's mastery Bloom level from
per-question results.

Swapping the inference algorithm later (e.g. a model-based approach) only
requires providing a new MasteryInferenceStrategy to MasteryService - the
persistence layer, API contract, and dashboard stay untouched. Two
strategies exist today:
- ManualMasteryInference: rule-based (highest correctly-answered Bloom level).
- DBNMasteryInference: one Dynamic Bayesian Network per unit, inferring the
  Knowledge Level via the Forward Algorithm - see its class docstring below.

Both Test (MasteryService.compute_and_save_unit_mastery) and Practice
(PracticeService._save_practice_attempt) resolve the SAME strategy for a
user (see MasteryService.resolve_strategy) and call
new_instance_for_unit(unit_code) before inferring each unit - so a unit's
observations, probabilities, and hidden state never mix with another
unit's, regardless of which flow is calling in.
"""

import hashlib
import json
import logging
import os
from abc import ABC, abstractmethod
from logging.handlers import RotatingFileHandler
from typing import Dict, List, Optional, Tuple

BLOOM_LEVELS = ["C1", "C2", "C3", "C4", "C5", "C6"]


def bloom_level_rank(level: Optional[str]) -> int:
    """Ordinal rank of a Bloom level (C1=1 ... C6=6); 0 if unset/unrecognized."""
    if not level:
        return 0
    try:
        return BLOOM_LEVELS.index(level.upper()) + 1
    except ValueError:
        return 0


def observations_from_bloom_correctness(bloom_correctness: Dict[str, bool]) -> List[Tuple[str, bool]]:
    """Test's one-question-per-level form as the ordered (level, is_correct) observation sequence (C1 -> C6)."""
    return [(level, bloom_correctness[level]) for level in BLOOM_LEVELS if level in bloom_correctness]


class MasteryInferenceStrategy(ABC):
    """Interface for inferring a unit's mastery level from its per-question results."""

    # Identifies which strategy produced a result (not persisted - the
    # user_mastery_level/practice_attempt_units tables have no method
    # column; which strategy ran is always re-derived from
    # users.inference_method, see MasteryService.resolve_strategy).
    method_name: str = "unknown"

    def new_instance_for_unit(self, unit_code: str) -> "MasteryInferenceStrategy":
        """
        Return the strategy instance to use for one specific unit's
        inference. Stateless strategies (e.g. Manual) can safely return
        themselves; strategies that need per-unit isolation for logging/
        debugging (e.g. DBN - "one DBN per unit") must return a fresh
        instance here, scoped to that unit only.
        """
        return self

    def infer_unit_mastery_level(self, bloom_correctness: Dict[str, bool]) -> Optional[str]:
        """
        Convenience form for data with at most one question per Bloom
        level (Test: quiz_attempt_details has exactly one C1-C6 question
        per unit). Internally converts to the ordered observation sequence
        and delegates to infer_from_observations.

        Args:
            bloom_correctness: mapping of Bloom level (C1-C6) answered in the unit
                to whether that question was answered correctly.

        Returns:
            The inferred Bloom mastery level (e.g. "C4"), or None if no
            question was observed for this unit.
        """
        return self.infer_from_observations(observations_from_bloom_correctness(bloom_correctness))

    @abstractmethod
    def infer_from_observations(self, observations: List[Tuple[str, bool]]) -> Optional[str]:
        """
        Core entry point: the unit's Question Response observations in
        quiz order, as (question_level, is_correct) pairs. May contain
        repeats (e.g. Practice, which can serve multiple questions at the
        same Bloom level for a unit in one session) - unlike
        infer_unit_mastery_level's dict form, nothing here is deduplicated.

        Returns:
            The inferred Bloom mastery level (e.g. "C4"), or None if
            `observations` is empty.
        """
        raise NotImplementedError


class ManualMasteryInference(MasteryInferenceStrategy):
    """
    Baseline rule-based inference: a unit's mastery level is the highest
    Bloom level the learner answered correctly within that unit.
    """

    method_name = "manual"

    def infer_from_observations(self, observations: List[Tuple[str, bool]]) -> Optional[str]:
        correct_levels = [level for level, is_correct in observations if is_correct]
        if not correct_levels:
            return None
        return max(correct_levels, key=bloom_level_rank)


_dbn_config_cache: Optional[Dict] = None


def _load_dbn_config() -> Dict:
    """
    Load DBN parameters (prior/transition/emission) from data/dbn_config.json,
    cached process-wide after the first read (same singleton-cache pattern as
    services/neo4j_service.py::get_neo4j_service()). A change to the config
    file requires a process restart to take effect, same as knowledge_target.json.
    """
    global _dbn_config_cache
    if _dbn_config_cache is None:
        backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(backend_dir, "data", "dbn_config.json")
        with open(path, "r", encoding="utf-8") as f:
            _dbn_config_cache = json.load(f)
    return _dbn_config_cache


def dbn_config_fingerprint(config: Dict) -> str:
    """
    Stable fingerprint of the DBN parameters (prior/transition/emission):
    SHA-256 of their canonical JSON. Stored next to every persisted
    posterior (user_dbn_posterior.config_fingerprint) so it is always known
    which dbn_config.json produced it.
    """
    params = {key: config.get(key) for key in ("prior", "transition", "emission")}
    canonical = json.dumps(params, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _build_dbn_logger() -> logging.Logger:
    """Dedicated logger writing to backend/logs/dbn.log (rotated at 2MB, 3 backups) - same pattern as services/neo4j_service.py::_build_logger()."""
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    log_dir = os.path.join(backend_dir, "logs")
    os.makedirs(log_dir, exist_ok=True)

    logger = logging.getLogger("dbn_inference")
    logger.setLevel(logging.INFO)
    if not logger.handlers:  # avoid duplicate handlers if the module is reloaded
        handler = RotatingFileHandler(
            os.path.join(log_dir, "dbn.log"), maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        logger.addHandler(handler)
    return logger


_dbn_logger = _build_dbn_logger()


def _fmt_posterior(alpha: Dict[str, float]) -> str:
    """Compact, readable posterior for log lines, e.g. 'C1=0.12 C2=0.34 ...'."""
    return " ".join(f"{state}={alpha[state]:.4f}" for state in BLOOM_LEVELS if state in alpha)


class DBNMasteryInference(MasteryInferenceStrategy):
    """
    One Dynamic Bayesian Network PER UNIT - new_instance_for_unit() always
    returns a fresh DBNMasteryInference scoped to a single unit_code, so
    two units' observations/posteriors/hidden states can never mix even
    when the same underlying strategy object is reused across a whole Test
    attempt or Practice session (see MasteryService.compute_and_save_unit_mastery
    / PracticeService._save_practice_attempt, both of which call
    new_instance_for_unit(unit_code) before inferring each unit).

    - Hidden state: Knowledge Level (C1-C6).
    - Time slice: one SESSION (a Pre-Test, a Practice session, a Post-Test
      or re-evaluation). Within a session the Knowledge Level is taken as
      fixed; it can only move between sessions, through the transition table.
    - Observation: each question answered in the session is a Question
      Response (Correct/Wrong) emitted by the Knowledge Level, conditioned
      on the question's own Bloom level (QC1-QC6). Given the Knowledge
      Level, the responses of one session are independent.

    Forward filtering, one session at a time, with 1-D vectors only
    (a dict C1..C6 -> probability):

      Predict (only for a session after the first):
          predicted[i] = sum_j previous_posterior[j] * transition[j][i]
        The Pre-Test skips this and uses the configured prior instead.
      Step 1 - likelihood, per Knowledge Level separately:
          likelihood[i] = product over the session's questions of
                          emission[correct|wrong][i][Q<question level>]
      Step 2 - element-wise product:
          unnormalized[i] = belief[i] * likelihood[i]
        where belief is the prior (Pre-Test) or `predicted` (later sessions).
      Step 3 - normalize:
          Z = sum_i unnormalized[i];  posterior[i] = unnormalized[i] / Z

    The inferred Knowledge Level is the state with the highest posterior.
    Parameters come from data/dbn_config.json (see _load_dbn_config),
    loaded once and shared read-only across every per-unit instance.
    Every step is logged to backend/logs/dbn.log. Where the previous
    posterior comes from, and where the result is kept, is decided by
    MasteryService.infer_dbn_posterior / save_dbn_posterior.
    """

    method_name = "dbn"

    def __init__(self, config: Optional[Dict] = None, unit_code: Optional[str] = None,
                 config_fingerprint: Optional[str] = None):
        self.config = config or _load_dbn_config()
        self.unit_code = unit_code
        self.config_fingerprint = config_fingerprint or dbn_config_fingerprint(self.config)

    def new_instance_for_unit(self, unit_code: str) -> "DBNMasteryInference":
        # Shares self.config (read-only, loaded once) but is otherwise a
        # brand new instance - no state from any other unit's inference
        # carries over.
        return DBNMasteryInference(
            config=self.config, unit_code=unit_code, config_fingerprint=self.config_fingerprint
        )

    def infer_from_observations(self, observations: List[Tuple[str, bool]]) -> Optional[str]:
        # Label only, for one session starting from the configured prior.
        return self.label_from_posterior(self.infer_posterior(observations))

    def infer_posterior(
        self, observations: List[Tuple[str, bool]], previous_posterior: Optional[Dict[str, float]] = None
    ) -> Optional[Dict[str, float]]:
        """The session's final C1-C6 posterior (see filter_session), or None without observations."""
        step = self.filter_session(observations, previous_posterior)
        return step["posterior"] if step else None

    def filter_session(
        self, observations: List[Tuple[str, bool]], previous_posterior: Optional[Dict[str, float]] = None
    ) -> Optional[Dict]:
        """
        One forward-filtering step for one session.

        previous_posterior None  -> first session (Pre-Test): belief = prior.
        previous_posterior given -> later session: belief = predict(previous_posterior).

        Returns every intermediate vector, so a stored step can be checked by hand:
            {"previous_posterior": dict or None, "belief": dict (prior or predicted),
             "likelihood": dict, "posterior": dict}
        or None if there are no observations (nothing to update with).
        """
        unit_label = self.unit_code or "(unassigned unit)"
        if not observations:
            _dbn_logger.info("[unit=%s] no observations - skipping DBN inference", unit_label)
            return None

        if previous_posterior is None:
            belief = {state: float(self.config["prior"].get(state, 0.0)) for state in BLOOM_LEVELS}
            _dbn_logger.info("[unit=%s] first session - belief = prior: %s", unit_label, _fmt_posterior(belief))
        else:
            previous_posterior = {state: float(previous_posterior.get(state, 0.0)) for state in BLOOM_LEVELS}
            belief = self.predict(previous_posterior)
            _dbn_logger.info(
                "[unit=%s] predict | previous posterior: %s -> predicted: %s",
                unit_label, _fmt_posterior(previous_posterior), _fmt_posterior(belief),
            )

        likelihood = self.likelihood(observations)
        posterior = self.update(belief, likelihood)
        _dbn_logger.info(
            "[unit=%s] update | observations=%s | likelihood: %s | posterior: %s | Knowledge Level = %s",
            unit_label, observations, _fmt_posterior(likelihood), _fmt_posterior(posterior),
            self.label_from_posterior(posterior),
        )
        return {
            "previous_posterior": previous_posterior,
            "belief": belief,
            "likelihood": likelihood,
            "posterior": posterior,
        }

    def predict(self, previous_posterior: Dict[str, float]) -> Dict[str, float]:
        """Predict step: predicted[i] = sum_j previous_posterior[j] * transition[j][i]."""
        transition = self.config["transition"]
        predicted = {}
        for state in BLOOM_LEVELS:
            total = 0.0
            for previous_state in BLOOM_LEVELS:
                total += previous_posterior[previous_state] * transition[previous_state].get(state, 0.0)
            predicted[state] = total
        return predicted

    def likelihood(self, observations: List[Tuple[str, bool]]) -> Dict[str, float]:
        """Step 1: likelihood[i] = product of the emission probability of every answered question, given level i."""
        likelihood = {}
        for state in BLOOM_LEVELS:
            product = 1.0
            for question_level, is_correct in observations:
                product *= self._emission_prob(state, question_level, is_correct)
            likelihood[state] = product
        return likelihood

    @staticmethod
    def update(belief: Dict[str, float], likelihood: Dict[str, float]) -> Dict[str, float]:
        """
        Step 2: unnormalized[i] = belief[i] * likelihood[i] (element-wise).
        Step 3: Z = sum(unnormalized); posterior[i] = unnormalized[i] / Z.
        """
        unnormalized = {state: belief[state] * likelihood[state] for state in BLOOM_LEVELS}
        z = sum(unnormalized.values())
        if z <= 0:
            # Only possible with zeroed/misconfigured probabilities; fall back
            # to uniform rather than dividing by zero.
            return {state: 1.0 / len(BLOOM_LEVELS) for state in BLOOM_LEVELS}
        return {state: unnormalized[state] / z for state in BLOOM_LEVELS}

    @staticmethod
    def label_from_posterior(posterior: Optional[Dict[str, float]]) -> Optional[str]:
        """The Knowledge Level label: the state with the highest posterior probability."""
        if not posterior:
            return None
        return max(BLOOM_LEVELS, key=lambda state: posterior.get(state, 0.0))

    def _emission_prob(self, hidden_state: str, question_level: str, is_correct: bool) -> float:
        """P(Question Response = correct/wrong | Knowledge Level = hidden_state, Question Level = question_level)."""
        outcome_key = "correct" if is_correct else "wrong"
        question_key = f"Q{question_level}"  # e.g. "C3" -> "QC3", matching dbn_config.json's emission keys
        return self.config["emission"].get(outcome_key, {}).get(hidden_state, {}).get(question_key, 0.0)
