"""Place split boundaries before retained top-level PDF bookmark destinations."""

import json

import pymupdf as fitz
import pytest
from PIL import Image

from forma.core import MAX_WORKSPACE_PAGES, PDFOUT
from forma.engine import execute
from forma.pdfoptions import SplitOptions
from test_bookmarks import pdf_file
from test_ui import app as app, saved_files, win as win


def manual(root, password=""):
    toc = [
        [1, "归档", 5],
        [2, "凭证", 6],
        [1, "登记", 2],
        [2, "清单", 3],
        [1, "同页另一标题", 2],
        [1, "外部目标", -1, {"kind": fitz.LINK_URI, "uri": "https://example.invalid/"}],
        [2, "外链下的子标题", 4],
        [1, "  ", 7],
    ]
    return pdf_file(root, "Packet", 7, toc, password)


def test_chapter_metadata_is_only_page_numbers_for_the_unlocked_workspace(tmp_path):
    src = manual(tmp_path, "protected")
    job = dict(paths=[src], target="probe")
    locked = execute(job, tmp_path)["items"][0]
    assert locked["locked"] and "chapter_pages" not in locked
    with pytest.raises(ValueError, match="密码"):
        execute(dict(job, options=dict(view="pdf", pw="wrong")), tmp_path)
    info = execute(dict(job, options=dict(view="pdf", pw="protected")), tmp_path)["items"][0]
    assert info["chapter_pages"] == [2, 5]
    assert "登记" not in json.dumps(info, ensure_ascii=False)
    assert "protected" not in str(info)


def test_bad_or_oversize_outline_never_blocks_thumbnail_validation(tmp_path, monkeypatch):
    src = manual(tmp_path)
    calls = []

    def unreadable(*args):
        calls.append(True)
        raise RecursionError("unavailable")

    monkeypatch.setattr(fitz.Document, "get_toc", unreadable)
    job = dict(paths=[src], target="probe")
    assert execute(job, tmp_path)["items"][0]["has_bookmarks"]
    with pytest.raises(ValueError, match="最多整理"):
        execute(dict(job, options=dict(view="pdf", remaining=6)), tmp_path)
    assert not calls
    info = execute(dict(job, options=dict(view="pdf")), tmp_path)["items"][0]
    assert not info.get("chapter_pages") and info["count"] == 7
    assert len(calls) == 1 and (tmp_path / "0-6.png").is_file()


def chapter_mode(view):
    view.target.setCurrentIndex(PDFOUT.index("split"))
    mode = view.split.mode
    index = mode.findText("按一级书签拆分")
    assert index > 0
    mode.setCurrentIndex(index)


def test_split_before_top_level_targets_preserves_front_matter_and_all_pages(win, app, tmp_path):
    src = manual(tmp_path)
    original = src.read_bytes()
    win.dispatch([str(src)], "pdf")
    view = win.pdf
    view.folder.setText(str(tmp_path))
    chapter_mode(view)
    assert view.split.options() == {"split_after": "1,4"}
    assert "第 2、5 页" in view.split.hint.text() and "前 1 页" in view.split.hint.text()
    assert "3 份" in view.split.summary.text() and "1、3、3" in view.split.summary.text()
    assert not view.bookmarks.isChecked() and view.save_btn.isEnabled()
    files = saved_files(win, app, view.save_btn)
    assert [f.name for f in files] == [f"Packet-整理-{i:04}.pdf" for i in (1, 2, 3)]
    for f, indexes in zip(files, [[1], [2, 3, 4], [5, 6, 7]], strict=True):
        with fitz.open(f) as part:
            assert [p.get_text().strip() for p in part] == [f"Packet page {i}" for i in indexes]
            assert not part.get_toc()
    assert src.read_bytes() == original


