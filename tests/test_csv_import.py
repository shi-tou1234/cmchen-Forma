"""Match CSV interpretation in the preview and the saved workbook."""

import csv
import zipfile
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from forma import core, office
from forma.engine import execute
from forma.jobs import run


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
