"""
Learning-loop migration: practice history, re-evaluation rounds.

  practice_attempts.session_id   the in-memory Practice session id, which also
                                 keys its stored mistakes and pattern
                                 (practice_mistakes / practice_patterns,
                                 migration 024), so a past session's feedback
                                 can be reopened.
  practice_attempts.result       the session's results page payload (score,
                                 review, levels per unit), to show it again.
  quiz_attempts.eval_round       which evaluation an attempt was: 1 for the
                                 Post-Test, 2, 3, ... for the re-evaluations
                                 that follow while a unit is still below
                                 target (test_stage 'reeval'). NULL for the
                                 Pre-Test and for attempts made before this.

Additive only; safe to run more than once. Existing Post-Tests get round 1.
"""

from config.database import execute_query


def migrate():
    try:
        execute_query("""
        ALTER TABLE practice_attempts ADD COLUMN IF NOT EXISTS session_id TEXT;
        ALTER TABLE practice_attempts ADD COLUMN IF NOT EXISTS result JSONB;
        CREATE INDEX IF NOT EXISTS idx_practice_attempts_session ON practice_attempts(session_id);

        ALTER TABLE quiz_attempts ADD COLUMN IF NOT EXISTS eval_round SMALLINT;
        UPDATE quiz_attempts SET eval_round = 1 WHERE test_stage = 'post' AND eval_round IS NULL;
        """)
        print("OK: practice sessions can be reopened; re-evaluation rounds can be stored")
        return True
    except Exception as e:
        print(f"FAILED: {str(e)}")
        return False


if __name__ == "__main__":
    migrate()
