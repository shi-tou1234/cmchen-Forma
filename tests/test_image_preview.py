"""Preview image results from the task list without opening an external app."""

import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from test_pdf_preview import inspect_preview
from test_ui import app as app, win as win


def test_single_image_preview_fits_a_narrow_window_and_reports_original_pixels(win, app, tmp_path):
    src = tmp_path / ("很长的文件名" * 15 + ".png")
    Image.new("RGB", (1536, 2048), "teal").save(src)
    original = src.read_bytes()
    win.resize(360, 600)
    app.processEvents()

    def inspect(dialog):
        assert dialog.width() <= 360 and dialog.height() <= 600
        assert dialog.name.text() == src.name
        assert "1536 × 2048" in dialog.status.text() and "已缩小" in dialog.status.text()
        assert dialog.sheet.page.height() == 1000
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#008080"
        assert not dialog.scroll.horizontalScrollBar().maximum()
        assert not dialog.scroll.verticalScrollBar().maximum()
        QTest.keyClick(dialog, Qt.Key_Equal, Qt.ControlModifier)
        assert dialog.sheet.zoom > 1
        dialog.fit.click()
        assert dialog.sheet.zoom == 1
        assert dialog.folder.isEnabled()

    inspect_preview(win, src, inspect)
    assert src.read_bytes() == original


@pytest.mark.parametrize("ext,warning", [("gif", "仅预览首帧"), ("tif", "仅预览第一页")])
def test_image_preview_identifies_the_first_frame_of_a_stack(win, tmp_path, ext, warning):
    src = tmp_path / f"多张.{ext}"
    Image.new("RGB", (150, 120), "red").save(
        src, save_all=True, append_images=[Image.new("RGB", (150, 120), "blue")]
    )

    def inspect(dialog):
        assert warning in dialog.status.text() and "已缩小" not in dialog.status.text()
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#ff0000"

    inspect_preview(win, src, inspect)
