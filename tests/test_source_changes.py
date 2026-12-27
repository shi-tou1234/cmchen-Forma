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
