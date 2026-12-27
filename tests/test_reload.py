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
    assert win.notice_action.text() == "查看变更"
    win.notice_action.click()
    assert "保留原位置" in win.notice_details.toPlainText()
    QTest.keyClick(win.notice_details, Qt.Key_Escape)
    assert win.notice_action.text() == "查看变更"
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
    assert "已更新 1 项" in win.notice_label.text() and "行" not in win.notice_label.text()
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


def test_update_follows_two_reordered_copies_and_keeps_failures_and_opt_in_duplicates(win, app):
    win.resize(360, 630)
    page = win.home
    old = dict(path="私人目录/年报.pdf", kind="pdf", count=2, bytes=80, mtime=17)
    stable = dict(old, path="私人目录/附录.pdf")
    fresh = dict(old, count=4, bytes=100)
    extra = dict(old, path="私人目录/参照.pdf")
    broken = dict(path="私人目录/缺页.pdf", error="文件为空，请重新下载。")
    page.loaded({"items": [old, stable, old.copy()]}, allow_duplicates=True)
    page.table.selectRow(1)
    page.target.setCurrentIndex(page.outputs.index("pdf"))
    page.loaded({"items": [fresh, stable.copy(), extra, broken]})
    page.move(0, 1)
    app.processEvents()
    assert [row["count"] for row in page.items] == [2, 2, 2, 2] and page.indices() == [0]
    assert win.width() == 360 and "变更1" in win.notice_label.text() and "跳过2" in win.notice_label.text()
    assert not win.dismiss.isActive() and win.notice_action.isVisible() and win.notice_extra.isVisible()
    win.notice_action.click()
    details = win.notice_details.toPlainText()
    assert "年报.pdf" in details and "2 处" in details and "私人目录" not in details
    assert "附录.pdf" in details and "重复" in details and "缺页.pdf" in details and "为空" in details
    win.notice_extra.click()
    assert page.items == [stable, fresh, fresh, extra]
    assert page.items[1] is not page.items[2] and page.indices() == [0]
    assert page.target.currentData() == "pdf" and win.notice_extra.text() == "仍然添加"
    assert win.notice_action.text() == "查看原因"
    win.notice_extra.click()
    assert page.items == [stable, fresh, fresh, extra, stable] and page.indices() == [0]
    assert "缺页.pdf" in win.notice_details.reasons and "重复" not in win.notice_details.reasons
    assert not win.notice_fn and not win.tasks.rows


def test_removing_the_row_before_confirming_does_not_recreate_it_or_change_its_neighbour(win):
    first = dict(path="甲.png", kind="png", bytes=10, mtime=1)
    second = dict(first, path="乙.png")
    page = win.home
    page.loaded({"items": [first, second]})
    page.loaded({"items": [dict(first, bytes=20)]})
    page.table.selectRow(0)
    page.remove()
    win.notice_extra.click()
    assert page.items == [second] and "已移出" in win.notice_label.text()
    page.restore.click()
    assert page.items == [first, second] and page.indices() == [0]


def test_changing_type_recomputes_destinations_and_undo_retires_the_success_notice(win):
    page = win.home
    image = dict(path="清单.pdf", kind="png", bytes=80, mtime=1)
    page.loaded({"items": [image]})
    page.target.setCurrentIndex(page.outputs.index("ico"))
    page.loaded({"items": [dict(image, kind="pdf", count=4, bytes=120)]})
    win.notice_extra.click()
    assert page.items[0]["kind"] == "pdf" and "ico" not in page.outputs
    assert "4 页" in page.file_desc.text() and "已更新" in win.notice_label.text()
    page.restore.click()
    assert page.items == [image] and page.target.currentData() == "ico"
    assert "已更新" not in win.notice_label.text()


def test_reimport_updates_the_preview_and_new_export_without_retargeting_an_older_job(
    win, app, tmp_path, monkeypatch,
):
    from openpyxl import load_workbook

    from test_ui import wait_for

    path = tmp_path / "领用.csv"
    path.write_bytes(b"code,total\n0103,12\n")
    win.home.loaded(read(path))
    win.goto(3)
    page = win.docs
    page.loaded(read(path))
    page.target.setCurrentIndex(page.outputs.index("xlsx"))
    page.folder.setText(str(tmp_path))
    page.name.setText("汇总")
    sample = page.sample
    page.sample_btn.click()

    def ready():
        return not sample.worker and not sample.delay.isActive()

    wait_for(app, ready)
    assert sample.table.item(1, 1).text() == "12"
    old = tmp_path / "汇总.xlsx"
    old.write_bytes(b"earlier export")
    updated = b"code,total\n0103,240\n"
    with monkeypatch.context() as paused:
        paused.setattr(win.tasks, "next", lambda: None)
        page.start.click()
        (first,) = win.tasks.rows
        replace_preserving_time(path, updated)
        win.import_paths([str(path)], "doc")
        wait_for(app, lambda: win.reader is None)
        assert sample.table.item(1, 1).text() == "12"
        win.notice_extra.click()
        wait_for(app, ready)
        assert sample.table.item(1, 1).text() == "240" and page.name.text() == "汇总"
        page.start.click()
        assert len(win.tasks.rows) == 2 and win.tasks.rows[0] is first
        newest = win.tasks.rows[1]
        assert first["job"]["sizes"] == [win.home.items[0]["bytes"]] != newest["job"]["sizes"]
        assert newest["job"]["sizes"] == [len(updated)] and page is win.stack.currentWidget()

    win.tasks.next()
    wait_for(app, lambda: newest["state"] in ("已完成", "失败"))
    assert first["state"] == "失败" and "已变更" in first["note"] and not first.get("paths")
    assert newest["state"] == "已完成" and newest["paths"] == [str(tmp_path / "汇总 (2).xlsx")]
    book = load_workbook(newest["paths"][0], read_only=True)
    try:
        assert list(book.active.values) == [("code", "total"), ("0103", "240")]
    finally:
        book.close()
    assert old.read_bytes() == b"earlier export" and path.read_bytes() == updated
    assert len(list(tmp_path.glob("*.xlsx"))) == 2
