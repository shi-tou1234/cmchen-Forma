"""Windows smoke test of the actual portable EXE. Invoke from repo root."""

import argparse
import csv
import os
import subprocess
import sys
import tempfile
import time
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz
import win32api
import win32con
import win32gui
import win32process
from docx import Document
from openpyxl import Workbook, load_workbook
from PIL import Image
from pptx import Presentation
from psd_tools import PSDImage

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_engine import make_dng

from forma.jobs import run
from forma.sources import source_checks
from tools.assemble import check_layout, check_version
from tools.build_app import ROOT, icon_frames


def check_icon(exe):
    svg = exe.parent / "_internal/assets/forma.svg"
    assert svg.read_bytes() == (ROOT / "assets/forma.svg").read_bytes(), "Outdated window icon"
    expected = {im.size: im.convert("RGBA").tobytes() for im in icon_frames()}
    module = win32api.LoadLibraryEx(str(exe), 0, win32con.LOAD_LIBRARY_AS_DATAFILE)
    try:
        actual = {}
        for name in win32api.EnumResourceNames(module, win32con.RT_ICON):
            data = win32api.LoadResource(module, win32con.RT_ICON, name)
            with Image.open(BytesIO(data)) as im:
                actual[im.size] = im.convert("RGBA").tobytes()
        assert actual == expected, "EXE icon does not match assets/forma.svg"
    finally:
        win32api.FreeLibrary(module)
    print("Icon OK", sorted(w for w, h in actual), flush=True)


def desktop(exe):
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = win32con.SW_HIDE
    proc = subprocess.Popen([str(exe)], startupinfo=startup)
    start = time.monotonic()
    try:

        def enum(h, found):
            if win32process.GetWindowThreadProcessId(h)[1] == proc.pid:
                if win32gui.GetWindowText(h).startswith("Forma  ·  文件处理"):
                    found.append(h)

        found = []
        while time.monotonic() - start < 35 and proc.poll() is None:
            win32gui.EnumWindows(enum, found)
            if found:
                break
            time.sleep(0.1)
        assert found, "Did not find desktop window"
        print("Window", win32gui.GetWindowText(found[0]), round(time.monotonic() - start, 2), flush=True)
        win32gui.PostMessage(found[0], win32con.WM_CLOSE, 0, 0)
        assert proc.wait(10) == 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait()


def check_file_errors(root, good):
    pdf, photo = root / "截断文档.dat", root / "损坏照片.dat"
    pdf.write_bytes(b"%PDF-1.7\ntruncated")
    photo.write_bytes(b"\x89PNG\r\n\x1a\n")
    paths = [pdf, good, photo]
    broken, valid, unreadable = run(dict(paths=paths, target="probe"))["items"]
    assert valid["kind"] == "png" and valid["dims"] == [256, 180]
    assert "PDF" in broken["error"] and "图片" in unreadable["error"]
    for row, path in ((broken, pdf), (unreadable, photo)):
        assert row["path"] == str(path) and "完整" in row["error"]
        assert root.name not in row["error"] and path.name not in row["error"]
    try:
        run(dict(paths=[pdf], target="probe", options={"view": "pdf"}))
    except ValueError as exc:
        assert str(exc) == broken["error"]
    else:
        raise AssertionError("Corrupt PDF opened unexpectedly")
    print("Mixed imports, localized errors and path privacy OK", flush=True)


def check_heif_failure(root):
    broken = root / "unreadable.heic"
    data = b"\0\0\0\x18ftypheic" + b"\0" * 4 + b"mif1heic" + b"\0" * 32
    broken.write_bytes(data)
    try:
        run(dict(paths=[broken], target="png", folder=str(root), name="unexpected"))
    except ValueError as error:
        reason = str(error)
        assert "HEIF" in reason and "请" in reason
        assert all(text not in reason for text in (root.name, broken.name, "cannot identify", "\\", "/"))
    else:
        raise AssertionError("Expected the incomplete HEIC to be rejected")
    assert not (root / "unexpected.png").exists() and broken.read_bytes() == data
    print("HEIF errors hide converter diagnostics OK", flush=True)


