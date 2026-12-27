"""Preview the CSV on disk, including quoting and formula guards left by the exporter."""

import csv
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView, QInputDialog

from forma.engine import execute
from forma.jobs import run
from test_pdf_preview import inspect_preview
from test_sheet_preview import select_csv
from test_sheets import sample
from test_ui import app as app, saved_files, wait_for, win as win


def preview_csv(path, **options):
    return dict(paths=[path], target="probe", options=dict(view="preview", csv_only=True, **options))


@pytest.mark.parametrize("encoding,delimiter", [("utf-8-sig", ","), ("utf-16", "\t"), ("gb18030", ";")])
def test_csv_sample_preserves_quotes_multiline_spaces_and_numbers(tmp_path, encoding, delimiter):
    src = tmp_path / "编号.CSV"
    rows = [
        ["编号", "说明", "原文"],
        ["0009", '带"引号",分号;\n换行', "'=1+1"],
        ["0010", "  两个空格", "<b>中文</b>"],
    ]
    with src.open("w", encoding=encoding, newline="") as f:
        csv.writer(f, delimiter=delimiter).writerows(rows)
    original = src.read_bytes()
    assert "sample" not in execute(dict(paths=[src], target="probe"), tmp_path)["items"][0]
    item = execute(preview_csv(src), tmp_path)["items"][0]
    assert item["sample"]["rows"] == rows
    assert item["delimiter"] == delimiter
    assert item["text"] == original.decode(encoding) and not item["more_text"]
    assert src.read_bytes() == original


@pytest.mark.parametrize("suffix", [".pdf", ".csv", ".txt", ".md"])
def test_imported_workbook_preview_uses_detected_type(win, tmp_path, monkeypatch, suffix):
    from forma import widgets

    src = sample(tmp_path).rename(tmp_path / ("月报" + suffix))
    win.home.open([str(src)])
    assert win.home.items[0]["kind"] == "xlsx"
    calls = []
    monkeypatch.setattr(widgets, "preview_csv", lambda *_: pytest.fail("expected document preview"))
    monkeypatch.setattr(widgets, "preview_text", lambda *_: pytest.fail("expected document preview"))
    monkeypatch.setattr(widgets, "probe", lambda parent, paths, mode, **opts: calls.append((paths, opts["pdf_only"])))
    win.home.inspect(0)
    assert calls == [([str(src)], False)]


def test_csv_header_can_start_with_a_bitmap_prefix(tmp_path):
    path = tmp_path / "体测.csv"
    path.write_bytes(b"BMI,value\r\n01,20\r\n")
    assert execute(preview_csv(path), tmp_path)["items"][0]["sample"]["rows"] == [["BMI", "value"], ["01", "20"]]
    path.write_bytes(b"BM\x46\x00\x00\x00" + b"\x00" * 64)
    with pytest.raises(ValueError):
        execute(preview_csv(path), tmp_path)


def test_csv_result_bounds_rows_columns_values_and_raw_text(tmp_path):
    src = tmp_path / "材料.csv"
    with src.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([str(i), "登记" * 160, *range(25)] for i in range(150))
    result = run(preview_csv(src))
    item = result["items"][0]
    grid = item["sample"]
    assert grid["more_rows"] and grid["more_columns"] and grid["shortened"]
    assert len(grid["rows"]) == 100 and all(len(row) == 26 for row in grid["rows"])
    assert grid["rows"][-1][0] == "99" and grid["rows"][-1][-1] == "23"
    assert len(grid["rows"][0][1]) == 160 and grid["rows"][0][1].endswith("…")
    assert len(item["text"]) == 30_000 and item["more_text"] and result["previews"] == {}


def test_csv_preview_handles_empty_sheets_and_explicit_separator(tmp_path):
    src = tmp_path / "空白附表.csv"
    src.write_bytes(b"\xef\xbb\xbf\r\n")
    assert execute(preview_csv(src), tmp_path)["items"][0]["sample"]["rows"] == [[]]
    src.write_text("id;value\n0009;1,23\n", encoding="utf-8")
    assert execute(preview_csv(src), tmp_path)["items"][0]["sample"]["rows"][1] == ["0009", "1,23"]
    item = execute(preview_csv(src, delimiter=","), tmp_path)["items"][0]
    assert item["sample"]["rows"][1] == ["0009;1", "23"]
    with pytest.raises(ValueError, match="分隔符"):
        execute(preview_csv(src, delimiter="|"), tmp_path)


