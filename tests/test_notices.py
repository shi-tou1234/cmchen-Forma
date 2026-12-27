"""Window notices must release deferred reads and keep active tasks reachable."""

import gc
import weakref

import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from forma import ui, widgets
from test_ui import app as app, sample_pdf, wait_for, win as win


@pytest.mark.parametrize("auto_close", [False, True])
def test_dismissing_a_notice_releases_the_pending_result(win, app, auto_close):
    class Result:
        pass

    held = Result()
    ref = weakref.ref(held)
    applied = []
    win.message(
        "保留的读取结果", "返回", lambda data=held: applied.append(data), 30 if auto_close else 0, owner=held
    )
    del held
    assert win.notice.isVisible() and ref() is not None
    if not auto_close:
        win.notice_close.click()
    wait_for(app, lambda: win.notice.isHidden())
    assert ref() is None and win.notice_fn is None and win.notice_owner is None
    assert not win.notice_label.text() and not win.notice_label.toolTip()
    assert not win.notice_label.accessibleName() and not win.dismiss.isActive()
    win.activate_notice()
    assert not applied


def test_a_notice_action_can_install_another_action_without_running_twice(win):
    actions = []

    def resume():
        actions.append("继续")
        win.message("下一份", "查看", lambda: actions.append("查看"))

    win.message("已读取", "继续", resume)
    win.notice_action.click()
    assert actions == ["继续"] and win.notice.isVisible() and win.notice_label.text() == "下一份"
    win.notice_action.click()
    win.activate_notice()
    assert actions == ["继续", "查看"] and not win.notice.isVisible()


@pytest.mark.parametrize("width", [360, 1160])
def test_read_every_import_error_inline_without_moving_the_page(win, app, monkeypatch, width):
    dialogs = []
    monkeypatch.setattr(ui, "warn", lambda *args: dialogs.append(args))
    win.resize(width, 640)
    app.processEvents()
    before = win.stack.geometry()
    win.nav[0].setFocus()
    errors = [{"path": f"私人目录/第{i}份.pdf", "error": "文件内容不完整，请重新下载"} for i in range(120)]
    errors[-1]["error"] = "请检查 <b>最后一份</b> 文件"
    win.home.loaded({"items": errors})
    app.processEvents()
    assert win.nav[0].hasFocus() and win.notice_action.text() == "查看原因"
    assert win.dismiss.isActive()
    win.notice_action.click()
    app.processEvents()
    assert not dialogs and QApplication.activeModalWidget() is None
    details = win.notice_details
    assert details.isVisible() and details.isReadOnly() and details.hasFocus()
    assert details.accessibleName() and win.notice_action.text() == "收起"
    assert not win.dismiss.isActive() and details.toPlainText().endswith(errors[-1]["error"])
    assert "私人目录" not in details.toPlainText()
    assert "最后一份" not in win.notice_label.toolTip()
    assert win.width() == width and win.stack.geometry() == before
    assert before.contains(details.geometry()) and details.horizontalScrollBar().maximum() == 0
    QTest.keyClick(details, Qt.Key_End, Qt.ControlModifier)
    scroll = details.verticalScrollBar()
    assert scroll.value() > 0 and details.textCursor().atEnd()
    assert details.viewport().rect().contains(details.cursorRect().center())
    QTest.keyClick(details, Qt.Key_Escape)
    assert details.isHidden() and win.notice_action.hasFocus() and win.dismiss.isActive()
    assert win.notice_action.text() == "查看原因"
    QTest.keyClick(win.notice_action, Qt.Key_Space)
    assert details.isVisible() and scroll.value() == 0
    win.notice_close.click()
    assert details.isHidden() and not details.toPlainText() and win.notice.isHidden()
    assert win.stack.geometry() == before


