"""
Engagement page migration (My Learning -> Engagement).

  user_engagement_settings   one row per learner: the weekly goal (study days
                             per week) picked on the Engagement page.
  user_activity              note self-tests are now logged as
                             'note_selftest' events (one per self-test, see
                             NotebookService.mark_card). Self-tests from
                             before this only kept their latest date on the
                             card (user_note_cards.last_tested_at), so each
                             of those becomes one backfilled event.
  idx_user_activity_user_time  the Engagement page reads a learner's events
                             by date.

Additive only; safe to run more than once.
"""

from config.database import execute_query


def migrate():
    try:
        execute_query("""
        CREATE TABLE IF NOT EXISTS user_engagement_settings (
            user_id UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            weekly_goal_days SMALLINT NOT NULL DEFAULT 3 CHECK (weekly_goal_days BETWEEN 1 AND 7),
            updated_at TIMESTAMP DEFAULT NOW()
        );

        INSERT INTO user_activity (id, user_id, activity_type, metadata, occurred_at)
        SELECT gen_random_uuid(), c.user_id, 'note_selftest',
               jsonb_build_object('card_id', c.id::text, 'unit_code', c.unit_code,
                                  'result', c.last_result, 'backfilled', true),
               c.last_tested_at
        FROM user_note_cards c
        WHERE c.last_tested_at IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM user_activity a
                          WHERE a.user_id = c.user_id AND a.activity_type = 'note_selftest'
                            AND a.metadata->>'card_id' = c.id::text);

        CREATE INDEX IF NOT EXISTS idx_user_activity_user_time ON user_activity(user_id, occurred_at);
        """)
        print("OK: weekly goals and note self-test events are in place")
        return True
    except Exception as e:
        print(f"FAILED: {str(e)}")
        return False


if __name__ == "__main__":
    migrate()
