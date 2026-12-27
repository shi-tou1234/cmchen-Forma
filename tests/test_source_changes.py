"""A queued operation must apply to the files the user inspected."""

import os

import pytest

from forma import engine
from forma.jobs import run
from forma.sources import source_checks, source_info
from test_ui import app as app, win as win


def replace_preserving_time(path, data):
    info = path.stat()
    replacement = path.with_name("新副本-" + path.name)
    replacement.write_bytes(data)
    os.utime(replacement, ns=(info.st_atime_ns, info.st_mtime_ns))
    replacement.replace(path)
    assert path.stat().st_mtime_ns == info.st_mtime_ns


@pytest.mark.parametrize("same_size", [False, True])
def test_queued_rename_stops_if_one_source_was_replaced_without_touching_earlier_files(
    win, tmp_path, same_size
):
    one, two = tmp_path / "甲.txt", tmp_path / "乙.txt"
    one.write_bytes(b"first")
    two.write_bytes(b"second")
    items = engine.execute(dict(paths=[one, two], target="probe"), tmp_path)["items"]
    dest = tmp_path / "副本"
    dest.mkdir()
    existing = dest / "一.txt"
    existing.write_bytes(b"keep")
    job = win.job(items, "rename", {"names": ["一", "二"]}, "存档", str(dest))
    new = b"edit-2" if same_size else b"changed length"
    if same_size and not two.stat().st_ino:
        pytest.skip("filesystem does not expose file IDs")
    replace_preserving_time(two, new)
    with pytest.raises(ValueError, match="变更.*重新导入"):
        run(job)
    assert list(dest.iterdir()) == [existing] and existing.read_bytes() == b"keep"
    assert one.read_bytes() == b"first" and two.read_bytes() == new
    current = engine.execute(dict(paths=[one, two], target="probe"), tmp_path)["items"]
    refreshed = win.job(current, "rename", job["options"], "存档", str(dest))
    assert run(refreshed)["paths"] == [str(dest / "一 (2).txt"), str(dest / "二.txt")]
    assert (dest / "一 (2).txt").read_bytes() == b"first" and (dest / "二.txt").read_bytes() == new


def test_queued_resize_in_place_is_checked_per_file_even_when_total_bytes_match(win, tmp_path):
    paths = [tmp_path / "上午.txt", tmp_path / "下午.txt"]
    for path in paths:
        path.write_bytes(b"123456")
    items = engine.execute(dict(paths=paths, target="probe"), tmp_path)["items"]
    job = win.job(items, "pack", {}, "整理", str(tmp_path))
    for path, new in zip(paths, (b"123", b"123456789"), strict=True):
        old = path.stat()
        path.write_bytes(new)
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert sum(path.stat().st_size for path in paths) == job["before"]
    with pytest.raises(ValueError, match="变更.*重新导入"):
        run(job)
    assert not list(tmp_path.glob("*.zip"))


def test_same_file_edited_in_place_with_restored_size_and_mtime_is_rejected(tmp_path):
    path = tmp_path / "清单.txt"
    path.write_bytes(b"code-001")
    old = source_info(path)
    flags = source_checks([old])
    probe = dict(paths=[path], target="probe", options=dict(view="preview", text_only=True))
    # Merely reading the file must not invalidate a subsequent request.
    assert run(dict(probe, **flags))["items"][0]["text"] == "code-001"
    info = path.stat()
    path.write_bytes(b"code-002")
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    assert info.st_ino == path.stat().st_ino and info.st_size == path.stat().st_size
    assert info.st_mtime_ns == path.stat().st_mtime_ns
    if old["change_time"] is None:
        pytest.skip("filesystem has no change timestamp")
    with pytest.raises(ValueError, match="文本已变更"):
        run(dict(probe, **flags))
    with pytest.raises(ValueError, match="已变更.*重新导入"):
        run(dict(paths=[path], name="归档", target="rename", folder=str(tmp_path), **flags))
    assert not (tmp_path / "归档.txt").exists()
    assert run(probe)["items"][0]["text"] == "code-002"


