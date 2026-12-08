"""
DBN posterior state: the latest full C1-C6 posterior per learner and unit.

  user_dbn_posterior   one row per (user_id, unit_code), overwritten every
                       time the DBN runs for that unit, so the next Test or
                       Practice continues from it instead of from the prior
                       (see MasteryService.infer_dbn_posterior):
    posterior            {"C1": p1, ..., "C6": p6}, sums to 1
    source               which flow wrote it last: 'pre', 'practice' or
                         'post' (a re-evaluation is a Post-Test round, 'post')
    source_id            quiz_attempts.id for 'pre'/'post',
                         practice_attempts.id for 'practice'
    config_fingerprint   SHA-256 of dbn_config.json's prior/transition/emission
                         that produced the posterior
    updated_at           when it was last written

Users on the Manual method get no rows. Additive only; safe to run more than once.
"""

from config.database import execute_query


def migrate():
    try:
        execute_query("""
        CREATE TABLE IF NOT EXISTS user_dbn_posterior (
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            unit_code VARCHAR(50) NOT NULL,
            posterior JSONB NOT NULL,
            source VARCHAR(10) NOT NULL CHECK (source IN ('pre', 'practice', 'post')),
            source_id UUID NOT NULL,
            config_fingerprint VARCHAR(64) NOT NULL,
            updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
            PRIMARY KEY (user_id, unit_code)
        );
        """)
        print("OK: user_dbn_posterior holds the latest DBN posterior per user and unit")
        return True
    except Exception as e:
        print(f"FAILED: {str(e)}")
        return False


if __name__ == "__main__":
    migrate()
