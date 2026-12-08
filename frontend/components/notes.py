"""
Save-to-Notes bookmark button.

render_save_button(...) is the reusable Save / Remove toggle on Reading
Materials cards, Practice questions and chatbot answers. A saved item lands
in the Notes Inbox (components/notebook.py), where the learner gives it a
cue to file it on a unit's Cornell sheet. Persistence goes through
utils/notes_api.py -> /api/notes/* (user_notes table).
"""

import streamlit as st

from utils.notebook_api import invalidate_inbox_count
from utils.notes_api import save_note, remove_note, get_saved_source_ids


def render_save_button(source_type, source_id, snapshot_text, title=None, source_ref=None, saved_ids=None, key=None,
                        use_container_width=True, icon_only=False, material_icon=False):
    """
    Reusable Save-to-Notes / Remove-from-Notes toggle for one piece of content.

    Args:
        source_type: SOURCE_MATERIAL | SOURCE_QUESTION | SOURCE_CHAT
        source_id:   stable id of the specific content (material url, question_id,
                     chat message id)
        snapshot_text: the selected/snapshot content stored with the note
        title:       optional short label for the note
        source_ref:  optional JSON-able dict used to open/return to the original
        saved_ids:   set of already-saved source_ids for this source_type (pass
                     from the caller's one-time get_saved_source_ids() so we don't
                     re-query per button); falls back to a lookup if omitted
        key:         unique Streamlit widget key
        use_container_width: stretch to fill its container (default) or shrink
                     to fit its label - pass False for a compact button (e.g.
                     side-by-side with another button in a card footer).
        icon_only:   show just 🔖/✅ instead of the "Save to Notes"/"Remove
                     from Notes" text - for tight spaces like the floating
                     chatbot widget (see components/chatbot_widget.py).
        material_icon: show an outlined / filled bookmark icon instead of
                     text (the Reading Materials card footer).
    """
    if not source_id or not snapshot_text:
        return
    if saved_ids is None:
        saved_ids = get_saved_source_ids(source_type)

    is_saved = source_id in saved_ids
    if material_icon:
        label = ":material/bookmark_added:" if is_saved else ":material/bookmark_border:"
    elif icon_only:
        label = "✅" if is_saved else "🔖"
    else:
        label = "Remove from Notes" if is_saved else "Save to Notes"

    if st.button(label, key=key, use_container_width=use_container_width, help="Remove from Notes" if is_saved else "Save to Notes"):
        if is_saved:
            result = remove_note(source_type=source_type, source_id=source_id)
            invalidate_inbox_count()
            if result.get("success"):
                st.toast("Removed from Notes")
            else:
                st.toast(f"Could not remove: {result.get('error', 'error')}", icon="⚠️")
        else:
            result = save_note(source_type, source_id, snapshot_text, title=title, source_ref=source_ref)
            invalidate_inbox_count()
            if result.get("success"):
                st.toast("Saved to your Notes Inbox. Give it a cue when you open Notes." if result.get("created") else "Already in your Notes")
            else:
                st.toast(f"Could not save: {result.get('error', 'error')}", icon="⚠️")
        st.rerun()