def test_new_notice_and_navigation_retire_expanded_reasons(win, app, monkeypatch):
    monkeypatch.setattr(ui, "warn", lambda *_: pytest.fail("unexpected modal warning"))
    win.message("未能保存", details="第一份的原因", timeout=0)
    win.notice_action.click()
    win.message("未能打开", details="第二份的原因", timeout=0)
    assert win.notice_details.isHidden() and win.notice_action.text() == "查看原因"
    win.notice_action.click()
    assert win.notice_details.toPlainText() == "第二份的原因"
    win.notice_action.click()
    assert win.notice_details.isHidden() and not win.dismiss.isActive()
    win.notice_action.click()
    win.goto(5)
    app.processEvents()
    assert win.notice_details.isHidden() and not win.notice_details.toPlainText()
    assert win.notice.isHidden() and win.status.isEnabled()
    actions = []
    win.message("未能保存", details="旧消息")
    win.notice_action.click()
    win.message("正在读取", "取消", lambda: actions.append(True), timeout=0)
    assert win.notice_details.isHidden() and not win.notice_details.toPlainText()
    win.notice_action.click()
    assert actions == [True] and win.notice.isHidden()


def test_invalid_save_and_missing_result_warn_in_place(win, app, monkeypatch):
    monkeypatch.setattr(ui.QMessageBox, "exec", lambda *_: pytest.fail("unexpected modal warning"))
    win.nav[0].setFocus()
    win.enqueue([{"name": "保留?.png"}])
    app.processEvents()
    assert not win.tasks.rows and win.nav[0].hasFocus()
    assert win.notice.isVisible() and "有效的文件名" in win.notice_label.text()
    win.goto(4)
    win.tasks.pack()
    assert win.notice_label.text() == "结果文件已不存在"
    assert win.stack.currentWidget() == win.tasks


@pytest.mark.parametrize("width, with_new", [(360, True), (1160, False)])
def test_skipped_duplicates_and_failures_keep_both_actions(win, app, width, with_new):
    win.resize(width, 640)
    home = win.home
    original = dict(path="材料/清单.png", kind="png", bytes=90, mtime=8)
    extra = dict(original, path="材料/手册.png")
    broken = dict(path="私人目录/签单.pdf", error="文件为空，请重新下载。")
    home.loaded({"items": [original.copy()]})
    home.table.selectRow(0)
    home.target.setCurrentIndex(home.outputs.index("webp"))
    items = [original.copy(), broken, *([extra] if with_new else [])]
    home.loaded({"items": items})
    app.processEvents()
    expected = [original["path"]] + ([extra["path"]] if with_new else [])
    assert [item["path"] for item in home.items] == expected
    assert "重复" in win.notice_label.text() and "未打开" in win.notice_label.text()
    assert win.notice_action.isVisible() and win.notice_action.text() == "查看原因"
    assert win.notice_extra.isVisible() and win.notice_extra.text() == "仍然添加"
    assert "1 个重复文件" in win.notice_extra.toolTip() == win.notice_extra.accessibleDescription()
    assert win.width() == width and win.notice_label.width() > 0
    win.notice_action.click()
    details = win.notice_details.toPlainText()
    assert "签单.pdf" in details and "文件为空" in details and "私人目录" not in details
    assert "清单.png" in details and "重复" in details
    win.notice_extra.click()
    app.processEvents()
    assert [item["path"] for item in home.items] == [*expected, original["path"]]
    assert home.indices() == [0] and home.target.currentData() == "webp"
    assert win.notice_extra.isHidden() and win.notice_details.isHidden()
    assert "签单.pdf" in win.notice_details.reasons and "清单.png" not in win.notice_details.reasons
    win.notice_close.click()
    assert not win.notice_fn and not win.notice_details.reasons


def test_failed_only_import_shows_full_count_and_not_just_the_first_name(win):
    win.home.loaded({"items": [dict(path=f"记录{i}.txt", error="文件为空") for i in range(3)]})
    assert win.notice_label.text() == "3 个文件未能打开"
    win.notice_action.click()
    assert len(win.notice_details.toPlainText().splitlines()) == 3
    assert not win.home.items and not win.notice_extra.isVisible()


