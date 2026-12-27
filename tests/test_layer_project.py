"""Round-trip an editor project without original paths, EXIF or undo history."""

import json
import threading
import zipfile

import pytest

from forma.jobs import run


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


def project_job(path, **changes):
    return {
        "paths": [str(path)],
        "target": "forma",
        "options": {"project": manifest()},
        "mtimes": [path.stat().st_mtime_ns],
        "folder": str(path.parent),
        "name": "排版图",
        **changes,
    }


def test_project_snapshot_can_retry_after_cancel_without_mixing_edits(tmp_path):
    from PIL import Image

    from forma.project import prepare_snapshot

    target = tmp_path / "new.rgba"
    planes = (Image.new("RGBA", (1024, 513), (11, 22, 33, 44)), Image.new("RGBA", (1024, 513), (99, 5, 0, 0)))
    info = dict(
        version=1, width=1024, height=513, active=1, tones=[0] * 9,
        layers=[dict(name="底图", visible=True, opacity=100), dict(name="备注", visible=False, opacity=56)],
    )
    job = dict(paths=[str(target)], options={"project": info}, _planes=planes)
    stop = threading.Event()
    stop.set()
    with pytest.raises(InterruptedError):
        prepare_snapshot(job, stop)
    assert not target.exists() and job["_planes"] is planes
    stop.clear()
    target.write_bytes(b"existing snapshot")
    with pytest.raises(FileExistsError):
        prepare_snapshot(job, stop)
    assert target.read_bytes() == b"existing snapshot"
    job["paths"] = [str(tmp_path / "copy.rgba")]
    prepare_snapshot(job, stop)
    saved = tmp_path / "copy.rgba"
    assert "_planes" not in job and job["mtimes"] == [saved.stat().st_mtime_ns]
    assert saved.read_bytes() == b"".join(plane.tobytes() for plane in planes)


def test_queue_retry_uses_the_captured_layers_after_publishing_failed(tmp_path):
    from PIL import Image

    path = tmp_path / "layers.rgba"
    path.touch()
    job = project_job(path)
    path.unlink()
    images = [Image.new("RGBA", (3, 2), (i, 2, 3, 255)) for i in range(3)]
    job["_planes"] = tuple(images)
    blocked = tmp_path / "file"
    blocked.write_bytes(b"existing")
    job["folder"] = str(blocked)
    with pytest.raises((OSError, ValueError)):
        run(job)
    assert blocked.read_bytes() == b"existing" and "_planes" not in job
    assert path.read_bytes() == b"".join(im.tobytes() for im in images)
    images[0].paste("red", (0, 0, 3, 2))
    job["folder"] = str(tmp_path)
    result = run(job)
    with zipfile.ZipFile(result["paths"][0]) as archive:
        assert archive.read("layers/00.rgba") == bytes((0, 2, 3, 255)) * 6


def test_worker_reopens_the_saved_copy_without_overwriting_a_namesake(tmp_path):
    raw = tmp_path / "snapshot.rgba"
    pixels = bytes(range(72))
    raw.write_bytes(pixels)
    existing = tmp_path / "排版图.forma"
    existing.write_bytes(b"existing")
    result = run(project_job(raw))
    dest = tmp_path / "排版图 (2).forma"
    assert result["paths"] == [str(dest)] and result["bytes"] == dest.stat().st_size
    assert existing.read_bytes() == b"existing" and raw.read_bytes() == pixels
    assert "3" in result["note"]
    path = dest.rename(tmp_path / "工程.FORMA")
    old = path.read_bytes()
    data = run(dict(paths=[path], target="probe", options={"view": "image"}))
    (item,) = data["items"]
    assert item["kind"] == "forma" and item["project"] == manifest()
    assert item["dims"] == [3, 2] and "meta" not in item and data["previews"] == {}
    assert len(data["layers"]) == 3
    for idx, im in enumerate(data["layers"]):
        assert im.size == (3, 2) and im.mode == "RGBA" and im.info == {}
        assert im.tobytes() == pixels[idx * 24 : idx * 24 + 24]
    assert path.read_bytes() == old


