"""Forma v1. A small manifest and fixed-size, bottom-to-top RGBA planes."""

import json
import zipfile
import zlib

from .core import INVALID_PROJECT as INVALID
from .core import MAX_SIZE, local, require
from .errors import CANCELLED, FormaError
from .sources import source_checks, source_info

MANIFEST = "project.json"
MAX_MANIFEST = 128 * 1024
CANVAS_LIMIT = "编辑画布上限 2400 万像素、40 层，所有图层合计最多 8000 万像素"


def canvas_fits(dims, count):
    w, h = dims
    return (
        0 < w <= 30_000
        and 0 < h <= 30_000
        and 0 < count <= 40
        and w * h <= 24_000_000
        and w * h * count <= 80_000_000
    )


def layer_name(name, *, normalize=False):
    """Normalize new editor labels only. Stored v1 names must already be valid."""
    error = "请用 1 至 512 个可显示字符命名图层。"
    require(isinstance(name, str) and 0 < len(name) <= 512, error)
    clean = "".join(c if c.isprintable() or c == "　" else " " for c in name)
    require(normalize or name == clean, error)
    return clean


def validate(info):
    """Check the same dimensions and adjustment ranges before saving or loading."""
    require(
        isinstance(info, dict) and info.keys() == {"version", "width", "height", "active", "tones", "layers"},
        INVALID,
    )
    require(type(info["version"]) is int and info["version"] == 1, "不支持此图层工程版本。")
    layers = info["layers"]
    w, h = info["width"], info["height"]
    require(isinstance(layers, list) and type(w) is type(h) is int, INVALID)
    require(canvas_fits((w, h), len(layers)), CANVAS_LIMIT)
    require(type(info["active"]) is int and 0 <= info["active"] < len(layers), INVALID)
    tones = info["tones"]
    require(isinstance(tones, list) and len(tones) == 9, INVALID)
    require(type(tones[0]) is int and 0 <= tones[0] <= 4, INVALID)
    for i, v in enumerate(tones[1:]):
        require(type(v) is int and (0 if i >= 6 else -100) <= v <= 100, INVALID)
    for layer in layers:
        require(isinstance(layer, dict) and layer.keys() == {"name", "visible", "opacity"}, INVALID)
        layer_name(layer["name"])
        require(type(layer["visible"]) is bool, INVALID)
        require(type(layer["opacity"]) is int and 0 <= layer["opacity"] <= 100, INVALID)
    return 4 * w * h


def members(info):
    return [f"layers/{i:02}.rgba" for i in range(len(info["layers"]))]


def prepare_snapshot(job, cancel):
    """Freeze a queued editor revision once. Retrying reuses the same private file."""
    info = job["options"]["project"]
    validate(info)
    planes = job["_planes"]
    dims = (info["width"], info["height"])
    require(len(job["paths"]) == 1 and len(planes) == len(info["layers"]), INVALID)
    require(all(im.mode == "RGBA" and im.size == dims for im in planes), INVALID)
    path = local(job["paths"][0])
    # Keep each crop near 1 MiB even for a very wide canvas.
    rows = max(1, 1024**2 // (4 * info["width"]))
    snapshot = path.open("xb")
    try:
        with snapshot:
            for im in planes:
                for y in range(0, im.height, rows):
                    if cancel.is_set():
                        raise InterruptedError(CANCELLED)
                    strip = im.crop((0, y, im.width, min(y + rows, im.height)))
                    snapshot.write(strip.tobytes())
        job.update(source_checks([source_info(path)]))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    del job["_planes"]


def copy_plane(source, dest, remaining):
    while remaining:
        chunk = source.read(min(remaining, 1024**2))
        require(chunk, INVALID)
        dest.write(chunk)
        remaining -= len(chunk)


def pack(snapshot, info, dest, progress):
    size = validate(info)
    names = members(info)
    require(snapshot.stat().st_size == size * len(names), INVALID)
    data = json.dumps(info, ensure_ascii=False, separators=(",", ":")).encode()
    require(len(data) <= MAX_MANIFEST, INVALID)
    with (
        snapshot.open("rb") as source,
        zipfile.ZipFile(dest, "x", zipfile.ZIP_DEFLATED, compresslevel=3) as z,
    ):
        z.writestr(MANIFEST, data)
        for i, name in enumerate(names, 1):
            with z.open(name, "w") as plane:
                copy_plane(source, plane, size)
            progress(95 * i // len(names))
        require(not source.read(1), INVALID)


def inspect_archive(z):
    """Validate the complete member list before treating a ZIP as an editor project."""
    files = z.infolist()
    require(2 <= len(files) <= 41, INVALID)
    require(
        all(
            f.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) and not f.flag_bits & 1
            for f in files
        ),
        INVALID,
    )
    require(MANIFEST in z.namelist() and z.getinfo(MANIFEST).file_size <= MAX_MANIFEST, INVALID)
    try:
        info = json.loads(z.read(MANIFEST).decode("utf-8"))
    except (zipfile.BadZipFile, zlib.error, ValueError, EOFError, RecursionError, RuntimeError) as exc:
        raise FormaError(INVALID) from exc
    size = validate(info)
    names = members(info)
    require(sorted(f.orig_filename for f in files) == sorted([MANIFEST, *names]), INVALID)
    require(all(z.getinfo(name).file_size == size for name in names), INVALID)
    return info, size, names


def unpack(path, dest, progress):
    """Never use an archive member name as a filesystem path."""
    require(path.is_file() and 0 < path.stat().st_size <= MAX_SIZE, "图层工程不存在、为空或超过 512 MiB。")
    try:
        with zipfile.ZipFile(path) as z:
            info, size, names = inspect_archive(z)
            with dest.open("xb") as raw:
                for i, name in enumerate(names, 1):
                    with z.open(name) as plane:
                        copy_plane(plane, raw, size)
                    progress(95 * i // len(names))
            return info
    except (zipfile.BadZipFile, zlib.error, KeyError, UnicodeError, EOFError) as exc:
        raise FormaError(INVALID) from exc


def read_planes(path, info, cancel):
    """Only fixed-size pixels from the isolated worker cross into the editor."""
    from PIL import Image

    size = validate(info)
    dims = (info["width"], info["height"])
    require(path.stat().st_size == size * len(info["layers"]), INVALID)
    layers = []
    with path.open("rb") as source:
        for _ in info["layers"]:
            if cancel.is_set():
                raise InterruptedError(CANCELLED)
            layers.append(Image.frombytes("RGBA", dims, source.read(size)))
    return layers
