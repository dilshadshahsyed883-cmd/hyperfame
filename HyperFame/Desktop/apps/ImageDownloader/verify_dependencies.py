"""Verify dependencies and exercise the bundled GUI startup path."""
import sys
import traceback
from importlib.metadata import PackageNotFoundError, version


def report(message):
    stream = sys.__stdout__ or sys.stdout
    stream.write(message + "\n")
    stream.flush()


def main():
    report("[verify 1/7] Checking Python and GUI dependencies")

    from PyQt5 import QtCore
    from PyQt5.QtWidgets import QApplication
    from PIL import features
    import requests
    import selenium
    import chromedriver_autoinstaller
    import send2trash

    if not features.check("webp"):
        raise RuntimeError("Pillow WebP support is unavailable")

    for package in ("PyQt5", "PyQt5-Qt5", "PyQt5-sip"):
        try:
            report(f"[verify] {package}: {version(package)}")
        except PackageNotFoundError as exc:
            raise RuntimeError(f"Required package is missing: {package}") from exc
    report(f"[verify] Qt runtime: {QtCore.QT_VERSION_STR}")

    report("[verify 2/7] Creating QApplication")
    app = QApplication.instance() or QApplication([])

    report("[verify 3/7] Importing bundled MainWindow")
    from mainwindow import MainWindow

    report("[verify 4/7] Constructing MainWindow and bundled tabs")
    window = MainWindow()

    report("[verify 5/7] Showing MainWindow")
    window.show()
    app.processEvents()

    report("[verify 6/7] Closing smoke-test window")
    window.close()
    app.processEvents()
    del window

    report("[verify 7/7] GUI smoke test passed")
    report("All dependency and GUI startup checks passed.")


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        stream = sys.__stderr__ or sys.stderr
        stream.write(traceback.format_exc())
        stream.flush()
        raise
