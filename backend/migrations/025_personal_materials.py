"""
Personal material migration (Reading Materials -> "For you").

  personal_materials   one row per learner and subtopic: the short "For you"
                       part written on top of the shared subtopic material
                       (generated_subtopic_materials, migration 016):
                         content   {"why", "watch", "task", "task_level", "from_practice"}
                         basis     what it was written from: level, target,
                                   the Practice mistakes used, role, goal
                         basis_key a fingerprint of basis; when the learner's
                                   level or mistakes change it no longer
                                   matches and the part shows as out of date.
                       Removed with the learner (ON DELETE CASCADE).

Additive only; safe to run more than once.
"""

from config.database import execute_query


def migrate():
    try:
        execute_query("""
        CREATE TABLE IF NOT EXISTS personal_materials (
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            unit_code VARCHAR(50) NOT NULL,
            subtopic_index INTEGER NOT NULL,
            subtopic_title TEXT,
            content JSONB NOT NULL,
            basis JSONB NOT NULL,
            basis_key TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT NOW(),
            PRIMARY KEY (user_id, unit_code, subtopic_index)
        );
        """)
        print("OK: personal 'For you' material can be stored")
        return True
    except Exception as e:
        print(f"FAILED: {str(e)}")
        return False


if __name__ == "__main__":
    migrate()
