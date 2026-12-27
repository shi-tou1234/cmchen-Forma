"""Return an actionable reason for each rejected file, without disclosing local paths."""

from forma import core
from forma.engine import execute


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
