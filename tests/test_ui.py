"""Qt integration tests on the native Windows platform with hidden windows."""

import time

import pymupdf as fitz
import pytest
from PIL import Image
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog

import forma.ui as ui
from forma import widgets


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


@pytest.fixture
def win(app, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr(widgets, "warn", lambda parent, msg: errors.append(msg))
    w = ui.Window(QSettings(str(tmp_path / "test.ini"), QSettings.IniFormat))
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    app.processEvents()
    yield w
    w.confirm = lambda msg: True
    w.close()
    app.processEvents()
    assert errors == []


def wait_for(app, predicate, limit=40):
    start = time.monotonic()
    while not predicate():
        app.processEvents()
        QTest.qWait(15)
        assert time.monotonic() - start < limit
    app.processEvents()


def test_editor(win, tmp_path, app, monkeypatch):
    p = tmp_path / "白 底.png"
    Image.new("RGB", (500, 400), "white").save(p)
    win.dispatch([str(p)], "image")
    ed = win.editor
    app.processEvents()
    a = ed.view.mapFromScene(40, 40)
    b = ed.view.mapFromScene(180, 80)
    QTest.mousePress(ed.view.viewport(), Qt.LeftButton, pos=a)
    QTest.mouseMove(ed.view.viewport(), b)
    QTest.mouseRelease(ed.view.viewport(), Qt.LeftButton, pos=b)
    assert ed.composite().getpixel((40, 40))[:3] != (255, 255, 255)
    ed.go_back()
    assert ed.composite().getpixel((40, 40))[:3] == (255, 255, 255)
    ed.go_forward()
    assert ed.composite().getpixel((40, 40))[:3] != (255, 255, 255)
    for tool in ["erase", "rect", "oval", "mosaic", "blur", "move", "pick"]:
        ed.set_tool(tool)
        ed.perform((35, 35), (180, 70), [(35, 35)])
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *args: ("中文文字", True))
    ed.set_tool("text")
    ed.perform((40, 40), (40, 40), [])
    assert len(ed.layers) == 2 and ed.layers[-1].im.getbbox()
    ed.list.item(0).setCheckState(Qt.Unchecked)
    assert not ed.layers[-1].visible
    ed.list.item(0).setCheckState(Qt.Checked)
    ed.opacity.setValue(40)
    assert ed.layers[-1].opacity == 40
    ed.reorder(-1)
    assert ed.layers[0].name == "中文文字"
    ed.set_tool("crop")
    ed.ratio.setCurrentIndex(1)
    ed.perform((0, 0), (150, 185), [])
    assert ed.composite().size == (150, 150)
    ed.w.setValue(120)
    ed.resize_all(False)
    assert ed.composite().size == (120, 120)
    ed.sliders[0].setValue(-40)
    ed.go_back()
    assert ed.sliders[0].value() == 0
    ed.go_forward()
    assert ed.sliders[0].value() == -40
    ed.apply_adjust()
    assert len(ed.layers) == 3
    ed.go_back()
    assert len(ed.layers) == 2
    assert Image.open(p).getpixel((40, 40)) == (255, 255, 255)


def test_batch(win, tmp_path, app):
    paths = []
    for i, c in enumerate(["red", "blue", "gold"]):
        p = tmp_path / (str(i) + ".png")
        Image.new("RGB", (200, 150), c).save(p)
        paths.append(str(p))
    win.dispatch(paths, "convert")
    home = win.home
    assert len(home.items) == 3
    home.name.setText("成品")
    home.folder.setText(str(tmp_path))
    home.target.setCurrentIndex(home.outputs.index("webp"))
    home.width.setValue(128)
    home.submit()
    tasks = win.tasks
    wait_for(app, lambda: len([r for r in tasks.rows if r["state"] in ("已完成", "失败")]) == 3)
    assert all(r["state"] == "已完成" for r in tasks.rows), tasks.rows
    assert len(list(tmp_path.glob("*.webp"))) == 3
    for r in tasks.rows:
        assert Image.open(r["paths"][0]).size == (128, 96)
    tasks.table.selectAll()
    assert tasks.zipbtn.isEnabled()
    assert "成品" in win.settings.value("history")
    tasks.clear()
    assert not tasks.rows
    win.dark.setCurrentIndex(1)
    assert win.settings.value("dark") == 1


