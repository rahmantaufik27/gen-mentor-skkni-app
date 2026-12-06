"""
Practice feedback migration (Practice -> results page).

  practice_mistakes   one row per question a learner answered wrong in a
                      Practice session: the question and options as shown,
                      the learner's choice, and the feedback written for it
                      (AI, or a fixed hint for recall-level items). The
                      correct option text (answer_key) is kept here only so
                      the server can check that feedback never gives it
                      away; it is never sent to the browser.
  practice_patterns   one row per session: what the mistakes have in
                      common (written by the AI, or a rule-based line).

Practice sessions themselves live in memory (services/practice_service.py),
so these rows are what lets feedback be written after the session ends and
reopened later. Additive only; safe to run more than once.
"""

from config.database import execute_query


def migrate():
    try:
        execute_query("""
        CREATE TABLE IF NOT EXISTS practice_mistakes (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            session_id TEXT NOT NULL,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            question_number SMALLINT NOT NULL,
            question_id TEXT,
            unit_code VARCHAR(50) NOT NULL,
            bloom_level VARCHAR(3),
            question_text TEXT NOT NULL,
            options JSONB NOT NULL DEFAULT '[]'::jsonb,
            chosen_letter VARCHAR(2),
            chosen_text TEXT,
            answer_key TEXT,
            feedback JSONB,
            feedback_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT NOW(),
            UNIQUE (session_id, question_number)
        );
        CREATE INDEX IF NOT EXISTS idx_practice_mistakes_user_session ON practice_mistakes(user_id, session_id);

        CREATE TABLE IF NOT EXISTS practice_patterns (
            session_id TEXT PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            text TEXT NOT NULL,
            kind VARCHAR(10) NOT NULL DEFAULT 'ai',
            created_at TIMESTAMP DEFAULT NOW()
        );
        """)
        print("OK: practice mistakes and patterns can be stored")
        return True
    except Exception as e:
        print(f"FAILED: {str(e)}")
        return False


if __name__ == "__main__":
    migrate()
