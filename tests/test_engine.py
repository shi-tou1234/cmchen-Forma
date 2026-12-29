import threading
import time
import zipfile
from pathlib import Path

import pillow_heif
import pymupdf as fitz
from PIL import Image

pillow_heif.register_heif_opener()
import pytest
from docx import Document

from forma import images
from forma.core import RASTER, detect, office
from forma.engine import execute
from forma.jobs import run


def convert(tmp_path, paths, target, **options):
    if isinstance(paths, Path):
        paths = [paths]
    import tempfile

    work = Path(tempfile.mkdtemp(dir=tmp_path))
    result = execute(dict(paths=[str(x) for x in paths], name="测试", target=target, options=options), work)
    return [work / file for file, name in result["files"]]


@pytest.fixture
def png(tmp_path):
    p = tmp_path / "测试 #1 & (中文).jpg"
    im = Image.new("RGBA", (360, 160), (10, 60, 150, 150))
    ex = Image.Exif()
    ex[271] = "Forma"
    im.save(p, format="PNG", exif=ex)
    return p


@pytest.mark.parametrize("target", RASTER)
def test_bitmap(tmp_path, png, target):
    assert detect(png) == "png"
    (path,) = convert(tmp_path, png, target, width=180)
    assert detect(path) == ("heic" if target == "heif" else target)
    with Image.open(path) as im:
        im.load()
        assert im.size == ((256, 256) if target == "ico" else (180, 80))
        assert 271 not in im.getexif()
        if target in ("png", "webp"):
            assert im.getpixel((0, 0))[3] == 150
    assert images.load(path, detect(path)).width > 0


def test_join_frames(tmp_path, png):
    p = tmp_path / "b.png"
    Image.new("RGB", (160, 180), "red").save(p)
    (a,) = convert(tmp_path, [png, p], "join")
    assert Image.open(a).size == (360, 340)
    (gif,) = convert(tmp_path, [png, p], "animate")
    (result,) = convert(tmp_path, gif, "gif", width=120)
    assert Image.open(result).n_frames == 2
    assert len(convert(tmp_path, result, "frames")) == 2
    svg = tmp_path / "a.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50"><rect width="100" height="50" fill="red"/></svg>'
    )
    (pic,) = convert(tmp_path, svg, "png", width=400)
    assert Image.open(pic).getpixel((50, 50)) == (255, 0, 0, 255)
    svg.write_text('<svg width="200"><script>alert(1)</script></svg>')
    with pytest.raises(ValueError):
        convert(tmp_path, svg, "png")


def test_large(tmp_path):
    p = tmp_path / "large.png"
    Image.new("RGB", (5000, 3400), "red").save(p)
    (out,) = convert(tmp_path, p, "jpg", width=1000)
    assert Image.open(out).size == (1000, 680)
    with pytest.raises(ValueError):
        convert(tmp_path, p, "jpg", width=50000, height=50000)
    with p.open("wb") as f:
        f.truncate(513 * 1024**2)
    with pytest.raises(ValueError):
        detect(p)


