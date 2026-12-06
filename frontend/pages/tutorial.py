"""
Public "Tutorial" page (/tutorial) - the learner walkthrough video.

Opened from the Tutorial menu of the landing and Philosophy pages. Like
pages/landing.py and pages/philosophy.py, the page itself is a standalone
HTML file (assets/tutorial.html) shown in an iframe that sizes itself to its
content. The video is the YouTube upload of the English learner walkthrough
(vid/GAMASKILL_Learner_Walkthrough_EN.mp4), embedded from youtube-nocookie.com,
with a chapter list that restarts the player at each step.
"""

import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="Tutorial - GAMASKILL", page_icon="assets/brand/favicon.png",
                   layout="wide", initial_sidebar_state="collapsed")

# Full-bleed, exactly as on the landing page.
st.markdown(
    """
    <style>
        [data-testid="collapsedControl"], [data-testid="stSidebar"], header[data-testid="stHeader"] { display: none !important; }
        .block-container, [data-testid="stMainBlockContainer"] { padding: 0 !important; max-width: 100% !important; }
        [data-testid="stAppViewContainer"], .stApp { background: #F6F6F3; }
        iframe { display: block; width: 100%; border: none; }
        [data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"] { gap: 0 !important; }
        [data-testid="stElementContainer"]:has(style) { display: none !important; }
    </style>
    """,
    unsafe_allow_html=True,
)

with open("assets/tutorial.html", "r", encoding="utf-8") as f:
    components.html(f.read(), height=1800, scrolling=False)
