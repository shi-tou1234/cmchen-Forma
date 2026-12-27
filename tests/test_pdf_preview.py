"""Read the published PDF through the same preview opened from task history."""

import pymupdf as fitz
import pytest
from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog

from forma.jobs import run
from forma.widgets import preview
from test_ui import app as app, saved_files, wait_for, win as win


def sample(folder, password=""):
    src = folder / "三页.pdf"
    with fitz.open() as doc:
        for text, color in [("Title", (1, 0, 0)), ("Rose", (0, 1, 0)), ("Rose", (0, 0, 1))]:
            page = doc.new_page(width=220, height=300)
            page.draw_rect(page.rect, color=color, fill=color)
            page.insert_text((30, 40), text, fontsize=20)
        opts = dict(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw=password)
        doc.save(src, **(opts if password else {}))
    return src


def inspect_preview(win, path, inspect, password="", *, from_history=False):
    results = []
    timer = QTimer()

    def poll():
        dialog = QApplication.activeModalWidget()
        if not dialog or not dialog.windowTitle().startswith("结果预览"):
            return
        timer.stop()
        try:
            inspect(dialog)
            results.append(True)
        except Exception as exc:
            results.append(exc)
        finally:
            dialog.reject()

    timer.timeout.connect(poll)
    timer.start(30)
    if from_history:
        win.tasks.previewbtn.click()
    else:
        preview(win, str(path), password)
    timer.stop()
    assert results
    if results[0] is not True:
        raise results[0]


def test_preview_navigates_encrypted_results_without_saving_password(win, app, tmp_path):
    src = sample(tmp_path, "session-only")
    original = src.read_bytes()

    def inspect(dialog):
        def color():
            return dialog.sheet.page.toImage().pixelColor(10, 10).name()

        assert dialog.page.maximum() == 3 and not dialog.previous.isEnabled()
        assert color() == "#ff0000"
        size = dialog.sheet.size()
        dialog.sheet.scale(1.25)
        assert dialog.sheet.height() > size.height()
        dialog.fit.click()
        assert dialog.sheet.size() == size
        dialog.next.click()
        wait_for(app, lambda: color() == "#00ff00")
        QTest.keyClick(dialog, Qt.Key_PageDown)
        wait_for(app, lambda: color() == "#0000ff")
        assert not dialog.next.isEnabled()
        QTest.keyClick(dialog, Qt.Key_G, Qt.ControlModifier)
        assert dialog.page.hasFocus()
        QTest.keyClicks(dialog.page, "1")
        QTest.keyClick(dialog.page, Qt.Key_Return)
        wait_for(app, lambda: color() == "#ff0000")
        assert not dialog.previous.isEnabled()

    inspect_preview(win, src, inspect, "session-only")
    assert src.read_bytes() == original
    assert "session-only" not in str(win.settings.value("history"))


def test_find_pages_wraps_and_clears_without_editing_the_pdf(win, app, tmp_path):
    src = sample(tmp_path)
    before = src.read_bytes()

    def inspect(dialog):
        QTest.keyClick(dialog, Qt.Key_F, Qt.ControlModifier)
        dialog.query.setText("rose")
        QTest.keyClick(dialog.query, Qt.Key_Return)
        wait_for(app, lambda: "匹配 2 页" in dialog.status.text())
        assert dialog.page.value() == 2
        dialog.next_match.click()
        wait_for(app, lambda: dialog.page.value() == 3 and dialog.sheet.isVisible())
        QTest.keyClick(dialog, Qt.Key_F3)
        wait_for(app, lambda: dialog.page.value() == 2 and dialog.sheet.isVisible())
        dialog.previous_match.click()
        wait_for(app, lambda: dialog.page.value() == 3 and dialog.sheet.isVisible())
        dialog.page.setValue(1)
        wait_for(app, dialog.sheet.isVisible)
        dialog.previous_match.click()
        wait_for(app, lambda: dialog.page.value() == 3 and dialog.sheet.isVisible())
        dialog.query.setText("missing")
        dialog.find_btn.click()
        wait_for(app, lambda: "未找到" in dialog.status.text())
        assert not dialog.next_match.isVisible()
        dialog.query.clear()
        wait_for(app, lambda: dialog.sheet.isVisible() and "未找到" not in dialog.status.text())
        assert dialog.page.value() == 3

    inspect_preview(win, src, inspect)
    assert src.read_bytes() == before


