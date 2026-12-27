"""A bounded sample of visible XLSX data, kept out of history."""

import json

import pytest
from openpyxl import Workbook
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView

from forma import engine, office
from forma.jobs import run
from test_sheets import sample
from test_ui import app as app, saved_files, wait_for, win as win


def preview(path, number=1):
    return dict(paths=[path], target="probe", options={"view": "sheet", "sheet": number})


def test_sheet_preview_is_explicit_and_uses_cached_data_only(tmp_path, monkeypatch):
    src = sample(tmp_path, hidden_first=True)
    original = src.read_bytes()
    probe = engine.execute(dict(paths=[src], target="probe", options={"cover": True}), tmp_path)
    assert "sample" not in probe["items"][0]
    monkeypatch.setattr(office, "render_pdf", lambda *_: pytest.fail("no desktop renderer for data"))
    item = engine.execute(preview(src, 2), tmp_path)["items"][0]
    grid = item["sample"]
    assert grid["title"] == "复核 明细" and grid["number"] == 2 and grid["count"] == 3
    assert grid["rows"] == [
        ["原始编号", "文本", "未缓存公式"], ["0009", "'  +标记", ""], ["", "'=文本", ""]
    ]
    assert "不导出" not in json.dumps(grid, ensure_ascii=False)
    assert "001" not in json.dumps(grid, ensure_ascii=False)
    assert not any(grid[k] for k in ("more_rows", "more_columns", "shortened"))
    empty = engine.execute(preview(src, 3), tmp_path)["items"][0]["sample"]
    assert empty["rows"] == []
    assert src.read_bytes() == original


@pytest.mark.parametrize("number", [0, 4, -1, True, "all"])
def test_invalid_preview_sheet_number_fails(tmp_path, number):
    with pytest.raises(ValueError, match="工作表"):
        engine.execute(preview(sample(tmp_path), number), tmp_path)


def test_large_worksheet_preview_limits_rows_columns_and_value_length(tmp_path):
    src = tmp_path / "wide.xlsx"
    book = Workbook(write_only=True)
    sheet = book.create_sheet()
    for i in range(104):
        sheet.append([f"id-{i}", "内容" * 150] + list(range(24)) + ["不可见的第27列"])
    book.save(src)
    data = run(preview(src))
    grid = data["items"][0]["sample"]
    assert len(grid["rows"]) == 100 and all(len(row) == 26 for row in grid["rows"])
    assert grid["rows"][-1][0] == "id-99" and grid["rows"][-1][-1] == "23"
    assert len(grid["rows"][0][1]) == 160 and grid["rows"][0][1].endswith("…")
    assert all(grid[k] for k in ("more_rows", "more_columns", "shortened"))
    assert "第27列" not in json.dumps(grid, ensure_ascii=False)
    assert data["previews"] == {}


def test_modified_source_or_non_workbook_cannot_be_sampled(tmp_path):
    src = sample(tmp_path)
    job = preview(src)
    with pytest.raises(ValueError, match="已变更"):
        engine.execute(dict(job, mtimes=[0]), tmp_path)
    other = tmp_path / "other.csv"
    other.write_text("a,b\n1,2", encoding="utf-8")
    with pytest.raises(ValueError, match="XLSX"):
        engine.execute(preview(other), tmp_path)


def select_csv(view, path):
    view.open([str(path)])
    view.folder.setText(str(path.parent))
    view.target.setCurrentIndex(view.outputs.index("csv"))


def test_inline_preview_is_opt_in_read_only_and_follows_selection(win, app, tmp_path):
    view = win.home
    src = sample(tmp_path, hidden_first=True)
    original = src.read_bytes()
    select_csv(view, src)
    display = view.sample
    grid = display.table
    assert view.sample_btn.isVisible() and display.isHidden() and display.worker is None
    view.sample_btn.click()
    wait_for(app, lambda: grid.rowCount() == 2)
    assert not view.cover.isVisible() and grid.isVisible()
    assert "登记" in display.caption.text() and grid.item(1, 0).text() == "001"
    assert grid.editTriggers() == QAbstractItemView.NoEditTriggers
    assert grid.horizontalHeaderItem(2).text() == "C" and grid.accessibleName()
    grid.setCurrentCell(0, 0)
    grid.setFocus()
    QTest.keyClick(grid, Qt.Key_Down)
    assert "A2" in display.value.text() and "001" in display.value.text()
    view.sheets.picker.setCurrentIndex(1)
    assert grid.rowCount() == 0 and not display.value.text()
    wait_for(app, lambda: grid.rowCount() == 3)
    assert grid.item(1, 0).text() == "0009" and "复核 明细" in display.caption.text()
    view.sheets.picker.setCurrentIndex(2)
    wait_for(app, lambda: "空白" in display.status.text())
    assert not grid.rowCount() and not grid.isVisible()
    view.sample_btn.click()
    assert display.isHidden() and view.cover.isVisible()
    assert not display.caption.text() and src.read_bytes() == original


def test_browsing_all_tabs_in_a_narrow_window_does_not_change_csv_export(win, app, tmp_path):
    win.resize(360, 600)
    win.goto(3)
    view = win.docs
    src = sample(tmp_path)
    select_csv(view, src)
    view.sheets.picker.setCurrentIndex(view.sheets.picker.findData("all"))
    view.work.select(0)
    view.sample_btn.click()
    display = view.sample
    assert display.tabs.isVisible() and display.tabs.count() == 3
    display.tabs.setCurrentIndex(2)
    display.tabs.setCurrentIndex(1)
    wait_for(app, lambda: display.table.rowCount() == 3)
    assert "0009" == display.table.item(1, 0).text()
    assert win.width() == 360 and display.table.width() <= view.size().width()
    assert view.sheets.options() == {"csv_sheets": "all"} and "3 份 CSV" in view.review.text()
    view.work.select(1)
    assert len(saved_files(win, app, view.start)) == 3
    view.clear()
    assert display.tabs.count() == 0 and display.table.rowCount() == 0 and not view.sample_btn.isChecked()
    assert "0009" not in win.settings.value("history", "")


def test_replaced_source_and_close_clear_the_inline_sample(win, app, tmp_path):
    view = win.home
    src = sample(tmp_path)
    select_csv(view, src)
    display = view.sample
    view.sample_btn.click()
    wait_for(app, lambda: display.table.rowCount() == 2)
    src.write_bytes(b"changed")
    view.sheets.picker.setCurrentIndex(1)
    wait_for(app, lambda: "已变更" in display.status.text())
    assert display.table.rowCount() == 0 and not display.value.text()
    assert win.close()
    assert display.worker is None and not display.delay.isActive()


def test_view_cancels_a_pending_read_when_the_workbook_leaves_the_card(win, app, tmp_path):
    src = sample(tmp_path)
    view = win.home
    select_csv(view, src)
    display = view.sample
    view.sample_btn.click()
    wait_for(app, lambda: display.worker is not None)
    first = display.worker
    view.clear()
    assert first.stop.is_set() and not display.delay.isActive()
    wait_for(app, lambda: display.worker is None)
    assert display.source is None and display.table.rowCount() == 0
    select_csv(view, src)
    view.sample_btn.click()
    wait_for(app, lambda: display.worker is not None)
    second = display.worker
    assert win.close() and not second.isRunning() and second.stop.is_set()
    assert display.worker is None and display.source is None