@pytest.mark.parametrize("same_size", [True, False])
def test_ordinary_checks_remain_active_without_a_change_timestamp(tmp_path, monkeypatch, same_size):
    from forma import sources

    path = tmp_path / "样本.txt"
    path.write_bytes(b"first")
    monkeypatch.setattr(sources, "change_time", lambda *_: None)
    item = source_info(path)
    job = dict(paths=[path], target="probe", options={"view": "preview", "text_only": True}, **source_checks([item]))
    assert engine.execute(job, tmp_path)["items"][0]["text"] == "first"
    if same_size:
        if not item["file_id"]:
            pytest.skip("filesystem does not expose file IDs")
        replace_preserving_time(path, b"later")
    else:
        path.write_bytes(b"longer")
        os.utime(path, ns=(item["mtime"],) * 2)
    with pytest.raises(ValueError, match="已变更"):
        engine.execute(job, tmp_path)


def test_partial_metadata_lists_cannot_omit_the_second_source(tmp_path):
    a, b = tmp_path / "一.txt", tmp_path / "二.txt"
    a.write_bytes(b"one")
    b.write_bytes(b"two")
    attrs = source_checks([source_info(a), source_info(b)])
    for field, values in attrs.items():
        job = dict(paths=[a, b], target="pack", name="交接", **{field: values[:1]})
        with pytest.raises(ValueError, match="变更"):
            engine.execute(job, tmp_path)
    assert not list(tmp_path.glob("*.zip"))


@pytest.mark.parametrize("failure", [None, lambda *args: 0])
def test_windows_change_time_is_optional_for_old_systems_and_unsupported_volumes(tmp_path, monkeypatch, failure):
    from forma import sources

    path = tmp_path / "记录.txt"
    path.write_bytes(b"test")
    if os.name == "nt":
        monkeypatch.setattr(sources, "_stat_by_name", failure)
        assert source_info(path)["change_time"] is None
    else:
        assert source_info(path)["change_time"] == path.stat().st_ctime_ns


def test_batch_copy_discards_results_if_the_first_file_changes_while_copying_the_second(tmp_path):
    paths = [tmp_path / "甲.txt", tmp_path / "乙.txt"]
    for path in paths:
        path.write_bytes(b"initial")
    job = dict(
        paths=paths, target="rename", name="归档", options={"names": ["一", "二"]},
        **source_checks([source_info(path) for path in paths]),
    )
    work = tmp_path / "临时"
    work.mkdir()

    def after_copy(percent):
        if percent == 95:
            replace_preserving_time(paths[0], b"replaced")

    with pytest.raises(ValueError, match="已变更.*重新导入"):
        engine.execute(job, work, after_copy)
    assert paths[0].read_bytes() == b"replaced" and paths[1].read_bytes() == b"initial"


def test_changed_file_during_detection_is_rejected_without_dropping_other_imports(tmp_path, monkeypatch):
    first, second = tmp_path / "旧版.csv", tmp_path / "保留.txt"
    first.write_bytes(b"id,name\n1,ABC\n")
    second.write_bytes(b"notes")
    detect = engine.detect

    def swap_after_detection(path):
        kind = detect(path)
        if path == first:
            replace_preserving_time(path, b"new file")
        return kind

    monkeypatch.setattr(engine, "detect", swap_after_detection)
    rejected, ok = engine.execute(dict(paths=[first, second], target="probe"), tmp_path)["items"]
    assert "已变更" in rejected["error"] and "kind" not in rejected
    assert ok["path"] == str(second) and ok["kind"] == "txt"


@pytest.mark.parametrize("csv", [True, False])
def test_changed_text_with_same_time_is_rejected_before_the_next_read(tmp_path, csv, monkeypatch):
    from forma import sheets, textreader

    path = tmp_path / ("名单.csv" if csv else "名单.txt")
    path.write_bytes(b"name,id\nAnna,01\n")
    previous = source_checks([source_info(path)])
    replace_preserving_time(path, b"name,id\nAlice,02\n")
    options = dict(view="preview", csv_only=csv, text_only=not csv)
    module, name = (sheets, "read_csv_result") if csv else (textreader, "read_part")
    monkeypatch.setattr(module, name, lambda *_: pytest.fail("read replacement using old options"))
    with pytest.raises(ValueError, match="(CSV|文本)已变更.*重新读取"):
        engine.execute(dict(paths=[path], target="probe", options=options, **previous), tmp_path)


def test_same_size_exchange_while_decoding_discards_old_text(tmp_path, monkeypatch):
    from forma import textreader

    path = tmp_path / "值班表.txt"
    path.write_bytes(b"A-0001")
    if not path.stat().st_ino:
        pytest.skip("filesystem does not expose file IDs")
    read = textreader.read_part

    def replace(path, opts):
        result = read(path, opts)
        replace_preserving_time(path, b"B-0002")
        return result

    monkeypatch.setattr(textreader, "read_part", replace)
    options = dict(view="preview", text_only=True)
    with pytest.raises(ValueError, match="文本已变更.*重新读取"):
        engine.execute(dict(paths=[path], target="probe", options=options), tmp_path)