def test_pdf_workspace(win, tmp_path, app, monkeypatch):
    d = fitz.open()
    for i in range(3):
        d.new_page().insert_text((30, 30), str(i))
    src = tmp_path / "secret.pdf"
    d.save(src, encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="abc", user_pw="abc")
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: ("abc", True))
    win.dispatch([str(src)], "pdf")
    w = win.pdf
    assert w.pages.count() == 3
    w.rotate()
    w.move(1)
    w.pages.setCurrentRow(2)
    w.delete()
    assert w.pages.count() == 2
    wait_for(app, lambda: w.cached is not None)
    w.folder.setText(str(tmp_path))
    w.save()
    wait_for(app, lambda: len(win.tasks.rows) and win.tasks.running is None)
    r = win.tasks.rows[0]
    assert r["state"] == "已完成", r
    with fitz.open(r["paths"][0]) as d:
        assert d.needs_pass and d.authenticate("abc")
        assert len(d) == 2 and d[0].get_text().strip() == "1" and d[1].rotation == 90
    assert "abc" not in win.settings.value("history")


def test_selection_and_new_batch(win, app, tmp_path):
    paths = [tmp_path / f"透明图 {i}.png" for i in range(2)]
    for p in paths:
        Image.new("RGBA", (90, 50), (15, 100, 75, 90)).save(p)
    h = win.home
    win.read_files(h, [str(p) for p in paths])
    wait_for(app, lambda: win.reader is None)
    assert h.target.currentData() == "merge"
    h.table.selectRow(1)
    assert "选中" in h.start.text()
    assert h.target.currentData() == "png"
    h.table.clearSelection()
    assert h.target.currentData() == "merge"
    h.table.selectRow(1)
    h.target.setCurrentIndex(h.outputs.index("webp"))
    h.width.setValue(60)
    h.cut.setChecked(True)
    assert "去背景" in h.review.text()
    h.folder.setText(str(tmp_path))
    h.submit()
    h.submit()
    assert len(win.tasks.rows) == 1 and "未重复添加" in win.notice_label.text()
    assert win.stack.currentWidget() == h and win.status.isVisible()
    wait_for(app, lambda: win.tasks.running is None)
    assert len(win.tasks.rows) == 1
    assert win.tasks.rows[0]["job"]["paths"] == [str(paths[1])]
    assert Image.open(win.tasks.rows[0]["paths"][0]).size == (60, 33)
    assert h.isVisible() and win.notice.isVisible()
    h.clear()
    h.restore_files()
    assert len(h.items) == 2
    h.clear()
    h.open([str(paths[0])])
    assert not h.cut.isChecked() and h.width.value() == 0 and not h.cover.original.isNull()
    assert h.target.currentData() == "png"
    assert not h.password.isVisible()
    win.tasks.clear()
    win.tasks.restore_history()
    assert len(win.tasks.rows) == 1
    assert win.tasks.rows[0]["state"] == "已完成"


