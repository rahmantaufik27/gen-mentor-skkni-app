"""
GAMASKILL brand mark - the geometric "G" monogram from logo/ (see
logo/GAMASKILL_Filosofi_Logo.html and assets/philosophy.html).

One source for every place the app draws the logo: the sidebar and admin
brand (utils/theme.py::render_brand), the login / register panels
(utils/auth_layout.py) and the onboarding side panel. The landing and
philosophy pages are standalone HTML and carry the same paths inline.

Colors are the logo's own: navy #0C1D2C, gold #FFC400, white. The G is
white on dark grounds and navy on light ones; the arrow and the mastery
pixel are always gold.
"""

NAVY = "#0C1D2C"
GOLD = "#FFC400"
WHITE = "#FFFFFF"

# Upper G (Competency), lower G (Knowledge), arrow (Advancement), pixel (Mastery).
_G_TOP = "M205 20 H78 L7 91 V130 H43 V106 L93 56 H205 Z"
_G_BOTTOM = "M7 166 V225 L78 296 H197 L267 226 V161 L249 143 H179 L143 179 H231 V211 L182 260 H93 L43 210 V166 Z"
_ARROW = "M205 20 H277 V92 H241 V81 L143 179 L117.5 153.5 L215 56 H205 Z"


def logo_mark(size: int = 36, on_dark: bool = True, title: str = "") -> str:
    """The monogram as inline SVG, `size` px tall (the mark is slightly narrower than tall)."""
    g = WHITE if on_dark else NAVY
    label = f'role="img" aria-label="{title}"' if title else 'aria-hidden="true"'
    return (
        f'<svg width="{round(size * 320 / 341)}" height="{size}" viewBox="0 -38 320 341" {label} '
        f'xmlns="http://www.w3.org/2000/svg">'
        f'<path fill="{g}" d="{_G_TOP}"/><path fill="{g}" d="{_G_BOTTOM}"/>'
        f'<path fill="{GOLD}" d="{_ARROW}"/><rect x="277" y="-31" width="36" height="36" fill="{GOLD}"/></svg>'
    )


def wordmark(on_dark: bool = True) -> str:
    """GAMA in white (or navy on light grounds) + SKILL in gold, as in the logo."""
    gama = WHITE if on_dark else NAVY
    return (f'<span style="color:{gama}">GAMA</span>'
            f'<span style="color:{GOLD}">SKILL</span>')