def test_bad_quotes_keep_original_text_instead_of_showing_merged_rows(tmp_path):
    src = tmp_path / "未闭合.csv"
    src.write_text('id,value\n1,"a\n2,b\n', encoding="utf-8", newline="")
    item = execute(preview_csv(src), tmp_path)["items"][0]
    assert "sample" not in item and item["text"].endswith("2,b\n")
    assert "原文" in item["sample_error"]


@pytest.mark.parametrize(
    "delimiter,rows",
    [
        (";", [["编码", "标题", "备注"], ["a", "a", "换行\n和文字"], ["项目\t", "2020", "三天"]]),
        ("\t", [["编码", "甲", "乙", "丙"], ["三天", "2020", " 001", "项目\t"], ["1,25", "1,25", "", "无"]]),
        (";", [["编号", "项目"], ["001", "上,中,下"], ["002", "两行\n三列\t\t"]]),
        (",", [["编号", "内容"], ["001", '含"引号"\n和;标记'], ["002", "一行\n二行\n三行"]]),
    ],
)
def test_separator_detection_checks_record_widths_instead_of_physical_lines(tmp_path, delimiter, rows):
    path = tmp_path / "现场采集.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        csv.writer(stream, delimiter=delimiter).writerows(rows)
    item = execute(preview_csv(path), tmp_path)["items"][0]
    assert item["delimiter"] == delimiter and item["sample"]["rows"] == rows


def test_csv_preview_refuses_missing_replaced_or_modified_files(tmp_path):
    src = tmp_path / "移动.csv"
    job = preview_csv(src)
    with pytest.raises(ValueError, match="已移动或不存在"):
        execute(job, tmp_path)
    src.write_bytes(b"%PDF-1.7\n")
    with pytest.raises(ValueError, match="不是 CSV"):
        execute(job, tmp_path)
    src.write_bytes(b"007,yes\n")
    with pytest.raises(ValueError, match="已变更"):
        execute(dict(job, mtimes=[0]), tmp_path)


@pytest.mark.parametrize("swap", [False, True])
def test_csv_replaced_during_read_discards_old_cells_even_with_same_mtime(tmp_path, monkeypatch, swap):
    import os

    from forma import sheets

    src = tmp_path / "样本.csv"
    src.write_bytes(b"item,id\nA,1")
    previous = src.stat().st_mtime_ns
    read = sheets.read_csv_result

    def replace(path, delimiter):
        item = read(path, delimiter)
        new = path.with_name("替换.csv") if swap else path
        new.write_bytes(b"item,id\nB,2" if swap else b"item,id\nB,22")
        os.utime(new, ns=(previous, previous))
        if swap:
            new.replace(path)
        return item

    monkeypatch.setattr(sheets, "read_csv_result", replace)
    with pytest.raises(ValueError, match="已变更"):
        execute(preview_csv(src), tmp_path)


@pytest.mark.parametrize("heading", ["# 编号", "<p>编号</p>", "图形 <svg>"])
def test_markup_in_csv_cells_is_only_text_in_result_preview(tmp_path, heading):
    path = tmp_path / "题目.csv"
    path.write_text(f"{heading},答案\n0001,=1+1\n", encoding="utf-8-sig")
    data = execute(preview_csv(path), tmp_path)["items"][0]
    assert data["kind"] == "csv"
    assert data["sample"]["rows"] == [[heading, "答案"], ["0001", "=1+1"]]