def test_pdf_scope_undo_preview(win, app, tmp_path):
    doc = fitz.open()
    for i in range(3):
        doc.new_page().insert_text((80, 80), f"original {i}")
    src = tmp_path / "三页.pdf"
    doc.save(src)
    win.dispatch([str(src)], "pdf")
    w = win.pdf
    assert not w.dirty() and not w.qual.isVisible() and not w.res.isVisible()
    w.rotate()
    assert w.dirty()
    w.undo()
    assert not w.dirty()
    w.redo()
    assert w.plan()[0][2] == 90
    w.undo()
    w.move(1)
    assert w.plan()[0][1] == 1
    w.undo()
    w.delete()
    assert len(w.plan()) == 2
    w.undo()
    assert len(w.plan()) == 3
    w.pages.setCurrentRow(1)
    w.toggle.setChecked(True)
    w.water.setText("WATER")
    wait_for(app, lambda: w.cached and w.cached[0] == w.config())
    assert w.cached[0][-1]["water"] == "WATER"
    assert w.dirty()
    w.folder.setText(str(tmp_path))
    w.save()
    wait_for(app, lambda: win.tasks.running is None)
    row = win.tasks.rows[0]
    assert row["state"] == "已完成", row
    assert not w.dirty()
    with fitz.open(row["paths"][0]) as result:
        assert ["WATER" in page.get_text().replace(" ", "") for page in result] == [False, True, False]
    assert win.stack.currentWidget() == w
    w.only.setChecked(True)
    w.save()
    wait_for(app, lambda: win.tasks.running is None)
    with fitz.open(win.tasks.rows[-1]["paths"][0]) as part:
        assert len(part) == 1 and "original 1" in part[0].get_text()


def test_cancel_then_resume(win, app, tmp_path):
    p = tmp_path / "large.png"
    Image.new("RGB", (550, 600), "teal").save(p)
    h = win.home
    h.open([str(p)])
    h.folder.setText(str(tmp_path))
    h.submit()
    win.stop_current()
    wait_for(app, lambda: win.tasks.running is None)
    r = win.tasks.rows[0]
    assert r["state"] == "已取消"
    win.activate_notice()
    wait_for(app, lambda: win.tasks.running is None)
    assert r["state"] == "已完成"
    assert Image.open(r["paths"][0]).size == (550, 600)


def test_useful_options_only(win, app, tmp_path):
    p = tmp_path / "report.pdf"
    doc = fitz.open()
    doc.new_page().insert_text((100, 100), "Hello")
    doc.save(p)
    h = win.home
    h.open([str(p)])
    assert h.password.isHidden() and h.ocr.isVisible()
    assert h.target.currentData() == "docx" and h.ocr.currentIndex() == 0
    h.target.setCurrentIndex(h.outputs.index("pdf"))
    assert h.ocr.isHidden() and h.qual.isHidden() and h.res.isHidden()
    h.compress.setChecked(True)
    h.toggle.setChecked(True)
    assert h.qual.isVisible() and h.res.isVisible()
    win.goto(4)
    assert win.tasks.empty.isVisible() and not win.tasks.clearbtn.isVisible()
    assert not win.tasks.progress.isVisible()
    win.goto(5)
    assert not win.timeout.isVisible()


def test_import_while_navigating(win, app, tmp_path):
    src = tmp_path / "文件.pdf"
    with fitz.open() as doc:
        doc.new_page().insert_text((40, 50), "Forma")
        doc.save(src)
    win.import_paths([str(src)], "pdf")
    win.goto(5)
    wait_for(app, lambda: win.reader is None)
    assert win.stack.currentIndex() == 5
    assert win.pdf.pages.count() == 1 and win.notice_action.text() == "查看"
    win.activate_notice()
    wait_for(app, lambda: win.pdf.cached is not None)
    assert win.stack.currentWidget() == win.pdf


def test_unsaved_adjustments(win, app, tmp_path):
    photos = [tmp_path / f"照片 {i}.png" for i in range(2)]
    for p in photos:
        Image.new("RGB", (60, 40), "gray").save(p)
    win.import_paths([str(photos[0])], "image")
    wait_for(app, lambda: win.reader is None)
    editor = win.editor
    assert not editor.dirty()
    editor.sliders[0].setValue(25)
    prompts = []
    win.confirm = lambda msg: prompts.append(msg) or False
    win.import_paths([str(photos[1])], "image")
    wait_for(app, lambda: win.reader is None)
    assert len(prompts) == 1 and editor.source == str(photos[0])
    assert editor.sliders[0].value() == 25 and editor.dirty()
    editor.go_back()
    assert not editor.dirty()
