"""Helpers for tests that assert on the browser UI.

The browser workspace is split into ``index.html``, ``styles.css`` and
``app.js``. Tests that check markup, styling and behaviour markers should look
at the combined source so a marker can move between files without a false
failure.
"""

from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "api" / "static"
UI_ASSETS = ("index.html", "styles.css", "app.js")


def ui_source() -> str:
    """Return the concatenated browser UI source for marker assertions."""
    return "\n".join(
        (STATIC / name).read_text(encoding="utf-8") for name in UI_ASSETS
    )
