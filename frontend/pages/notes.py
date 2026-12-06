"""
Notes page (Learning Path -> Notes): the Cornell notebook.

Route Protection: requires authentication. Renders
components/notebook.py::render_notebook() - one Cornell sheet per unit, the
Inbox of saved bookmarks, self-test and AI explanations. Replaces the former
Cue Questions and Key Points pages (their saved items now arrive in the
Inbox; old free notes were moved there by migration 020).
"""

import streamlit as st
from utils.auth_guard import require_authentication
from components.learning_path import LEARNING_METHODS

require_authentication()

with st.container(border=True):
    LEARNING_METHODS["notes"]["render"]()
