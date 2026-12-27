"""Page-only PDF bookmarks follow exported pages, never input filenames."""

from pathlib import Path

import pymupdf as fitz
import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from forma.core import PDFOUT
from forma.engine import execute
from forma.jobs import run
from forma.pdfbookmarks import Bookmarks
from test_pdf_preview import inspect_preview
from test_ui import app as app, saved_files, wait_for, win as win


def pdf_file(root, name, count, toc, password=""):
    path = root / f"{name}.pdf"
    with fitz.open() as doc:
        for i in range(count):
            doc.new_page(width=300, height=400).insert_text((24, 44), f"{name} page {i + 1}")
        if toc:
            doc.set_toc(toc)
        opts = dict(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw=password)
        doc.save(path, **(opts if password else {}))
    return path


def export(root, paths, target="pdf", **options):
    data = run(dict(paths=paths, target=target, folder=str(root), name="成品", options=options))
    return [Path(p) for p in data["paths"]], data["note"]


def test_bookmarks_are_opt_in_and_follow_rotated_reordered_pages(tmp_path):
    toc = [[1, "目录", 1], [2, "正文", 2], [2, "补充 (说明)", 3], [1, "索引", 3]]
    source = pdf_file(tmp_path, "Materials", 3, toc)
    original = source.read_bytes()
    pages = [[0, 2, 90], [0, 0, 0], [0, 1, 180]]
    (plain,), note = export(tmp_path, [source], pages=pages)
    assert "书签" not in note
    (output,), note = export(tmp_path, [source], pages=pages, bookmarks=True)
    with fitz.open(plain) as normal, fitz.open(output) as result:
        assert not normal.get_toc()
        assert result.get_toc() == [[1, "目录", 2], [2, "正文", 3], [2, "补充 (说明)", 1], [1, "索引", 1]]
        assert [p.rotation for p in result] == [90, 0, 180]
        assert all(a.get_pixmap().samples == b.get_pixmap().samples for a, b in zip(normal, result, strict=True))
    assert "保留 4 条书签" in note
    assert source.read_bytes() == original


def test_skipped_ancestors_do_not_expose_their_titles_or_capture_later_siblings(tmp_path):
    toc = [
        [1, "甲", 1], [2, "删去的分组", 2], [3, "甲的内容", 3],
        [1, "删去的另一组", 4], [2, "独立章节", 5], [3, "子项", 6],
    ]
    src = pdf_file(tmp_path, "Private", 6, toc)
    pages = [[0, i, 0] for i in (5, 4, 2, 0)]
    (output,), _ = export(tmp_path, [src], pages=pages, bookmarks=True)
    with fitz.open(output) as result:
        assert result.get_toc() == [[1, "甲", 4], [2, "甲的内容", 3], [1, "独立章节", 2], [2, "子项", 1]]


def test_many_split_parts_index_each_input_outline_once(monkeypatch):
    class Rows(list):
        scans = 0

        def __iter__(self):
            self.scans += 1
            return super().__iter__()

    rows = Rows()
    for page in range(1, 101):
        rows.extend([[1, f"章 {page}", page], [2, "小节", page], [3, "跨页", page + 1]])
    with fitz.open() as src:
        monkeypatch.setattr(src, "get_toc", lambda: rows)
        bookmarks = Bookmarks([src])
        for page in range(1, 101):
            with fitz.open() as part:
                part.new_page()
                bookmarks.apply(part, [[0, page - 1, 0]])
                expected = [[1, "跨页", 1]] if page > 1 else []
                assert part.get_toc() == expected + [[1, f"章 {page}", 1], [2, "小节", 1]]
    assert rows.scans == 1
    assert bookmarks.count == 299


