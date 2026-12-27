"""A queued operation must apply to the files the user inspected."""

import os

import pytest

from forma import engine
from forma.jobs import run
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
