"""
Cornell notebook migration (Learning Path -> Notes).

  user_note_cards    one row of a unit's Cornell sheet: cue (left column)
                     + note (right column). source_note_id links the row to
                     the bookmark it was filed from (user_notes); NULL for a
                     row the learner wrote directly. last_result keeps the
                     latest self-test answer ('knew' | 'notyet').
  user_note_sheets   per (learner, unit): the summary at the bottom of the
                     sheet and when it was last self-tested.
  note_explanations  cache of AI explanations per row and mode, so a second
                     click doesn't wait for the LLM again.

The Inbox needs no table: it is every bookmark in user_notes that no row
points at yet.

Existing free notes (user_free_notes, from the old Cue Questions / Key Points
pages) are copied into user_notes as source_type 'note', so they show up in
the Inbox and the learner can file them on a unit's sheet. user_free_notes
itself is left untouched.
"""

import html
import re

from config.database import execute_query


def _plain(html_text: str) -> str:
    text = re.sub(r"</p>|<br\s*/?>|</li>", "\n", html_text or "", flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    lines = [ln.strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def migrate():
    try:
        execute_query("""
        CREATE TABLE IF NOT EXISTS user_note_cards (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            unit_code VARCHAR(32) NOT NULL,
            cue TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            source_type VARCHAR(20) NOT NULL DEFAULT 'mine',
            source_note_id UUID REFERENCES user_notes(id) ON DELETE SET NULL,
            source_label TEXT,
            source_ref JSONB,
            position INT NOT NULL DEFAULT 0,
            last_result VARCHAR(10),
            last_tested_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT NOW(),
            updated_at TIMESTAMP DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_note_cards_user_unit ON user_note_cards(user_id, unit_code, position);
        CREATE UNIQUE INDEX IF NOT EXISTS uq_note_cards_source ON user_note_cards(source_note_id)
            WHERE source_note_id IS NOT NULL;

        CREATE TABLE IF NOT EXISTS user_note_sheets (
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            unit_code VARCHAR(32) NOT NULL,
            summary TEXT NOT NULL DEFAULT '',
            last_reviewed_at TIMESTAMP,
            updated_at TIMESTAMP DEFAULT NOW(),
            PRIMARY KEY (user_id, unit_code)
        );

        CREATE TABLE IF NOT EXISTS note_explanations (
            card_id UUID NOT NULL REFERENCES user_note_cards(id) ON DELETE CASCADE,
            mode VARCHAR(10) NOT NULL,
            content TEXT NOT NULL,
            key_line TEXT,
            created_at TIMESTAMP DEFAULT NOW(),
            PRIMARY KEY (card_id, mode)
        );
        """)

        moved = 0
        rows = execute_query(
            "SELECT id, user_id, category, content_html, created_at FROM user_free_notes", fetch=True) or []
        for note_id, user_id, category, content_html, created_at in rows:
            text = _plain(content_html)
            if not text:
                continue
            execute_query(
                """
                INSERT INTO user_notes (user_id, source_type, source_id, title, snapshot_text, source_ref, created_at)
                VALUES (%s, 'note', %s, %s, %s, jsonb_build_object('category', %s::text), %s)
                ON CONFLICT (user_id, source_type, source_id) DO NOTHING
                """,
                (user_id, str(note_id),
                 "My question note" if category == "question" else "My free note",
                 text, category, created_at),
            )
            moved += 1
        print(f"OK: notebook tables in place; {moved} free note(s) copied into the Inbox")
        return True
    except Exception as e:
        print(f"FAILED: {str(e)}")
        return False


if __name__ == "__main__":
    migrate()