def test_full_mixed_batch_counts_fit_and_repeated_action_is_retired_on_close(win, app):
    win.resize(360, 640)
    win.set_motion(True)
    app.processEvents()
    existing = dict(path="清单.png", kind="png", bytes=90, mtime=8)
    win.home.loaded({"items": [existing]})
    repeated = [existing.copy() for _ in range(251)]
    bad = [dict(path=f"清单{i}.pdf", error="文件为空") for i in range(249)]
    win.home.loaded({"items": repeated + bad})
    app.processEvents()
    label = win.notice_label
    assert "251" in label.text() and "249" in label.text()
    assert label.fontMetrics().horizontalAdvance(label.text()) <= label.width()
    assert win.notice_extra.isVisible() and win.notice_fn
    win.notice_close.click()
    assert win.notice_fn is None and not win.notice_details.reasons
    assert len(win.home.items) == 1
    win.message("另一项操作", "撤销", lambda: None)
    assert win.notice_extra.isHidden() and win.notice_icon.isVisible()
    assert not win.notice_extra.toolTip() and not win.notice_extra.accessibleDescription()
    assert win.notice_action.text() == "撤销"


def test_wrapped_names_do_not_need_sideways_scrolling(win, app):
    win.set_motion(True)
    win.resize(360, 640)
    app.processEvents()
    win.message("2 未打开", details=(
        "发票副本.pdf · PDF 无法读取，请检查文件是否完整或重新下载。\n"
        "项目说明.docx · 文档包损坏或内容不完整，请重新下载或另存一份。\n"
        "材料清单.pdf · 重复文件，已跳过"
    ))
    win.notice_action.click()
    app.processEvents()
    view = win.notice_details
    assert not view.horizontalScrollBar().isVisible() and view.horizontalScrollBar().maximum() == 0


def test_only_offer_details_when_more_is_available_and_follow_resizing(win, app, monkeypatch):
    monkeypatch.setattr(ui.QMessageBox, "exec", lambda *_: pytest.fail("unexpected modal warning"))
    win.resize(1160, 760)
    app.processEvents()
    reason = "至少保留一页。需要重新开始时，请点「换一份」。"
    ui.warn(win.pdf, reason)
    app.processEvents()
    assert win.notice.isVisible() and win.notice_action.isHidden()
    win.resize(360, 640)
    app.processEvents()
    assert win.notice_action.isVisible()
    win.notice_action.click()
    app.processEvents()
    details = win.notice_details
    assert details.hasFocus() and details.toPlainText() == reason
    for width in (360, 1160, 410):
        win.resize(width, 640)
        app.processEvents()
        rect = details.geometry()
        assert rect.left() == win.stack.contentsRect().left()
        assert rect.right() == win.stack.contentsRect().right()
        assert rect.bottom() == win.stack.contentsRect().bottom()
        assert win.notice_action.isVisible() and win.notice_action.text() == "收起"
    win.resize(1160, 760)
    app.processEvents()
    QTest.keyClick(details, Qt.Key_Escape)
    app.processEvents()
    assert details.isHidden() and win.notice_action.isHidden() and win.notice_close.hasFocus()
    ui.warn(win, "请先勾选当前图层")
    win.resize(360, 640)
    app.processEvents()
    assert win.notice_action.isHidden()
    win.message("未能打开", details="请先关闭原程序，再试一次。")
    assert win.notice_action.isVisible()


@pytest.mark.parametrize("width", [360, 1160])
def test_error_list_starts_and_scrolls_on_whole_lines(win, app, width):
    win.resize(width, 640)
    win.set_motion(True)
    app.processEvents()
    win.message("文件未能打开", details="\n".join(f"第 {n} 份 · 文件为空" for n in range(30)))
    win.notice_action.click()
    details = win.notice_details
    app.processEvents()
    for _ in range(2):
        block = details.firstVisibleBlock()
        count = 0
        visible = details.viewport().rect()
        while block.isValid():
            bounds = details.blockBoundingGeometry(block).translated(details.contentOffset()).toRect()
            if bounds.top() > visible.bottom():
                break
            assert bounds.top() >= visible.top() and bounds.bottom() <= visible.bottom()
            count += 1
            block = block.next()
        assert count >= 5
        QTest.keyClick(details, Qt.Key_PageDown)