def test_pdf(tmp_path, png):
    doc = fitz.open()
    p = doc.new_page()
    p.insert_text((40, 55), "Hello PDF", fontsize=24)
    p.insert_text((40, 100), "中文测试", fontname="china-s")
    for x in (50, 150, 250):
        p.draw_line((x, 200), (x, 300))
    for y in (200, 250, 300):
        p.draw_line((50, y), (250, y))
    for x, y, t in [(70, 230, "A1"), (190, 230, "B1"), (70, 280, "A2"), (190, 280, "B2")]:
        p.insert_text((x, y), t)
    doc.new_page().insert_text((100, 100), "Second")
    src = tmp_path / "a.pdf"
    doc.save(src)
    doc.close()
    (docx,) = convert(tmp_path, src, "docx")
    assert "中文测试" in "".join(p.text for p in Document(docx).paragraphs).replace(" ", "")
    for target, s in [("md", "# Hello PDF"), ("txt", "Second"), ("csv", "B2")]:
        (out,) = convert(tmp_path, src, target)
        assert s in out.read_text(encoding="utf-8-sig")
    (encrypted,) = convert(
        tmp_path,
        src,
        "pdf",
        newpw="secret",
        pages=[[0, 1, 90], [0, 0, 0]],
        margin=5,
        highlight="PDF",
        water="测试",
        note="PDF",
        ink=[[[0.1, 0.5], [0.2, 0.6], [0.4, 0.6]]],
        stamp=str(png),
    )
    assert fitz.open(encrypted).needs_pass
    with pytest.raises(ValueError):
        convert(tmp_path, encrypted, "pdf", pw="bad")
    (plain,) = convert(tmp_path, encrypted, "pdf", pw="secret")
    with fitz.open(plain) as d:
        assert not d.needs_pass and "Second" in d[0].get_text()
        assert d[0].rect.width > d[0].rect.height
        assert len(list(d[1].annots())) >= 3
    split = convert(tmp_path, src, "split", rotate=90)
    assert len(split) == 2 and fitz.open(split[1])[0].rotation == 90
    (merged,) = convert(tmp_path, split, "merge")
    assert len(fitz.open(merged)) == 2
    assert len(convert(tmp_path, merged, "png")) == 2
    (pdf,) = convert(tmp_path, [png, png], "merge")
    assert len(fitz.open(pdf)) == 2
    (compressed,) = convert(tmp_path, pdf, "pdf", compress=True, dpi=72, quality=64)
    assert len(fitz.open(compressed)) == 2
    assert convert(tmp_path, pdf, "images")


def test_ocr(tmp_path):
    blank = tmp_path / "empty.pdf"
    d = fitz.open()
    p = d.new_page()
    d.save(blank)
    with pytest.raises(ValueError):
        convert(tmp_path, blank, "docx")
    p.insert_text((50, 120), "FORMA STUDY 2026", fontsize=38)
    p.insert_text((60, 220), "中文识别", fontname="china-s", fontsize=38)
    im = tmp_path / "scan.png"
    p.get_pixmap(matrix=fitz.Matrix(2, 2)).save(im)
    (scan,) = convert(tmp_path, im, "pdf")
    (ocr,) = convert(tmp_path, scan, "txt", ocr=1)
    text = ocr.read_text(encoding="utf8")
    print("OCR:", text)
    assert "2026" in text and "中" in text


def test_queue(tmp_path, png):
    job = dict(paths=[str(png)], target="png", name="试验", folder=str(tmp_path))
    a = run(job)["paths"][0]
    b = run(job)["paths"][0]
    assert a != b and Image.open(a).size == (360, 160)
    pack = run(dict(job, target="pack", paths=[a, b]))["paths"][0]
    assert len(zipfile.ZipFile(pack).namelist()) == 2
    assert "Forma" in str(run(dict(job, target="probe", options={"view": "image"}))["items"][0]["meta"])
    with pytest.raises(ValueError):
        run(dict(job, name="../outside"))
    with pytest.raises(TimeoutError):
        run(job, timeout=0.001)
    stop = threading.Event()
    timer = threading.Timer(0.03, stop.set)
    timer.start()
    with pytest.raises(InterruptedError):
        run(job, cancel=stop)
    assert len(run(job)["paths"]) == 1
    assert len(list(tmp_path.glob("*.png"))) == 3
    assert Image.open(png).getexif()[271] == "Forma"


def test_bad(tmp_path):
    for bad in (b"", b"PK\x03\x04broken", b"MZ\0exe", b"%PDF-broken", b"\x89PNG\r\n\x1a\nbad"):
        p = tmp_path / "bad.pdf"
        p.write_bytes(bad)
        with pytest.raises(Exception):
            convert(tmp_path, p, "png")
    for key in ["../file", "word/vbaProject.bin", "word/embeddings/a.bin"]:
        with zipfile.ZipFile(p, "w") as z:
            z.writestr(key, b"bad")
        with pytest.raises(ValueError):
            detect(p)
    with zipfile.ZipFile(p, "w", compression=8) as z:
        z.writestr("a", "0" * 3000000)
    with pytest.raises(ValueError):
        detect(p)
    p = tmp_path / "test.html"
    p.write_text('<html><script>alert(1)</script><img src="http://invalid"><h1>Hello</h1></html>')
    (out,) = convert(tmp_path, p, "docx")
    assert Document(out).paragraphs[0].text == "Hello"


