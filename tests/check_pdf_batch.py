"""Opt-in worker checks for a long PDF split, its ZIP and sustained OCR."""

import argparse
import hashlib
import sys
import tempfile
import time
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from forma.core import MAX_PAGES
from forma.jobs import run


def process(root, paths, target, **options):
    start = time.perf_counter()
    result = run(
        {"paths": paths, "target": target, "name": "成品", "folder": str(root), "options": options}
    )
    elapsed = time.perf_counter() - start
    print(
        target, len(result["paths"]), "files", result["bytes"], "bytes", round(elapsed, 2), "s", flush=True
    )
    return [Path(p) for p in result["paths"]]


def check_split(root):
    src = root / "长文档.pdf"
    with fitz.open() as doc:
        for n in range(1, MAX_PAGES + 1):
            doc.new_page(width=175, height=220).insert_text((16, 36), f"F-{n:04}")
        doc.set_toc([[1 if n % 10 == 1 else 2, f"归档 {n:04}", n] for n in range(1, MAX_PAGES + 1)])
        doc.save(src, deflate=True)
    before = hashlib.sha256(src.read_bytes()).digest()
    pieces = process(root, [src], "split", split_every=1, bookmarks=True)
    assert len(pieces) == MAX_PAGES
    (package,) = process(root, pieces, "pack")
    with zipfile.ZipFile(package) as archive:
        assert len(archive.namelist()) == MAX_PAGES
        for i, name in enumerate(archive.namelist(), 1):
            assert name == f"成品-{i:04}.pdf"
            with fitz.open(stream=archive.read(name), filetype="pdf") as doc:
                assert len(doc) == 1 and doc[0].get_text().strip() == f"F-{i:04}"
                assert doc.get_toc() == [[1, f"归档 {i:04}", 1]]
    assert hashlib.sha256(src.read_bytes()).digest() == before
    print("Split, bookmarks and ZIP OK", MAX_PAGES, flush=True)


def check_scans(root):
    src = root / "扫描表单.pdf"
    with fitz.open() as art:
        page = art.new_page()
        page.insert_text((52, 100), "FORMA SAMPLE 2026", fontsize=35)
        page.insert_text((54, 230), "扫描表单", fontname="china-s", fontsize=35)
        scan = page.get_pixmap(dpi=144).tobytes("png")
    with fitz.open() as doc:
        for i in range(32):
            page = doc.new_page()
            page.insert_image(page.rect, stream=scan)
            page.draw_line((40, 370 + i), (500, 370 + i), width=2)
        doc.save(src, garbage=4, deflate=True)
    (output,) = process(root, [src], "pdf", searchable=True)
    with fitz.open(src) as original, fitz.open(output) as result:
        assert len(result) == 32
        for before, after in zip(original, result, strict=True):
            assert not before.get_text().strip() and after.search_for("2026")
            assert before.get_pixmap().samples == after.get_pixmap().samples
    print("OCR and visible pages OK", 32, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, help="Use a packaged Forma.exe instead of the source worker")
    args = parser.parse_args()
    with ExitStack() as stack:
        if args.exe:
            stack.enter_context(patch.object(sys, "executable", str(args.exe.resolve(strict=True))))
            stack.enter_context(patch.object(sys, "frozen", True, create=True))
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="Forma-批量 ")))
        check_split(folder)
        check_scans(folder)
