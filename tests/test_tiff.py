"""Round trips for scanned pages in a single local TIFF."""

from pathlib import Path

import pymupdf as fitz
import pytest
from PIL import Image

from forma.core import MAX_PAGES, choices, destination
from forma.jobs import run
from test_pdf_workflow import choose_action
from test_ui import app as app, saved_files, wait_for, win as win


def scans(folder, name="扫描件", colors=("red", "green", "blue")):
    path = folder / (name + ".tif")
    pages = [Image.new("RGB", (120, 80 + i * 20), color) for i, color in enumerate(colors)]
    pages[0].save(path, save_all=True, append_images=pages[1:], compression="tiff_deflate")
    return path


def test_convert_each_tiff_page_to_numbered_png_or_only_the_first(tmp_path):
    src = scans(tmp_path)
    original = src.read_bytes()
    info = run(dict(paths=[src], target="probe"))["items"][0]
    assert info["kind"] == "tiff" and info["count"] == 3 and info["dims"] == [120, 80]
    assert "frames" in choices(["tiff"]) and "frames" not in choices(["tiff", "jpg"])
    assert destination("frames", ["tiff"]) == "每页转成 PNG 图片"
    job = dict(paths=[src], name="材料", folder=str(tmp_path), options={"width": 60})
    pngs = [Path(p) for p in run(dict(job, target="frames"))["paths"]]
    assert [p.name for p in pngs] == [f"材料-{n:04}.png" for n in range(1, 4)]
    for i, path in enumerate(pngs):
        with Image.open(path) as frame:
            assert frame.size == (60, 40 + i * 10)
            assert frame.getpixel((0, 0))[:3] == [(255, 0, 0), (0, 128, 0), (0, 0, 255)][i]
    (single,) = run(dict(job, target="png"))["paths"]
    with Image.open(single) as first:
        assert first.size == (60, 40) and first.getpixel((0, 0))[:3] == (255, 0, 0)
    assert src.read_bytes() == original


def test_per_page_conversion_limit_does_not_publish_a_partial_scan(win, app, tmp_path):
    src = tmp_path / "过长.tif"
    frame = Image.new("1", (2, 3))
    frame.save(src, save_all=True, append_images=[frame] * MAX_PAGES)
    with pytest.raises(ValueError, match="2000 页"):
        run(dict(paths=[src], target="frames", folder=str(tmp_path), name="拆页"))
    with pytest.raises(ValueError, match="2000 页"):
        run(dict(paths=[src], target="pdf", folder=str(tmp_path), name="合并"))
    assert list(tmp_path.iterdir()) == [src]
    home = win.home
    home.open([str(src)])
    assert "超过 2000 页" in home.file_desc.text()
    for target in ("pdf", "frames"):
        home.target.setCurrentIndex(home.outputs.index(target))
        assert not home.start.isEnabled() and "2000 页" in home.msg.text()
    home.target.setCurrentIndex(home.outputs.index("png"))
    assert home.start.isEnabled() and "只取第一页" in home.hint.text()


def test_merge_and_individual_file_limits_use_separate_page_counts(win, app):
    home = win.home
    home.loaded({"items": [
        dict(path="A.tif", kind="tiff", animated=True, count=1001, bytes=3000),
        dict(path="B.tif", kind="tiff", animated=True, count=1000, bytes=3000),
    ]})
    home.target.setCurrentIndex(home.outputs.index("merge"))
    assert not home.start.isEnabled() and "2000 页" in home.msg.text()
    home.target.setCurrentIndex(home.outputs.index("pdf"))
    assert home.start.isEnabled() and "全部页面" in home.msg.text()
    assert not home.inspectbtn.isEnabled() and "500 页" in home.msg.text()
    home.table.selectRow(0)
    assert home.start.isEnabled() and not home.inspectbtn.isEnabled()
    home.inspect(0)
    assert win.reader is None and "500 页" in win.notice_label.text()
    home.target.setCurrentIndex(home.outputs.index("png"))
    assert home.inspectbtn.isEnabled() and "第一页" in home.inspectbtn.text()


def test_tiff_choices_show_page_count_and_warn_about_a_single_page(win, app, tmp_path):
    home = win.home
    src = scans(tmp_path)
    home.open([str(src)])
    assert "3 页" in home.file_desc.text()
    home.target.setCurrentIndex(home.outputs.index("png"))
    assert "只取第一页" in home.hint.text() and "第一页" in home.inspectbtn.text()
    assert "每页转成 PNG 图片" in home.hint.text()
    home.target.setCurrentIndex(home.outputs.index("frames"))
    assert home.hint.isHidden() and "3 张 PNG" in home.msg.text()
    home.folder.setText(str(tmp_path))
    outputs = saved_files(win, app, home.start)
    assert [p.name for p in outputs] == [f"扫描件-{n:04}.png" for n in range(1, 4)]


