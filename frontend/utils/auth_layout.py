"""Shared pieces of the split-layout auth pages (pages/login.py, pages/register.py).

The CSS lives in assets/css/main.css under "Login page"; every rule there is
scoped by :has(.gm-login-brand), so any page that renders brand_panel() gets
the full layout.
"""

from html import escape

import streamlit as st

from utils.brand import logo_mark, wordmark

LOGO_SVG = logo_mark(40)
LOGO_SVG_LIGHT = logo_mark(40, on_dark=False)

_ALERT_ICONS = {
    "error": '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M12 7v6M12 16.5v.5"/></svg>',
    "warn": '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m4 7 8 6 8-6"/></svg>',
    "ok": '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="m5 12 4.5 4.5L19 7"/></svg>',
}


def hide_app_chrome():
    """Auth pages don't use the app shell: no sidebar, no Streamlit header."""
    st.markdown(
        """
        <style>
            [data-testid="collapsedControl"], [data-testid="baseButton-header-close"],
            ul[data-testid="stSidebarNavigation"], section[data-testid="stSidebar"],
            header[data-testid="stHeader"] { display: none !important; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def brand_panel(headline_html: str, lead: str = ""):
    """Navy left panel. headline_html may contain one <em> for the gold phrase.

    Below the pitch: the animated logo (static/brand/logo_loop.gif, a copy of
    logo/logo_loop.gif served by Streamlit static serving), cropped in CSS to
    the area the animation actually uses."""
    lead_html = f'<div class="gm-lb-p">{escape(lead)}</div>' if lead else ""
    st.markdown(
        f"""<div class="gm-login-brand">
<div class="gm-lb-brand"><div class="gm-lb-logo">{LOGO_SVG}</div><div><div class="gm-lb-name">{wordmark()}</div><div class="gm-lb-tag">Gateway for Adaptive Mastery and Advancement of Skills</div></div></div>
<div class="gm-lb-pitch"><div class="gm-lb-h2">{headline_html}</div>{lead_html}</div>
<div class="gm-lb-anim" role="img" aria-label="Animated GAMASKILL logo"><img src="/app/static/brand/logo_loop.gif" alt=""></div>
<div class="gm-lb-foot">&copy; DTETI UGM 2026</div>
</div>""",
        unsafe_allow_html=True,
    )


def form_top():
    """Small logo (shown only on narrow screens) and the "Back to home" link."""
    st.markdown(f'<div class="gm-login-mobile-brand"><div class="gm-lb-logo">{LOGO_SVG_LIGHT}</div>'
                f'<div class="gm-lb-name dark">{wordmark(on_dark=False)}</div></div>', unsafe_allow_html=True)
    st.markdown('<a class="gm-login-back" href="/landing" target="_self">← Back to home</a>', unsafe_allow_html=True)


def form_bottom():
    st.markdown('<div class="gm-login-admin">Administrator? '
                '<a href="/admin_login" target="_self">Sign in to the admin console</a></div>',
                unsafe_allow_html=True)


def heading(title: str, subtitle: str):
    st.markdown(f'<div class="gm-login-h1">{escape(title)}</div><div class="gm-login-sub">{escape(subtitle)}</div>',
                unsafe_allow_html=True)


def alert(kind: str, html_body: str):
    """kind: error | warn | ok. html_body is trusted HTML; escape user text first."""
    st.markdown(f'<div class="gm-login-alert {kind}">{_ALERT_ICONS[kind]}<div>{html_body}</div></div>',
                unsafe_allow_html=True)
