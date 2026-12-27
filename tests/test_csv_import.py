"""Match CSV interpretation in the preview and the saved workbook."""

import csv
import zipfile
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from forma import core, office
from forma.engine import execute
from forma.jobs import run
from test_ui import app as app, saved_files, wait_for, win as win


def csv_file(root, rows, delimiter=";", encoding="utf-8-sig", name="数据"):
    source = root / (name + ".csv")
    with source.open("w", encoding=encoding, newline="") as stream:
        csv.writer(stream, delimiter=delimiter).writerows(rows)
    return source


def job(src, **options):
    return dict(paths=[src], target="xlsx", folder=str(src.parent), name="导入", options=options)


def values(path):
    book = load_workbook(path, read_only=True)
    try:
        return [["" if v is None else v for v in row] for row in book.active.values]
    finally:
        book.close()


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(core, "office", lambda: None)
    monkeypatch.setattr(office, "office", lambda: None)
    monkeypatch.setattr(core, "registered", lambda *args: False)
    monkeypatch.setattr(office, "run_lo", lambda *args: pytest.fail("unexpected layout engine"))


@pytest.mark.parametrize(
    "delimiter,encoding,rows",
    [
        (";", "utf-8-sig", [["编码", "标题", "备注"], ["0009", "a", "换行\n和文字"], ["项目\t", "2020", "三天"]]),
        ("\t", "utf-16", [["编码", "甲", "乙", "丙"], ["三天", "2020", " 001", "项目\t"], ["1,25", "1,25", "", "无"]]),
        (",", "gb18030", [["编号", " 名称"], ["001", "  缩进"], ["002", "  空格"]]),
        (",", "utf-8", [["编号", "说明"], ["01", '含"双引号"的内容,以及\n下一行']]),
    ],
)
def test_text_import_uses_same_record_boundaries_as_preview(tmp_path, offline, delimiter, encoding, rows):
    src = csv_file(tmp_path, rows, delimiter, encoding)
    original = src.read_bytes()
    probe = dict(paths=[src], target="probe", options=dict(view="preview", csv_only=True))
    item = execute(probe, tmp_path)["items"][0]
    result = execute(job(src), tmp_path)
    assert values(tmp_path / result["files"][0][0]) == item["sample"]["rows"] == rows
    assert src.read_bytes() == original


@pytest.mark.parametrize("heading", ["# 编号", "图形 <svg>", "<p>编号</p>"])
def test_csv_header_and_cell_markup_do_not_change_the_import_route(tmp_path, offline, heading):
    rows = [[heading, "类别"], ["0001", "# 其它文字"]]
    src = csv_file(tmp_path, rows, ",")
    assert core.detect(src) == "csv"
    result = execute(job(src), tmp_path)
    assert values(tmp_path / result["files"][0][0]) == rows


def test_leading_bm_code_is_text_but_a_renamed_bitmap_is_still_a_bitmap(tmp_path, offline):
    rows = [["BM001", "加工"], ["BM002", "装配"]]
    src = csv_file(tmp_path, rows, ",", "utf-8")
    assert core.detect(src) == "csv"
    preview = dict(paths=[src], target="probe", options=dict(view="preview", csv_only=True))
    assert execute(preview, tmp_path)["items"][0]["sample"]["rows"] == rows
    result = execute(job(src), tmp_path)
    assert values(tmp_path / result["files"][0][0]) == rows
    Image.new("RGB", (8, 8), "green").save(src, format="BMP")
    assert core.detect(src) == "bmp"
    with pytest.raises(ValueError, match="不是 CSV"):
        execute(preview, tmp_path)


@pytest.mark.parametrize("control", ["\v", "\f"])
def test_csv_unwritable_xml_controls_are_rejected_at_detection(tmp_path, control):
    src = csv_file(tmp_path, [["标题", "代码"], ["项目", "甲" + control + "乙"]])
    with pytest.raises(ValueError, match="文件内容"):
        core.detect(src)


def test_selected_separator_controls_real_csv_to_xlsx_conversion(tmp_path):
    src = tmp_path / "单列.csv"
    src.write_bytes(b"001;first\n002;second\n")
    path = Path(run(job(src, csv_delimiter=","))["paths"][0])
    assert values(path) == [["001;first"], ["002;second"]]
    with pytest.raises(ValueError, match="分隔符"):
        execute(job(src, csv_delimiter="|"), tmp_path)


def test_bad_csv_quotes_fail_before_a_partial_file_is_published(tmp_path):
    src = tmp_path / "异常.csv"
    src.write_bytes(b'id,value\n001,"open\n002,last\n')
    with pytest.raises(ValueError, match="引号"):
        run(job(src))
    assert not list(tmp_path.glob("*.xlsx"))