def test_new_request_supersedes_slow_page_or_search_and_can_close(win, app, tmp_path):
    src = sample(tmp_path)

    def inspect(dialog):
        dialog.page.setValue(2)
        QTest.qWait(120)
        dialog.page.setValue(3)
        wait_for(app, dialog.sheet.isVisible)
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#0000ff"
        dialog.query.setText("Rose")
        dialog.find_btn.click()
        QTest.qWait(120)
        dialog.query.setText("Title")
        dialog.find_btn.click()
        wait_for(app, lambda: "匹配 1 页" in dialog.status.text())
        assert dialog.page.value() == 1
        dialog.next.click()
        QTest.qWait(120)
        dialog.reject()
        assert not dialog.isVisible()

    inspect_preview(win, src, inspect)


def test_replaced_result_cannot_mix_new_pages_with_old_preview(win, app, tmp_path):
    src = sample(tmp_path)

    def inspect(dialog):
        src.write_bytes(b"changed")
        dialog.next.click()
        wait_for(app, lambda: "已变更" in dialog.status.text())
        assert not dialog.sheet.isVisible()

    inspect_preview(win, src, inspect)


def test_split_navigation_does_not_open_a_replacement_with_another_format(tmp_path):
    src = sample(tmp_path)
    with fitz.open(src) as pdf:
        image = pdf[0].get_pixmap().tobytes("png")
    src.write_bytes(image)
    with pytest.raises(ValueError, match="不是 PDF"):
        run(dict(paths=[src], target="probe", options={"view": "preview", "pdf_only": True}))


def test_preview_text_is_opt_in_limited_to_one_page_and_bounded(tmp_path):
    src = tmp_path / "分页文字.pdf"
    with fitz.open() as doc:
        doc.new_page().insert_text((24, 34), "Page one only")
        page = doc.new_page(width=840, height=1600)
        page.insert_text((24, 36), ("CONTENT " * 17 + "\n") * 250, fontsize=4)
        doc.save(src)
    opts = {"view": "preview", "page": 1}
    job = dict(paths=[src], target="probe", options=opts)
    assert "text" not in run(job)["items"][0]
    opts["include_text"] = True
    info = run(job)["items"][0]
    assert info["text"].startswith("CONTENT") and "Page one" not in info["text"]
    assert len(info["text"]) == 30_000 and info["text_truncated"]
    opts["page"] = 0
    info = run(job)["items"][0]
    assert info["text"] == "Page one only" and not info["text_truncated"]


def test_text_preview_respects_pdf_copy_permissions(tmp_path):
    src = tmp_path / "只读.pdf"
    with fitz.open() as doc:
        doc.new_page().insert_text((40, 50), "View only")
        doc.save(
            src,
            encryption=fitz.PDF_ENCRYPT_AES_256,
            owner_pw="owner",
            user_pw="reader",
            permissions=fitz.PDF_PERM_PRINT,
        )
    options = {"view": "preview", "include_text": True, "pw": "reader"}
    result = run(dict(paths=[src], target="probe", options=options))
    assert result["items"][0]["copy_restricted"] and "text" not in result["items"][0]
    assert result["previews"]["image"]


def test_text_preview_does_not_recreate_large_vertical_margins_with_blank_lines(tmp_path):
    src = tmp_path / "稀疏表单.pdf"
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((24, 34), "Header")
        page.insert_text((24, 700), "Footer")
        doc.save(src)
    result = run(dict(paths=[src], target="probe", options={"view": "preview", "include_text": True}))
    text = result["items"][0]["text"]
    assert text.split() == ["Header", "Footer"]
    assert "\n\n\n" not in text


def check_highlight(app, view):
    mark = view.extraSelections()[0]
    assert mark.format.background().color().name() == app.property("forma_match")
    assert mark.format.foreground().color().name() == app.property("forma_match_ink")


