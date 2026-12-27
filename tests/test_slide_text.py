"""Read native slide content without launching a desktop Office application."""

from pathlib import Path

import pytest
from pptx import Presentation
from pptx.util import Inches
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from forma import core, office
from forma.engine import execute
from forma.jobs import run
from test_ui import app as app, saved_files, win as win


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


def with_notes(root, name="分组演示", hidden="0"):
    deck = Presentation()
    for number in range(1, 4):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        text_box(slide.shapes, f"正文内容{number}")
        if number == 2:
            slide._element.set("show", hidden)
        if number < 3:
            slide.notes_slide.notes_text_frame.text = f"讲稿{number}\v第二行"
    src = root / (name + ".pptx")
    deck.save(src)
    return src


@pytest.mark.parametrize("include_notes", [False, True])
@pytest.mark.parametrize("include_hidden", [False, True])
def test_hidden_slides_and_notes_are_separate_opt_ins(tmp_path, include_notes, include_hidden):
    src = with_notes(tmp_path)
    original = src.read_bytes()
    opts = {key: True for key, value in [("speaker_notes", include_notes), ("hidden_slides", include_hidden)] if value}
    result = execute(job(src, **opts), tmp_path)
    text = (tmp_path / result["files"][0][0]).read_text(encoding="utf-8")
    assert text.startswith("第 1 页\n正文内容1\n") and text.endswith("第 3 页\n正文内容3\n")
    assert ("第 2 页（隐藏页）\n正文内容2" in text) is include_hidden
    assert ("正文内容2" in text) is include_hidden
    assert ("演讲者备注\n讲稿1\n第二行" in text) is include_notes
    assert ("讲稿2" in text) is (include_notes and include_hidden)
    assert text.count("演讲者备注") == int(include_notes) * (1 + int(include_hidden))
    assert ("跳过 1 张隐藏页" in result["note"]) is not include_hidden
    assert "正文内容" not in result["note"] and "讲稿" not in result["note"]
    assert src.read_bytes() == original


@pytest.mark.parametrize("flag", ["false", "off", "0"])
def test_all_hidden_deck_requires_an_explicit_choice_and_publishes_no_empty_file(tmp_path, flag):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide._element.set("show", flag)
    text_box(slide.shapes, "暂不公开")
    src = tmp_path / "待定.pptx"
    deck.save(src)
    with pytest.raises(ValueError, match="包含隐藏页"):
        run(job(src))
    assert not list(tmp_path.glob("*.txt"))
    saved = execute(job(src, hidden_slides=True), tmp_path)
    text = (tmp_path / saved["files"][0][0]).read_text(encoding="utf-8")
    assert "暂不公开" in text and "隐藏页" in text


@pytest.mark.parametrize("key", ["speaker_notes", "hidden_slides"])
def test_ambiguous_options_do_not_enable_extra_content(tmp_path, key):
    with pytest.raises(ValueError, match="提取范围"):
        execute(job(with_notes(tmp_path), **{key: "false"}), tmp_path)


def select_text(view, *sources):
    view.open([str(p) for p in sources])
    view.target.setCurrentIndex(view.outputs.index("txt"))
    view.folder.setText(str(sources[0].parent))
    view.work.select(1)


def test_notes_are_opt_in_in_the_document_view_and_stay_out_of_history(win, app, tmp_path):
    src = with_notes(tmp_path)
    win.set_motion(True)
    win.resize(360, 600)
    win.dark.setCurrentIndex(1)
    win.goto(3)
    view = win.docs
    select_text(view, src)
    panel = view.slides
    app.processEvents()
    assert panel.isVisible() and not panel.options()
    assert panel.notes.isVisible() and panel.hidden.isVisible()
    assert "放映页" in view.review.text() and win.width() == 360
    panel.notes.setFocus()
    QTest.keyClick(panel.notes, Qt.Key_Space)
    assert panel.options() == {"speaker_notes": True} and "演讲者备注" in view.review.text()
    (out,) = saved_files(win, app, view.start)
    text = out.read_text(encoding="utf-8")
    assert "讲稿1" in text and "讲稿2" not in text and "正文内容2" not in text
    assert "讲稿1" not in win.settings.value("history", "")
    view.clear()
    assert not panel.options() and not panel.notes.isChecked()
    view.restore_files()
    assert not panel.options()


def test_changing_the_file_selection_resets_extra_slide_content(win, app, tmp_path):
    first = with_notes(tmp_path, "甲")
    second = with_notes(tmp_path, "乙")
    view = win.home
    select_text(view, first, second)
    panel = view.slides
    panel.hidden.click()
    panel.notes.click()
    assert panel.options() == {"speaker_notes": True, "hidden_slides": True}
    view.table.selectRow(1)
    assert not panel.options() and not panel.hidden.isChecked() and not panel.notes.isChecked()
    panel.hidden.click()
    assert "隐藏页" in view.review.text()
    (out,) = saved_files(win, app, view.start)
    assert out.name == "乙.txt"
    text = out.read_text(encoding="utf-8")
    assert "正文内容2" in text and "讲稿" not in text
    view.table.clearSelection()
    assert not panel.options()


def test_mixed_text_export_only_sends_slide_options_to_pptx(win, tmp_path, monkeypatch):
    from docx import Document

    source = with_notes(tmp_path)
    doc = tmp_path / "附件.docx"
    Document().save(doc)
    view = win.home
    select_text(view, source, doc)
    view.slides.notes.click()
    jobs = []
    monkeypatch.setattr(win, "enqueue", jobs.extend)
    view.submit()
    assert len(jobs) == 2
    assert jobs[0]["options"].get("speaker_notes") is True
    assert "speaker_notes" not in jobs[1]["options"]
    view.table.selectRow(1)
    assert view.slides.isHidden() and not view.slides.options()