@pytest.mark.parametrize("installed", [False, True])
def test_default_workbook_stores_literal_strings_and_no_formulas(tmp_path, installed, monkeypatch):
    monkeypatch.setattr(core, "office", lambda: "present" if installed else None)
    monkeypatch.setattr(office, "office", lambda: "present" if installed else None)
    monkeypatch.setattr(office, "run_lo", lambda *args: pytest.fail("automatic typing was not selected"))
    rows = [
        ["编号", "日期", "金额", "原文字段"],
        ["001", "2026-01-02", "1.20", "=2+2"],
        ["019000000000000001", "1/2", "-003.10", " +原文"],
        ["0004", "2-10", "+008", " @标记"],
        ["0005", "01:20", "-7", "#N/A"],
        ["0006", "20261227", "2.30e5", "'=原有单引号"],
    ]
    src = csv_file(tmp_path, rows, ",")
    original = src.read_bytes()
    result = execute(job(src), tmp_path)
    output = tmp_path / result["files"][0][0]
    assert values(output) == rows and "按文本导入" in result["note"]
    book = load_workbook(output)
    try:
        assert all(c.data_type == "s" for row in book.active for c in row)
    finally:
        book.close()
    with zipfile.ZipFile(output) as package:
        xml = package.read("xl/worksheets/sheet1.xml")
        assert b"<f>" not in xml and b"<f " not in xml
    assert src.read_bytes() == original


@pytest.mark.skipif(not core.office(), reason="optional LibreOffice")
def test_calc_opt_in_keeps_signs_and_the_default_copy_is_unchanged(tmp_path):
    rows = [["编号", "金额", "型号", "备注"], ["0012", "-12.50", "--12", "=1+1"]]
    src = csv_file(tmp_path, rows)
    original = src.read_bytes()
    literal = Path(run(job(src))["paths"][0])
    typed = Path(run(job(src, csv_auto_types=True))["paths"][0])
    assert typed != literal and values(literal) == rows
    book = load_workbook(typed)
    try:
        _, amount, model, note = book.active[2]
        assert amount.value == -12.5 and amount.data_type == "n"
        assert model.value == "--12" and model.data_type == "s"
        assert note.data_type == "s" and note.value.endswith("=1+1")
    finally:
        book.close()
    assert src.read_bytes() == original


def test_calc_auto_type_is_explicit_and_retains_csv_protection(tmp_path, monkeypatch):
    monkeypatch.setattr(office, "office", lambda: "present")
    seen = []

    def calc(source, target, work):
        assert source.suffix == ".csv" and target == "xlsx"
        with source.open(encoding="utf-8", newline="") as stream:
            seen.extend(csv.reader(stream))
        output = work / "converted.xlsx"
        Workbook().save(output)
        return output

    monkeypatch.setattr(office, "run_lo", calc)
    src = csv_file(tmp_path, [["编号", "金额", "内容"], ["0009", "-12.5", "=1+1"]])
    result = execute(job(src, csv_auto_types=True), tmp_path)
    assert seen == [["编号", "金额", "内容"], ["0009", "-12.5", "'=1+1"]]
    assert "Calc" in result["note"] and "前导零" in result["note"]


def test_request_for_automatic_types_needs_calc_and_a_boolean(tmp_path, offline):
    src = csv_file(tmp_path, [["001", "10.0"]])
    with pytest.raises(ValueError, match="LibreOffice"):
        execute(job(src, csv_auto_types=True), tmp_path)
    with pytest.raises(ValueError, match="导入方式"):
        execute(job(src, csv_auto_types="false"), tmp_path)
    assert not list(tmp_path.glob("*.xlsx"))


@pytest.mark.parametrize("bad", [["a"] * 16385, ["值" * 32768]])
def test_oversize_rows_are_rejected_before_starting_the_excel_writer(tmp_path, offline, bad):
    src = csv_file(tmp_path, [["前一行", "应当保留"], bad], ",")
    original = src.read_bytes()
    with pytest.raises(ValueError, match="上限"):
        execute(job(src), tmp_path)
    assert not list(tmp_path.glob("*.xlsx")) and src.read_bytes() == original


def select_xlsx(view, *paths):
    view.open(list(map(str, paths)))
    view.target.setCurrentIndex(view.outputs.index("xlsx"))
    view.folder.setText(str(paths[0].parent))