def test_text_panel_tracks_search_page_and_closes_without_modifying_file(win, app, tmp_path):
    src = sample(tmp_path)
    before = src.read_bytes()

    def inspect(dialog):
        assert dialog.transcript.isHidden()
        dialog.text_btn.click()
        wait_for(app, lambda: dialog.transcript.toPlainText() == "Title")
        assert dialog.transcript.isReadOnly() and dialog.sheet.isVisible()
        dialog.query.setText("Rose")
        dialog.find_btn.click()
        assert not dialog.transcript.toPlainText()
        wait_for(app, lambda: dialog.transcript.toPlainText() == "Rose")
        assert dialog.page.value() == 2 and dialog.transcript.extraSelections()
        check_highlight(app, dialog.transcript)
        dialog.resize(360, 574)
        app.processEvents()
        assert dialog.splitter.orientation() == Qt.Vertical and dialog.sheet.isVisible()
        dialog.text_btn.click()
        assert dialog.transcript.isHidden() and not dialog.transcript.toPlainText()
        assert dialog.sheet.isVisible() and dialog.page.value() == 2

    inspect_preview(win, src, inspect)
    assert src.read_bytes() == before


def test_split_preview_switches_files_and_repeats_search_only_on_active_part(
    win, app, tmp_path, monkeypatch
):
    src = sample(tmp_path)
    win.dispatch([str(src)], "convert")
    home = win.home
    home.folder.setText(str(tmp_path))
    home.target.setCurrentIndex(home.outputs.index("split"))
    home.split.every.setValue(2)
    first, second = saved_files(win, app, home.start)
    win.goto(4)
    win.tasks.table.selectRow(0)
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: ("", False))

    def inspect(dialog):
        assert dialog.files.count() == 2 and first.name in dialog.files.currentText()
        assert dialog.page.maximum() == 2 and not dialog.prev_file.isEnabled()
        dialog.query.setText("Rose")
        dialog.find_btn.click()
        wait_for(app, lambda: "匹配 1 页" in dialog.status.text())
        assert dialog.page.value() == 2
        dialog.next_file.click()
        wait_for(app, lambda: dialog.sheet.isVisible() and second.name in dialog.windowTitle())
        assert dialog.page.maximum() == 1 and not dialog.next_file.isEnabled()
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#0000ff"
        assert "匹配 1 页" in dialog.status.text()
        QTest.keyClick(dialog, Qt.Key_PageUp, Qt.ControlModifier)
        wait_for(app, lambda: dialog.sheet.isVisible() and first.name in dialog.windowTitle())
        assert dialog.page.value() == 2 and dialog.page.maximum() == 2
        second.rename(tmp_path / "移走.pdf")
        dialog.files.setCurrentIndex(1)
        wait_for(app, lambda: "正在" not in dialog.status.text())
        assert not dialog.sheet.isVisible() and dialog.prev_file.isEnabled()
        dialog.prev_file.click()
        wait_for(app, dialog.sheet.isVisible)
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#00ff00"

    inspect_preview(win, first, inspect, from_history=True)


def test_reopened_split_history_prompts_once_and_does_not_save_the_password(
    win, app, tmp_path, monkeypatch
):
    password = "only-for-this-test"
    src = sample(tmp_path, password)
    win.dispatch([str(src)], "convert")
    home = win.home
    home.folder.setText(str(tmp_path))
    home.target.setCurrentIndex(home.outputs.index("split"))
    home.password.setText(password)
    parts = saved_files(win, app, home.start)
    assert len(parts) == 3
    win.settings.sync()
    assert password not in win.settings.value("history")
    win.hide()
    other = type(win)(QSettings(win.settings.fileName(), QSettings.IniFormat))
    if app.platformName() != "offscreen":
        other.setAttribute(Qt.WA_DontShowOnScreen)
    other.show()
    other.goto(4)
    other.tasks.table.selectRow(0)
    prompts = []

    def enter(*args):
        prompts.append(True)
        return password, True

    def inspect(dialog):
        assert dialog.files.count() == 3
        dialog.next_file.click()
        QTest.qWait(110)
        dialog.next_file.click()
        wait_for(app, dialog.sheet.isVisible)
        assert parts[-1].name in dialog.windowTitle()
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#0000ff"

    monkeypatch.setattr(QInputDialog, "getText", enter)
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: ("", False))
    try:
        inspect_preview(other, parts[0], inspect, from_history=True)
        assert prompts == [True]
        assert password not in other.settings.value("history")
    finally:
        other.close()
