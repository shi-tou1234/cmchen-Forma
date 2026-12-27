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


def test_preview_uses_detected_workbook_format_even_when_extension_differs(tmp_path):
    source = sample(tmp_path).rename(tmp_path / "归档.dat")
    grid = engine.execute(preview(source), tmp_path)["items"][0]["sample"]
    assert grid["rows"][1][0] == "001"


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
    assert not display.status.isVisible() and "缓存" in view.sample_btn.toolTip()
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
    assert display.status.isVisible()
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
    assert display.table.viewport().height() >= 3 * display.table.rowHeight(0)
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


def test_late_worker_only_restarts_the_last_selected_sheet(win, app, tmp_path, monkeypatch):
    from threading import Event

    from forma.widgets import Worker

    view = win.home
    select_csv(view, sample(tmp_path))
    display = view.sample
    release = Event()
    calls = []
    run_worker = Worker.run

    def delayed(worker):
        calls.append(worker.job["options"]["sheet"])
        if len(calls) == 1:
            release.wait(10)
            worker.error = "过期的错误"
        else:
            run_worker(worker)

    monkeypatch.setattr(Worker, "run", delayed)
    view.sample_btn.click()
    try:
        wait_for(app, lambda: calls == [1])
        view.sheets.picker.setCurrentIndex(2)
        view.sheets.picker.setCurrentIndex(1)
        wait_for(app, lambda: not display.delay.isActive())
        assert display.worker.stop.is_set() and calls == [1]
    finally:
        release.set()
    wait_for(app, lambda: display.table.rowCount() == 3)
    assert calls == [1, 2] and display.table.item(1, 0).text() == "0009"
    assert not display.status.text() and display.worker is None
    view.sheets.picker.setCurrentIndex(0)
    view.sample_btn.click()
    assert not display.delay.isActive() and display.pending_read is None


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


def test_compact_grid_handles_multi_line_values_and_reports_bounded_data(win, app, tmp_path):
    src = tmp_path / "wide.xlsx"
    book = Workbook()
    book.active.append(["<b>按字面显示</b>\n第二行", "内容" * 160] + list(range(26)))
    for i in range(101):
        book.active.append([i])
    book.save(src)
    win.set_motion(True)
    win.dark.setCurrentIndex(1)
    win.resize(360, 600)
    view = win.home
    select_csv(view, src)
    view.work.select(0)
    view.sample_btn.click()
    display = view.sample
    grid = display.table
    wait_for(app, lambda: grid.rowCount() == 100)
    assert grid.columnCount() == 26 and grid.horizontalHeaderItem(25).text() == "Z"
    assert "第二行" in display.value.text() and "\n" not in display.value.text()
    assert "<b>" not in display.value.toolTip() and "&lt;b&gt;" in display.value.toolTip()
    assert all(s in display.status.text() for s in ("100 行", "A 至 Z", "160 字符"))
    assert grid.viewport().height() >= 3 * grid.rowHeight(0)
    assert not view.file_desc.isVisible()
    view.sample_btn.click()
    assert view.file_desc.isVisible() and view.cover.isVisible()


def test_short_six_column_table_fits_without_panning_past_its_id_column(win, app, tmp_path):
    src = tmp_path / "tracking.xlsx"
    book = Workbook()
    book.active.append(["材料编号", "类别", "提交日期", "份数", "状态", "备注"])
    for i in range(18):
        book.active.append([f"03-{i:03}", "接收单", "2026-12-06", 3, "已归档", "核对, 并随附清单"])
    book.save(src)
    win.resize(1160, 760)
    view = win.home
    select_csv(view, src)
    view.sample_btn.click()
    grid = view.sample.table
    wait_for(app, lambda: grid.rowCount() == 19)
    grid.setCurrentCell(5, 5)
    app.processEvents()
    assert grid.horizontalScrollBar().maximum() == 0 and grid.columnViewportPosition(0) == 0
