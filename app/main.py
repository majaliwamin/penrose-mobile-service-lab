"""Desktop application entry point.

PySide6 remains an optional dependency. The browser UI and all headless
services work without it; only this desktop entry point requires the ``ui``
extra.
"""

import argparse
import sys

from app import __version__


def _pyside6_status():
    """Return an actionable capability report without importing Qt widgets."""
    try:
        from importlib.util import find_spec

        available = find_spec("PySide6") is not None
    except (ImportError, ValueError) as exc:  # pragma: no cover - broken installs
        return False, f"PySide6 detection failed: {type(exc).__name__}"
    if available:
        return True, "PySide6 is installed."
    return False, (
        "PySide6 is not installed. Install the optional desktop extra with "
        '`python -m pip install PySide6` or `python -m pip install -e ".[ui]"`. '
        "The browser UI is available without it."
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description="Launch the Penrose desktop workspace.")
    parser.add_argument("--version", action="store_true", help="Print the application version and exit.")
    parser.add_argument(
        "--check", action="store_true",
        help="Check desktop dependencies without opening a window, then exit.",
    )
    args = parser.parse_args(argv)

    if args.version:
        print(__version__)
        return 0

    available, message = _pyside6_status()
    if args.check:
        print(f"version: {__version__}")
        print(f"pyside6: {'available' if available else 'unavailable'}")
        print(message)
        return 0 if available else 3

    if not available:
        print(message, file=sys.stderr)
        return 3

    from PySide6.QtWidgets import QApplication

    from app.ui.main_window import PenroseMainWindow

    application = QApplication(argv or sys.argv)
    window = PenroseMainWindow()
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