def test_combined_sources_follow_first_exported_page_and_skip_photos(tmp_path):
    a = pdf_file(tmp_path, "A", 2, [[1, "同名", 1], [2, "附件", 2]])
    b = pdf_file(tmp_path, "B", 2, [[1, "同名", 1], [1, "另一份", 2]])
    photo = tmp_path / "照片.png"
    Image.new("RGB", (60, 80), "gray").save(photo)
    (quick,), _ = export(tmp_path, [a, photo, b], "merge", bookmarks=True)
    with fitz.open(quick) as result:
        assert result.get_toc() == [[1, "同名", 1], [2, "附件", 2], [1, "同名", 4], [1, "另一份", 5]]
    pages = [[2, 1, 0], [1, 0, 0], [0, 0, 0], [2, 0, 0], [0, 0, 0]]
    (mixed,), _ = export(tmp_path, [a, photo, b], pages=pages, bookmarks=True)
    with fitz.open(mixed) as result:
        assert result.get_toc() == [[1, "同名", 4], [1, "另一份", 1], [1, "同名", 3]]
        assert len(result) == 5 and result[2].get_text() == result[4].get_text()
        assert result[1].get_pixmap().pixel(5, 5) == (128, 128, 128)


@pytest.mark.parametrize("split", [dict(split_after="2,4"), dict(split_every=2)])
def test_split_remaps_each_part_independently_and_preserves_output_password(tmp_path, split):
    source = pdf_file(tmp_path, "A", 4, [[1, "章一", 1], [2, "正文", 2], [1, "章二", 3]], "source")
    pages = [[0, n, 0] for n in (1, 0, 2, 1, 3)]
    files, note = export(
        tmp_path, [source], "split", bookmarks=True, pages=pages, pw="source", newpw="output", **split
    )
    assert len(files) == 3
    expected = [[[1, "章一", 2], [2, "正文", 1]], [[1, "正文", 2], [1, "章二", 1]], []]
    for file, bookmarks in zip(files, expected, strict=True):
        with fitz.open(file) as result:
            assert result.needs_pass and result.authenticate("output")
            assert result.get_toc() == bookmarks
    assert "3 份 PDF" in note and "保留 4 条书签" in note


def test_only_local_page_destinations_are_rebuilt(tmp_path):
    toc = [
        [1, "外部网页", -1, {"kind": fitz.LINK_URI, "uri": "https://example.invalid/"}],
        [2, "内部章节", 2],
        [1, "外部文件", -1, {"kind": fitz.LINK_GOTOR, "file": "other.pdf", "page": 0, "zoom": 0}],
        [1, "空分组", -1],
        [2, "保留同页标题", 2],
    ]
    source = pdf_file(tmp_path, "Mixed", 2, toc)
    (output,), _ = export(tmp_path, [source], bookmarks=True)
    with fitz.open(output) as result:
        assert result.get_toc() == [[1, "内部章节", 2], [1, "保留同页标题", 2]]
        assert all(dest["kind"] == fitz.LINK_GOTO for _, _, _, dest in result.get_toc(simple=False))
    (none,), note = export(tmp_path, [source], pages=[[0, 0, 0]], bookmarks=True)
    with fitz.open(none) as result:
        assert result.get_toc() == []
    assert "没有指向导出页面的书签" in note


def test_conversion_shows_bookmarks_only_for_relevant_formats_and_sources(win, app, tmp_path):
    marked = pdf_file(tmp_path, "Marked", 2, [[1, "封面", 1], [1, "清单", 2]])
    plain = pdf_file(tmp_path, "Plain", 1, [])
    home = win.home
    home.open([str(marked), str(plain)])
    home.folder.setText(str(tmp_path))
    home.target.setCurrentIndex(home.outputs.index("merge"))
    assert not home.bookmarks.isHidden() and not home.bookmarks.isChecked()
    home.bookmarks.click()
    assert "书签" in home.review.text()
    (output,) = saved_files(win, app, home.start)
    with fitz.open(output) as doc:
        assert doc.get_toc() == [[1, "封面", 1], [1, "清单", 2]] and len(doc) == 3
    home.table.selectRow(1)
    home.target.setCurrentIndex(home.outputs.index("pdf"))
    assert home.bookmarks.isHidden() and not home.options_for_save()["bookmarks"]
    home.table.selectRow(0)
    home.target.setCurrentIndex(home.outputs.index("png"))
    assert home.bookmarks.isHidden() and not home.options_for_save()["bookmarks"]
    home.clear()
    home.open([str(marked)])
    assert not home.bookmarks.isChecked()


