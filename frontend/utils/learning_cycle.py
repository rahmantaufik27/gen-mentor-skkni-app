"""The "Learning cycle" strip shown at the top of the Learning Path pages:
1 Read -> 2 Practice -> 3 Notes -> 4 Reflect -> 5 Discuss (the menu order),
with the current page highlighted. Styled by .gm-nb-cycle in main.css."""

from html import escape

import streamlit as st

STEPS = (("reading_materials", "1 Read"), ("practice", "2 Practice"), ("notes", "3 Notes"),
         ("reflection_learning", "4 Reflect"), ("discussion", "5 Discuss"))


def render_learning_cycle(current: str):
    items = '<span class="arrow">→</span>'.join(
        f'<span class="step{" on" if key == current else ""}">{escape(label)}</span>' for key, label in STEPS)
    st.markdown(f'<div class="gm-nb-cycle"><span class="k">Learning cycle</span>{items}</div>', unsafe_allow_html=True)
