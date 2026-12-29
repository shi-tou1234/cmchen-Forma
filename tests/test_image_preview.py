"""Preview image results from the task list without opening an external app."""

import pytest
from PIL import Image
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QInputDialog

from forma.core import MAX_PAGES
from forma.engine import execute
from forma.jobs import run
from test_pdf_preview import inspect_preview
from test_tiff import scans
from test_ui import app as app, saved_files, wait_for, win as win


@pytest.fixture(autouse=True)
def no_file_picker(monkeypatch):
    # A regression to the old file picker must fail instead of blocking an offscreen run.
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: ("", False))


@pytest.mark.parametrize("view", ["", "preview", "image"])
def test_preview_reads_raster_once_and_only_the_editor_needs_exif(tmp_path, monkeypatch, view):
    path = tmp_path / "有方向的图片.jpg"
    exif = Image.Exif()
    exif[271] = "Test camera"
    exif[274] = 6
    Image.new("RGB", (120, 80), "teal").save(path, exif=exif)
    original_open = Image.open
    reads = []

    def track(source, *args, **kwargs):
        if source == path:
            reads.append(source)
        return original_open(source, *args, **kwargs)

    monkeypatch.setattr(Image, "open", track)
    job = dict(paths=[path], target="probe", options=dict(view=view, cover=not view))
    info = execute(job, tmp_path)["items"][0]
    assert reads == [path]
    if not view:
        assert info["dims"] == [120, 80]
        with original_open(tmp_path / "cover.png") as cover:
            assert cover.size == (80, 120)
        return
    assert info["dims"] == [80, 120] and not info["animated"] and not info["alpha"]
    if view == "image":
        assert info["meta"]["Make"] == "Test camera"
    else:
        assert "meta" not in info
        with original_open(tmp_path / "image.png") as preview:
            assert not preview.getexif()


def test_single_image_preview_fits_a_narrow_window_and_reports_original_pixels(win, app, tmp_path):
    src = tmp_path / ("很长的文件名" * 15 + ".png")
    Image.new("RGB", (1536, 2048), "teal").save(src)
    original = src.read_bytes()
    win.resize(360, 600)
    app.processEvents()

    def inspect(dialog):
        assert dialog.width() <= 360 and dialog.height() <= 600
        assert dialog.name.text() == src.name
        assert "1536 × 2048" in dialog.status.text() and "已缩小" in dialog.status.text()
        assert dialog.sheet.page.height() == 1000
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#008080"
        assert not dialog.scroll.horizontalScrollBar().maximum()
        assert not dialog.scroll.verticalScrollBar().maximum()
        QTest.keyClick(dialog, Qt.Key_Equal, Qt.ControlModifier)
        assert dialog.sheet.zoom > 1
        dialog.fit.click()
        assert dialog.sheet.zoom == 1
        assert dialog.folder.isEnabled()

    inspect_preview(win, src, inspect)
    assert src.read_bytes() == original


def test_image_series_probe_rejects_replaced_files_and_missing_results(tmp_path):
    path = tmp_path / "第一页.png"
    job = dict(paths=[path], target="probe", options=dict(view="preview", image_only=True))
    with pytest.raises(ValueError, match="已移动或不存在"):
        run(job)
    path.write_bytes(b"%PDF-1.7\n")
    with pytest.raises(ValueError, match="不是图片"):
        run(job)


@pytest.mark.parametrize("moved, message", [(True, "图片已移动"), (False, "图片已变更")])
def test_image_changed_during_decode_never_reaches_the_preview(tmp_path, monkeypatch, moved, message):
    from forma import images

    path = tmp_path / "扫描.png"
    Image.new("RGB", (128, 172), "green").save(path)
    job = dict(paths=[path], target="probe", options=dict(view="preview", image_only=True))
    job["mtimes"] = [path.stat().st_mtime_ns]
    load = images.load

    def replace_after_loading(*args, **kwargs):
        image = load(*args, **kwargs)
        if moved:
            path.rename(tmp_path / "原图.png")
        else:
            Image.new("RGB", (12, 18), "blue").save(path)
        return image

    monkeypatch.setattr(images, "load", replace_after_loading)
    with pytest.raises(ValueError, match=message):
        execute(job, tmp_path)
    assert not (tmp_path / "image.png").exists()


def test_unreadable_image_uses_a_short_recovery_message(tmp_path):
    path = tmp_path / "无效.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    job = dict(paths=[path], target="probe", options=dict(view="preview", image_only=True))
    with pytest.raises(ValueError, match="图片.*(不完整|损坏|无法读取)"):
        execute(job, tmp_path)
    assert not (tmp_path / "image.png").exists()


