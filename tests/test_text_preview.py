"""Use the saved text through the same preview as the history page."""

from docx import Document
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QInputDialog

from test_pdf_preview import check_highlight, inspect_preview
from test_ui import app as app, saved_files, wait_for, win as win


def ready(dialog):
    return not dialog.delay.isActive() and not dialog.worker


def key(dialog, key, modifier=Qt.NoModifier):
    QTest.keyClick(dialog, key, modifier)


def test_text_preview_displays_complete_html_source_without_launching_a_renderer(win, app, tmp_path):
    path = tmp_path / "正文.html"
    original = '<body><a href="missing.html">页签</a><img src="picture.png"></body>'
    path.write_bytes(original.encode())

    def inspect(d):
        wait_for(app, lambda: ready(d))
        assert d.body.toPlainText() == original and d.body.isReadOnly()
        assert not d.part_bar.isVisible() and d.query.isVisible()
        assert not d.next_match.isEnabled() and not d.previous_match.isEnabled()
        assert "原文" in d.body.accessibleName() and "字符" in d.status.text()
        assert d.folder.isEnabled() and "正文.html" in d.windowTitle()

    inspect_preview(win, path, inspect)
    assert path.read_bytes() == original.encode()


def test_keyboard_search_handles_unicode_and_spanning_matches_and_clears_on_edit(win, app, tmp_path):
    path = tmp_path / "核对.md"
    needle = "🌼[B].样本"
    text = "🇨🇳\n" + "甲\n" * 14_997 + needle + "\n" + "乙\n" * 15_001 + needle.lower()
    path.write_bytes(text.replace("\n", "\r\n").encode("utf-16"))
    win.resize(360, 600)
    win.dark.setCurrentIndex(1)
    win.set_motion(True)
    app.processEvents()

    def inspect(d):
        def hit():
            marks = d.body.extraSelections()
            return marks[0].cursor.selectedText() if marks else ""

        wait_for(app, lambda: ready(d))
        assert d.width() <= 360 and d.height() <= 600
        assert d.body.toPlainText() == text[:30_000] and d.part.maximum() == 3
        assert d.part_bar.isVisible() and not d.previous.isEnabled()
        key(d, Qt.Key_F, Qt.ControlModifier)
        assert d.query.hasFocus()
        d.query.setText(needle)
        key(d.query, Qt.Key_Return)
        wait_for(app, lambda: ready(d))
        assert hit() == needle and d.part.value() == 1
        check_highlight(app, d.body)
        assert "行" in d.status.text() and len(d.body.toPlainText()) <= 30_000
        key(d, Qt.Key_F3)
        wait_for(app, lambda: ready(d))
        assert d.part.value() == 3 and not d.next.isEnabled()
        assert hit() == needle.lower()
        key(d, Qt.Key_F3)
        wait_for(app, lambda: ready(d))
        assert hit() == needle and "开头" in d.status.text()
        key(d, Qt.Key_F3, Qt.ShiftModifier)
        wait_for(app, lambda: ready(d))
        assert hit() == needle.lower() and "末尾" in d.status.text()
        d.query.setText("missing")
        assert not hit()
        d.next_match.click()
        wait_for(app, lambda: ready(d))
        assert "未找到" in d.status.text() and d.part.value() == 3
        d.query.clear()
        assert "未找到" not in d.status.text()
        key(d, Qt.Key_G, Qt.ControlModifier)
        assert d.part.hasFocus()
        QTest.keyClicks(d.part, "2")
        key(d.part, Qt.Key_Return)
        wait_for(app, lambda: ready(d))
        assert d.part.value() == 2 and d.body.toPlainText() == text[30_000:60_000]
        key(d, Qt.Key_PageUp, Qt.ControlModifier)
        wait_for(app, lambda: ready(d))
        assert d.part.value() == 1 and d.body.toPlainText() == text[:30_000]
        assert d.width() <= 360 and d.query.width() > 100

    inspect_preview(win, path, inspect)
    assert needle not in win.settings.value("history", "")


def test_file_change_clears_stale_text_and_requires_explicit_retry(win, app, tmp_path):
    path = tmp_path / "日志.txt"
    path.write_bytes(b"row\n" * 10_000)

    def inspect(d):
        wait_for(app, lambda: ready(d))
        old = d.versions[str(path)]
        assert old.mtime == path.stat().st_mtime_ns and old.bytes == 40_000
        path.write_bytes("新数据".encode())
        d.next.click()
        assert not d.body.toPlainText()
        wait_for(app, lambda: ready(d))
        assert "已变更" in d.status.text() and d.retry.isVisible()
        assert d.versions[str(path)] == old and not d.body.isVisible()
        assert not d.part_bar.isVisible() and not d.query.isVisible()
        key(d, Qt.Key_F5)
        wait_for(app, lambda: ready(d))
        assert d.body.toPlainText() == "新数据" and not d.retry.isVisible()
        assert d.part.maximum() == 1 and not d.part_bar.isVisible()

    inspect_preview(win, path, inspect)


