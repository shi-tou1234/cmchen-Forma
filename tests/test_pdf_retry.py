"""A failed page should not strand the reader or mix two saved PDFs."""

import os

import pymupdf as fitz
import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QInputDialog, QLineEdit

from forma.jobs import run
from test_pdf_preview import inspect_preview, sample
from test_ui import app as app, saved_files, wait_for, win as win


def manual(folder, pages, password="", *, copy=True):
    src = folder / "复核手册.pdf"
    with fitz.open() as doc:
        for text in pages:
            doc.new_page(width=220, height=300).insert_text((25, 40), text, fontsize=15)
        doc.set_toc([[1, f"目录 {text}", i] for i, text in enumerate(pages, 1)])
        opts = {}
        if password:
            opts = dict(
                encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw=password,
                permissions=fitz.PDF_PERM_PRINT | (fitz.PDF_PERM_COPY if copy else 0),
            )
        doc.save(src, **opts)
    return src


def completed(dialog):
    return not dialog.delay.isActive() and not dialog.worker


def test_missing_pdf_is_reported_even_when_a_timestamp_was_supplied(tmp_path):
    path = tmp_path / "不存在.pdf"
    opts = dict(view="preview", pdf_only=True)
    for mtimes in [None, [123]]:
        with pytest.raises(ValueError, match="PDF 已移动或不存在"):
            run(dict(paths=[path], target="probe", mtimes=mtimes, options=opts))


def test_retry_discards_the_old_page_matches_and_outline_before_reading_a_replacement(win, app, tmp_path):
    src = manual(tmp_path, ["Intro", "Old Rose", "Last Rose"])

    def inspect(dialog):
        dialog.text_btn.click()
        dialog.query.setText("Rose")
        dialog.find_btn.click()
        wait_for(app, lambda: dialog.transcript.toPlainText() == "Old Rose")
        assert dialog.matches == [1, 2] and dialog.transcript.extraSelections()
        assert dialog.bookmarks.currentData() == 2
        old = src.stat().st_mtime_ns
        manual(tmp_path, ["First Rose"])
        os.utime(src, ns=(old + 2_000_000_000,) * 2)
        changed = src.read_bytes()
        dialog.next.click()
        wait_for(app, lambda: "已变更" in dialog.status.text())
        assert not dialog.matches and not dialog.next_match.isVisible()
        assert dialog.sheet.page.isNull() and not dialog.splitter.isVisible()
        assert not dialog.transcript.toPlainText() and not dialog.transcript.extraSelections()
        assert not dialog.bookmarks.count() and not dialog.bookmark_bar.isVisible()
        assert not dialog.page.isEnabled() and not dialog.next.isEnabled() and not dialog.previous.isEnabled()
        assert not dialog.fit.isEnabled() and not dialog.text_btn.isEnabled()
        assert dialog.retry.isVisible() and dialog.retry.isEnabled()
        for key in (Qt.Key_PageUp, Qt.Key_PageDown, Qt.Key_F3):
            QTest.keyClick(dialog, key)
        assert completed(dialog) and dialog.versions[str(src)].mtime == old
        QTest.keyClick(dialog, Qt.Key_F5)
        wait_for(app, lambda: dialog.transcript.toPlainText() == "First Rose")
        assert dialog.sheet.isVisible() and not dialog.retry.isVisible()
        assert dialog.page.isEnabled() and dialog.page.value() == dialog.page.maximum() == 1
        assert dialog.matches == [0] and dialog.bookmarks.count() == 1
        assert "First Rose" in dialog.bookmarks.currentText()
        assert dialog.versions[str(src)].mtime == src.stat().st_mtime_ns and dialog.fit.isEnabled()
        assert dialog.versions[str(src)].bytes == len(changed)
        assert src.read_bytes() == changed

    inspect_preview(win, src, inspect)