def test_default_tiff_action_opens_all_pages_without_changing_photo_editing(win, app, tmp_path):
    home = win.home
    src = scans(tmp_path)
    home.open([str(src)])
    assert home.target.currentData() == "pdf" and "整理 PDF" in home.inspectbtn.text()
    home.inspectbtn.click()
    wait_for(app, lambda: win.reader is None)
    assert win.stack.currentWidget() is win.pdf and win.pdf.pages.count() == 3
    assert not win.tasks.rows
    win.goto(0)
    home.target.setCurrentIndex(home.outputs.index("jpg"))
    home.inspectbtn.click()
    wait_for(app, lambda: win.reader is None)
    assert win.stack.currentWidget() is win.editor
    assert win.editor.original.size == (120, 80) and "仅编辑第一页" in win.editor.info.text()
    win.goto(0)
    home.clear()
    one = scans(tmp_path, "单张", ("white",))
    home.open([str(one)])
    assert home.inspectbtn.text() == "编辑图片"
    assert home.target.currentData() != "pdf" and "第一页" not in home.hint.text()


def test_tiff_to_pdf_keeps_each_sheet_at_the_requested_scale(win, app, tmp_path):
    home = win.home
    src = scans(tmp_path)
    home.open([str(src)])
    home.target.setCurrentIndex(home.outputs.index("pdf"))
    assert "全部页面" in home.msg.text() and home.hint.isHidden()
    home.folder.setText(str(tmp_path))
    home.dpi.setValue(72)
    (result,) = saved_files(win, app, home.start)
    with fitz.open(result) as doc:
        assert [(int(p.rect.width), int(p.rect.height)) for p in doc] == [(120, 80), (120, 100), (120, 120)]
        assert [p.get_pixmap().pixel(12, 12) for p in doc] == [(255, 0, 0), (0, 128, 0), (0, 0, 255)]


def test_mixed_merge_keeps_tiff_order_native_text_and_one_frame_of_gif(tmp_path):
    one = scans(tmp_path, "正面", ("red", "green"))
    two = scans(tmp_path, "背面", ("blue", "yellow"))
    pdf = tmp_path / "附件.pdf"
    with fitz.open() as doc:
        doc.new_page().insert_text((24, 40), "Attachment")
        doc.save(pdf)
    gif = tmp_path / "预览.gif"
    Image.new("RGB", (60, 60), "navy").save(gif, save_all=True, append_images=[Image.new("RGB", (60, 60), "red")])
    result = run(dict(paths=[one, pdf, two, gif], target="merge", name="一套", folder=str(tmp_path)))
    with fitz.open(result["paths"][0]) as doc:
        assert len(doc) == 6
        assert doc[2].get_text().strip() == "Attachment"
        assert [doc[i].get_pixmap().pixel(12, 12) for i in (0, 1, 3, 4, 5)] == [
            (255, 0, 0), (0, 128, 0), (0, 0, 255), (255, 255, 0), (0, 0, 128)
        ]


def test_workspace_counts_each_tiff_page_before_thumbnails(tmp_path):
    sources = [scans(tmp_path), scans(tmp_path, "附表", ("white", "purple"))]
    opts = dict(view="pdf", remaining=4)
    with pytest.raises(ValueError, match="还可添加 4 页"):
        run(dict(paths=sources, target="probe", options=opts))
    opts["remaining"] = 5
    result = run(dict(paths=sources, target="probe", options=opts))
    assert [item["count"] for item in result["items"]] == [3, 2]
    assert set(result["previews"]) == {"0-0", "0-1", "0-2", "1-0", "1-1"}
    assert fitz.Pixmap(result["previews"]["0-1"]).pixel(10, 10) == (0, 128, 0)


def test_page_preview_reuses_the_imported_count_and_checks_source(tmp_path, monkeypatch):
    from forma import engine, images

    src = scans(tmp_path)
    mtime = src.stat().st_mtime_ns
    opts = dict(view="page", page=1, source_count=3)
    job = dict(paths=[src], target="probe", mtimes=[mtime], options=opts)
    monkeypatch.setattr(images, "page_count", lambda *args: pytest.fail("recounted the TIFF"))
    result = engine.execute(job, tmp_path)
    assert result["items"][0]["count"] == 3
    assert fitz.Pixmap(str(tmp_path / "image.png")).pixel(10, 10) == (0, 128, 0, 255)
    with pytest.raises(ValueError, match="源文件已变更"):
        engine.execute(dict(job, mtimes=[mtime - 1]), tmp_path)