def test_new_query_supersedes_a_slow_search_and_closing_cancels_pending_work(win, app, tmp_path):
    path = tmp_path / "索引.txt"
    path.write_bytes(b"old\n" + b"abc\n" * 22_000 + b"new")

    def inspect(d):
        wait_for(app, lambda: ready(d))
        d.query.setText("old")
        d.next_match.click()
        QTest.qWait(105)
        d.query.setText("new")
        d.next_match.click()
        wait_for(app, lambda: ready(d))
        assert d.body.extraSelections()[0].cursor.selectedText() == "new"
        assert d.part.value() == 3 and "old" not in d.body.toPlainText()
        d.previous.click()
        QTest.qWait(100)
        d.reject()
        assert not d.body.toPlainText() and not d.query.text() and ready(d)

    inspect_preview(win, path, inspect)


def test_repeated_enter_during_lookup_cannot_reset_the_search_to_the_first_hit(win, app, tmp_path):
    path = tmp_path / "样本.md"
    path.write_bytes(b"report\nsecond report\nthird report")

    def inspect(d):
        wait_for(app, lambda: ready(d))
        d.query.setText("report")
        key(d.query, Qt.Key_Return)
        wait_for(app, lambda: ready(d))
        assert d.match == [0, 6]
        key(d.query, Qt.Key_Return)
        key(d.query, Qt.Key_Return)
        wait_for(app, lambda: ready(d))
        assert d.match == [14, 20] and d.next_match.isEnabled()
        key(d.body, Qt.Key_F3, Qt.ShiftModifier)
        key(d.body, Qt.Key_F3, Qt.ShiftModifier)
        wait_for(app, lambda: ready(d))
        assert d.match == [0, 6] and d.previous_match.isEnabled()
        # Close via a plain key so QTest does not leave Shift active in the next table.
        key(d.body, Qt.Key_Escape)
        assert not d.isVisible() and not d.query.text()

    inspect_preview(win, path, inspect)


def test_renamed_text_series_bypasses_file_picker_and_recovers_missing_first(win, app, tmp_path, monkeypatch):
    first, second = tmp_path / "记录一.txt", tmp_path / "记录二.md"
    second.write_bytes("# 文件二\n资料复核".encode())
    prompts = []
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (prompts.append(True), False))
    win.goto(4)
    win.tasks.add(dict(title="重命名", state="已完成", before=800, note="", paths=[str(first), str(second)]))
    win.tasks.persist()
    history = win.settings.value("history")
    assert second.name in history
    win.tasks.table.selectRow(0)
    assert win.tasks.previewbtn.isEnabled() and win.tasks.chosen()["paths"] == [str(first), str(second)]

    def inspect(d):
        wait_for(app, lambda: ready(d))
        assert "已移动" in d.status.text() and d.files.count() == 2
        assert d.files.isEnabled() and d.retry.isVisible()
        d.files.setCurrentIndex(1)
        wait_for(app, lambda: ready(d))
        assert d.body.toPlainText().startswith("# 文件二") and second.name in d.windowTitle()
        d.query.setText("私密查找词")
        d.files.setCurrentIndex(0)
        assert not d.body.toPlainText() and not d.query.text()
        wait_for(app, lambda: ready(d))
        first.write_bytes(b"\x89PNG\r\n\x1a\n")
        d.retry.click()
        wait_for(app, lambda: ready(d))
        assert "不是" in d.status.text() and not d.body.isVisible()
        first.write_bytes("已移回".encode())
        d.retry.click()
        wait_for(app, lambda: ready(d))
        assert d.body.toPlainText() == "已移回"

    inspect_preview(win, first, inspect, from_history=True)
    win.tasks.persist()
    assert not prompts and win.settings.value("history") == history


def test_search_actual_export_after_the_first_30000_characters(win, app, tmp_path):
    source = tmp_path / "交接手册.docx"
    book = Document()
    for i in range(1_200):
        book.add_paragraph(f"交接记录 {i:04d}  " + "附件数量和封面日期需要复核。" * 2)
    needle = "最后一行的内部说明"
    book.add_paragraph(needle)
    book.save(source)
    view = win.home
    view.open([str(source)])
    view.folder.setText(str(tmp_path))
    view.target.setCurrentIndex(view.outputs.index("txt"))
    (result,) = saved_files(win, app, view.start)
    original = result.read_bytes()
    assert original.decode("utf-8-sig").index(needle) > 30_000
    win.goto(4)
    win.tasks.table.selectRow(0)

    def inspect(d):
        wait_for(app, lambda: ready(d))
        assert d.part.maximum() > 1 and needle not in d.body.toPlainText()
        d.query.setText(needle)
        d.next_match.click()
        wait_for(app, lambda: ready(d))
        assert d.part.value() == d.part.maximum()
        assert d.body.extraSelections()[0].cursor.selectedText() == needle

    inspect_preview(win, result, inspect, from_history=True)
    assert result.read_bytes() == original and needle not in win.settings.value("history")
