"""
Guided reflection migration: many reflections per learner, in the SAME
user_reflections table.

Before: one row per (user, question) - a new answer overwrote the old one.
After:  one row per (reflection entry, question). Rows of one reflection
share an entry_id; the entry is about one SKKNI unit.

Added columns:
  - entry_id         UUID NOT NULL  - groups the rows of one reflection
  - unit_code        VARCHAR(32)    - the unit reflected on (NULL for old rows)
  - selected_options JSONB          - the options the learner tapped
  - other_text       TEXT           - what they typed under "Other..."
answer_text keeps a readable version of the whole answer (options + other
text), so anything that only reads answer_text (admin console, exports)
still shows something sensible. answer_number keeps numeric answers (the
1-5 motivation). The follow-up on a plan ("did you do it?") is stored as
one more row of that entry, question_key 'followup_status'.

Existing rows: each learner's current answers become one entry
(deterministic entry_id from the user id) with no unit. Nothing is deleted.
"""

from config.database import execute_query


def migrate():
    query = """
    ALTER TABLE user_reflections ADD COLUMN IF NOT EXISTS entry_id UUID;
    ALTER TABLE user_reflections ADD COLUMN IF NOT EXISTS unit_code VARCHAR(32);
    ALTER TABLE user_reflections ADD COLUMN IF NOT EXISTS selected_options JSONB NOT NULL DEFAULT '[]'::jsonb;
    ALTER TABLE user_reflections ADD COLUMN IF NOT EXISTS other_text TEXT;

    UPDATE user_reflections SET entry_id = md5('legacy-' || user_id::text)::uuid WHERE entry_id IS NULL;
    ALTER TABLE user_reflections ALTER COLUMN entry_id SET NOT NULL;

    ALTER TABLE user_reflections DROP CONSTRAINT IF EXISTS user_reflections_user_id_question_key_key;
    CREATE UNIQUE INDEX IF NOT EXISTS uq_user_reflections_entry_question ON user_reflections(entry_id, question_key);
    CREATE INDEX IF NOT EXISTS idx_user_reflections_user_entry ON user_reflections(user_id, entry_id);
    """
    try:
        execute_query(query)
        print("OK: user_reflections holds one row per (entry, question)")
        return True
    except Exception as e:
        print(f"FAILED: {str(e)}")
        return False


if __name__ == "__main__":
    migrate()
