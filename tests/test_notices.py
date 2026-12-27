"""Window notices must release deferred reads and keep active tasks reachable."""

import gc
import weakref

import pytest
from PIL import Image

from forma import widgets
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
