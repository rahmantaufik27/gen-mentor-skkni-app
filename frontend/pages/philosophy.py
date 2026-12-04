"""
Public "Philosophy" page (/philosophy) - what the GAMASKILL logo means.

Opened from the landing page's top menu. Like pages/landing.py, the page
itself is a standalone HTML file (assets/philosophy.html) shown in an
iframe that sizes itself to its content; it carries the same top menu as
the landing page plus a "Back to home" button. The source text is
logo/GAMASKILL_Filosofi_Logo.html.
"""

import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="Logo Philosophy - GAMASKILL", page_icon="assets/brand/favicon.png",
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

with open("assets/philosophy.html", "r", encoding="utf-8") as f:
    components.html(f.read(), height=6000, scrolling=False)