def check_source_changes(root):
    path = root / "排队前.txt"
    path.write_bytes(b"first")
    job = dict(paths=[path], target="probe", options={"view": "preview", "text_only": True})
    original = run(job)["items"][0]
    assert original["text"] == "first" and original["bytes"] == 5
    other = root / "替换.txt"
    other.write_bytes(b"later" if original.get("file_id") else b"updated")
    os.utime(other, ns=(original["mtime"],) * 2)
    other.replace(path)
    assert path.stat().st_mtime_ns == original["mtime"]
    output = root / "核对副本.txt"
    queued = dict(paths=[path], name=output.stem, target="rename", folder=str(root))
    for request in (job, queued):
        try:
            run(dict(request, **source_checks([original])))
        except ValueError as error:
            assert "已变更" in str(error) and root.name not in str(error)
        else:
            raise AssertionError("Replacement accepted with previous input checks")
        assert not output.exists()
    current = run(job)["items"][0]
    assert run(dict(queued, **source_checks([current])))["paths"] == [str(output)]
    assert output.read_bytes() == path.read_bytes() == current["text"].encode()
    if current["change_time"] is not None:
        saved = output.read_bytes()
        path.write_bytes(b"X" * len(saved))
        os.utime(path, ns=(current["mtime"],) * 2)
        try:
            run(dict(queued, **source_checks([current])))
        except ValueError as error:
            assert "已变更" in str(error)
        else:
            raise AssertionError("In-place edit reused old queue entry")
        assert output.read_bytes() == saved and not (root / "核对副本 (2).txt").exists()
    print("Source replacement and explicit reimport OK", flush=True)


def check_text(root):
    path = root / "识别原文.md"
    needle = "📝[B].核对"
    text = "开头\n" + "甲" * 29_995 + needle + "\n" + needle.lower()
    original = text.replace("\n", "\r\n").encode("utf-16")
    path.write_bytes(original)

    def preview(**options):
        result = run(dict(paths=[path], target="probe", options=dict(view="preview", text_only=True, **options)))
        assert not result["previews"]
        return result["items"][0]

    first = preview()
    assert first["parts"] == 2 and first["text"] + preview(part=2)["text"] == text
    hit = preview(query=needle)
    assert hit["line"] == 2 and hit["text"].endswith(needle) and len(hit["text"]) == 30_000
    next_hit = preview(query=needle, offset=hit["match"][1])
    assert next_hit["part"] == 2 and next_hit["match"][0] == text.index(needle.lower())
    assert path.read_bytes() == original
    print("Text parts, CRLF, Unicode, cross-part search and next match OK", flush=True)


def check_project(root):
    info = dict(
        version=1, width=4, height=2, active=1, tones=[1, 22, 0, -4, 0, 8, 0, 7, 0],
        layers=[
            dict(name="底图", visible=True, opacity=100),
            dict(name="内部批注", visible=False, opacity=62),
        ],
    )
    raw = root / "工程像素.rgba"
    planes = [bytes(range(32)), bytes([120, 40, 90, 0]) * 8]
    raw.write_bytes(b"".join(planes))
    job = dict(paths=[raw], target="forma", name="可继续编辑", folder=str(root), options=dict(project=info))
    saved = run(job)
    (path,) = saved["paths"]
    assert Path(path).name == "可继续编辑.forma"
    raw.unlink()
    reopened = run(dict(paths=[path], target="probe", options=dict(view="image", project_only=True)))
    assert reopened["items"][0]["project"] == info
    assert [im.tobytes() for im in reopened["layers"]] == planes
    print("Layer project, hidden pixels and adjustments OK", flush=True)