@pytest.mark.parametrize("target", ["md", "html"])
@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "gb18030"])
def test_plain_export_matches_word_round_trip(tmp_path, target, encoding, monkeypatch):
    from forma import office as bridge

    path = tmp_path / "plain.txt"
    text = "  甲\t 乙 &amp; <script> '0042'  \r\n\t\n\u3000\r丙\v丁\f戊\u2028己\u2029末行🌼"
    original = text.encode(encoding)
    path.write_bytes(original)
    assert detect(path) == "txt"
    legacy = bridge.to_word(bridge.clean_markup(path, "txt"))
    expected = bridge.from_word(legacy, target)
    monkeypatch.setattr(bridge, "to_word", lambda *_: pytest.fail("unexpected Word conversion"))
    result, = convert(tmp_path, path, target)
    assert result.read_text(encoding="utf-8") == expected
    assert "&lt;script&gt;" in expected and "&amp;amp;" in expected
    assert path.read_bytes() == original


def test_plain_export_keeps_empty_and_xml_guards(tmp_path):
    path = tmp_path / "blank.txt"
    path.write_text(" \t\n\u3000\n", encoding="utf-8")
    with pytest.raises(ValueError, match="输出为空"):
        convert(tmp_path, path, "md")
    page, = convert(tmp_path, path, "html")
    assert "<body></body>" in page.read_text(encoding="utf-8")
    for char in ("\ufffe", "\uffff", "\x07"):
        path.write_text("text" + char, encoding="utf-8")
        with pytest.raises(ValueError):
            convert(tmp_path, path, "md")


def test_office_lookup_is_local_to_one_selection(tmp_path, monkeypatch):
    from forma import core

    monkeypatch.setattr(core, "HOME", tmp_path)
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path))
    monkeypatch.setattr(core, "registered", lambda _: False)
    searches = []
    monkeypatch.setattr(core.shutil, "which", lambda name: searches.append(name))
    bundled = tmp_path / "LibreOffice/program/soffice.exe"
    bundled.parent.mkdir(parents=True)
    bundled.touch()
    kinds = ["docx", "xlsx", "pptx"]
    assert core.choices(kinds) == ["pdf"] and not searches
    fallback = bundled.rename(tmp_path / "soffice.exe")
    assert core.choices(kinds) == [] and searches == ["soffice"]
    monkeypatch.setattr(core.shutil, "which", lambda _: str(fallback))
    assert core.choices(kinds) == ["pdf"]
    assert core.choices(kinds, "ms") == []


@pytest.mark.skipif(not office(), reason="optional LibreOffice")
@pytest.mark.parametrize(
    "kind,outputs",
    [("docx", "pdf doc odt rtf txt md html"), ("xlsx", "pdf xls ods csv"), ("pptx", "pdf ppt odp png")],
)
def test_office(tmp_path, png, kind, outputs):
    src = tmp_path / ("学业 # &." + kind)
    if kind == "docx":
        from docx.oxml import parse_xml

        d = Document()
        d.add_heading("Forma 中文", 1)
        d.add_table(2, 2).cell(0, 0).text = "score"
        d.add_picture(str(png))
        d.add_paragraph()._p.append(
            parse_xml(
                '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><m:r><m:t>x+y=3</m:t></m:r></m:oMath>'
            )
        )
        d.sections[0].header.paragraphs[0].text = "header"
        d.save(src)
    elif kind == "xlsx":
        import openpyxl

        d = openpyxl.Workbook()
        d.active.append(["Forma", "中文", 123])
        d.active["D1"] = "=C1*2"
        d.save(src)
    else:
        import pptx

        d = pptx.Presentation()
        for i in range(2):
            d.slides.add_slide(d.slide_layouts[0]).shapes.title.text = "Forma 中文"
        d.save(src)
    for target in outputs.split():
        start = time.monotonic()
        files = convert(tmp_path, src, target)
        print(kind, target, round(time.monotonic() - start, 2), flush=True)
        if target == "png":
            assert len(files) == 2
            Image.open(files[1]).verify()
        elif target == "pdf":
            with fitz.open(files[0]) as doc:
                s = doc[0].get_text()
                print(s, flush=True)
                assert "Forma" in s and "中文" in s.replace(" ", "").replace("\n", "")
                if kind == "docx":
                    assert doc[0].get_images() and "score" in s and "header" in s
        elif target in ("md", "html", "txt", "csv"):
            assert "Forma" in files[0].read_text(encoding="utf-8-sig")
        else:
            if target == "doc":
                # LibreOffice stores the legacy equation as an embedded OLE object.
                with pytest.raises(ValueError, match="嵌入"):
                    detect(files[0])
                simple = tmp_path / "normal.docx"
                d = Document()
                d.add_paragraph("Normal 中文")
                d.save(simple)
                files = convert(tmp_path, simple, "doc")
            assert detect(files[0]) == target
            (again,) = convert(tmp_path, files[0], kind)
            assert detect(again) == kind


