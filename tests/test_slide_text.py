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
from test_ui import app as app, saved_files, wait_for, win as win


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


@pytest.mark.parametrize("installed", [False, True])
def test_pptx_to_markdown_is_local_and_preserves_grouped_tables(tmp_path, monkeypatch, installed):
    monkeypatch.setattr(core, "office", lambda: "present" if installed else None)
    monkeypatch.setattr(core, "registered", lambda *_: False)
    monkeypatch.setattr(office, "run_lo", lambda *args: pytest.fail("must not use LibreOffice"))
    assert "md" in core.targets("pptx")
    assert "md" not in core.targets("ppt") and "md" not in core.targets("odp")
    src = sample(tmp_path)
    result = execute(job(src, "md", speaker_notes=True), tmp_path)
    path = tmp_path / result["files"][0][0]
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# 第 1 页\n\n汇报题目\n\n设备分组")
    assert "清单<br>分项" in text
    assert "| 编号 | 数量 |\n| --- | --- |\n| 0009 | 2 |\n| 0010 |  |" in text
    assert "## 演讲者备注\n\n演讲者专用的提示\n\n# 第 2 页\n\n# 第 3 页" in text
    assert "Markdown" in result["note"] and core.detect(path) == "md"
    soup = office.clean_markup(path, "md")
    assert [title.text for title in soup.find_all("h1")] == ["第 1 页", "第 2 页", "第 3 页"]
    assert [[cell.text for cell in row.find_all(["td", "th"])] for row in soup.table.find_all("tr")] == [
        ["编号", "数量"], ["0009", "2"], ["0010", ""]
    ]


def test_markdown_preserves_literal_text_without_links_extra_headings_or_active_html(tmp_path):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    literal = '# 成员 *名单* <i>原文</i> & 物料 [查看](https://example.invalid)'
    text_box(slide.shapes, literal)
    text_box(slide.shapes, "1. 序号为正文")
    text_box(slide.shapes, "![外链](https://example.invalid/test.png)")
    text_box(slide.shapes, "2026-12-27 + 3.14")
    table = slide.shapes.add_table(2, 2, 0, 0, Inches(5), Inches(2)).table
    table.cell(0, 0).text = "A|B"
    table.cell(0, 1).text = r"C:\材料"
    table.cell(1, 0).text = "01|02\n第二行"
    table.cell(1, 1).text = "<img src='bad'>"
    slide.notes_slide.notes_text_frame.text = "## 不应成为新标题\n<x>备注</x>"
    path = tmp_path / "标记.pptx"
    deck.save(path)
    saved = Path(run(job(path, "md", speaker_notes=True))["paths"][0])
    soup = office.clean_markup(saved, "md")
    assert len(soup.find_all("h1")) == len(soup.find_all("h2")) == 1
    assert not soup.find(["em", "i", "ol", "a", "img"])
    assert literal in soup.get_text() and "![外链](https://example.invalid/test.png)" in soup.get_text()
    assert "## 不应成为新标题" in soup.get_text() and "<x>备注</x>" in soup.get_text()
    assert [cell.text for cell in soup.table.find_all("th")] == ["A|B", r"C:\材料"]
    cells = soup.table.find_all("td")
    assert len(cells) == 2 and cells[0].find("br") and cells[1].text == "<img src='bad'>"
    assert "2026-12-27 + 3.14" in saved.read_text(encoding="utf-8")


def test_new_format_requires_a_new_choice_about_notes_and_hidden_slides(win, app, tmp_path):
    view = win.home
    src = with_notes(tmp_path)
    select_text(view, src)
    view.slides.notes.click()
    view.slides.hidden.click()
    view.target.setCurrentIndex(view.outputs.index("md"))
    assert view.slides.isVisible() and not view.slides.options()
    view.slides.notes.click()
    (out,) = saved_files(win, app, view.start)
    assert out.suffix == ".md"
    text = out.read_text(encoding="utf-8")
    assert "讲稿1" in text and "讲稿2" not in text and "正文内容2" not in text
    assert "# 第 3 页" in text


def test_slide_markdown_keeps_leading_equals_indents_and_fences_as_text(tmp_path):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    values = ["=SUM(1,2)", "-12.50", "    0004", "\t编号", "~~~", "中间内容", "~~~", "尾页"]
    for value in values:
        text_box(slide.shapes, value)
    path = tmp_path / "编号.pptx"
    deck.save(path)
    saved = execute(job(path, "md"), tmp_path)
    output = tmp_path / saved["files"][0][0]
    soup = office.clean_markup(output, "md")
    assert [p.text for p in soup.find_all("p")] == values
    assert not soup.find(["pre", "code"])
    assert "\n-12.50\n" in output.read_text(encoding="utf-8")


