"""
DBN posterior history: one row per DBN update, never overwritten.

  user_dbn_posterior_history   one row each time the DBN runs for a unit
                               (Pre-Test, Practice session, Post-Test or
                               re-evaluation), with every vector of that
                               forward-filtering step so it can be checked
                               by hand (see DBNMasteryInference.filter_session):
    observations         [{"level": "C3", "correct": true}, ...] answered this session
    previous_posterior   posterior the session continued from; NULL for the Pre-Test
    belief               prior (Pre-Test) or predicted = previous_posterior x transition
    likelihood           per level, product of the emission probability of every answer
    posterior            belief x likelihood, normalized to sum to 1
    source, source_id, config_fingerprint   as in user_dbn_posterior (migration 028)

user_dbn_posterior keeps only the latest posterior per user and unit, which
the next session continues from; both are written in the same statement
(MasteryService.save_dbn_posterior). Additive only; safe to run more than once.
"""

from config.database import execute_query


def migrate():
    try:
        execute_query("""
        CREATE TABLE IF NOT EXISTS user_dbn_posterior_history (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            unit_code VARCHAR(50) NOT NULL,
            source VARCHAR(10) NOT NULL CHECK (source IN ('pre', 'practice', 'post')),
            source_id UUID NOT NULL,
            observations JSONB NOT NULL,
            previous_posterior JSONB,
            belief JSONB NOT NULL,
            likelihood JSONB NOT NULL,
            posterior JSONB NOT NULL,
            config_fingerprint VARCHAR(64) NOT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT NOW()
        );

        CREATE INDEX IF NOT EXISTS idx_dbn_posterior_history_user_unit
            ON user_dbn_posterior_history(user_id, unit_code, created_at);
        """)
        print("OK: user_dbn_posterior_history keeps every DBN posterior update")
        return True
    except Exception as e:
        print(f"FAILED: {str(e)}")
        return False


if __name__ == "__main__":
    migrate()
