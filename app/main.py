"""Desktop application entry point."""

import sys


def main(argv=None):
    from PySide6.QtWidgets import QApplication

    from app.ui.main_window import PenroseMainWindow

    application = QApplication(argv or sys.argv)
    window = PenroseMainWindow()
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