def test_split_history_keeps_the_first_slot_when_the_file_is_missing(win, app, tmp_path, monkeypatch):
    prompts = []
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a: (prompts.append(True), False))
    win.home.open([str(sample(tmp_path))])
    win.home.folder.setText(str(tmp_path))
    win.home.target.setCurrentIndex(win.home.outputs.index("split"))
    first, second, third = saved_files(win, app, win.home.start)
    moved = first.rename(tmp_path / "临时移走.pdf")
    win.goto(4)
    win.tasks.table.selectRow(0)
    win.resize(360, 600)
    win.dark.setCurrentIndex(1)

    def inspect(dialog):
        wait_for(app, lambda: completed(dialog))
        assert dialog.width() <= 360 and dialog.height() <= 600
        assert dialog.retry.isVisible() and "移动" in dialog.status.text()
        assert not any(w.isVisible() for w in (dialog.query, dialog.text_btn, dialog.page, dialog.fit))
        assert dialog.files.count() == 3 and first.name in dialog.files.currentText()
        assert not dialog.prev_file.isEnabled() and dialog.next_file.isEnabled()
        QTest.keyClick(dialog, Qt.Key_PageDown, Qt.ControlModifier)
        wait_for(app, dialog.sheet.isVisible)
        assert second.name in dialog.windowTitle() and not dialog.retry.isVisible()
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#00ff00"
        dialog.prev_file.click()
        wait_for(app, lambda: dialog.retry.isVisible() and completed(dialog))
        moved.rename(first)
        dialog.retry.click()
        wait_for(app, dialog.sheet.isVisible)
        assert all(w.isVisible() for w in (dialog.query, dialog.text_btn, dialog.page, dialog.fit))
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#ff0000"
        assert dialog.files.currentIndex() == 0 and third.exists()

    inspect_preview(win, first, inspect, from_history=True)
    assert prompts == []


def test_first_pdf_replaced_with_an_image_never_opens_the_image_reader(win, app, tmp_path):
    path = tmp_path / "复核手册.pdf"
    Image.new("RGB", (42, 27), "teal").save(path, format="PNG")

    def inspect(dialog):
        assert "不是 PDF" in dialog.status.text() and dialog.retry.isVisible()
        assert not dialog.sheet.isVisible()
        manual(tmp_path, ["Restored"])
        dialog.retry.click()
        wait_for(app, dialog.sheet.isVisible)
        assert "Restored" in dialog.bookmarks.currentText()

    inspect_preview(win, path, inspect)


def test_password_retry_stays_in_the_preview_and_respects_updated_copy_rights(win, app, tmp_path, monkeypatch):
    src = manual(tmp_path, ["Before"])
    win.resize(360, 600)
    win.dark.setCurrentIndex(1)
    app.processEvents()
    prompts = []
    monkeypatch.setattr(QInputDialog, "getText", lambda *a: (prompts.append(True), False))
    secret = "temporary-reader"
    dialogs = []

    def inspect(dialog):
        dialogs.append(dialog)
        dialog.text_btn.click()
        wait_for(app, lambda: dialog.transcript.toPlainText() == "Before")
        old = src.stat().st_mtime_ns
        manual(tmp_path, ["After"], secret, copy=False)
        os.utime(src, ns=(old + 2_000_000_000,) * 2)
        dialog.text_btn.click()
        dialog.text_btn.click()
        wait_for(app, lambda: "已变更" in dialog.status.text())
        dialog.retry.click()
        wait_for(app, lambda: completed(dialog) and "密码" in dialog.status.text())
        assert dialog.password.isVisible() and dialog.password.echoMode() == QLineEdit.Password
        hint_width = dialog.password.fontMetrics().horizontalAdvance(dialog.password.placeholderText())
        assert dialog.width() <= 360 and dialog.password.width() >= hint_width + 28
        assert not dialog.retry.isEnabled()
        dialog.password.setText("wrong")
        dialog.retry.click()
        assert not dialog.password.text()
        wait_for(app, lambda: completed(dialog) and dialog.password.isVisible())
        assert not dialog.transcript.toPlainText() and "wrong" not in dialog.status.text()
        dialog.password.setText(secret)
        QTest.keyClick(dialog.password, Qt.Key_Return)
        wait_for(app, dialog.sheet.isVisible)
        assert not dialog.password.text() and dialog.password.isHidden()
        assert not dialog.transcript.toPlainText() and "限制复制" in dialog.transcript.placeholderText()
        assert "After" in dialog.bookmarks.currentText()

    inspect_preview(win, src, inspect)
    assert prompts == [] and secret not in str(win.settings.value("history"))
    assert not dialogs[0].pw


