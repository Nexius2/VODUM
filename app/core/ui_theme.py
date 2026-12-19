"""Admin interface themes (Settings > General and setup wizard).

"classic" loads no extra stylesheet, so it is exactly the historical look.
Other themes add one file from static/css/themes/ that only redefines colours,
fonts and corner radius.
"""
from __future__ import annotations

DEFAULT_UI_THEME = "classic"
UI_THEMES: tuple[str, ...] = ("classic", "cinema", "control-room")


def normalize_ui_theme(value, fallback: str = DEFAULT_UI_THEME) -> str:
    theme = str(value or "").strip().lower()
    if theme in UI_THEMES:
        return theme
    return fallback if fallback in UI_THEMES else DEFAULT_UI_THEME


def ui_theme_stylesheet(theme) -> str | None:
    theme = normalize_ui_theme(theme)
    if theme == DEFAULT_UI_THEME:
        return None
    return f"css/themes/{theme}.css"