def preview_job(src, number=1, fmt="txt", **opts):
    return dict(paths=[src], target="probe", options=dict(view="slide", number=number, format=fmt, **opts))


@pytest.mark.parametrize("fmt", ["txt", "md"])
@pytest.mark.parametrize("notes,hidden", [(False, False), (True, False), (True, True)])
def test_preview_samples_only_one_selected_slide_and_matches_the_export(tmp_path, fmt, notes, hidden):
    src = with_notes(tmp_path)
    original = src.read_bytes()
    opts = dict(speaker_notes=notes, hidden_slides=hidden)
    exported = execute(job(src, fmt, **opts), tmp_path)
    text = (tmp_path / exported["files"][0][0]).read_text(encoding="utf-8")
    assert "sample" not in execute(dict(paths=[src], target="probe"), tmp_path)["items"][0]
    pages = [1, 2, 3] if hidden else [1, 3]
    parts = []
    for page in pages:
        item = execute(preview_job(src, page, fmt, **opts), tmp_path)["items"][0]
        data = item["sample"]
        assert data["pages"] == pages and data["number"] == page and data["hidden_count"] == 1
        assert not data["shortened"] and data["text"].count("正文内容") == 1
        assert ("讲稿" in data["text"]) is (notes and page != 3)
        parts.append(data["text"])
    assert "".join(parts) == text
    if not hidden:
        skipped = execute(preview_job(src, 2, fmt, **opts), tmp_path)["items"][0]["sample"]
        assert skipped["number"] == 3 and "正文内容2" not in str(skipped) and "讲稿2" not in str(skipped)
    assert src.read_bytes() == original


def test_slide_sample_is_bounded_and_does_not_use_a_renderer(tmp_path, monkeypatch):
    deck = Presentation()
    first = deck.slides.add_slide(deck.slide_layouts[6])
    text_box(first.shapes, "目录" * 20_000)
    text_box(first.shapes, "结尾")
    text_box(deck.slides.add_slide(deck.slide_layouts[6]).shapes, "其他页面")
    src = tmp_path / "长文稿.pptx"
    deck.save(src)
    monkeypatch.setattr(office, "render_pdf", lambda *_: pytest.fail("no layout engine"))
    data = run(preview_job(src))
    sample = data["items"][0]["sample"]
    assert len(sample["text"]) == 30_000 and sample["shortened"]
    assert "结尾" not in str(data) and "其他页面" not in str(data)
    assert not data["previews"] and not list(tmp_path.glob("*.txt"))
    exported = execute(job(src), tmp_path)
    text = (tmp_path / exported["files"][0][0]).read_text(encoding="utf-8")
    assert text.startswith(sample["text"]) and "结尾" in text and "其他页面" in text


@pytest.mark.parametrize("page", [False, 0, -1, 4, "1"])
def test_slide_sample_checks_source_page_and_output_format(tmp_path, page):
    src = sample(tmp_path)
    with pytest.raises(ValueError, match="页码"):
        execute(preview_job(src, page), tmp_path)
    with pytest.raises(ValueError, match="提取格式"):
        execute(preview_job(src, fmt="html"), tmp_path)
    with pytest.raises(ValueError, match="已变更"):
        execute(dict(preview_job(src), mtimes=[0]), tmp_path)
    other = tmp_path / "其他.txt"
    other.write_bytes(b"abc")
    with pytest.raises(ValueError, match="PPTX"):
        execute(preview_job(other), tmp_path)


