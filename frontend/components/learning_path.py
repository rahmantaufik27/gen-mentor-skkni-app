"""
Learning Path module.

LEARNING_METHODS is the single source of truth for the Learning Path
sub-features (Reading Materials, Practice with Generative Questions, Notes,
Reflection Learning, Discussion - in learning-cycle order): their sidebar
labels/grouping (via get_learning_path_submenu()) and their render
functions. Each method is its own dedicated full page
(pages/reading_materials.py, pages/practice.py, pages/notes.py,
pages/reflection_learning.py, pages/discussion.py)
rather than content switched inside Learning Path - Learning Path itself is
a separate landing page (pages/learning_path.py).

"Learning with Chatbot Assistance" used to be a menu entry here too - it's
now the floating Learning Assistant widget instead (see
components/chatbot_widget.py, rendered on every page from
pages/learner_profile.py), specifically so it can proactively surface a
nudge no matter what page the learner is on, not just when they happen to
open a dedicated chat menu.

Notes is the Cornell notebook (components/notebook.py). It replaced the
former Cue Questions and Key Points pages, which used to be nested under a
"Notes" group; entries can still share a "group" to be nested into one
expandable submenu entry (utils/theme.py::render_sidebar_nav), though none
does today.

Practice's Start button is enabled/disabled based on Test eligibility - see
utils/gating.py (components/practice.py enforces it; the menu entry itself
always stays visible/clickable).

Adding a new learning method later: add an entry to LEARNING_METHODS
(optionally with a "group" to nest it under a shared expandable submenu
entry), create its own pages/<name>.py (follow the existing pattern - see
any of the above), and add one elif branch to pages/learner_profile.py's
routing - no changes needed to the other methods or to the sidebar.
"""

from components.reading_materials import render_reading_materials
from components.practice import render_practice
from components.notebook import render_notebook
from components.reflection_learning import render_reflection_learning
from components.discussion import render_discussion


LEARNING_METHODS = {
    "reading_materials": {"label": "Reading Materials", "render": render_reading_materials},
    "practice": {"label": "Practice", "render": render_practice},
    # Cornell notebook - replaces the former Cue Questions / Key Points pages
    "notes": {"label": "Notes", "render": render_notebook},
    "reflection_learning": {"label": "Reflection Learning", "render": render_reflection_learning},
    "discussion": {"label": "Discussion", "render": render_discussion},
}

# Label shown for the sidebar group that nests entries sharing a "group" key
# (no entry uses a group today; Notes used to be one). See
# render_sidebar_nav in utils/theme.py for how groups render as an
# expandable/dropdown submenu.
GROUP_LABELS = {}


def get_learning_path_submenu() -> list:
    """
    Sidebar submenu items for Learning Path, derived from LEARNING_METHODS.

    Entries with no "group" become a plain {"key", "label"} nav item.
    Entries sharing a "group" are nested together into one
    {"label", "children": [...]} group item (rendered as an expandable
    submenu), placed at the position of the group's first member.
    """
    items = []
    group_items = {}  # group name -> its group item dict, already appended to items
    for key, method in LEARNING_METHODS.items():
        group = method.get("group")
        if not group:
            items.append({"key": key, "label": method["label"]})
            continue
        if group not in group_items:
            group_item = {"label": GROUP_LABELS.get(group, group.title()), "children": []}
            group_items[group] = group_item
            items.append(group_item)
        group_items[group]["children"].append({"key": key, "label": method["label"]})
    return items