def test_single_history_image_recovers_in_place_and_rejects_non_image(win, app, tmp_path, monkeypatch):
    from forma import ui

    path = tmp_path / ("归档扫描件" * 12 + ".JPEG")
    notices = []
    monkeypatch.setattr(ui, "warn", lambda parent, text: notices.append(text))
    win.resize(360, 600)
    win.goto(4)
    win.tasks.add(dict(title="另存", state="已完成", before=80, note="", paths=[str(path)]))
    win.tasks.persist()
    history = win.settings.value("history")
    win.tasks.table.selectRow(0)

    def inspect(d):
        wait_for(app, lambda: "已移动" in d.status.text())
        assert d.name.text() == path.name and d.width() <= 360
        assert d.retry.isVisible() and not d.fit.isEnabled() and d.folder.isEnabled()
        assert not d.scroll.isVisible() and "第 1 张" not in d.problem.text()
        path.write_bytes(b"%PDF-1.7\n")
        d.retry.click()
        wait_for(app, lambda: "不是图片" in d.status.text())
        assert not d.sheet.isVisible() and not d.versions
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (120, 80), "teal").save(path, exif=exif)
        original = path.read_bytes()
        QTest.keyClick(d, Qt.Key_F5)
        wait_for(app, d.sheet.isVisible)
        assert d.fit.isEnabled() and not d.retry.isVisible()
        assert "80 × 120" in d.status.text() and d.sheet.page.height() == 120
        assert list(d.versions) == [str(path)] and path.read_bytes() == original
        assert d.versions[str(path)].mtime == path.stat().st_mtime_ns
        assert d.versions[str(path)].bytes == len(original)
        assert d.width() <= 360 and not d.problem.isVisible()

    inspect_preview(win, path, inspect, from_history=True)
    win.tasks.persist()
    assert not notices and win.settings.value("history") == history


def test_renamed_bmp_and_tiff_share_history_navigation(win, app, tmp_path):
    paths = [tmp_path / "前页.BMP", tmp_path / "附录.TiF"]
    Image.new("RGB", (160, 90), "red").save(paths[0])
    Image.new("RGB", (810, 1200), "blue").save(
        paths[1], save_all=True, append_images=[Image.new("RGB", (90, 90), "green")]
    )
    originals = [p.read_bytes() for p in paths]
    win.goto(4)
    win.tasks.add(dict(title="重命名", state="已完成", before=80, note="", paths=list(map(str, paths))))
    win.tasks.table.selectRow(0)

    def inspect(d):
        wait_for(app, d.sheet.isVisible)
        assert d.files.count() == 2 and d.sheet.page.toImage().pixelColor(1, 1).name() == "#ff0000"
        QTest.keyClick(d, Qt.Key_PageDown)
        wait_for(app, d.sheet.isVisible)
        assert d.files.currentText() == paths[1].name
        assert "TIFF" in d.status.text() and "仅预览第一页" in d.status.text()
        assert d.sheet.page.toImage().pixelColor(1, 1).name() == "#0000ff"
        wide = d.status.text()
        assert "预览已缩小" in wide and "\n" not in wide
        d.resize(360, 574)
        app.processEvents()
        assert d.width() <= 360 and "\n仅预览第一页  ·  预览已缩小" in d.status.text()
        d.resize(860, 734)
        app.processEvents()
        assert d.status.text() == wide

    inspect_preview(win, paths[0], inspect, from_history=True)
    assert [p.read_bytes() for p in paths] == originals


def test_history_previews_numbered_pngs_in_order_and_skips_a_moved_file(win, app, tmp_path):
    src = scans(tmp_path)
    home = win.home
    home.open([str(src)])
    home.target.setCurrentIndex(home.outputs.index("frames"))
    home.folder.setText(str(tmp_path))
    paths = saved_files(win, app, home.start)
    paths[1].rename(tmp_path / "移走.png")
    win.goto(4)
    win.tasks.table.selectRow(0)

    def inspect(dialog):
        wait_for(app, dialog.sheet.isVisible)
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#ff0000"
        assert not dialog.previous.isEnabled() and dialog.next.isEnabled()
        assert dialog.files.count() == 3 and paths[0].name in dialog.files.currentText()
        dialog.next.click()
        assert not dialog.sheet.isVisible()
        wait_for(app, lambda: "已移动或不存在" in dialog.status.text())
        assert dialog.previous.isEnabled() and dialog.next.isEnabled()
        assert dialog.retry.isVisible() and not dialog.fit.isEnabled()
        assert not dialog.scroll.isVisible() and dialog.folder.isEnabled()
        (tmp_path / "移走.png").rename(paths[1])
        dialog.retry.click()
        wait_for(app, dialog.sheet.isVisible)
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#008000"
        assert dialog.position.value() == 2 and dialog.fit.isEnabled() and not dialog.retry.isVisible()
        QTest.keyClick(dialog, Qt.Key_PageDown)
        wait_for(app, dialog.sheet.isVisible)
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#0000ff"
        assert not dialog.next.isEnabled() and dialog.position.value() == 3
        assert paths[-1].name in dialog.windowTitle()
        dialog.files.setCurrentIndex(0)
        wait_for(app, dialog.sheet.isVisible)
        assert dialog.position.value() == 1 and dialog.sheet.page.height() == 80

    inspect_preview(win, paths[0], inspect, from_history=True)