def test_inline_slide_preview_follows_notes_and_original_page_numbers(win, app, tmp_path):
    view = win.home
    src = with_notes(tmp_path)
    select_text(view, src)
    preview = view.slide_preview
    assert preview.isHidden() and preview.worker is None and view.sample_btn.isVisible()
    assert "原稿页码" in view.sample_btn.toolTip() and "公式" not in view.sample_btn.toolTip()
    view.sample_btn.click()
    wait_for(app, lambda: "正文内容1" in preview.text.toPlainText())
    assert preview.text.isReadOnly() and not view.cover.isVisible()
    assert "讲稿" not in preview.text.toPlainText()
    assert preview.pages.count() == 2 and preview.pages.itemData(1) == 3
    assert "跳过 1 张隐藏页" in preview.status.text()
    if app.platformName() == "offscreen":
        # The virtual desktop can have no active window after a slow probe.
        win.activateWindow()
    preview.text.setFocus()
    app.processEvents()
    if app.platformName() == "offscreen":
        assert win.isActiveWindow() and preview.text.hasFocus()
    QTest.keyClick(preview.text, Qt.Key_PageDown, Qt.ControlModifier)
    # Qt's virtual keyboard can keep Ctrl active for the next table selection.
    QTest.keyRelease(preview.text, Qt.Key_Control)
    assert not preview.text.toPlainText()
    wait_for(app, lambda: "正文内容3" in preview.text.toPlainText())
    assert preview.previous.isEnabled() and not preview.next.isEnabled()
    view.slides.hidden.click()
    wait_for(app, lambda: preview.pages.count() == 3 and "正文内容3" in preview.text.toPlainText())
    preview.previous.click()
    wait_for(app, lambda: "正文内容2" in preview.text.toPlainText())
    assert "隐藏页" in preview.text.toPlainText() and "讲稿2" not in preview.text.toPlainText()
    view.slides.notes.click()
    wait_for(app, lambda: "讲稿2" in preview.text.toPlainText())
    view.slides.hidden.click()
    assert not preview.text.toPlainText()
    wait_for(app, lambda: preview.pages.count() == 2 and "正文内容3" in preview.text.toPlainText())
    preview.pages.setCurrentIndex(0)
    wait_for(app, lambda: "讲稿1" in preview.text.toPlainText())
    view.target.setCurrentIndex(view.outputs.index("md"))
    wait_for(app, lambda: preview.text.toPlainText().startswith("# 第 1 页"))
    assert "讲稿" not in preview.text.toPlainText() and not view.slides.options()
    assert "Markdown" in preview.status.text()
    view.sample_btn.click()
    assert view.cover.isVisible() and preview.isHidden() and not preview.text.toPlainText()
    assert not preview.pages.count() and not preview.source


def test_slide_preview_cancels_quick_changes_and_drops_data_on_clear_and_close(win, app, tmp_path):
    win.set_motion(True)
    win.resize(360, 600)
    win.dark.setCurrentIndex(1)
    win.goto(3)
    view = win.docs
    src = with_notes(tmp_path)
    select_text(view, src)
    view.work.select(0)
    preview = view.slide_preview
    view.sample_btn.click()
    wait_for(app, lambda: preview.worker is not None)
    first = preview.worker
    view.slides.notes.click()
    view.slides.hidden.click()
    view.slides.notes.click()
    assert first.stop.is_set()
    wait_for(app, lambda: preview.pages.count() == 3)
    assert "讲稿" not in preview.text.toPlainText() and win.width() == 360
    assert preview.text.viewport().height() >= 3 * preview.text.fontMetrics().height()
    assert preview.pages.width() >= 90
    src.write_bytes(b"changed")
    preview.next.click()
    wait_for(app, lambda: "已变更" in preview.status.text())
    assert not preview.text.toPlainText() and not preview.pages.count()
    view.clear()
    assert preview.source is None and not preview.delay.isActive() and preview.isHidden()
    src = with_notes(tmp_path, "另一份")
    select_text(view, src)
    view.work.select(0)
    view.sample_btn.click()
    wait_for(app, lambda: preview.worker is not None)
    last = preview.worker
    assert win.close()
    assert preview.worker is None and not last.isRunning() and last.stop.is_set()
    assert not preview.text.toPlainText()


def test_previewing_one_slide_does_not_change_export_range_or_history(win, app, tmp_path):
    view = win.home
    src = with_notes(tmp_path)
    select_text(view, src)
    view.slides.notes.click()
    view.sample_btn.click()
    preview = view.slide_preview
    wait_for(app, lambda: "讲稿1" in preview.text.toPlainText())
    preview.next.click()
    wait_for(app, lambda: "正文内容3" in preview.text.toPlainText())
    (path,) = saved_files(win, app, view.start)
    text = path.read_text(encoding="utf-8")
    assert "讲稿1" in text and "正文内容3" in text and "正文内容2" not in text
    assert "正文内容3" not in win.settings.value("history", "")
    view.open([str(with_notes(tmp_path, "另一份"))])
    assert view.sample_btn.isHidden() and preview.isHidden() and not preview.text.toPlainText()
