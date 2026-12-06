"""
Subtopic planner version on the shared generation cache.

  generated_subtopic_lists.plan_version      which planner produced the titles
  generated_subtopic_materials.plan_version  which planner's title the material was written for

Planner 1 (every existing row) named all subtopics of a unit in one call whose
prompt did not fit the model's context window, so most titles described some
other reference group, and the material written for such a title drifted away
from its own references. Planner 2 names each subtopic from its own group
(services/materials_service.py, _PLAN_VERSION). Rows of version 1 are kept but
no longer served; each is replaced the next time a learner opens that unit or
subtopic.

Additive only; safe to run more than once.
"""

from config.database import execute_query


def migrate():
    try:
        execute_query("""
        ALTER TABLE generated_subtopic_lists ADD COLUMN IF NOT EXISTS plan_version SMALLINT NOT NULL DEFAULT 1;
        ALTER TABLE generated_subtopic_materials ADD COLUMN IF NOT EXISTS plan_version SMALLINT NOT NULL DEFAULT 1;
        """)
        print("OK: generated subtopic lists and materials carry their planner version")
        return True
    except Exception as e:
        print(f"FAILED: {str(e)}")
        return False


if __name__ == "__main__":
    migrate()
