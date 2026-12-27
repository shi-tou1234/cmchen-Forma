"""XLSX worksheet selection and numbered CSV output without a desktop suite."""

import csv
from pathlib import Path

import pytest
from openpyxl import Workbook

from forma import engine, office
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
