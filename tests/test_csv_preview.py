"""Preview the CSV on disk, including quoting and formula guards left by the exporter."""

import csv

import pytest

from forma.engine import execute
from forma.jobs import run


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