def test_pdf_workspace_drops_thumbnails_if_a_source_changed_during_the_batch(tmp_path):
    from PIL import Image

    path = tmp_path / "扫描件.png"
    Image.new("RGB", (60, 80), "blue").save(path)
    job = dict(paths=[path], target="probe", options={"view": "pdf"})

    def after_render(percent):
        if percent == 95:
            path.write_bytes(b"new scan")

    with pytest.raises(ValueError, match="已变更"):
        engine.execute(job, tmp_path, after_render)


@pytest.mark.parametrize("kind,target", [("csv", "xlsx"), ("xlsx", "csv"), ("pptx", "txt")])
def test_switching_between_imports_of_the_same_name_never_carries_private_options(
    win, tmp_path, monkeypatch, kind, target
):
    from forma import core
    from test_csv_import import csv_file
    from test_sheets import sample
    from test_slide_text import with_notes

    monkeypatch.setattr(core, "office", lambda: "present")
    if kind == "csv":
        path = csv_file(tmp_path, [["001", "2026-12-27"]])
    elif kind == "xlsx":
        path = sample(tmp_path)
    else:
        path = with_notes(tmp_path)
    if not path.stat().st_ino:
        pytest.skip("filesystem does not expose file IDs")
    job = dict(paths=[path], target="probe")
    old = engine.execute(job, tmp_path)["items"][0]
    replace_preserving_time(path, path.read_bytes())
    latest = engine.execute(job, tmp_path)["items"][0]
    assert old["mtime"] == latest["mtime"] and old["file_id"] != latest["file_id"]
    view = win.home
    view.loaded({"items": [old, latest]}, allow_duplicates=True)
    view.target.setCurrentIndex(view.outputs.index(target))
    view.table.selectRow(0)
    if kind == "csv":
        panel = view.csv_input
        panel.separator.setCurrentIndex(1)
        panel.auto.click()
    elif kind == "xlsx":
        panel = view.sheets
        panel.picker.setCurrentIndex(1)
    else:
        panel = view.slides
        panel.notes.click()
        panel.hidden.click()
    assert panel.options()
    view.table.selectRow(1)
    assert not panel.options()


@pytest.mark.parametrize("suffix", ["txt", "csv", "pdf"])
def test_preview_needs_explicit_reload_after_replacement_with_matching_mtime(win, app, tmp_path, suffix):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from test_pdf_preview import inspect_preview, sample
    from test_pdf_retry import completed, manual
    from test_ui import wait_for

    if suffix == "pdf":
        path = sample(tmp_path)
        new = manual(tmp_path, ["New page"]).read_bytes()
    elif suffix == "csv":
        path = tmp_path / "样本.csv"
        path.write_bytes(b"code,value\nA,1\n")
        new = b"code,value\nB,123\n"
    else:
        path = tmp_path / "样本.txt"
        path.write_bytes(b"x" * 40_000)
        new = b"new text"

    def inspect(dialog):
        wait_for(app, lambda: completed(dialog))
        replace_preserving_time(path, new)
        QTest.keyClick(dialog, Qt.Key_F5)
        assert completed(dialog) and str(path) in dialog.versions
        if suffix == "csv":
            dialog.separator.setCurrentIndex(1)
        else:
            dialog.next.click()
        wait_for(app, lambda: completed(dialog))
        assert dialog.retry.isVisible() and "已变更" in dialog.status.text()
        QTest.keyClick(dialog, Qt.Key_F5)
        wait_for(app, lambda: completed(dialog))
        assert not dialog.retry.isVisible() and path.read_bytes() == new
        if suffix == "pdf":
            assert dialog.page.maximum() == 1 and "New page" in dialog.bookmarks.itemText(0)
        elif suffix == "csv":
            assert "B,123" in dialog.raw.toPlainText()
        else:
            assert dialog.body.toPlainText() == "new text" and dialog.part.maximum() == 1

    inspect_preview(win, path, inspect)


