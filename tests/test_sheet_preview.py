"""A bounded sample of visible XLSX data, kept out of history."""

import json

import pytest
from openpyxl import Workbook

from forma import engine, office
from forma.jobs import run
from test_sheets import sample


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