def test_markdown(tmp_path):
    p = tmp_path / "中文.md"
    p.write_text(
        "# 测试\\n\\n| field | value |\\n|---|---|\\n|test|123|".replace("\\n", "\n"), encoding="utf8"
    )
    d = Document(convert(tmp_path, p, "docx")[0])
    assert d.tables[0].cell(1, 1).text == "123" and d.paragraphs[0].text == "测试"


@pytest.mark.parametrize("version,suffix", [(1, "psd"), (2, "psb")])
def test_psd(tmp_path, version, suffix):
    from psd_tools import PSDImage
    from psd_tools.constants import Compression

    d = PSDImage.frompil(Image.new("RGB", (40, 60), "green"), compression=Compression.RAW)
    d.low_level.header.version = version
    src = tmp_path / ("平面." + suffix)
    d.save(src)
    assert detect(src) == suffix
    (out,) = convert(tmp_path, src, "png")
    assert Image.open(out).getpixel((10, 15)) == (0, 128, 0, 255)


@pytest.mark.skipif(not office(), reason="optional LibreOffice")
def test_csv(tmp_path):
    import openpyxl

    p = tmp_path / "data.csv"
    p.write_text("name,amount,value\n中文,22,=2+2\n", encoding="utf-8-sig")
    (xlsx,) = convert(tmp_path, p, "xlsx")
    book = openpyxl.load_workbook(xlsx)
    assert book.active["A2"].value == "中文"
    assert book.active["C2"].data_type != "f"
    assert str(book.active["B2"].value) == "22"


def test_size_and_strip(tmp_path, png):
    im = Image.effect_noise((500, 500), 120).convert("RGBA")
    dst = tmp_path / "size.jpg"
    assert "未达到目标" in images.save(im, dst, "jpg", dict(kb=1))
    assert dst.stat().st_size > 1024
    assert images.save(im, dst, "jpg", dict(kb=80)) == ""
    assert 30 * 1024 < dst.stat().st_size <= 80 * 1024
    (out,) = convert(tmp_path, png, "png", strip=False)
    assert Image.open(out).getexif()[271] == "Forma"
    (out,) = convert(tmp_path, png, "png", cut=True)
    assert Image.open(out).getpixel((0, 0))[3] == 0


def make_dng(path):
    import numpy as np
    import tifffile

    a = np.arange(64 * 128, dtype=np.uint16).reshape(64, 128)
    tifffile.imwrite(
        path,
        a,
        photometric=32803,
        metadata=None,
        extratags=[
            (50706, "B", 4, (1, 4, 0, 0), False),
            (50707, "B", 4, (1, 1, 0, 0), False),
            (50708, "s", 0, "Forma Test", False),
            (271, "s", 0, "Forma", False),
            (272, "s", 0, "Test", False),
            (33421, "H", 2, (2, 2), False),
            (33422, "B", 4, (0, 1, 1, 2), False),
            (50717, "I", 1, 8191, False),
            (50721, "2i", 9, (1, 1, 0, 1, 0, 1, 0, 1, 1, 1, 0, 1, 0, 1, 0, 1, 1, 1), False),
            (50778, "H", 1, 21, False),
        ],
    )


def test_dng(tmp_path):
    src = tmp_path / "相机.dng"
    make_dng(src)
    assert detect(src) == "raw"
    (out,) = convert(tmp_path, src, "png")
    im = Image.open(out)
    assert im.size == (128, 64)
    assert im.getpixel((64, 5)) != im.getpixel((64, 55))