def test_page_and_layer_warnings_keep_the_current_document(win, app, tmp_path, monkeypatch):
    monkeypatch.setattr(ui.QMessageBox, "exec", lambda *_: pytest.fail("unexpected modal warning"))
    win.import_paths([sample_pdf(tmp_path)], "pdf")
    wait_for(app, lambda: win.reader is None and not win.pdf.loading)
    pages = win.pdf.pages
    pages.selectAll()
    count = pages.count()
    win.pdf.delete()
    assert pages.count() == count == len(pages.selectedItems())
    assert "至少保留一页" in win.notice_label.text()
    path = tmp_path / "图层.png"
    Image.new("RGB", (20, 20), "white").save(path)
    win.import_paths([str(path)], "image")
    wait_for(app, lambda: win.reader is None)
    editor = win.editor
    editor.set_tool("brush")
    editor.list.item(0).setCheckState(Qt.Unchecked)
    assert not editor.layers[0].visible
    original = editor.state()
    editor.perform((2, 2), (5, 5), [(2, 2)])
    assert win.notice_label.text() == "请先勾选当前图层"
    assert editor.state() == original and win.stack.currentWidget() == editor


def test_background_completions_preserve_the_reading_position_and_live_queue(win, app):
    win.resize(360, 640)
    win.set_motion(True)
    app.processEvents()
    waiting = {"state": "等待中"}
    win.tasks.rows.append(waiting)
    try:
        win.queue_status()
        assert win.status.isEnabled() and win.view_tasks.isVisible()
        errors = "\n".join(f"文件 {i} 无法打开，请检查所在目录。" for i in range(80))
        win.message("80 个文件未能打开", details=errors)
        win.notice_action.click()
        app.processEvents()
        details = win.notice_details
        assert not win.status.isEnabled() and details.hasFocus()
        QTest.keyClick(details, Qt.Key_PageDown)
        position = details.verticalScrollBar().value()
        assert position > 0
        for row in (
            {"state": "已完成", "paths": ["另一份.png"], "note": ""},
            {"state": "失败", "note": "保存位置已移动"},
            {"state": "已取消", "note": "任务已取消"},
        ):
            win.completed(row)
            win.queue_status()
            app.processEvents()
            assert details.isVisible() and details.hasFocus() and details.toPlainText() == errors
            assert details.verticalScrollBar().value() == position
            assert not win.dismiss.isActive()
        win.notice_close.click()
        assert win.status.isEnabled() and win.view_tasks.isVisible() and details.isHidden()
        assert "剩余 1 项" in win.status_text.text()
        win.view_tasks.click()
        assert win.stack.currentWidget() == win.tasks
    finally:
        win.tasks.rows.remove(waiting)
        win.queue_status()


def observe_results(monkeypatch, view):
    class Result(dict):
        pass

    refs = []
    read = widgets.run

    def observe(job, *args):
        data = read(job, *args)
        if job["options"].get("view") != view:
            return data
        result = Result(data)
        refs.append(weakref.ref(result))
        return result

    monkeypatch.setattr(widgets, "run", observe)
    return refs


def test_closing_return_notice_releases_import_and_keeps_dirty_canvas(win, app, tmp_path, monkeypatch):
    first, second = tmp_path / "底图.png", tmp_path / "另一张.png"
    Image.new("RGB", (30, 40), "white").save(first)
    Image.new("RGB", (240, 180), "teal").save(second)
    win.import_paths([str(first)], "image")
    wait_for(app, lambda: win.reader is None)
    win.editor.sliders[0].setValue(15)
    original = win.editor.state()
    refs = observe_results(monkeypatch, "image")
    win.import_paths([str(second)], "image")
    win.goto(5)
    wait_for(app, lambda: win.reader is None)
    assert win.notice_action.text() == "返回" and refs[0]() is not None
    win.notice_close.click()
    app.processEvents()
    gc.collect()
    assert refs[0]() is None and win.stack.currentIndex() == 5
    assert win.editor.source == str(first) and win.editor.state() == original and win.editor.dirty()


def test_pdf_workspace_keeps_only_the_display_pixmap_after_each_read(win, app, tmp_path, monkeypatch):
    refs = observe_results(monkeypatch, "page")
    win.import_paths([sample_pdf(tmp_path)], "pdf")
    wait_for(app, lambda: win.reader is None)
    view = win.pdf
    for page in (0, 2, 1):
        view.pages.setCurrentRow(page)
        wait_for(app, lambda: view.cached and view.cached[0][1] == page and not view.loading)
        assert not view.cached[1].isNull()
        gc.collect()
        assert refs and all(ref() is None for ref in refs)
    assert len(refs) >= 3