def test_split_follows_export_order_subset_and_undo_without_silent_fallback(win, app, tmp_path):
    src = manual(tmp_path)
    win.dispatch([str(src)], "pdf")
    view = win.pdf
    view.folder.setText(str(tmp_path))
    chapter_mode(view)
    view.pages.selectAll()
    view.reverse_selection()
    assert view.split.options() == {"split_after": "2,5"}
    assert "第 3、6 页" in view.split.hint.text()
    view.undo()
    assert view.split.options() == {"split_after": "1,4"}
    view.only.click()
    view.choose_rows([1, 3, 6])
    assert not view.save_btn.isEnabled() and "一级书签" in view.split.summary.text()
    view.choose_rows([1, 3, 4, 6])
    assert view.save_btn.isEnabled() and view.split.options() == {"split_after": "2"}
    assert "第 3 页" in view.split.hint.text() and "前 2 页" not in view.split.hint.text()
    view.bookmarks.click()
    parts = saved_files(win, app, view.save_btn)
    assert len(parts) == 2
    with fitz.open(parts[0]) as first, fitz.open(parts[1]) as second:
        assert [p.get_text().strip() for p in first] == ["Packet page 2", "Packet page 4"]
        assert [p.get_text().strip() for p in second] == ["Packet page 5", "Packet page 7"]
        assert first.get_toc()[0] == [1, "登记", 1] and second.get_toc() == [[1, "归档", 1]]


def test_chapter_splits_can_be_adjusted_manually_and_reset_on_new_file(win, tmp_path):
    src = manual(tmp_path)
    plain = pdf_file(tmp_path, "Plain", 3, [])
    win.dispatch([str(src)], "pdf")
    view = win.pdf
    chapter_mode(view)
    view.split.adjust.click()
    assert view.split.mode.currentIndex() == 1 and view.split.after.text() == "1,4"
    view.split.after.setText("3")
    assert view.split.options() == {"split_after": "3"}
    win.dispatch([str(plain)], "pdf", replace=True)
    view.target.setCurrentIndex(PDFOUT.index("split"))
    assert view.split.mode.count() == 2 and view.split.options() == {"split_every": 1}


def test_all_workspace_boundaries_fit_manual_editor(app):
    controls = SplitOptions()
    count = MAX_WORKSPACE_PAGES
    boundaries = list(range(1, count))
    controls.review(count, chapters=boundaries)
    controls.mode.setCurrentIndex(2)
    assert controls.review(count, chapters=boundaries)
    controls.adjust.click()
    assert controls.options() == {"split_after": ",".join(map(str, boundaries))}


def test_chapters_recalculate_across_files_with_a_cover_delete_and_undo(win, app, tmp_path):
    photo = tmp_path / "Cover.png"
    Image.new("RGB", (60, 80), "navy").save(photo)
    a = pdf_file(tmp_path, "A", 2, [[1, "甲", 1]])
    b = pdf_file(tmp_path, "B", 3, [[1, "乙", 1], [2, "乙-子项", 2]])
    win.dispatch([str(photo), str(a), str(b)], "pdf")
    win.resize(360, 600)
    view = win.pdf
    view.folder.setText(str(tmp_path))
    view.work.select(2)
    chapter_mode(view)
    assert "第 2、4 页" in view.split.hint.text()
    view.choose_rows([1, 3])
    view.delete()
    assert not view.save_btn.isEnabled() and not view.split.adjust.isEnabled()
    assert view.split.mode.currentText() == "按一级书签拆分"
    view.undo()
    assert view.split.options() == {"split_after": "1,3"}
    assert view.save_btn.isEnabled() and win.width() == 360
    view.bookmarks.click()
    files = saved_files(win, app, view.save_btn)
    assert len(files) == 3
    for file, count, toc in zip(files, [1, 2, 3], [[], [[1, "甲", 1]], [[1, "乙", 1], [2, "乙-子项", 2]]], strict=True):
        with fitz.open(file) as doc:
            assert len(doc) == count and doc.get_toc() == toc


def test_conversion_points_to_workspace_only_if_chapter_split_is_relevant(win, tmp_path):
    src = manual(tmp_path)
    home = win.home
    home.open([str(src)])
    home.target.setCurrentIndex(home.outputs.index("split"))
    assert "一级书签" in home.msg.text() and home.split.mode.isHidden()
    home.clear()
    home.open([str(pdf_file(tmp_path, "Plain", 3, []))])
    home.target.setCurrentIndex(home.outputs.index("split"))
    assert "一级书签" not in home.msg.text()
