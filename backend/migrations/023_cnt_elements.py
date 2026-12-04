"""
Modified Cornell Note-Taking migration (Learning Path -> Notes).

  user_note_cards.element_no   which SKKNI element of the unit (1, 2, ...) a
                               cue covers; NULL = not tagged. Drives the
                               "elements covered" view in the sheet header.
  note_explanations            saved hints for notes that came from RECALL-level
                               practice questions (C1, C2) are removed: they were
                               written before hints became level-aware and can
                               define the very term the question asks about.
                               The next request writes a new, level-aware hint.

Additive except for that cache cleanup; safe to run more than once.
"""

from config.database import execute_query


def migrate():
    try:
        execute_query("""
        ALTER TABLE user_note_cards ADD COLUMN IF NOT EXISTS element_no SMALLINT;

        DELETE FROM note_explanations e
        USING user_note_cards c
        WHERE e.card_id = c.id
          AND c.source_type = 'question'
          AND c.source_ref->>'bloom_level' IN ('C1', 'C2');
        """)
        print("OK: note element tags added; recall-level hints will be regenerated")
        return True
    except Exception as e:
        print(f"FAILED: {str(e)}")
        return False


if __name__ == "__main__":
    migrate()
