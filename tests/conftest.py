"""Optional Qt tests without mapping dialogs onto the Windows desktop."""

import os

import pytest


def pytest_addoption(parser):
    parser.addoption("--offscreen", action="store_true", help="Use the Qt offscreen platform for GUI tests")


def pytest_configure(config):
    if not config.getoption("--offscreen"):
        return
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app and app.platformName() != "offscreen":
        raise pytest.UsageError("A desktop QApplication is already running. Start a new pytest process.")
    QApplication.setAttribute(Qt.AA_DontUseNativeDialogs)


@pytest.fixture(autouse=True)
def guard_desktop(request, monkeypatch):
    if request.config.getoption("--offscreen"):
        from PySide6.QtGui import QDesktopServices

        def blocked(*args, **kwargs):
            pytest.fail("Opening external applications is disabled during offscreen tests")

        monkeypatch.setattr(QDesktopServices, "openUrl", blocked)
        if hasattr(os, "startfile"):
            monkeypatch.setattr(os, "startfile", blocked)