def check_tiff(root):
    source = root / "双页扫描.tif"
    pages = [Image.new("1", (96, 144), fill) for fill in (0, 1)]
    pages[0].save(source, save_all=True, append_images=pages[1:], compression="group4")
    job = dict(paths=[source], name="扫描", folder=str(root))
    thumbs = run(dict(job, target="probe", options={"view": "pdf"}))
    assert set(thumbs["previews"]) == {"0-0", "0-1"}
    pngs = run(dict(job, target="frames"))["paths"]
    assert len(pngs) == 2
    with Image.open(pngs[1]) as page:
        assert page.getpixel((20, 20))[:3] == (255, 255, 255)
    preview = run(dict(paths=pngs[1:], target="probe", options=dict(view="preview", image_only=True)))
    assert preview["items"][0]["dims"] == [96, 144]
    with Image.open(BytesIO(preview["previews"]["image"])) as im:
        assert im.getpixel((20, 20))[:3] == (255, 255, 255)
    (output,) = run(dict(job, target="pdf"))["paths"]
    with fitz.open(output) as doc:
        assert [page.get_pixmap().pixel(10, 10) for page in doc] == [(0, 0, 0), (255, 255, 255)]
    print("Group 4 TIFF thumbnails, PNG pages and PDF OK", flush=True)


def check_slide_text(root):
    deck = Presentation()
    for i in range(1, 4):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        if i == 2:
            slide._element.set("show", "0")
        nested = slide.shapes.add_group_shape().shapes.add_group_shape()
        nested.shapes.add_textbox(0, 0, 4_000_000, 500_000).text = f"组合内文字{i}"
        slide.notes_slide.notes_text_frame.text = f"演讲者提示{i}"
    table = slide.shapes.add_table(2, 2, 0, 0, 5_000_000, 1_000_000).table
    table.cell(0, 0).text = "编号"
    table.cell(0, 1).text = "分组"
    table.cell(1, 0).text = "0007"
    table.cell(1, 1).text = "A|B"
    source = root / "课堂讲义.pptx"
    deck.save(source)
    original = source.read_bytes()
    job = dict(paths=[source], name="提取结果", folder=str(root))
    plain = Path(run(dict(job, target="txt"))["paths"][0]).read_text(encoding="utf-8")
    assert "组合内文字1" in plain and "0007\tA|B" in plain
    assert "组合内文字2" not in plain and "演讲者提示" not in plain
    opts = dict(speaker_notes=True)
    md = Path(run(dict(job, target="md", options=opts))["paths"][0]).read_text(encoding="utf-8")
    assert "演讲者提示1" in md and "演讲者提示2" not in md and r"| 0007 | A\|B |" in md
    sample = dict(opts, view="slide", number=2, format="md")
    page = run(dict(job, target="probe", options=sample))["items"][0]["sample"]
    assert page["pages"] == [1, 3] and page["number"] == 3 and md.endswith(page["text"])
    assert "演讲者提示3" in page["text"] and "组合内文字1" not in page["text"]
    assert source.read_bytes() == original
    print("PPTX groups, hidden pages, notes, Markdown table and slide preview OK", flush=True)


def check_sheets(root):
    source = root / "年度登记.xlsx"
    book = Workbook()
    book.active.append(["不要导出"])
    book.active.sheet_state = "veryHidden"
    for month in range(1, 13):
        sheet = book.create_sheet(f"{month} 月")
        for row in range(120):
            sheet.append([f"{month:02}{row:03}", "复核,记录\n下一行", -row, "=2+2"])
    book.active = 3
    book.save(source)
    original = source.read_bytes()
    job = dict(paths=[source], name="登记", folder=str(root))
    info = run(dict(job, target="probe"))["items"][0]
    assert info["worksheets"] == [f"{i} 月" for i in range(1, 13)] and info["hidden_sheets"] == 1
    preview = run(dict(job, target="probe", options=dict(view="sheet", sheet=12)))["items"][0]["sample"]
    assert preview["more_rows"] and len(preview["rows"]) == 100
    assert preview["rows"][99] == ["12099", "复核,记录\n下一行", "-99", ""]
    (first,) = run(dict(job, target="csv"))["paths"]
    outputs = run(dict(job, target="csv", options=dict(csv_sheets="all")))["paths"]
    assert len(outputs) == 12 and Path(first).read_bytes() == Path(outputs[0]).read_bytes()
    for month, path in enumerate(outputs, 1):
        assert Path(path).name == f"登记-{month:04}.csv"
        with Path(path).open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        assert rows == [[f"{month:02}{row:03}", "复核,记录\n下一行", str(-row), ""] for row in range(120)]
    saved = run(dict(paths=[outputs[-1]], target="probe", options=dict(view="preview", csv_only=True)))
    item = saved["items"][0]
    assert item["sample"]["rows"] == preview["rows"] and item["sample"]["more_rows"]
    assert item["delimiter"] == "," and not item["more_text"] and not saved["previews"]
    assert item["text"] == Path(outputs[-1]).read_bytes().decode("utf-8-sig")
    first_csv = Path(outputs[0])
    original_csv = first_csv.read_bytes()
    imported = run(dict(job, paths=[first_csv], name="重读", target="xlsx"))
    book = load_workbook(imported["paths"][0], read_only=True)
    try:
        assert list(book.active.values) == [
            (f"01{row:03}", "复核,记录\n下一行", str(-row), None) for row in range(120)
        ]
    finally:
        book.close()
    assert first_csv.read_bytes() == original_csv
    assert source.read_bytes() == original
    print("XLSX sample, 12 visible CSVs, grid + raw text and CSV reimport OK", flush=True)


