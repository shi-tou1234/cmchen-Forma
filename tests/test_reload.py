"""Reimport in the conversion list is explicit and preserves the affected rows."""

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from forma import engine
from test_source_changes import replace_preserving_time
from test_ui import app as app, win as win


def read(*paths):
    return engine.execute(dict(target="probe", paths=paths), paths[0].parent)


@pytest.mark.parametrize("keyboard", [False, True])
def test_same_path_can_be_updated_in_place_or_left_unchanged(win, app, tmp_path, keyboard):
    path = tmp_path / "发货清单.csv"
    path.write_bytes(b"code,total\n001,12\n")
    page = win.home
    page.loaded(read(path))
    page.target.setCurrentIndex(page.outputs.index("xlsx"))
    page.csv_input.separator.setCurrentIndex(1)
    page.name.setText("本周出库")
    old = page.items[0]
    replace_preserving_time(path, b"code,total\n001,24\n")
    assert path.stat().st_size == old["bytes"]
    current = read(path)
    page.loaded(current)
    app.processEvents()
    assert "已变更" in win.notice_label.text() and win.notice_extra.text() == "更新列表"
    assert page.items == [old] and page.csv_input.options()
    win.notice_close.click()
    assert page.items == [old] and not win.notice_fn and page.csv_input.options()
    page.loaded(read(path))
    if keyboard:
        win.notice_extra.setFocus()
        QTest.keyClick(win.notice_extra, Qt.Key_Space)
    else:
        QTest.mouseClick(win.notice_extra, Qt.LeftButton)
    app.processEvents()
    assert len(page.items) == 1 and page.items[0]["file_id"] == current["items"][0]["file_id"]
    assert page.items[0] is not old and not page.csv_input.options()
    assert page.target.currentData() == "xlsx" and page.name.text() == "本周出库"
    assert page.restore.isVisible() and page.restore.text() == "撤销更新"
    assert not win.tasks.rows and not win.notice_fn
    assert page.isAncestorOf(app.focusWidget())
    QTest.keyClick(app.focusWidget(), Qt.Key_Z, Qt.ControlModifier)
    QTest.keyRelease(page, Qt.Key_Control)
    app.processEvents()
    assert page.items == [old] and page.restore.isHidden()
    assert Path(old["path"]).read_bytes() == b"code,total\n001,24\n"


def test_changed_protected_pdf_never_reuses_the_password_in_either_direction(win, tmp_path):
    from test_pdf_preview import sample
    from test_pdf_retry import manual

    path = sample(tmp_path, "old-access")
    other = manual(tmp_path, ["New"], password="new-access")
    page = win.home
    page.loaded(read(path))
    page.target.setCurrentIndex(page.outputs.index("pdf"))
    page.password.setText("old-access")
    replace_preserving_time(path, other.read_bytes())
    page.loaded(read(path))
    assert page.options_for_save()["pw"] == "old-access"
    win.notice_extra.click()
    assert page.password.isVisible() and not page.options_for_save()["pw"]
    page.password.setText("new-access")
    page.restore.click()
    assert page.password.isVisible() and not page.options_for_save()["pw"]
    assert not win.settings.value("history")


def test_updating_an_unselected_image_keeps_the_active_pdf_password_and_choices(win):
    page = win.home
    locked = dict(path="受保护.pdf", kind="pdf", bytes=40, mtime=1, locked=True)
    image = dict(path="其他.png", kind="png", bytes=40, mtime=1)
    page.loaded({"items": [locked, image]})
    page.table.selectRow(0)
    page.target.setCurrentIndex(page.outputs.index("pdf"))
    page.password.setText("retained")
    page.bookmarks.click()
    page.loaded({"items": [dict(image, bytes=45)]})
    win.notice_extra.click()
    assert page.indices() == [0] and page.items[1]["bytes"] == 45
    assert page.bookmarks.isChecked() and page.options_for_save()["pw"] == "retained"
    page.restore.click()
    assert page.items[1]["bytes"] == 40 and page.options_for_save()["pw"] == "retained"


def test_password_belongs_to_the_protected_sources_not_to_a_filename_or_output_format(win):
    page = win.home
    first = dict(path="甲.pdf", kind="pdf", bytes=40, mtime=1, locked=True)
    second = dict(first, path="乙.pdf")
    page.loaded({"items": [first, second]})
    page.table.selectRow(0)
    page.password.setText("first-only")
    page.target.setCurrentIndex(page.outputs.index("pdf"))
    assert page.options_for_save()["pw"] == "first-only"
    page.table.selectRow(1)
    assert not page.options_for_save()["pw"]
    page.table.clearSelection()
    page.password.setText("in-common")
    page.move(0, 1)
    assert page.options_for_save()["pw"] == "in-common"
    page.table.selectRow(0)
    assert not page.options_for_save()["pw"]
