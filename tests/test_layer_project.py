"""Round-trip an editor project without original paths, EXIF or undo history."""

import json
import zipfile

import pytest


def manifest():
    return {
        "version": 1,
        "width": 3,
        "height": 2,
        "active": 1,
        "tones": [3, -22, 60, -4, 70, -9, 5, 14, 3],
        "layers": [
            {"name": "底图", "visible": True, "opacity": 100},
            {"name": "批注 ✍️", "visible": False, "opacity": 35},
            {"name": "透明🌼", "visible": True, "opacity": 0},
        ],
    }


def test_project_preserves_editable_rgba_and_settings_without_the_source(tmp_path):
    from forma import project

    info = manifest()
    pixels = bytes(range(72))
    snapshot = tmp_path / "临时画布.rgba"
    snapshot.write_bytes(pixels)
    dest = tmp_path / "复核稿.forma"
    progress = []
    project.pack(snapshot, info, dest, progress.append)
    assert progress == sorted(progress) and len(progress) == 3
    assert snapshot.read_bytes() == pixels
    snapshot.rename(tmp_path / "移开的快照")
    with zipfile.ZipFile(dest) as archive:
        assert archive.namelist() == ["project.json", "layers/00.rgba", "layers/01.rgba", "layers/02.rgba"]
        assert json.loads(archive.read("project.json")) == info
        assert archive.read("layers/01.rgba") == pixels[24:48]
        assert archive.testzip() is None
    original = dest.read_bytes()
    raw = tmp_path / "restored.rgba"
    assert project.unpack(dest, raw, lambda n: None) == info
    assert raw.read_bytes() == pixels and dest.read_bytes() == original


def make_archive(path, info, planes=None, *, manifest_bytes=None):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "project.json", json.dumps(info).encode() if manifest_bytes is None else manifest_bytes
        )
        for name, raw in (
            planes if planes is not None else [(f"layers/{n:02}.rgba", bytes(24)) for n in range(3)]
        ):
            archive.writestr(name, raw)


@pytest.mark.parametrize(
    "change",
    [
        {"version": 2},
        {"version": True},
        {"width": False},
        {"height": 0},
        {"width": -2},
        {"height": 30001},
        {"width": 5000, "height": 5000},
        {"layers": []},
        {"layers": manifest()["layers"] * 14},
        {"width": 4000, "height": 5000, "layers": manifest()["layers"] * 2},
        {"active": 3},
        {"active": True},
        {"active": -1},
        {"source": "private.jpg"},
        {"undo": []},
        {"tones": [1] * 8},
        {"tones": [5] + [0] * 8},
        {"tones": [0] * 8 + [-1]},
        {"tones": [0, -101] + [0] * 7},
        {"tones": [0, 0.5] + [0] * 7},
    ],
)
def test_invalid_project_settings_are_rejected_before_loading_pixels(tmp_path, change):
    from forma import project

    info = dict(manifest(), **change)
    path, flat = tmp_path / "bad.forma", tmp_path / "pixels"
    make_archive(path, info)
    with pytest.raises(ValueError):
        project.unpack(path, flat, lambda n: None)
    assert not flat.exists()
    with pytest.raises(ValueError):
        project.validate(info)


@pytest.mark.parametrize(
    "change",
    [
        {"name": ""},
        {"name": "a" * 513},
        {"name": "A\nB"},
        {"name": None},
        {"visible": 0},
        {"opacity": 101},
        {"opacity": -1},
        {"opacity": False},
        {"path": "other.png"},
    ],
)
def test_invalid_layer_settings_never_start_writing_a_project(tmp_path, change):
    from forma import project

    info = manifest()
    info["layers"][1].update(change)
    path, flat = tmp_path / "bad.forma", tmp_path / "pixels"
    flat.write_bytes(bytes(72))
    with pytest.raises(ValueError):
        project.pack(flat, info, path, lambda n: None)
    assert not path.exists()


@pytest.mark.parametrize("length", [0, 23, 25])
def test_truncated_or_oversized_plane_stops_the_whole_load(tmp_path, length):
    from forma import project

    path, flat = tmp_path / "bad.forma", tmp_path / "pixels"
    planes = [(f"layers/{n:02}.rgba", bytes(24 if n != 2 else length)) for n in range(3)]
    make_archive(path, manifest(), planes)
    with pytest.raises(ValueError, match="工程"):
        project.unpack(path, flat, lambda n: None)
    assert not flat.exists()


@pytest.mark.parametrize("extra", ["other.json", "layers/03.rgba", "other/02.rgba"])
def test_project_accepts_only_its_exact_members(tmp_path, extra):
    from forma import project

    path, flat = tmp_path / "bad.forma", tmp_path / "pixels"
    planes = [(n, bytes(24)) for n in ("layers/00.rgba", "layers/01.rgba", extra)]
    make_archive(path, manifest(), planes)
    with pytest.raises(ValueError, match="工程"):
        project.unpack(path, flat, lambda n: None)
    assert list(tmp_path.iterdir()) == [path]


def test_missing_layer_and_truncated_zip_are_handled_without_touching_an_existing_file(tmp_path):
    from forma import project

    path, flat = tmp_path / "bad.forma", tmp_path / "pixels"
    flat.write_bytes(b"existing")
    make_archive(path, manifest(), [("layers/00.rgba", bytes(24))])
    with pytest.raises(ValueError, match="工程"):
        project.unpack(path, flat, lambda n: None)
    path.write_bytes(path.read_bytes()[:-16])
    with pytest.raises(ValueError, match="工程"):
        project.unpack(path, flat, lambda n: None)
    assert flat.read_bytes() == b"existing"


@pytest.mark.parametrize("data", [b"?", b"\xfe", b" " * (128 * 1024 + 1), b'{"version":1}'])
def test_invalid_project_manifest(tmp_path, data):
    from forma import project

    path, flat = tmp_path / "bad.forma", tmp_path / "pixels"
    make_archive(path, manifest(), manifest_bytes=data)
    with pytest.raises(ValueError, match="工程"):
        project.unpack(path, flat, lambda n: None)
    assert not flat.exists()
