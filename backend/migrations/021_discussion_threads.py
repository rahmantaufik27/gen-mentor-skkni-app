"""
Discussion redesign migration (Learning Path -> Discussion).

  unit_discussion_posts.title  a thread's one-line title (top-level posts).
                               Existing threads get the first line of their
                               body, so nothing shows up untitled.
  unit_discussion_posts.kind   'question' | 'tip' for a thread, 'reply' for
                               an answer.
  discussion_helpful           one row per (post, learner) who marked a reply
                               as helpful - so the count can't be inflated by
                               clicking twice.

Additive only; existing posts, replies and best answers are untouched.
"""

from config.database import execute_query


def migrate():
    try:
        execute_query("""
        ALTER TABLE unit_discussion_posts ADD COLUMN IF NOT EXISTS title TEXT;
        ALTER TABLE unit_discussion_posts ADD COLUMN IF NOT EXISTS kind VARCHAR(10) NOT NULL DEFAULT 'question';
        UPDATE unit_discussion_posts SET kind = 'reply' WHERE parent_post_id IS NOT NULL AND kind = 'question';
        UPDATE unit_discussion_posts SET title = left(split_part(trim(body), E'\\n', 1), 160)
            WHERE parent_post_id IS NULL AND (title IS NULL OR title = '');

        CREATE TABLE IF NOT EXISTS discussion_helpful (
            post_id UUID NOT NULL REFERENCES unit_discussion_posts(id) ON DELETE CASCADE,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TIMESTAMP DEFAULT NOW(),
            PRIMARY KEY (post_id, user_id)
        );
        CREATE INDEX IF NOT EXISTS idx_discussion_posts_unit ON unit_discussion_posts(unit_code, parent_post_id);
        """)
        print("OK: discussion titles, kinds and helpful marks are in place")
        return True
    except Exception as e:
        print(f"FAILED: {str(e)}")
        return False


if __name__ == "__main__":
    migrate()