def test_select_rotate_and_extract_a_later_tiff_page(win, app, tmp_path):
    source = scans(tmp_path)
    original = source.read_bytes()
    win.dispatch([str(source)], "pdf")
    view = win.pdf
    assert view.pages.count() == 3
    assert "首帧" not in view.impact.text()
    view.pages.setCurrentRow(1)
    view.rotatebtn.click()
    view.only.click()
    wait_for(app, lambda: view.cached and view.cached[0] == view.config())
    preview = view.sheet.page.toImage()
    assert preview.width() < preview.height()
    assert preview.pixelColor(20, 20).name() == "#008000"
    view.folder.setText(str(tmp_path))
    (output,) = saved_files(win, app, view.save_btn)
    with fitz.open(output) as doc:
        assert len(doc) == 1 and doc[0].rect == fitz.Rect(0, 0, 50, 60)
        assert doc[0].get_pixmap().pixel(15, 15) == (0, 128, 0)
    assert source.read_bytes() == original


def test_mixed_page_hints_only_describe_included_sources(win, app, tmp_path):
    src = scans(tmp_path)
    photo = tmp_path / "照片.png"
    Image.new("RGB", (80, 72), "blue").save(photo)
    win.dispatch([str(src), str(photo)], "pdf")
    view = win.pdf
    view.only.click()
    assert "TIFF" in view.impact.text() and "首帧" not in view.impact.text()
    view.pages.setCurrentRow(3)
    assert "TIFF" not in view.impact.text()
    view.up.click()
    assert "TIFF" not in view.impact.text()
    view.pages.setCurrentRow(3)
    assert "TIFF" in view.impact.text()


@pytest.mark.parametrize("together", [True, False])
def test_tiff_duplex_uses_original_page_numbers_and_file_sides(win, app, tmp_path, together):
    front, back = ("red", "green", "blue"), ("white", "yellow")
    if together:
        sources = [scans(tmp_path, "全部", front + back)]
    else:
        sources = [scans(tmp_path, "背面", back), scans(tmp_path, "正面", front)]
    win.dispatch([str(p) for p in sources], "pdf")
    view = win.pdf
    view.folder.setText(str(tmp_path))
    original = view.plan()

    def pair(dialog):
        if not together:
            assert dialog.front.currentIndex() == 1
        assert dialog.preview.item(0, 0).text() == "原第 1 页"
        assert dialog.preview.item(0, 1).text() == ("原第 5 页" if together else "原第 2 页")
        assert dialog.preview.item(2, 1).text() == "无背面"
        dialog.apply.click()

    choose_action(view, "双面扫描排序…", pair)
    view.undo_btn.click()
    assert view.plan() == original
    view.redo_btn.click()
    (output,) = saved_files(win, app, view.save_btn)
    with fitz.open(output) as doc:
        assert [page.get_pixmap().pixel(10, 10) for page in doc] == [
            (255, 0, 0), (255, 255, 0), (0, 128, 0), (255, 255, 255), (0, 0, 255)
        ]


def test_group4_scans_are_searchable_and_split_in_selected_order(tmp_path):
    src = tmp_path / "传真.tif"
    sheets = []
    for number in (2026, 3478):
        with fitz.open() as doc:
            page = doc.new_page(width=420, height=300)
            page.insert_text((40, 100), f"FORM {number}", fontsize=42)
            page.insert_text((40, 166), "中文测试", fontname="china-s", fontsize=36)
            pix = page.get_pixmap(dpi=144, colorspace=fitz.csGRAY)
            sheets.append(Image.frombytes("L", (pix.width, pix.height), pix.samples).convert("1"))
    sheets[0].save(src, compression="group4", save_all=True, append_images=sheets[1:])
    job = dict(paths=[src], folder=str(tmp_path), name="换序", target="split")
    pages = [[0, 1, 0], [0, 0, 0]]
    plain = run(dict(job, options={"pages": pages}))
    searchable = run(dict(job, options={"pages": pages, "searchable": True}))
    assert "新增文字层 2 页" in searchable["note"]
    for a, b, number in zip(plain["paths"], searchable["paths"], ("3478", "2026"), strict=True):
        with fitz.open(a) as before, fitz.open(b) as after:
            assert not before[0].get_text().strip()
            assert after[0].search_for(number) and after[0].search_for("中文")
            assert after[0].get_pixmap().samples == before[0].get_pixmap().samples


def test_tiff_exif_orientation_is_applied_once_per_page(tmp_path):
    import numpy as np
    import tifffile

    src = tmp_path / "方向.tif"
    pixels = np.zeros((30, 60, 3), dtype=np.uint8)
    pixels[:15, :30, 0] = 255
    with tifffile.TiffWriter(src) as out:
        for orientation in (1, 6, 3, 8):
            out.write(pixels, photometric="rgb", extratags=[(274, "H", 1, orientation, False)])
    outputs = run(dict(paths=[src], target="frames", folder=str(tmp_path), name="方向"))["paths"]
    for path, corner in zip(outputs, ((2, 2), (28, 2), (58, 28), (2, 58)), strict=True):
        with Image.open(path) as image:
            assert image.getpixel(corner)[:3] == (255, 0, 0)
            assert image.getexif().get(274, 1) == 1