def test_large_csv_result_only_reads_a_bounded_prefix_without_relaxing_the_import_limit(tmp_path, monkeypatch):
    src = tmp_path / "完整月报.csv"
    block = ("0009,测量值\r\n" * 4096).encode()
    with src.open("wb") as stream:
        stream.write("编号,内容\r\n".encode("utf-8-sig"))
        for _ in range(300):
            stream.write(block)
    assert src.stat().st_size > 16 * 1024**2
    with pytest.raises(ValueError, match="16 MiB"):
        execute(dict(paths=[src], target="probe", options=dict(view="preview")), tmp_path)
    real_open = Path.open
    requested = []

    def track(path, *args, **kwargs):
        stream = real_open(path, *args, **kwargs)
        if path == src:
            read = stream.read

            def limited(n=-1):
                assert n > 0
                requested.append(n)
                return read(n)

            stream.read = limited
        return stream

    monkeypatch.setattr(Path, "open", track)
    item = execute(preview_csv(src), tmp_path)["items"][0]
    grid = item["sample"]
    assert requested and sum(requested) <= 1024**2 + 8193
    assert len(grid["rows"]) == 100 and grid["more_rows"] and item["more_text"]
    assert grid["rows"][-1] == ["0009", "测量值"] and len(item["text"]) == 30_000


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "gb18030"])
def test_cutoff_in_a_wide_row_does_not_show_a_partial_record(tmp_path, encoding):
    src = tmp_path / "长文本.csv"
    row = "0002," + "中" * 40_001 + "\n"
    src.write_bytes(("编号,内容\n" + row * 20).encode(encoding))
    item = execute(preview_csv(src), tmp_path)["items"][0]
    grid = item["sample"]
    assert grid["partial"] and not grid["more_rows"] and grid["shortened"]
    assert 1 < len(grid["rows"]) < 21 and grid["rows"][0] == ["编号", "内容"]
    assert all(r[1] == "中" * 159 + "…" for r in grid["rows"][1:])
    count = len(grid["rows"]) - 1
    assert len(("编号,内容\n" + row * count).encode(encoding)) <= 1024**2
    assert len(("编号,内容\n" + row * (count + 1)).encode(encoding)) > 1024**2


@pytest.mark.parametrize("data", [b"first,second\n00\x00,1", b"first,second\n00\x07,1", b"no columns"])
def test_csv_preview_still_rejects_binary_or_unseparated_input(tmp_path, data):
    src = tmp_path / "伪装.csv"
    src.write_bytes(data)
    with pytest.raises(ValueError):
        execute(preview_csv(src), tmp_path)


@pytest.fixture(autouse=True)
def no_file_picker(monkeypatch):
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: ("", False))


def test_csv_result_switches_between_raw_and_sample_in_a_compact_window(win, app, tmp_path):
    path = tmp_path / ("材料归档台账" * 12 + ".csv")
    path.write_bytes(("编号;内容\n0009;<b>按字面显示</b>\n" + "0033;核对\n" * 5000).encode())
    original = path.read_bytes()
    win.set_motion(True)
    win.dark.setCurrentIndex(1)
    win.resize(360, 600)
    app.processEvents()

    def inspect(dialog):
        grid = dialog.grid
        table = grid.table
        wait_for(app, lambda: table.rowCount() == 100)
        assert dialog.width() <= 360 and dialog.height() <= 600
        assert table.isVisible() and table.viewport().height() >= 3 * table.rowHeight(0)
        assert table.editTriggers() == QAbstractItemView.NoEditTriggers
        assert "100 行" in grid.status.text() and "分号" in dialog.separator.currentText()
        table.setCurrentCell(1, 1)
        assert "B2" in grid.value.text() and "&lt;b&gt;" in grid.value.toolTip()
        dialog.toggle.click()
        assert not grid.isVisible() and dialog.raw.isReadOnly() and dialog.raw.isVisible()
        assert dialog.raw.toPlainText().startswith("编号;内容\n0009;<b>")
        assert "3 万" in dialog.status.text()
        dialog.toggle.click()
        assert table.currentRow() == 1
        dialog.separator.setCurrentIndex(dialog.separator.findData(","))
        assert table.rowCount() == 0 and not dialog.raw.toPlainText()
        wait_for(app, lambda: table.columnCount() == 1)
        assert table.item(1, 0).text() == "0009;<b>按字面显示</b>"

    inspect_preview(win, path, inspect)
    assert path.read_bytes() == original


def test_exported_sheet_series_can_be_checked_in_one_read_only_dialog(win, app, tmp_path):
    src = sample(tmp_path, hidden_first=True)
    view = win.home
    select_csv(view, src)
    view.sheets.picker.setCurrentIndex(view.sheets.picker.findData("all"))
    paths = saved_files(win, app, view.start)
    win.goto(4)
    win.tasks.table.selectRow(0)

    def inspect(dialog):
        table = dialog.grid.table
        wait_for(app, lambda: table.rowCount() == 2)
        assert dialog.files.count() == 3 and paths[0].name in dialog.files.currentText()
        assert not dialog.previous.isEnabled() and dialog.next.isEnabled()
        assert "2 行" in dialog.grid.status.text() and "3 列" in dialog.grid.status.text()
        assert table.item(1, 1).text() == '带"引号",逗号\n和换行'
        table.setFocus()
        QTest.keyClick(table, Qt.Key_PageDown, Qt.ControlModifier)
        assert not table.rowCount() and not dialog.grid.value.text()
        wait_for(app, lambda: table.rowCount() == 3)
        assert dialog.position.value() == 2 and table.item(1, 0).text() == "0009"
        assert table.item(2, 1).text() == "'=文本"
        dialog.next.click()
        wait_for(app, lambda: "空白" in dialog.grid.status.text())
        assert not table.rowCount() and not dialog.next.isEnabled()
        QTest.keyClick(dialog, Qt.Key_G, Qt.ControlModifier)
        QTest.keyClicks(dialog.position, "1")
        QTest.keyClick(dialog.position, Qt.Key_Return)
        wait_for(app, lambda: table.rowCount() == 2)
        assert paths[0].name in dialog.windowTitle()

    inspect_preview(win, paths[0], inspect, from_history=True)
    assert "0009" not in win.settings.value("history", "")