def test_sheet_sample_never_reads_cells_from_a_replacement_with_the_same_time(win, app, tmp_path):
    from test_sheet_preview import select_csv
    from test_sheets import sample
    from test_ui import wait_for

    path = sample(tmp_path)
    view = win.home
    select_csv(view, path)
    replace_preserving_time(path, sample(tmp_path, "另一份", hidden_first=True).read_bytes())
    view.sample_btn.click()
    display = view.sample
    wait_for(app, lambda: not display.delay.isActive() and not display.worker)
    assert "已变更" in display.status.text() and not display.table.rowCount()


@pytest.mark.parametrize("route", ["image", "pdf", "document", "compare"])
def test_switching_workspaces_does_not_silently_open_a_different_file(
    win, app, tmp_path, monkeypatch, route
):
    from PIL import Image
    from PySide6.QtWidgets import QDialog

    from forma import widgets
    from test_pdf_preview import sample
    from test_pdf_retry import manual
    from test_ui import wait_for

    if route in ("image", "compare"):
        path = tmp_path / "原件.png"
        Image.new("RGB", (8, 8), "blue").save(path)
        other = tmp_path / "替换.png"
        Image.new("RGB", (20, 10), "teal").save(other)
        new = other.read_bytes()
    elif route == "pdf":
        path = sample(tmp_path)
        new = manual(tmp_path, ["First"]).read_bytes()
    else:
        path = tmp_path / "报告.txt"
        path.write_bytes(b"first")
        new = b"replaced draft"
    view = win.home
    view.open([str(path)])
    replace_preserving_time(path, new)
    dialogs = []
    monkeypatch.setattr(widgets, "warn", lambda parent, msg: win.message(msg))
    monkeypatch.setattr(QDialog, "exec", lambda dialog: dialogs.append(dialog.windowTitle()) or QDialog.Rejected)
    if route == "compare":
        view.target.setCurrentIndex(view.outputs.index("jpg"))
        view.compare_btn.click()
    else:
        view.inspect()
    wait_for(app, lambda: win.reader is None)
    assert not dialogs and "已变更" in win.notice_label.text()
    assert not win.editor.layers and not win.pdf.pages.count() and not win.tasks.rows
    assert path.read_bytes() == new and view.items[0]["bytes"] != len(new)


def test_pdf_retry_after_password_prompt_keeps_the_original_import_check(win, app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    from test_pdf_preview import sample
    from test_pdf_retry import manual
    from test_ui import wait_for

    path = sample(tmp_path, "key")
    alternative = manual(tmp_path, ["Not the previewed file"], password="key")
    win.home.open([str(path)])
    asked = []

    def supply(*args):
        asked.append(True)
        replace_preserving_time(path, alternative.read_bytes())
        return "key", True

    monkeypatch.setattr(QInputDialog, "getText", supply)
    win.home.inspect()
    wait_for(app, lambda: win.reader is None)
    assert asked == [True] and not win.pdf.pages.count()
    assert "已变更" in win.notice_label.text() and "key" not in win.settings.value("history", "")


def test_same_size_image_replacement_stays_hidden_until_explicit_reload(win, app, tmp_path):
    from PIL import Image
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from test_pdf_preview import inspect_preview
    from test_pdf_retry import completed
    from test_ui import wait_for

    first, other = tmp_path / "一.bmp", tmp_path / "二.bmp"
    Image.new("RGB", (64, 48), "blue").save(first)
    Image.new("RGB", (64, 48), "red").save(other)
    assert first.stat().st_size == other.stat().st_size
    if not first.stat().st_ino:
        pytest.skip("filesystem does not expose file IDs")
    win.goto(4)
    win.tasks.add(dict(title="图像", state="已完成", before=100, note="", paths=[str(first), str(other)]))
    win.tasks.table.selectRow(0)

    def inspect(dialog):
        wait_for(app, dialog.sheet.isVisible)
        assert dialog.sheet.page.toImage().pixelColor(1, 1).name() == "#0000ff"
        QTest.keyClick(dialog, Qt.Key_F5)
        assert completed(dialog) and str(first) in dialog.versions
        dialog.next.click()
        wait_for(app, dialog.sheet.isVisible)
        replace_preserving_time(first, other.read_bytes())
        dialog.previous.click()
        wait_for(app, lambda: completed(dialog))
        assert not dialog.sheet.isVisible() and "已变更" in dialog.status.text()
        QTest.keyClick(dialog, Qt.Key_F5)
        wait_for(app, dialog.sheet.isVisible)
        assert dialog.sheet.page.toImage().pixelColor(1, 1).name() == "#ff0000"

    inspect_preview(win, first, inspect, from_history=True)
