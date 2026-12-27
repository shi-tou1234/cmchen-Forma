"""Window notices must release deferred reads and keep active tasks reachable."""

import weakref

import pytest

from test_ui import app as app, wait_for, win as win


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
