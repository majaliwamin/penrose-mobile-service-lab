"""Helpers for tests that assert on the browser UI.

The browser workspace is split into HTML, CSS and ES modules. Tests that check
markup, styling and behaviour markers inspect the combined source so a marker
can move between modules without a false failure.
"""

from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "api" / "static"
UI_ASSETS = ("index.html", "styles.css", "core.js", "dashboard.js", "connectivity.js", "quality.js", "security.js", "pilot.js", "diagnostics.js", "repair.js", "mirroring.js", "intelligence.js", "repository.js", "maintenance.js", "app.js")


def ui_source() -> str:
    """Return the concatenated browser UI source for marker assertions."""
    return "\n".join(
        (STATIC / name).read_text(encoding="utf-8") for name in UI_ASSETS
    )