def check(exe, root):
    def convert(p, t, **opts):
        start = time.monotonic()
        result = run(
            dict(paths=[str(p)], name="混合 文件", target=t, folder=str(root), options=opts), timeout=90
        )
        print(p.suffix, t, round(time.monotonic() - start, 2), result["bytes"], flush=True)
        return Path(result["paths"][0])

    src = root / "彩色.png"
    Image.new("RGBA", (256, 180), (64, 170, 30, 192)).save(src)
    assert run(dict(paths=[str(src)], target="probe"))["items"][0]["kind"] == "png"
    for t in ("jpg", "webp", "avif", "tiff", "ico"):
        with Image.open(convert(src, t)) as im:
            im.load()
    check_file_errors(root, src)
    check_source_changes(root)
    check_text(root)
    check_project(root)
    check_tiff(root)
    check_sheets(root)
    check_slide_text(root)
    if (exe.parent / "HEIF/HEIF.exe").exists():
        heic = convert(src, "heic")
        assert Image.open(heic).size == (256, 180)
        assert Image.open(convert(heic, "png")).size == (256, 180)
        check_heif_failure(root)
    psd = root / "a.psd"
    PSDImage.frompil(Image.new("RGB", (50, 50), "green")).save(psd)
    assert Image.open(convert(psd, "png")).getpixel((5, 5))[:3] == (0, 128, 0)
    dng = root / "a.dng"
    make_dng(dng)
    assert Image.open(convert(dng, "png")).size == (128, 64)
    pdf = convert(src, "pdf", newpw="test")
    assert fitz.open(pdf).needs_pass
    assert not fitz.open(convert(pdf, "pdf", pw="test")).needs_pass
    d = fitz.open()
    p = d.new_page()
    p.insert_text((50, 100), "FORM 2026", fontsize=40)
    p.insert_text((50, 180), "中文测试", fontname="china-s", fontsize=40)
    p.get_pixmap(matrix=fitz.Matrix(2, 2)).save(src)
    scan = convert(src, "pdf")
    text = convert(scan, "txt", ocr=1).read_text(encoding="utf-8")
    assert "2026" in text and "中文" in text.replace(" ", "")
    marked = root / "带书签的扫描件.pdf"
    with fitz.open(scan) as doc:
        doc.set_toc([
            [1, "网页", -1, {"kind": fitz.LINK_URI, "uri": "https://example.invalid/"}],
            [2, "中文表单", 1],
        ])
        doc.save(marked)
    searchable = convert(marked, "pdf", searchable=True, bookmarks=True)
    with fitz.open(scan) as original, fitz.open(searchable) as result:
        assert result[0].search_for("2026") and result[0].search_for("中文")
        assert original[0].get_pixmap().samples == result[0].get_pixmap().samples
        assert result.get_toc() == [[1, "中文表单", 1]]
    parts = run(
        dict(
            paths=[searchable],
            name="拆分",
            target="split",
            folder=str(root),
            options={"pages": [[0, 0, 0], [0, 0, 90], [0, 0, 0]], "split_every": 2, "bookmarks": True},
        )
    )
    assert len(parts["paths"]) == 2
    with fitz.open(parts["paths"][0]) as first, fitz.open(parts["paths"][1]) as last:
        assert len(first) == 2 and first[1].rotation == 90 and len(last) == 1
        assert first[1].search_for("2026") and last[0].search_for("中文")
        assert first.get_toc() == last.get_toc() == [[1, "中文表单", 1]]
    mixed = run(dict(
        paths=[src, searchable], name="图文合并", target="merge", folder=str(root), options={"bookmarks": True}
    ))
    preview = run(
        dict(
            paths=mixed["paths"],
            target="probe",
            options=dict(view="preview", query="2026", find=True, include_text=True, include_bookmarks=True),
        )
    )
    assert preview["items"][0]["matches"] == [1] and preview["items"][0]["page"] == 1
    assert preview["items"][0]["bookmarks"] == [[1, "中文表单", 2]]
    assert "2026" in preview["items"][0]["text"] and not preview["items"][0]["text_truncated"]
    with Image.open(BytesIO(preview["previews"]["image"])) as im:
        im.verify()
    sources = [src, searchable]
    workspace = run(dict(paths=sources, target="probe", options={"view": "pdf", "remaining": 2}))
    assert set(workspace["previews"]) == {"0-0", "1-0"}
    assert workspace["items"][1]["has_bookmarks"]
    assert workspace["items"][1]["chapter_pages"] == [1]
    arranged = run(
        dict(
            paths=sources,
            mtimes=[item["mtime"] for item in workspace["items"]],
            name="插页",
            target="split",
            folder=str(root),
            options={"pages": [[1, 0, 0], [0, 0, 90]], "split_every": 1},
        )
    )
    first, photo = arranged["paths"]
    with fitz.open(first) as doc, fitz.open(photo) as rotated:
        assert doc[0].search_for("中文") and not rotated[0].get_text().strip()
        assert rotated[0].rotation == 90
        assert rotated[0].rect == fitz.Rect(0, 0, doc[0].rect.height, doc[0].rect.width)
    print("Searchable PDF, split, bookmarks, mixed merge, photo workspace and find OK", flush=True)
    md = root / "文档.md"
    md.write_text("# Forma 中文\n\nText", encoding="utf8")
    word = convert(md, "docx")
    assert "中文" in Document(word).paragraphs[0].text
    if (exe.parent / "LibreOffice/program/soffice.exe").exists():
        book = Workbook()
        book.active.append(["Forma", "中文", 234])
        x = root / "表格.xlsx"
        book.save(x)
        ppt = Presentation()
        ppt.slides.add_slide(ppt.slide_layouts[0]).shapes.title.text = "Forma 中文"
        deck = root / "演示文稿.pptx"
        ppt.save(deck)
        for file in (word, x, deck):
            doc = convert(file, "pdf")
            with fitz.open(doc) as d:
                content = d[0].get_text().replace(" ", "").replace("\n", "")
                assert "Forma" in content and "中文" in content, content
            if file == word:
                assert "Forma" in "".join(p.text for p in Document(convert(doc, "docx")).paragraphs)
        assert load_workbook(convert(convert(x, "ods"), "xlsx")).active["B1"].value == "中文"


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("--variant", choices=["full", "no-office"])
    parser.add_argument(
        "--workers-only", action="store_true", help="Check package contents and workers without opening a window"
    )
    args = parser.parse_args(argv)
    exe = args.exe.resolve()
    assert exe.is_file()
    if args.variant:
        check_layout(exe.parent, args.variant)
    check_icon(exe)
    check_version(exe)
    if not args.workers_only:
        desktop(exe)
    with tempfile.TemporaryDirectory(prefix="QA-中文 ") as tmp:
        with patch.object(sys, "executable", str(exe)), patch.object(sys, "frozen", True, create=True):
            check(exe, Path(tmp))
    print("WORKERS OK (desktop not tested)" if args.workers_only else "BUNDLE OK", flush=True)


if __name__ == "__main__":
    main()
