"""Read native slide content without launching a desktop Office application."""

from pathlib import Path

import pytest
from pptx import Presentation
from pptx.util import Inches

from forma import core, office
from forma.engine import execute
from forma.jobs import run


def text_box(shapes, text):
    shape = shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(1))
    shape.text = text
    return shape


def sample(root, name="课程报告"):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    text_box(slide.shapes, "汇报题目")
    grouped = slide.shapes.add_group_shape()
    text_box(grouped.shapes, "设备分组")
    nested = grouped.shapes.add_group_shape()
    text_box(nested.shapes, "清单\v分项")
    label = text_box(slide.shapes, "统计表")
    grid = slide.shapes.add_table(3, 2, 0, 0, Inches(5), Inches(2))
    for index, row in enumerate([["编号", "数量"], ["0009", "2"], ["0010", ""]]):
        for col, value in enumerate(row):
            grid.table.cell(index, col).text = value
    slide.shapes.add_group_shape([label, grid])
    text_box(slide.shapes, "第一部分结束")
    slide.notes_slide.notes_text_frame.text = "演讲者专用的提示"
    deck.slides.add_slide(deck.slide_layouts[6])
    last = deck.slides.add_slide(deck.slide_layouts[6])
    text_box(last.shapes, "第三页总结")
    src = root / (name + ".pptx")
    deck.save(src)
    return src


def job(src, target="txt", **options):
    return dict(paths=[src], target=target, name="提取结果", folder=str(src.parent), options=options)


def test_extract_grouped_content_once_in_shape_order_and_keep_original_slide_numbers(tmp_path, monkeypatch):
    src = sample(tmp_path)
    original = src.read_bytes()
    monkeypatch.setattr(office, "office", lambda: "installed")
    monkeypatch.setattr(office, "run_lo", lambda *args: pytest.fail("must not use LibreOffice"))
    monkeypatch.setattr(office, "render_pdf", lambda *args: pytest.fail("must not launch a desktop renderer"))
    result = execute(job(src), tmp_path)
    text = (tmp_path / result["files"][0][0]).read_text(encoding="utf-8")
    assert text.splitlines() == [
        "第 1 页", "汇报题目", "设备分组", "清单", "分项", "统计表",
        "编号\t数量", "0009\t2", "0010\t", "第一部分结束",
        "第 2 页", "第 3 页", "第三页总结",
    ]
    assert "\v" not in text and "提示" not in result["note"]
    assert "3 页" in result["note"] and "不含图片" in result["note"]
    assert src.read_bytes() == original


def test_group_extraction_works_in_the_worker_without_an_office_suite(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "office", lambda: None)
    monkeypatch.setattr(core, "registered", lambda *_: False)
    assert "txt" in core.targets("pptx") and "txt" not in core.targets("ppt")
    src = sample(tmp_path)
    result = run(job(src))
    saved = Path(result["paths"][0])
    text = saved.read_text(encoding="utf-8")
    assert text.count("设备分组") == 1 and text.count("0009\t2") == 1
    assert "演讲者专用" not in text and "备注" in result["note"]
    assert saved.name == "提取结果.txt" and src.exists()