def test_csv_series_recovers_missing_and_changed_files_without_stale_contents(win, app, tmp_path):
    paths = [tmp_path / f"核对-{i}.csv" for i in range(3)]
    paths[1].write_bytes(b"a,b\n01,original\n")
    paths[2].write_bytes(b'a,b\n02,"broken\n03,x\n')
    win.goto(4)
    win.tasks.add(dict(title="核对", state="已完成", before=100, note="", paths=list(map(str, paths))))
    win.tasks.table.selectRow(0)

    def inspect(dialog):
        dialog.resize(360, 548)
        table = dialog.grid.table
        wait_for(app, dialog.retry.isVisible)
        assert "已移动" in dialog.status.text() and not dialog.toggle.isEnabled()
        assert not dialog.separator.isVisible() and not dialog.toggle.isVisible()
        assert dialog.previous.mapTo(dialog, dialog.previous.rect().topLeft()).y() <= 72
        assert dialog.retry.mapTo(dialog, dialog.retry.rect().topLeft()).y() < dialog.height() * 0.8
        dialog.files.setCurrentIndex(1)
        wait_for(app, lambda: table.rowCount() == 2)
        assert table.item(1, 1).text() == "original"
        paths[1].write_bytes(b"a,b\n0001,replacement\n")
        dialog.next.click()
        assert not table.rowCount() and not dialog.raw.toPlainText()
        wait_for(app, dialog.raw.isVisible)
        assert "broken" in dialog.raw.toPlainText() and "原文" in dialog.status.text()
        assert not dialog.grid.isVisible() and not dialog.toggle.isEnabled()
        assert dialog.separator.isVisible() and not dialog.toggle.isVisible()
        dialog.previous.click()
        wait_for(app, dialog.retry.isVisible)
        assert "已变更" in dialog.status.text() and not dialog.raw.toPlainText()
        assert not table.rowCount() and not dialog.grid.value.toolTip()
        QTest.keyClick(dialog, Qt.Key_F5)
        wait_for(app, lambda: table.rowCount() == 2)
        assert table.item(1, 1).text() == "replacement" and not dialog.retry.isVisible()
        paths[0].write_bytes(b"%PDF-1.7\n")
        dialog.previous.click()
        wait_for(app, dialog.retry.isVisible)
        assert "不是 CSV" in dialog.status.text()
        dialog.next.click()
        wait_for(app, lambda: dialog.worker is not None)
        worker = dialog.worker
        dialog.files.setCurrentIndex(0)
        dialog.files.setCurrentIndex(2)
        assert worker.stop.is_set()
        wait_for(app, lambda: dialog.raw.isVisible() and "broken" in dialog.raw.toPlainText())
        dialog.previous.click()
        wait_for(app, lambda: dialog.worker is not None)
        worker = dialog.worker
        dialog.reject()
        assert not dialog.delay.isActive() and dialog.worker is None and not worker.isRunning()

    inspect_preview(win, paths[0], inspect, from_history=True)


def test_empty_first_hundred_records_do_not_hide_that_more_data_exists(win, app, tmp_path):
    path = tmp_path / "有内容.csv"
    path.write_bytes(b"\r\n" * 100 + b"id,value\r\n01,2\r\n")

    def inspect(dialog):
        wait_for(app, dialog.grid.isVisible)
        assert "100 行" in dialog.grid.status.text() and "后续" in dialog.grid.status.text()
        dialog.toggle.click()
        assert "01,2" in dialog.raw.toPlainText()

    inspect_preview(win, path, inspect)