def test_workspace_bookmarks_follow_only_the_included_sources_and_reset(win, app, tmp_path):
    marked = pdf_file(tmp_path, "Parts", 3, [[1, "封面", 1], [2, "正文", 2], [1, "附件", 3]])
    photo = tmp_path / "image.png"
    Image.new("RGB", (120, 80), "teal").save(photo)
    win.dispatch([str(marked), str(photo)], "pdf")
    view = win.pdf
    view.folder.setText(str(tmp_path))
    assert not view.bookmarks.isHidden() and not view.bookmarks.isChecked()
    view.bookmarks.click()
    view.only.click()
    view.pages.setCurrentRow(3)
    assert view.bookmarks.isHidden() and "书签" not in view.impact.text()
    view.choose_rows([1, 2])
    view.target.setCurrentIndex(PDFOUT.index("png"))
    assert view.bookmarks.isHidden()
    view.target.setCurrentIndex(PDFOUT.index("split"))
    assert not view.bookmarks.isHidden() and "书签" in view.impact.text()
    parts = saved_files(win, app, view.save_btn)
    assert len(parts) == 2
    for file, title in zip(parts, ["正文", "附件"], strict=True):
        with fitz.open(file) as doc:
            assert doc.get_toc() == [[1, title, 1]]
    win.dispatch([str(marked)], "pdf", replace=True)
    assert not view.bookmarks.isChecked()


def test_locked_bookmarks_are_read_only_after_authentication(win, app, tmp_path):
    source = pdf_file(tmp_path, "Protected", 1, [[1, "受保护的目录", 1]], "test-open")
    home = win.home
    home.open([str(source)])
    assert home.items[0]["locked"] and "has_bookmarks" not in home.items[0]
    home.target.setCurrentIndex(home.outputs.index("pdf"))
    assert not home.bookmarks.isHidden()
    home.password.setText("test-open")
    home.bookmarks.click()
    home.folder.setText(str(tmp_path))
    (output,) = saved_files(win, app, home.start)
    with fitz.open(output) as doc:
        assert doc.needs_pass and doc.authenticate("test-open")
        assert doc.get_toc() == [[1, "受保护的目录", 1]]
    assert "受保护的目录" not in win.settings.value("history", "")
    assert "test-open" not in win.settings.value("history", "")


def test_only_requested_previews_return_bounded_local_bookmarks(tmp_path):
    toc = [
        [1, "External", -1, {"kind": fitz.LINK_URI, "uri": "https://example.invalid/"}],
        [2, "章一\n起点", 2], [3, "小节", 1], [1, "长标题" * 100, 1],
    ]
    source = pdf_file(tmp_path, "Long", 2, toc)
    job = dict(paths=[source], target="probe", options=dict(view="preview"))
    assert "bookmarks" not in run(job)["items"][0]
    job["options"]["include_bookmarks"] = True
    item = run(job)["items"][0]
    assert item["bookmarks"][:2] == [[1, "章一 起点", 2], [2, "小节", 1]]
    assert len(item["bookmarks"]) == 3
    assert len(item["bookmarks"][-1][1]) <= 160 and item["bookmarks"][-1][1].endswith("…")


def test_unreadable_outline_does_not_block_pages_and_only_fails_opted_in_export(tmp_path, monkeypatch):
    source = pdf_file(tmp_path, "Damaged", 2, [[1, "标题", 2]])
    original = source.read_bytes()

    def unreadable(*args, **kwargs):
        raise RecursionError("too deep")

    monkeypatch.setattr(fitz.Document, "get_toc", unreadable)
    preview = dict(paths=[source], target="probe", options=dict(view="preview", include_bookmarks=True))
    item = execute(preview, tmp_path)["items"][0]
    assert item["bookmarks"] == [] and item["bookmark_error"]
    assert item["count"] == 2 and (tmp_path / "image.png").is_file()
    job = dict(paths=[source], target="pdf", name="成品")
    with pytest.raises(ValueError, match="关闭「保留 PDF 书签」"):
        execute(dict(job, options={"bookmarks": True}), tmp_path)
    assert not list(tmp_path.glob("output-*.pdf"))
    assert execute(job, tmp_path)["files"] == [("output-0.pdf", "成品.pdf")]
    assert source.read_bytes() == original


