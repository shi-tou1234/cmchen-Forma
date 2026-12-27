"""Opt-in TIFF limits, ordering, frame integrity and no-clobber checks."""

import argparse
import hashlib
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from forma.core import MAX_PAGES, MAX_WORKSPACE_PAGES
from forma.jobs import run


def color(index):
    return index // 256, index % 256, (index * 31 + 7) % 256


def scans(root, count):
    path = root / f"扫描-{count}.tif"
    pages = [Image.new("RGB", (72, 40), color(i)) for i in range(count)]
    pages[0].save(path, save_all=True, append_images=pages[1:], compression="tiff_deflate")
    return path


def process(root, src, target, **options):
    job = dict(paths=[src], name="图册", target=target, folder=str(root), options=options)
    start = time.perf_counter()
    data = run(job)
    print(src.name, target, round(time.perf_counter() - start, 2), "s", flush=True)
    return data


def expect_limit(root, src, target, count, **options):
    before = set(root.iterdir())
    try:
        process(root, src, target, **options)
    except ValueError as exc:
        assert f"{count} 页" in str(exc), str(exc)
    else:
        raise AssertionError(f"Expected {count} page limit")
    assert set(root.iterdir()) == before


def check_workspace(root):
    src = scans(root, MAX_WORKSPACE_PAGES)
    data = process(root, src, "probe", view="pdf")
    assert data["items"][0]["count"] == len(data["previews"]) == MAX_WORKSPACE_PAGES
    for i in range(MAX_WORKSPACE_PAGES):
        assert fitz.Pixmap(data["previews"][f"0-{i}"]).pixel(10, 10) == color(i)
    sequence = [MAX_WORKSPACE_PAGES - 1, 0, 250, 123]
    pages = [[0, i, 90] for i in sequence]
    (output,) = process(root, src, "pdf", pages=pages)["paths"]
    with fitz.open(output) as doc:
        assert len(doc) == len(sequence)
        for page, index in zip(doc, sequence, strict=True):
            assert page.rect == fitz.Rect(0, 0, 20, 36)
            assert page.get_pixmap().pixel(10, 10) == color(index)
    expect_limit(root, scans(root, MAX_WORKSPACE_PAGES + 1), "probe", MAX_WORKSPACE_PAGES, view="pdf")
    print("Workspace OK", MAX_WORKSPACE_PAGES, flush=True)


def check_exports(root):
    src = scans(root, MAX_PAGES)
    digest = hashlib.sha256(src.read_bytes()).digest()
    sibling = root / "图册.pdf"
    sibling.write_bytes(b"original")
    (output,) = process(root, src, "pdf", dpi=72)["paths"]
    assert sibling.read_bytes() == b"original"
    assert Path(output).name == "图册 (2).pdf"
    with fitz.open(output) as doc:
        assert len(doc) == MAX_PAGES
        for i, page in enumerate(doc):
            assert page.rect == fitz.Rect(0, 0, 72, 40)
            assert page.get_pixmap().pixel(10, 10) == color(i)
    existing = root / "图册-0001.png"
    existing.write_bytes(b"keep")
    files = process(root, src, "frames")["paths"]
    assert len(files) == MAX_PAGES
    assert existing.read_bytes() == b"keep"
    for i, path in enumerate(files):
        assert Path(path).name == ("图册-0001 (2).png" if i == 0 else f"图册-{i + 1:04}.png")
        with Image.open(path) as im:
            assert im.size == (72, 40) and im.getpixel((10, 10))[:3] == color(i)
    assert hashlib.sha256(src.read_bytes()).digest() == digest
    too_many = scans(root, MAX_PAGES + 1)
    for target in ("pdf", "frames"):
        expect_limit(root, too_many, target, MAX_PAGES)
    print("TIFF to PDF and PNG OK", MAX_PAGES, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, help="Use a packaged Forma.exe instead of the source worker")
    args = parser.parse_args()
    with ExitStack() as stack:
        if args.exe:
            stack.enter_context(patch.object(sys, "executable", str(args.exe.resolve(strict=True))))
            stack.enter_context(patch.object(sys, "frozen", True, create=True))
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="Forma-TIFF ")))
        check_workspace(folder)
        exports = folder / "批量导出"
        exports.mkdir()
        check_exports(exports)
