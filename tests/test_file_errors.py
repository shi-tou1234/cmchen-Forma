"""Return an actionable reason for each rejected file, without disclosing local paths."""

import pytest
from PIL import Image

from forma import core, engine
from forma.engine import execute
from forma.jobs import run


def test_missing_empty_folder_and_oversize_are_distinct_before_decoding(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "MAX_SIZE", 1024**2)
    missing = tmp_path / "未同步.pdf"
    empty = tmp_path / "空白.xlsx"
    empty.touch()
    big = tmp_path / "过大.dat"
    full = tmp_path / "刚好.dat"
    full.write_bytes(b"%PDF-" + bytes(core.MAX_SIZE - 5))
    big.write_bytes(full.read_bytes() + b"x")
    assert core.binary_kind(full) == "pdf"
    paths = [missing, empty, tmp_path, big]
    rows = execute(dict(target="probe", paths=paths), tmp_path)["items"]
    assert [row["path"] for row in rows] == list(map(str, paths))
    errors = [row["error"] for row in rows]
    assert len(set(errors)) == 4
    assert "移动" in errors[0] and "目录" in errors[0]
    assert "为空" in errors[1] and "重新" in errors[1]
    assert "文件夹" in errors[2]
    assert "1 MiB" in errors[3] and "较小" in errors[3]
    assert all(tmp_path.name not in reason for reason in errors)
    assert not missing.exists() and not empty.stat().st_size and big.stat().st_size == core.MAX_SIZE + 1


@pytest.mark.parametrize("signature, kind, view", [
    (b"%PDF-1.7\ntruncated", "PDF", "pdf"),
    (b"\x89PNG\r\n\x1a\n", "图片", "image"),
    (b"\xff\xd8\xff", "图片", "image"),
])
def test_corrupt_files_keep_only_the_reason_in_batch_and_single_worker_errors(tmp_path, signature, kind, view):
    folder = tmp_path / "不应显示的目录"
    folder.mkdir()
    bad = folder / "损坏.dat"
    bad.write_bytes(signature)
    good = folder / "正常.png"
    Image.new("RGB", (11, 7), "teal").save(good)
    rows = run(dict(target="probe", paths=[bad, good], options={}))["items"]
    assert rows[1]["kind"] == "png" and rows[1]["dims"] == [11, 7]
    assert rows[0]["path"] == str(bad)
    with pytest.raises(ValueError) as exc:
        run(dict(target="probe", paths=[bad], options={"view": view}))
    for reason in (rows[0]["error"], str(exc.value)):
        assert kind in reason and "完整" in reason and "请" in reason
        assert folder.name not in reason and bad.name not in reason
    assert bad.read_bytes() == signature


@pytest.mark.parametrize("failure, expected", [
    (PermissionError, "权限"),
    (FileNotFoundError, "已移动"),
    (MemoryError, "内存"),
    (RuntimeError, "请"),
    (ValueError, "请"),
])
def test_unexpected_backend_text_is_never_part_of_batch_feedback(tmp_path, monkeypatch, failure, expected):
    def fail(path):
        raise failure(f"组件内部信息 invalid data at {path}")

    monkeypatch.setattr(engine, "detect", fail)
    items = execute(dict(target="probe", paths=[tmp_path / "一份文件.pdf"]), tmp_path)["items"]
    assert expected in items[0]["error"]
    assert all(secret not in items[0]["error"] for secret in ("内部信息", "invalid", tmp_path.name))


def test_user_instructions_survive_worker_boundary(tmp_path):
    with pytest.raises(ValueError, match="文件为空"):
        path = tmp_path / "空文件"
        path.touch()
        run(dict(target="probe", paths=[path], options={"view": "image"}))