def test_input_grid_and_export_follow_the_selected_separator(win, app, tmp_path, offline):
    win.set_motion(True)
    win.resize(360, 600)
    win.dark.setCurrentIndex(1)
    win.goto(3)
    view = win.docs
    rows = [["编号", "数值"], ["0009", "1,23"], ["0021", "4,56"]]
    src = csv_file(tmp_path, rows)
    select_xlsx(view, src)
    panel = view.csv_input
    assert panel.auto.isHidden() and not panel.options()
    view.work.select(0)
    assert view.sample_btn.isVisible() and "分列" in view.sample_btn.text()
    assert "CSV 原文" in view.sample_btn.toolTip() and "公式" not in view.sample_btn.toolTip()
    view.sample_btn.click()
    grid = view.sample.table
    wait_for(app, lambda: grid.rowCount() == 3)
    assert "分号" in view.sample.caption.text() and grid.item(1, 0).text() == "0009"
    assert grid.item(1, 1).text() == "1,23" and grid.viewport().height() >= 3 * grid.rowHeight(0)
    view.work.select(1)
    assert panel.isVisible() and "文本" in panel.hint.text()
    panel.separator.setFocus()
    QTest.keyClick(panel.separator, Qt.Key_Down)
    assert panel.options() == {"csv_delimiter": ","}
    assert not grid.rowCount() and not view.sample.value.text()
    wait_for(app, lambda: grid.rowCount() == 3)
    assert "逗号" in view.sample.caption.text() and grid.item(1, 0).text() == "0009;1"
    assert win.width() == 360 and panel.separator.accessibleName()
    panel.separator.setCurrentIndex(panel.separator.findData(";"))
    wait_for(app, lambda: grid.rowCount() == 3)
    assert "分号" in view.review.text()
    (out,) = saved_files(win, app, view.start)
    assert values(out) == rows and "1,23" not in win.settings.value("history", "")
    view.clear()
    assert not panel.options() and not grid.rowCount() and view.sample.isHidden()


def test_calc_inference_and_manual_separator_reset_when_scope_changes(win, tmp_path, monkeypatch):
    monkeypatch.setattr(core, "office", lambda: "present")
    win.set_motion(True)
    first = csv_file(tmp_path, [["001", "2027-01-02"]], name="甲")
    second = csv_file(tmp_path, [["010", "1.02"]], name="乙")
    view = win.home
    select_xlsx(view, first, second)
    panel = view.csv_input
    assert not view.sample_btn.isVisible() and not panel.options() and panel.auto.isVisible()
    panel.separator.setCurrentIndex(panel.separator.findData(";"))
    panel.auto.click()
    assert panel.auto.amount == 1
    assert "前导零" in panel.hint.text() and "Calc" in view.review.text()
    jobs = []
    monkeypatch.setattr(win, "enqueue", jobs.extend)
    view.submit()
    assert len(jobs) == 2
    for entry in jobs:
        assert entry["options"]["csv_auto_types"] and entry["options"]["csv_delimiter"] == ";"
    view.table.selectRow(0)
    assert not panel.options() and not panel.auto.isChecked()
    assert panel.auto.amount == 0 and "按文本" in view.review.text()
    panel.auto.click()
    view.target.setCurrentIndex(view.outputs.index("ods"))
    assert panel.auto.isHidden() and not panel.options()
    view.target.setCurrentIndex(view.outputs.index("xlsx"))
    assert not panel.options() and panel.auto.amount == 0


def test_auto_type_toggle_keeps_the_source_grid_and_selected_cell(win, app, tmp_path, monkeypatch):
    monkeypatch.setattr(core, "office", lambda: "present")
    src = csv_file(tmp_path, [["编号", "金额"], ["0006", "20.00"]])
    view = win.home
    select_xlsx(view, src)
    view.sample_btn.click()
    grid = view.sample.table
    wait_for(app, lambda: grid.rowCount() == 2)
    grid.setCurrentCell(1, 1)
    for state in (True, False):
        view.csv_input.auto.setChecked(state)
        assert ("Calc" in view.review.text()) == state
        assert not view.sample.delay.isActive() and grid.rowCount() == 2
        assert grid.currentItem().text() == "20.00"


def test_input_preview_drops_stale_csv_data_and_selection(win, app, tmp_path, offline):
    src = csv_file(tmp_path, [["001", "第一条"], ["002", "第二条"]])
    view = win.home
    select_xlsx(view, src)
    view.sample_btn.click()
    wait_for(app, lambda: view.sample.table.rowCount() == 2)
    src.write_bytes(b"009,replaced\n")
    view.csv_input.separator.setCurrentIndex(1)
    assert view.sample.table.rowCount() == 0
    wait_for(app, lambda: "已变更" in view.sample.status.text())
    assert not view.sample.value.text() and not view.sample.caption.text()
    view.clear()
    assert view.sample.source is None and not view.csv_input.options()
