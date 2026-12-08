"""
DBN forward filtering, one session per time step: Pre-Test -> Practice -> Post-Test.

Checks the math against numbers worked out by hand from data/dbn_config.json,
and runs the real MasteryService / PracticeService code paths with PostgreSQL
replaced by an in-memory fake (no database, Neo4j or credentials needed).

    cd backend && venv/bin/python -m unittest tests.test_dbn_posterior_chain -v
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import mastery_inference as inference_module  # noqa: E402
from services import mastery_service as mastery_module  # noqa: E402
from services import practice_service as practice_module  # noqa: E402
from services.mastery_inference import (  # noqa: E402
    BLOOM_LEVELS, DBNMasteryInference, ManualMasteryInference, dbn_config_fingerprint,
    observations_from_bloom_correctness,
)
from services.mastery_service import MasteryService  # noqa: E402
from services.practice_service import PracticeService  # noqa: E402

USER = "00000000-0000-0000-0000-000000000001"
# Keep test runs out of the app's real backend/logs/dbn.log.
inference_module._dbn_logger.disabled = True

PRE_ID = "11111111-1111-1111-1111-111111111111"
POST_ID = "22222222-2222-2222-2222-222222222222"


class HandCalculationTest(unittest.TestCase):
    """Steps 1-3 and the predict step, against values computed by hand."""

    def setUp(self):
        self.dbn = DBNMasteryInference()

    def assertVector(self, actual, expected, places=12):
        self.assertEqual(set(actual), set(BLOOM_LEVELS))
        for state in BLOOM_LEVELS:
            self.assertAlmostEqual(actual[state], expected[state], places=places, msg=state)

    def assertTruncatedTo(self, actual, expected, decimals):
        step = 10 ** -decimals
        for state in BLOOM_LEVELS:
            self.assertGreaterEqual(actual[state], expected[state] - 1e-15, msg=state)
            self.assertLess(actual[state], expected[state] + step, msg=state)

    def test_pretest_prior_times_likelihood_normalized(self):
        # Answers: a C1 question correct, a C2 question wrong.
        step = self.dbn.filter_session([("C1", True), ("C2", False)])

        # First session: belief is the prior itself, no predict step.
        self.assertIsNone(step["previous_posterior"])
        self.assertVector(step["belief"], {"C1": 0.34, "C2": 0.27, "C3": 0.19, "C4": 0.12, "C5": 0.06, "C6": 0.02})

        # Step 1: likelihood[i] = P(correct | i, QC1) * P(wrong | i, QC2)
        likelihood = {"C1": 0.65 * 0.58, "C2": 0.76 * 0.35, "C3": 0.83 * 0.24,
                      "C4": 0.88 * 0.17, "C5": 0.92 * 0.12, "C6": 0.92 * 0.08}
        self.assertVector(step["likelihood"], {"C1": 0.377, "C2": 0.266, "C3": 0.1992,
                                               "C4": 0.1496, "C5": 0.1104, "C6": 0.0736})
        self.assertVector(step["likelihood"], likelihood)

        # Step 2: element-wise prior x likelihood
        unnormalized = {"C1": 0.12818, "C2": 0.07182, "C3": 0.037848,
                        "C4": 0.017952, "C5": 0.006624, "C6": 0.001472}
        # Step 3: Z = sum, posterior = unnormalized / Z
        z = 0.263896
        self.assertAlmostEqual(sum(unnormalized.values()), z, places=12)
        self.assertVector(step["posterior"], {s: v / z for s, v in unnormalized.items()})
        self.assertAlmostEqual(sum(step["posterior"].values()), 1.0, places=12)
        self.assertEqual(DBNMasteryInference.label_from_posterior(step["posterior"]), "C1")

    def test_case_study_unit_010_pretest(self):
        # Wrong C1, wrong C2, correct C3, wrong C4, correct C5, correct C6 - as answers [0, 0, 1, 0, 1, 1].
        answers = [0, 0, 1, 0, 1, 1]
        observations = [(level, bool(a)) for level, a in zip(BLOOM_LEVELS, answers)]
        step = self.dbn.new_instance_for_unit("J.620100.010").filter_session(observations)

        # e.g. C1: 0.35 * 0.58 * 0.28 * 0.80 * 0.15 * 0.12 = 0.000818496
        self.assertVector(step["likelihood"], {
            "C1": 0.35 * 0.58 * 0.28 * 0.80 * 0.15 * 0.12,
            "C2": 0.24 * 0.35 * 0.42 * 0.72 * 0.20 * 0.15,
            "C3": 0.17 * 0.24 * 0.65 * 0.58 * 0.28 * 0.20,
            "C4": 0.12 * 0.17 * 0.76 * 0.35 * 0.42 * 0.28,
            "C5": 0.08 * 0.12 * 0.83 * 0.24 * 0.65 * 0.42,
            "C6": 0.08 * 0.08 * 0.88 * 0.17 * 0.76 * 0.65,
        })
        expected_likelihood = {"C1": 0.000818496, "C2": 0.000762048, "C3": 0.000861369,
                               "C4": 0.000638144, "C5": 0.000522063, "C6": 0.000472975}
        # The expected values are truncated, not rounded (e.g. C3 is exactly 0.0008613696).
        self.assertTruncatedTo(step["likelihood"], expected_likelihood, 9)

        # Exact: C1 0.363746 C2 0.268936 C3 0.213917 C4 0.100093 C5 0.040943 C6 0.012364
        expected_posterior = {"C1": 0.3637, "C2": 0.2689, "C3": 0.2139, "C4": 0.1000, "C5": 0.0409, "C6": 0.0123}
        self.assertTruncatedTo(step["posterior"], expected_posterior, 4)
        self.assertAlmostEqual(sum(step["posterior"].values()), 1.0, places=12)
        self.assertEqual(DBNMasteryInference.label_from_posterior(step["posterior"]), "C1")

    def test_case_study_unit_010_second_session(self):
        # Same answers again in session 2: predict from the session 1 posterior, then update.
        observations = [(level, bool(a)) for level, a in zip(BLOOM_LEVELS, [0, 0, 1, 0, 1, 1])]
        dbn = self.dbn.new_instance_for_unit("J.620100.010")
        session1 = dbn.filter_session(observations)
        session2 = dbn.filter_session(observations, session1["posterior"])

        self.assertVector(session2["previous_posterior"], session1["posterior"])
        # Belief = posterior_session1 x A, e.g. C2 = 0.12 * P1(C1) + 0.88 * P1(C2)
        p1 = session1["posterior"]
        self.assertAlmostEqual(session2["belief"]["C2"], 0.12 * p1["C1"] + 0.88 * p1["C2"], places=12)
        self.assertVector(session2["belief"], {"C1": 0.3201, "C2": 0.2803, "C3": 0.2205,
                                               "C4": 0.1158, "C5": 0.0469, "C6": 0.0165}, places=4)
        self.assertVector(session2["likelihood"], session1["likelihood"])
        # Posterior = belief x likelihood / Z
        self.assertVector(session2["posterior"], {"C1": 0.3395, "C2": 0.2768, "C3": 0.2462,
                                                  "C4": 0.0957, "C5": 0.0317, "C6": 0.0101}, places=4)
        self.assertAlmostEqual(sum(session2["posterior"].values()), 1.0, places=12)
        self.assertEqual(DBNMasteryInference.label_from_posterior(session2["posterior"]), "C1")

    def test_later_session_predicts_then_updates(self):
        previous = {"C1": 0.1, "C2": 0.2, "C3": 0.3, "C4": 0.2, "C5": 0.15, "C6": 0.05}
        step = self.dbn.filter_session([("C4", True)], previous)

        # Predict: predicted[i] = sum_j previous[j] * transition[j][i]
        predicted = {
            "C1": 0.1 * 0.88,
            "C2": 0.1 * 0.12 + 0.2 * 0.88,
            "C3": 0.2 * 0.12 + 0.3 * 0.88,
            "C4": 0.3 * 0.12 + 0.2 * 0.90,
            "C5": 0.2 * 0.10 + 0.15 * 0.90,
            "C6": 0.15 * 0.10 + 0.05 * 1.0,
        }
        self.assertVector(step["previous_posterior"], previous)
        self.assertVector(step["belief"], predicted)
        self.assertAlmostEqual(sum(predicted.values()), 1.0, places=12)

        # Step 1-3 on the predicted belief: one C4 question answered correctly.
        likelihood = {"C1": 0.20, "C2": 0.28, "C3": 0.42, "C4": 0.65, "C5": 0.76, "C6": 0.83}
        self.assertVector(step["likelihood"], likelihood)
        unnormalized = {s: predicted[s] * likelihood[s] for s in BLOOM_LEVELS}
        z = sum(unnormalized.values())
        self.assertVector(step["posterior"], {s: unnormalized[s] / z for s in BLOOM_LEVELS})

    def test_no_transition_inside_a_session(self):
        # The level is fixed within a session: answer order does not change the result.
        a = self.dbn.infer_posterior([("C1", True), ("C4", False), ("C2", True)])
        b = self.dbn.infer_posterior([("C2", True), ("C1", True), ("C4", False)])
        self.assertVector(a, b)

    def test_no_observations(self):
        self.assertIsNone(self.dbn.filter_session([]))


class FakeDB:
    """Answers only the queries the mastery/practice inference path makes."""

    def __init__(self):
        self.attempts = {}   # quiz attempt id -> (test_stage, [(unit_code, bloom_level, is_correct)])
        self.latest = {}     # (user_id, unit_code) -> row, like user_dbn_posterior
        self.history = []    # rows, like user_dbn_posterior_history

    def execute_query(self, query, params=None, fetch=False):
        q = " ".join(query.split())
        if q.startswith("SELECT test_stage FROM quiz_attempts"):
            return [(self.attempts[params[0]][0],)]
        if q.startswith("SELECT unit_code, bloom_level, is_correct FROM quiz_attempt_details"):
            return self.attempts[params[0]][1]
        if q.startswith("SELECT posterior FROM user_dbn_posterior"):
            row = self.latest.get((params[0], params[1]))
            return [(row["posterior"],)] if row else []
        if q.startswith("WITH history AS ( INSERT INTO user_dbn_posterior_history"):
            row = {k: (v.adapted if hasattr(v, "adapted") else v) for k, v in params.items()}
            self.history.append(row)
            self.latest[(row["user_id"], row["unit_code"])] = {
                k: row[k] for k in ("posterior", "source", "source_id", "config_fingerprint")}
            return None
        return [] if fetch else None  # user_mastery_level / practice_attempts inserts etc.


class PosteriorChainTest(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        self.method = "DBN"
        patches = [
            mock.patch.object(mastery_module, "execute_query", self.db.execute_query),
            mock.patch.object(practice_module, "execute_query", self.db.execute_query),
            mock.patch.object(mastery_module, "get_neo4j_service", mock.MagicMock()),
            mock.patch.object(mastery_module.AuthenticationService, "get_inference_method",
                              side_effect=lambda user_id: self.method),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

        self.mastery = MasteryService()
        self.unit = next(iter(self.mastery.targets))
        self.practice = PracticeService(neo4j_service=mock.MagicMock(), mastery_service=self.mastery)
        self.dbn = DBNMasteryInference()

    def run_test(self, attempt_id, stage, bloom_correctness):
        rows = [(self.unit, level, ok) for level, ok in bloom_correctness.items()]
        self.db.attempts[attempt_id] = (stage, rows)
        return {r["unit_code"]: r for r in self.mastery.compute_and_save_unit_mastery(
            attempt_id, USER, only_tested=(stage == "reeval"))}

    def run_practice(self, observations):
        questions = [{"unit_code": self.unit + ".01", "bloom_level": lvl} for lvl, _ in observations]
        answers = [{"question_index": i, "is_correct": ok} for i, (_, ok) in enumerate(observations)]
        return self.practice._save_practice_attempt(USER, questions, answers, len(questions), 0, 0, 0,
                                                    session_id="s-1")

    def assertVector(self, a, b):
        for s in BLOOM_LEVELS:
            self.assertAlmostEqual(a[s], b[s], places=12)

    def test_pre_practice_post_continue_and_keep_history(self):
        pre_answers = {"C1": True, "C2": True, "C3": True, "C4": False, "C5": False, "C6": False}
        practice_obs = [("C4", True), ("C4", True), ("C5", False)]
        post_answers = {"C1": True, "C2": True, "C3": True, "C4": True, "C5": True, "C6": False}

        pre = self.run_test(PRE_ID, "pre", pre_answers)
        practice_levels = self.run_practice(practice_obs)
        post = self.run_test(POST_ID, "post", post_answers)

        h_pre, h_practice, h_post = self.db.history  # one appended row per session, none overwritten
        self.assertEqual([h["source"] for h in self.db.history], ["pre", "practice", "post"])
        self.assertEqual(h_pre["source_id"], PRE_ID)
        self.assertEqual(h_post["source_id"], POST_ID)
        fingerprint = dbn_config_fingerprint(self.dbn.config)
        self.assertTrue(all(h["config_fingerprint"] == fingerprint for h in self.db.history))

        # Pre-Test: prior, no predict step.
        expected_pre = self.dbn.update(self.dbn.config["prior"],
                                       self.dbn.likelihood(observations_from_bloom_correctness(pre_answers)))
        self.assertIsNone(h_pre["previous_posterior"])
        self.assertVector(h_pre["belief"], self.dbn.config["prior"])
        self.assertVector(h_pre["posterior"], expected_pre)
        self.assertEqual(pre[self.unit]["unit_mastery_level"], DBNMasteryInference.label_from_posterior(expected_pre))

        # Practice: predict from the Pre-Test posterior, then update.
        self.assertVector(h_practice["previous_posterior"], h_pre["posterior"])
        self.assertVector(h_practice["belief"], self.dbn.predict(h_pre["posterior"]))
        expected_practice = self.dbn.update(self.dbn.predict(expected_pre), self.dbn.likelihood(practice_obs))
        self.assertVector(h_practice["posterior"], expected_practice)
        self.assertEqual(practice_levels[self.unit], DBNMasteryInference.label_from_posterior(expected_practice))

        # Post-Test: predict from the Practice posterior, then update.
        self.assertVector(h_post["previous_posterior"], h_practice["posterior"])
        post_likelihood = self.dbn.likelihood(observations_from_bloom_correctness(post_answers))
        expected_post = self.dbn.update(self.dbn.predict(expected_practice), post_likelihood)
        self.assertVector(h_post["posterior"], expected_post)
        self.assertEqual(post[self.unit]["unit_mastery_level"], DBNMasteryInference.label_from_posterior(expected_post))

        # The prior is used only by the Pre-Test; restarting the Post-Test at it gives something else.
        self.assertEqual([h["previous_posterior"] is None for h in self.db.history], [True, False, False])
        restarted = self.dbn.update(self.dbn.config["prior"], post_likelihood)
        self.assertGreater(max(abs(restarted[s] - expected_post[s]) for s in BLOOM_LEVELS), 1e-6)

        # Latest state = the Post-Test step; the Pre-Test row in history is untouched.
        latest = self.db.latest[(USER, self.unit)]
        self.assertEqual((latest["source"], latest["source_id"]), ("post", POST_ID))
        self.assertVector(latest["posterior"], expected_post)
        self.assertVector(h_pre["posterior"], expected_pre)
        # Units with no observations get no state.
        self.assertEqual(list(self.db.latest), [(USER, self.unit)])

    def test_practice_counts_skipped_questions_as_wrong_in_every_unit(self):
        # The real session: unit .010 answered only C3, C5, C6 (all correct), C1/C2/C4
        # skipped; another unit served but every question skipped.
        pattern = [0, 0, 1, 0, 1, 1]
        self.run_test(PRE_ID, "pre", {lvl: bool(a) for lvl, a in zip(BLOOM_LEVELS, pattern)})

        other_unit = list(self.mastery.targets)[1]
        questions = ([{"unit_code": self.unit + ".01", "bloom_level": lvl} for lvl in BLOOM_LEVELS]
                     + [{"unit_code": other_unit + ".01", "bloom_level": lvl} for lvl in BLOOM_LEVELS])
        answers = [{"question_index": BLOOM_LEVELS.index(lvl), "is_correct": True} for lvl in ("C3", "C5", "C6")]
        levels = self.practice._save_practice_attempt(USER, questions, answers, 12, 3, 0, 0, session_id="s-2")

        self.assertEqual(list(levels), [self.unit, other_unit])  # fully skipped unit is inferred too
        pre_row, practice_row, skipped_row = self.db.history
        # Fully skipped unit: six wrong observations [0,0,0,0,0,0], same DBN step as any other.
        all_wrong = [(lvl, False) for lvl in BLOOM_LEVELS]
        self.assertEqual(skipped_row["unit_code"], other_unit)
        self.assertEqual(skipped_row["source"], "practice")
        self.assertEqual(skipped_row["observations"], [{"level": lvl, "correct": False} for lvl in BLOOM_LEVELS])
        # No stored posterior for that unit yet, so the step starts from the prior.
        self.assertIsNone(skipped_row["previous_posterior"])
        expected_skipped = self.dbn.update(self.dbn.config["prior"], self.dbn.likelihood(all_wrong))
        self.assertVector(skipped_row["likelihood"], self.dbn.likelihood(all_wrong))
        self.assertVector(skipped_row["posterior"], expected_skipped)
        self.assertEqual(levels[other_unit], DBNMasteryInference.label_from_posterior(expected_skipped))
        self.assertVector(self.db.latest[(USER, other_unit)]["posterior"], expected_skipped)
        self.assertEqual(practice_row["observations"],
                         [{"level": lvl, "correct": bool(a)} for lvl, a in zip(BLOOM_LEVELS, pattern)])
        # Six questions multiplied: same likelihood as the Pre-Test, not 0.00504 / 0.4347.
        self.assertVector(practice_row["likelihood"], pre_row["likelihood"])
        self.assertAlmostEqual(practice_row["likelihood"]["C1"], 0.000818496, places=12)
        # Belief = Pre-Test posterior x A; posterior = belief x likelihood / Z.
        self.assertVector(practice_row["previous_posterior"], pre_row["posterior"])
        for state, value in {"C1": 0.3201, "C2": 0.2803, "C3": 0.2205, "C4": 0.1158, "C5": 0.0469, "C6": 0.0165}.items():
            self.assertAlmostEqual(practice_row["belief"][state], value, places=4)
        for state, value in {"C1": 0.3395, "C2": 0.2768, "C3": 0.2462, "C4": 0.0957, "C5": 0.0317, "C6": 0.0101}.items():
            self.assertAlmostEqual(practice_row["posterior"][state], value, places=4)
        self.assertEqual(levels[self.unit], "C1")

    def test_reevaluation_continues_and_is_stored_as_post(self):
        self.run_test(PRE_ID, "pre", {"C1": True, "C2": False})
        self.run_test("33333333-3333-3333-3333-333333333333", "reeval", {"C3": True})
        self.assertVector(self.db.history[1]["previous_posterior"], self.db.history[0]["posterior"])
        self.assertEqual(self.db.history[1]["source"], "post")

    def test_manual_method_stores_no_posterior(self):
        self.method = "Manual"
        answers = {"C1": True, "C2": True, "C3": False}
        pre = self.run_test(PRE_ID, "pre", answers)
        levels = self.run_practice([("C3", True)])
        self.assertEqual(self.db.history, [])
        self.assertEqual(self.db.latest, {})
        self.assertEqual(pre[self.unit]["unit_mastery_level"], ManualMasteryInference().infer_unit_mastery_level(answers))
        self.assertEqual(levels[self.unit], "C3")


if __name__ == "__main__":
    unittest.main()