def test_invalid_outline_pointer_does_not_block_pdf_import(tmp_path, monkeypatch):
    source = pdf_file(tmp_path, "Test", 1, [])
    lookup = fitz.Document.xref_get_key

    def broken_key(doc, xref, key):
        if key == "Outlines/First":
            raise ValueError("invalid outline")
        return lookup(doc, xref, key)

    monkeypatch.setattr(fitz.Document, "xref_get_key", broken_key)
    for options in ({}, {"view": "pdf"}):
        info = execute(dict(paths=[source], target="probe", options=options), tmp_path)["items"][0]
        assert info["count"] == 1 and not info["has_bookmarks"]


def test_bookmark_titles_stay_plain_and_are_discarded_on_file_change(win, app, tmp_path):
    source = pdf_file(tmp_path, "Original", 2, [[1, "<b>标题</b>", 1], [2, "同页标题", 1], [1, "下一节", 2]])

    def inspect(dialog):
        assert "<b>标题</b>" in dialog.bookmarks.currentText()
        assert "<b>" not in dialog.bookmarks.toolTip()
        assert "Ctrl + B" in dialog.bookmarks.toolTip()
        dialog.bookmarks.setCurrentIndex(1)
        assert "同页标题" in dialog.bookmarks.toolTip() and not dialog.delay.isActive()
        source.write_bytes(b"changed")
        dialog.next.click()
        wait_for(app, lambda: "已变更" in dialog.status.text())
        assert not dialog.sheet.isVisible()
        assert not dialog.bookmarks.isVisible() and not dialog.bookmarks.count()
        assert "标题" not in dialog.bookmarks.toolTip()

    inspect_preview(win, source, inspect)


def test_result_bookmarks_follow_search_jumps_and_clear_between_parts(win, app, tmp_path):
    toc = [[1, "封面", 1], [2, "第一份清单", 2], [1, "末页", 5]]
    source = pdf_file(tmp_path, "Preview", 5, toc)
    files, _ = export(tmp_path, [source], "split", bookmarks=True, split_every=2)
    win.resize(360, 600)
    win.goto(4)
    win.tasks.add(dict(
        title="拆分结果", state="已完成", before=500, note="", split=True, paths=[str(p) for p in files],
    ))
    win.tasks.table.selectRow(0)

    def inspect(dialog):
        picker = dialog.bookmarks
        assert picker.count() == 2 and "封面" in picker.currentText()
        assert picker.accessibleName() and dialog.width() <= 360
        query = dialog.query
        assert dialog.bookmark_bar.geometry().bottom() < query.mapTo(dialog, query.rect().topLeft()).y()
        QTest.keyClick(dialog, Qt.Key_B, Qt.ControlModifier)
        assert picker.hasFocus()
        QTest.keyClick(picker, Qt.Key_Down)
        wait_for(app, lambda: dialog.sheet.isVisible() and dialog.page.value() == 2)
        assert "第一份清单" in picker.currentText()
        assert not dialog.preview_options()["include_bookmarks"]
        dialog.query.setText("page 1")
        dialog.find_btn.click()
        wait_for(app, lambda: "匹配 1 页" in dialog.status.text())
        assert dialog.page.value() == 1 and picker.currentIndex() == 0
        dialog.next_file.click()
        assert picker.count() == 0 and picker.isHidden()
        wait_for(app, dialog.sheet.isVisible)
        assert picker.isHidden() and dialog.page.maximum() == 2
        dialog.next_file.click()
        wait_for(app, dialog.sheet.isVisible)
        assert picker.count() == 1 and "末页" in picker.currentText()
        assert dialog.page.maximum() == 1 and picker.currentData() == 1
        dialog.resize(860, 640)
        app.processEvents()
        assert dialog.bookmark_bar.geometry().right() < query.mapTo(dialog, query.rect().topLeft()).x()
        dialog.reject()
        assert picker.count() == 0

    inspect_preview(win, files[0], inspect, from_history=True)
