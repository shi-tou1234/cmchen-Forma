"""XLSX worksheet selection and numbered CSV output without a desktop suite."""

import csv
import json
import zipfile
from pathlib import Path

import pytest
from openpyxl import Workbook

from forma import engine, office, sheets
from forma.jobs import run


def sample(root, name="材料", *, hidden_first=False):
    src = root / (name + ".xlsx")
    book = Workbook()
    first = book.active
    first.title = "登记"
    first.append(["编号", "说明", "费用"])
    first.append(["001", '带"引号",逗号\n和换行', -12.5])
    for state in ("hidden", "veryHidden"):
        secret = book.create_sheet(f"内部-{state}", 0 if hidden_first else None)
        secret.append(["不导出"])
        secret.sheet_state = state
    second = book.create_sheet("复核 明细")
    second.append(["原始编号", "文本", "未缓存公式"])
    second.append(["0009", "  +标记", "=2+2"])
    second["B3"] = "=文本"
    second["B3"].data_type = "s"
    book.create_sheet("空白附表")
    book.active = second
    book.save(src)
    return src


def read_rows(path):
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return list(csv.reader(stream))


def job(src, selection):
    return dict(paths=[src], target="csv", name="报表", folder=str(src.parent), options={"csv_sheets": selection})


def test_all_csvs_skip_hidden_sheets_preserve_order_and_protect_existing_files(tmp_path):
    source = sample(tmp_path, hidden_first=True)
    original = source.read_bytes()
    conflict = tmp_path / "报表-0002.csv"
    conflict.write_bytes(b"untouched")
    result = run(job(source, "all"))
    paths = list(map(Path, result["paths"]))
    assert [p.name for p in paths] == ["报表-0001.csv", "报表-0002 (2).csv", "报表-0003.csv"]
    assert all(p.read_bytes().startswith(b"\xef\xbb\xbf") for p in paths)
    assert read_rows(paths[0]) == [["编号", "说明", "费用"], ["001", '带"引号",逗号\n和换行', "-12.5"]]
    assert read_rows(paths[1]) == [
        ["原始编号", "文本", "未缓存公式"], ["0009", "'  +标记", ""], ["", "'=文本", ""]
    ]
    assert read_rows(paths[2]) == [[]]
    assert "3 份" in result["note"] and "缓存" in result["note"]
    assert all("不导出" not in p.read_text(encoding="utf-8-sig") for p in paths)
    assert source.read_bytes() == original and conflict.read_bytes() == b"untouched"


@pytest.mark.parametrize("installed", [False, True])
def test_one_visible_sheet_uses_the_same_offline_reader_in_both_variants(tmp_path, monkeypatch, installed):
    source = sample(tmp_path, hidden_first=True)
    monkeypatch.setattr(office, "office", lambda: "present" if installed else None)
    monkeypatch.setattr(office, "run_lo", lambda *_: pytest.fail("unnecessary Office process"))
    result = engine.execute(job(source, 2), tmp_path)
    assert result["files"] == [("output-0.csv", "报表.csv")]
    assert read_rows(tmp_path / "output-0.csv")[1] == ["0009", "'  +标记", ""]
    assert "复核 明细" not in result["note"]


@pytest.mark.parametrize("selection", [0, -1, True, 4, "hidden", "2"])
def test_invalid_sheet_choice_is_rejected_before_writing(tmp_path, monkeypatch, selection):
    source = sample(tmp_path)
    monkeypatch.setattr(office, "office", lambda: None)
    with pytest.raises(ValueError, match="工作表"):
        engine.execute(job(source, selection), tmp_path)
    assert not list(tmp_path.glob("output-*.csv"))


def test_probe_lists_only_visible_worksheet_titles_without_reading_cells(tmp_path, monkeypatch):
    import openpyxl

    source = sample(tmp_path, hidden_first=True)
    monkeypatch.setattr(openpyxl, "load_workbook", lambda *_a, **_k: pytest.fail("expensive import"))
    info = engine.execute(dict(paths=[source], target="probe"), tmp_path)["items"][0]
    assert info["worksheets"] == ["登记", "复核 明细", "空白附表"]
    assert info["hidden_sheets"] == 2
    assert "内部-" not in json.dumps(info, ensure_ascii=False)


def test_offline_default_does_not_publish_a_hidden_first_sheet(tmp_path, monkeypatch):
    source = sample(tmp_path, hidden_first=True)
    monkeypatch.setattr(office, "office", lambda: None)
    result = engine.execute(dict(paths=[source], target="csv", name="测试"), tmp_path)
    assert read_rows(tmp_path / result["files"][0][0])[1][0] == "001"


def test_chart_sheet_between_tables_does_not_change_the_visible_ordinal(tmp_path):
    from openpyxl.chart import BarChart, Reference

    book = Workbook()
    book.active.append([7, 8])
    chart = BarChart()
    chart.add_data(Reference(book.active, min_col=1, max_col=2, min_row=1))
    book.create_chartsheet("图表").add_chart(chart)
    book.create_sheet("汇总").append(["末表", "002"])
    source = tmp_path / "charts.xlsx"
    book.save(source)
    assert sheets.worksheet_info(source) == {"worksheets": ["Sheet", "汇总"], "hidden_sheets": 0}
    result = engine.execute(job(source, 2), tmp_path)
    assert read_rows(tmp_path / result["files"][0][0]) == [["末表", "002"]]


def test_unavailable_sheet_metadata_is_optional(tmp_path):
    path = tmp_path / "missing.xlsx"
    with zipfile.ZipFile(path, "w") as book:
        book.writestr("xl/workbook.xml", b"<invalid")
        book.writestr("xl/_rels/workbook.xml.rels", b"<Relationships/>")
    assert sheets.worksheet_info(path) == {}


def test_bad_dimension_does_not_drop_rows_and_checks_real_cell_count(tmp_path, monkeypatch):
    src = sample(tmp_path)
    stale = tmp_path / "old.xlsx"
    with zipfile.ZipFile(src) as before, zipfile.ZipFile(stale, "w") as after:
        for name in before.namelist():
            data = before.read(name)
            if name == "xl/worksheets/sheet1.xml":
                data = data.replace(b'ref="A1:C2"', b'ref="A1"')
            after.writestr(name, data)
    output = engine.execute(job(stale, 1), tmp_path)
    assert read_rows(tmp_path / output["files"][0][0])[1][2] == "-12.5"
    monkeypatch.setattr(sheets, "MAX_CELLS", 5)
    with pytest.raises(ValueError, match="单元格"):
        engine.execute(job(stale, 1), tmp_path)


def test_aggregate_sheet_limit_fails_before_publishing_any_csv(tmp_path, monkeypatch):
    source = sample(tmp_path)
    monkeypatch.setattr(sheets, "MAX_CELLS", 10)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    with pytest.raises(ValueError, match="单元格"):
        engine.execute(job(source, "all"), scratch)
    assert not list(tmp_path.glob("*.csv"))