def test_history_mixed_jpeg_and_webp_use_one_preview(win, app, tmp_path):
    paths = [tmp_path / "正面.JPEG", tmp_path / "背面.WebP"]
    Image.new("RGB", (120, 80), "red").save(paths[0])
    Image.new("RGB", (80, 120), "blue").save(paths[1])
    win.goto(4)
    win.tasks.add(dict(title="核对", state="已完成", before=100, note="", paths=list(map(str, paths))))
    win.tasks.table.selectRow(0)

    def inspect(dialog):
        wait_for(app, dialog.sheet.isVisible)
        assert "JPG" in dialog.status.text() and dialog.sheet.page.width() == 120
        QTest.keyClick(dialog, Qt.Key_PageDown)
        wait_for(app, dialog.sheet.isVisible)
        assert "WEBP" in dialog.status.text() and dialog.sheet.page.height() == 120
        assert dialog.files.currentText() == paths[1].name

    inspect_preview(win, paths[0], inspect, from_history=True)


def test_series_can_jump_from_a_missing_first_file_to_the_last_image(win, app, tmp_path):
    win.resize(360, 600)
    paths = [str(tmp_path / f"表单-{n:04}.png") for n in range(1, MAX_PAGES + 1)]
    Image.new("RGB", (96, 72), "teal").save(paths[-1])
    win.goto(4)
    win.tasks.add(dict(title="导出的图片", state="已完成", before=2000, note="", paths=paths))
    win.tasks.table.selectRow(0)

    def inspect(dialog):
        wait_for(app, lambda: "已移动或不存在" in dialog.status.text())
        assert dialog.position.maximum() == MAX_PAGES and not dialog.sheet.isVisible()
        assert dialog.width() <= 360 and dialog.height() <= 600
        QTest.keyClick(dialog, Qt.Key_G, Qt.ControlModifier)
        assert dialog.position.hasFocus()
        QTest.keyClicks(dialog.position, str(MAX_PAGES))
        QTest.keyClick(dialog.position, Qt.Key_Return)
        wait_for(app, dialog.sheet.isVisible)
        assert dialog.files.currentIndex() == MAX_PAGES - 1 and not dialog.next.isEnabled()
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#008080"
        assert list(dialog.versions) == [paths[-1]]
        assert dialog.width() <= 360
        QTest.keyClick(dialog, Qt.Key_PageUp)
        assert dialog.position.value() == MAX_PAGES - 1
        dialog.reject()
        assert not dialog.delay.isActive() and dialog.worker is None

    inspect_preview(win, paths[0], inspect, from_history=True)


def test_preview_tracks_the_latest_picture_and_rejects_a_changed_result(win, app, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", opened.append)
    other = tmp_path / "另一目录"
    other.mkdir()
    paths = []
    for index, color in enumerate(("red", "green", "blue")):
        path = (other if index == 2 else tmp_path) / f"原图-{index}.png"
        Image.new("RGB", (140, 200), color).save(path)
        paths.append(str(path))
    win.goto(4)
    win.tasks.add(dict(title="预览", state="已完成", before=400, note="", paths=paths))
    win.tasks.table.selectRow(0)

    def inspect(dialog):
        wait_for(app, dialog.sheet.isVisible)
        dialog.next.click()
        wait_for(app, lambda: dialog.worker is not None)
        dialog.next.click()
        wait_for(app, dialog.sheet.isVisible)
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#0000ff"
        dialog.folder.click()
        assert opened == [QUrl.fromLocalFile(str(other))]
        Image.new("RGB", (140, 200), "gold").save(paths[0])
        dialog.files.setCurrentIndex(0)
        wait_for(app, lambda: "已变更" in dialog.status.text())
        assert not dialog.sheet.isVisible()
        assert "重新读取" in dialog.status.text()
        assert dialog.retry.isVisible() and not dialog.fit.isEnabled()
        dialog.folder.click()
        assert opened[-1] == QUrl.fromLocalFile(str(tmp_path))
        QTest.keyClick(dialog, Qt.Key_F5)
        wait_for(app, dialog.sheet.isVisible)
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#ffd700"
        dialog.next.click()
        wait_for(app, lambda: dialog.worker is not None)
        dialog.reject()
        assert not dialog.delay.isActive() and dialog.worker is None

    inspect_preview(win, paths[0], inspect, from_history=True)


@pytest.mark.parametrize("ext,warning", [("gif", "仅预览首帧"), ("tif", "仅预览第一页")])
def test_image_preview_identifies_the_first_frame_of_a_stack(win, tmp_path, ext, warning):
    src = tmp_path / f"多张.{ext}"
    Image.new("RGB", (150, 120), "red").save(
        src, save_all=True, append_images=[Image.new("RGB", (150, 120), "blue")]
    )

    def inspect(dialog):
        assert warning in dialog.status.text() and "已缩小" not in dialog.status.text()
        assert dialog.sheet.page.toImage().pixelColor(10, 10).name() == "#ff0000"

    inspect_preview(win, src, inspect)