def test_initial_mistyped_password_does_not_reopen_the_prompt(win, app, tmp_path, monkeypatch):
    secret = "current-reader"
    src = manual(tmp_path, ["Review"], secret)
    prompts = []

    def enter(*args):
        prompts.append(True)
        return "mistyped", len(prompts) == 1

    def inspect(dialog):
        assert dialog.password.isVisible() and not dialog.password.text()
        dialog.password.setText(secret)
        dialog.retry.click()
        wait_for(app, dialog.sheet.isVisible)
        assert "Review" in dialog.bookmarks.currentText()

    monkeypatch.setattr(QInputDialog, "getText", enter)
    inspect_preview(win, src, inspect)
    assert len(prompts) == 1 and secret not in str(win.settings.value("history"))


def test_later_locked_part_can_unlock_the_series_if_the_first_is_missing(win, app, tmp_path, monkeypatch):
    secret = "series-reader"
    src = sample(tmp_path, secret)
    win.home.open([str(src)])
    win.home.folder.setText(str(tmp_path))
    win.home.target.setCurrentIndex(win.home.outputs.index("split"))
    win.home.password.setText(secret)
    first, second, third = saved_files(win, app, win.home.start)
    moved = first.rename(tmp_path / "暂存.pdf")
    win.goto(4)
    win.tasks.table.selectRow(0)
    # Simulate reopening a persisted task, which contains paths but no job or password.
    record = {"split": True, "paths": list(map(str, (first, second, third)))}
    monkeypatch.setattr(win.tasks, "chosen", lambda: record)
    prompts = []
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: (prompts.append(True), False))
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (prompts.append(True), False))

    def inspect(dialog):
        assert dialog.retry.isVisible() and not dialog.password.isVisible()
        dialog.next_file.click()
        wait_for(app, lambda: completed(dialog))
        assert dialog.password.isVisible()
        dialog.password.setText("unfinished")
        dialog.next_file.click()
        assert not dialog.password.text()
        wait_for(app, lambda: completed(dialog))
        assert dialog.password.isVisible() and not dialog.retry.isEnabled()
        dialog.password.setText(secret)
        dialog.retry.click()
        wait_for(app, dialog.sheet.isVisible)
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#0000ff"
        moved.rename(first)
        dialog.files.setCurrentIndex(0)
        wait_for(app, lambda: completed(dialog))
        assert dialog.sheet.isVisible() and not dialog.password.text()
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#ff0000"

    inspect_preview(win, first, inspect, from_history=True)
    assert not prompts and secret not in str(win.settings.value("history"))


def test_pdf_zoom_shortcuts_match_image_results_and_stop_while_loading(win, app, tmp_path):
    src = sample(tmp_path)

    def inspect(dialog):
        for key, zoom in [(Qt.Key_Equal, 1.25), (Qt.Key_Minus, 1), (Qt.Key_Plus, 1.25), (Qt.Key_0, 1)]:
            QTest.keyClick(dialog, key, Qt.ControlModifier)
            assert dialog.sheet.zoom == zoom
        dialog.next.click()
        assert not dialog.fit.isEnabled()
        QTest.keyClick(dialog, Qt.Key_Equal, Qt.ControlModifier)
        assert dialog.sheet.zoom == 1
        wait_for(app, dialog.sheet.isVisible)
        assert dialog.fit.isEnabled()

    inspect_preview(win, src, inspect)


def test_wide_preview_can_shrink_to_one_column_in_one_resize(win, app, tmp_path):
    src = manual(tmp_path, ["First", "Second"])

    def inspect(dialog):
        dialog.text_btn.click()
        wait_for(app, lambda: dialog.transcript.toPlainText() == "First")
        for width in (860, 360, 720, 360):
            dialog.resize(width, 574)
            app.processEvents()
            assert dialog.width() == width
            bookmarks, search = dialog.bookmark_bar.geometry(), dialog.search_bar.geometry()
            assert dialog.bookmarks.width() > 120 and dialog.query.width() > 100
            if width < 660:
                assert bookmarks.bottom() < search.top()
                assert dialog.splitter.orientation() == Qt.Vertical
            else:
                assert bookmarks.right() < search.left()
                assert dialog.splitter.orientation() == Qt.Horizontal

    inspect_preview(win, src, inspect)