def test_project_cancel_change_and_short_snapshot_never_publish(tmp_path):
    raw = tmp_path / "snapshot.rgba"
    raw.write_bytes(bytes(72))
    stop = threading.Event()
    stop.set()
    with pytest.raises(InterruptedError):
        run(project_job(raw), cancel=stop)
    with pytest.raises(ValueError, match="已变更"):
        run(project_job(raw, mtimes=[0]))
    raw.write_bytes(bytes(71))
    with pytest.raises(ValueError, match="工程"):
        run(project_job(raw))
    assert list(tmp_path.iterdir()) == [raw]


def test_project_detection_uses_container_and_respects_intended_use(tmp_path):
    from forma.core import detect

    path = tmp_path / "改名后的工程.dat"
    make_archive(path, manifest())
    assert detect(path) == "forma"
    decoded = run(dict(paths=[path], target="probe", options={"view": "image"}))
    assert decoded["items"][0]["project"] == manifest() and len(decoded["layers"]) == 3
    with pytest.raises(ValueError, match="单独"):
        run(dict(paths=[path, path], target="probe", options={"view": "image"}))
    with pytest.raises(ValueError, match="图片"):
        run(dict(paths=[path], target="probe", options={"view": "image", "image_only": True}))
    assert "编辑图片" in run(dict(paths=[path], target="probe", options={}))["items"][0]["error"]


def test_image_with_project_suffix_works_but_cannot_replace_a_history_project(tmp_path):
    from PIL import Image

    path = tmp_path / "相片.forma"
    Image.new("RGB", (10, 14), "blue").save(path, format="PNG")
    decoded = run(dict(paths=[path], target="probe", options={"view": "image"}))
    assert decoded["items"][0]["kind"] == "png" and "image" in decoded["previews"]
    with pytest.raises(ValueError, match="不是图层工程"):
        run(dict(paths=[path], target="probe", options={"view": "image", "project_only": True}))


def test_invalid_project_cannot_mask_another_document_package(tmp_path):
    from forma.core import detect

    path = tmp_path / "混合.xlsx"
    make_archive(path, manifest())
    with zipfile.ZipFile(path, "a") as z:
        z.writestr("xl/workbook.xml", "<workbook/>")
    with pytest.raises(ValueError, match="图层工程"):
        detect(path)


def test_bad_project_reports_which_editor_can_open_it(tmp_path):
    path = tmp_path / "测试.forma"
    make_archive(path, manifest())
    info = run(dict(paths=[path], target="probe", options={}))["items"][0]
    assert "编辑图片" in info["error"]
    path.write_bytes(b"broken")
    with pytest.raises(ValueError, match="工程"):
        run(dict(paths=[path], target="probe", options={"view": "image"}))


@pytest.mark.parametrize("damage", ["truncated", "missing_first", "missing_manifest"])
def test_worker_reports_project_damage_instead_of_an_office_or_zip_error(tmp_path, damage):
    path = tmp_path / "草稿.forma"
    if damage == "missing_manifest":
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("layers/00.rgba", bytes(24))
    elif damage == "missing_first":
        make_archive(path, manifest(), [("layers/01.rgba", bytes(24))])
    else:
        make_archive(path, manifest())
        path.write_bytes(path.read_bytes()[:-16])
    original = path.read_bytes()
    with pytest.raises(ValueError, match="图层工程"):
        run(dict(paths=[path], target="probe", options={"view": "image"}))
    assert path.read_bytes() == original and list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("change_type", ["move", "resize", "swap"])
def test_changed_project_is_not_returned_even_if_pixels_finished_loading(tmp_path, monkeypatch, change_type):
    import os

    from forma import project
    from forma.engine import execute

    path = tmp_path / "草稿.forma"
    make_archive(path, manifest())
    modified = path.stat().st_mtime_ns

    original = project.unpack

    def change(source, dest, progress):
        result = original(source, dest, progress)
        if change_type == "move":
            path.rename(tmp_path / "其他.forma")
        elif change_type == "swap":
            new = tmp_path / "替换.forma"
            make_archive(new, manifest(), [(f"layers/{n:02}.rgba", b"B" * 24) for n in range(3)])
            assert new.stat().st_size == path.stat().st_size
            os.utime(new, ns=(modified, modified))
            new.replace(path)
        else:
            path.write_bytes(b"replaced")
            os.utime(path, ns=(modified, modified))
        return result

    monkeypatch.setattr(project, "unpack", change)
    with pytest.raises(ValueError, match="图层工程已"):
        execute(dict(paths=[path], target="probe", options={"view": "image"}), tmp_path)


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
