"""No-clobber output and archive round trips with real files."""

import os
import tempfile
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from forma.core import safe_name
from forma.jobs import run


@pytest.fixture
def folder():
    # Keep the path to a long file short on Windows.
    with tempfile.TemporaryDirectory(prefix="Forma-") as root:
        yield Path(root)


def test_archive_accepts_existing_numbered_copies_without_relaxing_new_names(folder):
    stem = "扫描件" * 50 + "-01022"
    src = folder / (stem + " (2).png")
    Image.new("RGB", (16, 16), "navy").save(src)
    assert len(src.name) == 164
    with pytest.raises(ValueError):
        safe_name(src.name)
    result = run({"paths": [src, src], "target": "pack", "name": "归档", "folder": str(folder)})
    with zipfile.ZipFile(result["paths"][0]) as z:
        assert z.namelist() == [src.name, stem + " (2) (2).png"]
        assert all(z.read(name) == src.read_bytes() for name in z.namelist())


@pytest.mark.parametrize("invalid", ["../file.pdf", "con.txt", "a|b.pdf", "a" * 256])
def test_archive_names_retain_validation(invalid):
    from forma.core import MAX_FILENAME_UNITS

    with pytest.raises(ValueError):
        safe_name(invalid, limit=MAX_FILENAME_UNITS)


@pytest.mark.parametrize("stem", ["a" * 246, "📄" * 123])
def test_long_duplicate_archive_entries_keep_the_extension_and_batch_number(stem):
    # Exercise a full Windows filename without relying on long directory path support.
    from forma.core import MAX_FILENAME_UNITS, numbered_name

    original = stem + "-0001.png"
    names = [numbered_name(original, n, limit=MAX_FILENAME_UNITS) for n in range(1, 13)]
    assert len(set(names)) == 12 and names[0] == original
    assert max(len(name.encode("utf-16-le")) for name in names) <= 255 * 2
    assert names[-1].endswith("-0001 (12).png")


def test_repeated_saves_leave_packable_names_and_preserve_original_files(folder):
    src = folder / "原图.png"
    Image.new("RGB", (12, 16), "green").save(src)
    stem = "表" * 151 + "-0001"
    job = {"paths": [src], "target": "png", "name": stem, "folder": str(folder)}
    first = folder / (stem + ".png")
    first.write_bytes(b"existing")
    copies = [Path(run(job)["paths"][0]) for _ in range(2)]
    assert first.read_bytes() == b"existing"
    assert all(len(p.name) <= 160 for p in copies)
    assert copies[0].name.endswith("-0001 (2).png") and copies[1].name.endswith("-0001 (3).png")
    result = run({"paths": copies, "target": "pack", "name": "打包", "folder": str(folder)})
    with zipfile.ZipFile(result["paths"][0]) as z:
        assert z.namelist() == [p.name for p in copies]
        assert all(z.read(p.name) == p.read_bytes() for p in copies)


def test_unusable_numbered_extension_keeps_entire_batch_unpublished(folder):
    from threading import Event

    from forma.jobs import publish

    out = folder / "out"
    out.mkdir()
    (folder / "source").write_bytes(b"copy")
    existing = out / ("a." + "x" * 158)
    existing.write_bytes(b"original")
    with pytest.raises(ValueError, match="扩展名过长"):
        publish(folder, [("source", "short.png"), ("source", existing.name)], out, Event())
    assert list(out.iterdir()) == [existing]
    assert existing.read_bytes() == b"original"


@pytest.mark.parametrize("collision", [False, True])
def test_deep_save_preflights_the_whole_batch_before_publishing(folder, collision):
    src = folder / "source.png"
    Image.new("RGB", (18, 12), "blue").save(src)
    out = folder / ("d" * max(1, 111 - len(str(folder))))
    out.mkdir()
    stem = "x" * (260 - len(str(out)) - 1 - len(".png") - (4 if collision else 0))
    target = out / (stem + ".png")
    if collision:
        target.write_bytes(b"previous")
    # The same Windows build may be configured with long paths enabled or disabled.
    check = out / ("z" * (260 - len(str(out)) - 1))
    try:
        check.touch()
    except OSError:
        assert os.name == "nt"
        supported = False
    else:
        supported = True
    before = set(out.iterdir())
    job = {
        "paths": [src, src],
        "target": "rename",
        "options": {"names": ["short", stem]},
        "name": "copies",
        "folder": str(out),
    }
    if supported:
        result = run(job)
        assert len(result["paths"]) == 2 and (out / "short.png").is_file()
    else:
        with pytest.raises(ValueError, match="路径过长"):
            run(job)
        assert set(out.iterdir()) == before
    if collision:
        assert target.read_bytes() == b"previous"
