"""Qt integration tests on the native Windows platform with hidden windows."""

import os
import time
import zipfile
from pathlib import Path

import pymupdf as fitz
import pytest
from PIL import Image
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QInputDialog, QPushButton

import forma.ui as ui
from forma import widgets


@pytest.fixture(scope="module")
def app(request):
    app = QApplication.instance() or QApplication([])
    if request.config.getoption("--offscreen"):
        assert app.platformName() == "offscreen"
        assert app.testAttribute(Qt.AA_DontUseNativeDialogs)
        # On Windows the offscreen plugin can start with an empty font database.
        # Box glyphs for every character give wrong label widths and hide missing text.
        if os.name == "nt":
            fonts = Path(os.environ["WINDIR"]) / "Fonts"
            for family, files in [
                ("Microsoft YaHei UI", ("msyh.ttc", "msyhbd.ttc")),
                ("Segoe UI", ("segoeui.ttf", "seguisb.ttf")),
            ]:
                if family not in QFontDatabase.families():
                    for filename in files:
                        if (fonts / filename).is_file():
                            QFontDatabase.addApplicationFont(str(fonts / filename))
        assert QFontMetrics(QFont("Microsoft YaHei UI")).inFont("页"), "Qt needs a Chinese font for layout tests"
    if app.style().objectName() != "fusion":
        app.setStyle("Fusion")
    return app


@pytest.fixture
def win(app, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr(widgets, "warn", lambda parent, msg: errors.append(msg))
    w = ui.Window(QSettings(str(tmp_path / "test.ini"), QSettings.IniFormat))
    # The offscreen plugin has its own virtual desktop. Hiding the window
    # from that desktop would also prevent focus and keyboard shortcuts.
    if app.platformName() != "offscreen":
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


def test_settings_show_the_current_package_version(win):
    from PySide6.QtWidgets import QLabel

    from forma import __version__

    win.goto(5)
    text = [label.text() for label in win.prefs.findChildren(QLabel)]
    assert any(s.startswith(f"Forma {__version__} ") and "不会覆盖原件" in s for s in text)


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


def test_disjoint_selection_survives_move_remove_and_restore(win):
    home = win.home
    items = [dict(path=f"{i}.png", kind="png", bytes=100) for i in range(12)]
    home.loaded(dict(items=items))
    rows = [0, 1, 2, 5, 8, 9, 10]
    home.refresh(rows)
    home.move(2, 1)
    assert home.indices() == [0, 1, 3, 5, 8, 9, 10]
    assert home.current_items() == [items[i] for i in rows]
    home.restore_files()
    assert home.indices() == rows
    home.remove()
    assert home.items == [item for i, item in enumerate(items) if i not in rows]
    home.restore_files()
    assert home.items == items and home.indices() == rows
    home.refresh()
    assert not home.indices()


def test_batch_checks_each_name_and_new_destination_before_enqueue(win, tmp_path, monkeypatch):
    checked = []
    local = ui.local

    def track(path):
        checked.append(path)
        return local(path)

    monkeypatch.setattr(ui, "local", track)
    job = dict(name="first", folder=str(tmp_path))
    other = str(tmp_path / "other")
    assert not win.enqueue([job, dict(job, name="second"), dict(job, folder=other), dict(job, folder="relative")])
    assert checked == [str(tmp_path), other] and not win.tasks.rows
    assert not win.enqueue([job, dict(job, name="../invalid")])
    assert not win.tasks.rows


def test_history_keeps_last_sixty_completed_in_order(win):
    import json

    tasks = win.tasks
    tasks.rows = [
        dict(title=str(i), state="已完成" if i % 2 else "已取消", job={"pw": "secret"}) for i in range(140)
    ]
    tasks.persist()
    history = json.loads(win.settings.value("history"))
    assert history == [dict(title=str(i), state="已完成") for i in range(21, 140, 2)]


def test_bulk_cancel_and_retry_keep_selection_and_sync_once(win, monkeypatch):
    tasks = win.tasks
    for i in range(30):
        tasks.add(dict(title=str(i), state="等待中", job={"target": "jpg"}, note="", before=10), sync=False)
    tasks.sync_summary()
    tasks.table.selectAll()
    calls = []
    sync = tasks.sync_summary

    def counted():
        calls.append(True)
        sync()

    monkeypatch.setattr(tasks, "sync_summary", counted)
    monkeypatch.setattr(tasks, "next", lambda: None)
    for action, state, note in [(tasks.cancel, "已取消", "未执行"), (tasks.retry, "等待中", "")]:
        calls.clear()
        action()
        assert len(calls) == 1
        assert tasks.selected() == list(range(30))
        assert tasks.retrybtn.isEnabled() == (state == "已取消")
        assert tasks.cancelbtn.isEnabled() == (state == "等待中")
        for i, row in enumerate(tasks.rows):
            assert row["state"] == tasks.table.item(i, 1).text() == state
            assert row["note"] == tasks.table.item(i, 3).toolTip() == note
    tasks.cancel()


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


def sample_pdf(tmp_path, name="报告"):
    path = tmp_path / (name + ".pdf")
    with fitz.open() as doc:
        for i in range(3):
            doc.new_page().insert_text((45, 65), f"Chapter {i + 1}")
        doc.save(path)
    return str(path)


def saved_files(win, app, button):
    before = len(win.tasks.rows)
    QTest.mouseClick(button, Qt.LeftButton)
    assert len(win.tasks.rows) > before
    wait_for(app, lambda: all(r["state"] in ("已完成", "失败") for r in win.tasks.rows[before:]), 90)
    rows = win.tasks.rows[before:]
    assert all(r["state"] == "已完成" for r in rows), rows
    return [Path(path) for r in rows for path in r["paths"]]


def test_doc_quick_actions_keep_home_separate(win, app, tmp_path, monkeypatch):
    p = tmp_path / "之前的图片.png"
    Image.new("RGB", (100, 90), "blue").save(p)
    win.home.open([str(p)])
    src = sample_pdf(tmp_path)
    win.nav[3].click()
    docs = win.docs
    monkeypatch.setattr(win, "files", lambda mode: [src])
    docs.quick_open("txt")
    wait_for(app, lambda: win.reader is None)
    assert win.stack.currentWidget() is docs and docs.target.currentData() == "txt"
    assert [it["path"] for it in win.home.items] == [str(p)]
    docs.folder.setText(str(tmp_path))
    docs.save_key.activated.emit()
    wait_for(app, lambda: win.tasks.running is None)
    assert "Chapter 3" in Path(win.tasks.rows[0]["paths"][0]).read_text(encoding="utf8")
    docs.clearbtn.click()
    docs.quick_open("docx")
    wait_for(app, lambda: win.reader is None)
    assert docs.target.currentData() == "docx"
    docs.folder.setText(str(tmp_path))
    (word,) = saved_files(win, app, docs.start)
    from docx import Document

    assert any("Chapter 2" in p.text for p in Document(word).paragraphs)


def test_quick_merge_one_at_a_time(win, app, tmp_path, monkeypatch):
    files = iter([sample_pdf(tmp_path, "甲"), sample_pdf(tmp_path, "乙")])
    monkeypatch.setattr(win, "files", lambda mode: [next(files)])
    h = win.home
    h.quick_open("merge")
    wait_for(app, lambda: win.reader is None)
    assert "添加" in h.start.text() and "至少" in h.msg.text()
    h.start.click()
    wait_for(app, lambda: win.reader is None)
    assert h.target.currentData() == "merge"
    h.folder.setText(str(tmp_path))
    (merged,) = saved_files(win, app, h.start)
    with fitz.open(merged) as doc:
        assert len(doc) == 6


def test_reorder_join_animate_and_recover(win, app, tmp_path):
    paths = []
    for i, color in enumerate(("red", "blue", "green")):
        path = tmp_path / f"{i}.png"
        Image.new("RGB", (64, 40), color).save(path)
        paths.append(str(path))
    h = win.home
    h.open(paths)
    h.folder.setText(str(tmp_path))
    h.target.setCurrentIndex(h.outputs.index("join"))
    h.direction.setCurrentIndex(1)
    QTest.mouseClick(h.table.cellWidget(1, 3).findChildren(QPushButton)[0], Qt.LeftButton)
    assert h.indices() == [] and h.target.currentData() == "join"
    (joined,) = saved_files(win, app, h.start)
    with Image.open(joined) as im:
        assert im.size == (192, 40) and im.getpixel((5, 5))[:3] == (0, 0, 255)
    h.restore.click()
    assert [it["path"] for it in h.items] == paths
    h.target.setCurrentIndex(h.outputs.index("animate"))
    h.duration.setValue(450)
    h.table.selectRow(1)
    h.removebtn.click()
    h.restore.click()
    assert h.indices() == [1]
    h.allbtn.click()
    assert h.target.currentData() == "animate"
    (gif,) = saved_files(win, app, h.start)
    with Image.open(gif) as im:
        assert im.n_frames == 3 and im.info["duration"] == 450
    h.clearbtn.click()
    h.open([str(gif)])
    h.target.setCurrentIndex(h.outputs.index("frames"))
    h.folder.setText(str(tmp_path))
    assert len(saved_files(win, app, h.start)) == 3


def test_marked_pages_survive_browsing_and_moves(win, app, tmp_path):
    win.dispatch([sample_pdf(tmp_path)], "pdf")
    w = win.pdf
    w.folder.setText(str(tmp_path))
    w.pages.selectAll()
    w.invert()
    assert not w.pages.selectedItems()
    w.pages.setCurrentRow(1)
    assert w.selection_refs() == {(0, 1)}
    w.toggle.click()
    w.water.setText("DRAFT")
    w.pages.setCurrentRow(2)
    assert w.config()[-1] == {} and "第 2 页" in w.impact.text()
    assert w.retarget.isVisible()
    w.up.click()
    assert "第 3 页" in w.impact.text()
    w.only.click()
    assert not w.save_btn.isEnabled()
    w.only.click()
    (output,) = saved_files(win, app, w.save_btn)
    with fitz.open(output) as doc:
        assert ["DRAFT" in p.get_text().replace(" ", "") for p in doc] == [False, False, True]
        assert "Chapter 2" in doc[2].get_text()
    w.pages.setCurrentRow(0)
    assert not w.dirty()
    w.retarget.click()
    assert w.dirty() and "第 1 页" in w.impact.text()
    w.delete()
    assert not w.save_btn.isEnabled()
    w.undo()
    assert w.save_btn.isEnabled() and "第 1 页" in w.impact.text()
    w.scope.click()
    assert w.config()[-1]["water"] == "DRAFT"
    w.water.clear()
    assert not w.marked_pages


def test_editor_pick_overlay_and_export(win, app, tmp_path, monkeypatch):
    p = tmp_path / "底图.png"
    im = Image.new("RGB", (300, 200), "white")
    im.paste("red", (100, 60, 210, 170))
    im.save(p)
    win.settings.setValue("folder", str(tmp_path))
    win.dispatch([str(p)], "image")
    e = win.editor
    app.processEvents()
    e.pick_bg.click()
    assert e.tool == "pick" and not e.cut_btn.isEnabled()
    QTest.mouseClick(e.view.viewport(), Qt.LeftButton, pos=e.view.mapFromScene(20, 20))
    assert e.cut_btn.isEnabled()
    e.cut_btn.click()
    assert e.composite().getpixel((20, 20))[3] == 0
    e.back.click()
    assert e.composite().getpixel((20, 20))[3] == 255
    e.forward.click()
    e.w.setValue(150)
    assert "裁掉" in e.size_hint.text()
    e.scale_btn.click()
    assert e.composite().size == (150, 100) and not e.scale_btn.isEnabled()
    e.list.item(0).setCheckState(Qt.Unchecked)
    assert not e.export.isEnabled()
    e.list.item(0).setCheckState(Qt.Checked)
    overlay = tmp_path / "叠图.png"
    Image.new("RGB", (20, 20), "blue").save(overlay)
    monkeypatch.setattr(QInputDialog, "getInt", lambda *args: (10, True))
    e.overlay([str(overlay)])
    e.tool_buttons["move"].click()
    e.preview_move(-35, 0)
    preview = e.view.item.pixmap().toImage()
    assert preview.pixelColor(40, 50).blue() == 255 and preview.pixelColor(70, 50).red() == 255
    e.perform((75, 50), (40, 50), [])
    e.view.zoom(1.25)
    zoom = e.view.transform().m11()
    e.compare.click()
    assert e.view.transform().m11() == pytest.approx(zoom)
    QTimer.singleShot(80, lambda: app.activeModalWidget().accept())
    (output,) = saved_files(win, app, e.export)
    with Image.open(output) as image:
        assert image.size == (150, 100)
        assert image.getpixel((40, 50))[:3] == (0, 0, 255)
        assert image.getpixel((70, 50))[:3] == (255, 0, 0)
    assert not e.dirty()


def test_history_zip_undo_and_preferences(win, app, tmp_path):
    old = win.default()
    win.home.folder.setText(str(tmp_path / "单独保存"))
    win.dir.setText(str(tmp_path))
    win.change_dir()
    assert old != win.default() and win.docs.folder.text() == str(tmp_path)
    assert win.home.folder.text() == str(tmp_path / "单独保存")
    paths = []
    for i in range(2):
        path = tmp_path / f"图片{i}.png"
        Image.new("RGB", (45, 47), "red").save(path)
        paths.append(str(path))
    win.home.open(paths)
    win.home.target.setCurrentIndex(win.home.outputs.index("webp"))
    results = saved_files(win, app, win.home.start)
    assert win.nav[4].shortcut().toString() == "Ctrl+5"
    win.nav[4].click()
    tasks = win.tasks
    tasks.table.selectAll()
    assert "2 个文件" in tasks.zipbtn.text()
    (archive,) = saved_files(win, app, tasks.zipbtn)
    with zipfile.ZipFile(archive) as z:
        assert sorted(z.namelist()) == sorted(p.name for p in results)
    assert tasks.previewbtn.isHidden()
    tasks.clearbtn.click()
    win.notice.hide()
    assert tasks.undo_btn.isVisible()
    tasks.undo_btn.click()
    assert len(tasks.rows) == 3 and archive.is_file()
    tasks.rows[0]["paths"] = [str(tmp_path / "已移动.png")]
    tasks.table.selectAll()
    messages = []
    win.confirm = lambda text: messages.append(text) or False
    tasks.zipbtn.click()
    assert messages and len(tasks.rows) == 3
    win.nav[5].click()
    win.prefs.findChild(QCheckBox).click()
    assert not win.settings.contains("history")
    assert archive.is_file()


def test_interrupt_and_reduce_motion(win, app, monkeypatch):
    from forma import motion

    system_enabled = motion.enabled
    monkeypatch.setattr(motion, "enabled", lambda widget: widget.isVisible())
    for i in [1, 4, 2, 5, 3, 0]:
        win.goto(i)
        QTest.qWait(19)
        assert win.stack.currentIndex() == i
        assert win.stack._outgoing.testAttribute(Qt.WA_TransparentForMouseEvents)
    QTest.qWait(240)
    assert win.stack._outgoing.isHidden() and win.stack._outgoing.image.isNull()
    assert win.indicator.geometry() == win.nav[0].geometry()
    win.goto(5)
    check = win.prefs.findChild(QCheckBox)
    check.click()
    QTest.qWait(28)
    check.click()
    win.goto(0)
    assert check.amount == float(check.isChecked())
    win.resize(380, 680)
    app.processEvents()
    assert win.stack._outgoing.isHidden()
    monkeypatch.setattr(motion, "enabled", system_enabled)
    app.setProperty("reduceMotion", True)
    try:
        win.goto(5)
        check.click()
        assert check.amount == float(check.isChecked())
        assert win.stack._outgoing.isHidden()
        assert win.indicator.geometry() == win.nav[5].geometry()
        win.status_progress.show()
        win.status_progress.setValue(72)
        assert win.status_progress.shown == 72
    finally:
        app.setProperty("reduceMotion", False)


def test_motion_list_and_footer(win, app):
    h = win.home
    paths = [f"{i} - 中文.png" for i in range(500)]
    h.loaded({"items": [{"path": p, "kind": "png", "bytes": 3000, "mtime": 0} for p in paths]})
    app.processEvents()
    table = h.table
    assert len(table.controls) < 35
    assert table.cellWidget(0, 3)
    table.verticalScrollBar().setValue(table.verticalScrollBar().maximum())
    app.processEvents()
    assert table.cellWidget(499, 3) and not table.cellWidget(0, 3)
    table.selectRow(499)
    table.cellWidget(499, 3).findChildren(QPushButton)[0].click()
    assert table.item(498, 0).text() == paths[-1] and h.indices() == [498]
    h.restore_files()
    assert h.indices() == [499] and h.items[-1]["path"] == paths[-1]
    h.clear()
    h.restore_files()
    app.processEvents()
    assert table.cellWidget(table.rowAt(0), 3)
    size = win.stack.geometry()
    win.message("正在读取文件…", "取消", lambda: None, timeout=0)
    app.processEvents()
    assert win.stack.geometry() == size
    win.message("未完成", details="测试错误")
    win.close_notice()
    QTest.qWait(200)
    assert win.stack.geometry() == size and win.notice.isHidden()


def test_recycled_rows_and_scope(win, app):
    h = win.home
    items = [dict(path=f"{i}.png", kind="png", bytes=120, alpha=i == 1) for i in range(500)]
    h.loaded(dict(items=items))
    t = h.table
    app.processEvents()
    t.selectRow(0)
    h.target.setCurrentIndex(h.outputs.index("jpg"))
    assert h.hint.isHidden()
    changes = []
    h.target.model().rowsInserted.connect(lambda *_: changes.append(True))
    t.selectRow(1)
    assert not changes and "透明" in h.hint.text()
    t.clearSelection()
    assert changes and "join" in h.outputs
    for width in (1160, 940, 360, 680, 1160):
        win.resize(width, 650)
        app.processEvents()
        for pos in (0, 25, 88, 489, 499):
            t.verticalScrollBar().setValue(pos)
            app.processEvents()
            for i, controls in t.controls.items():
                assert controls.geometry() == t.visualRect(t.model().index(i, 3))
                assert controls.down.accessibleName() == f"下移 {i}.png"
            assert len(t.controls) + len(t.pool) < 30
    old = t.cellWidget(499, 3)
    QTest.mousePress(old.up, Qt.LeftButton)
    t.verticalScrollBar().setValue(0)
    QTest.mouseRelease(old.up, Qt.LeftButton)
    assert h.items == items
    assert old in t.pool or old in t.controls.values()
    assert not old.up.isDown()
    h.clear()
    assert not t.controls


def test_drag_layers_with_transparency_and_filter(win, app):
    from forma.editor import Layer

    e = win.editor
    under = Image.new("RGBA", (48, 48), "red")
    moving = Image.new("RGBA", (48, 48), "blue")
    above = Image.new("RGBA", (48, 48))
    above.putpixel((0, 0), (0, 255, 0, 255))
    e.layers = [Layer(under, "A"), Layer(moving, "B", opacity=50), Layer(above, "C")]
    e.index = 1
    e.animated = False
    e.sync()
    for delta in (-8, 8):
        e.preview_move(delta, 0)
        im = e.view.item.pixmap().toImage()
        assert im.pixelColor(0, 0).green() == 255
        assert im.pixelColor(45 if delta < 0 else 1, 4).red() == 255
        assert abs(im.pixelColor(24, 24).blue() - 128) <= 1
    e.tones = (1,) + (0,) * 8
    e.render()
    e.preview_move(8, 0)
    pixel = e.view.item.pixmap().toImage().pixelColor(24, 24)
    assert pixel.red() == pixel.green() == pixel.blue()


def test_compact_panes_and_theme(win, app, tmp_path):
    from forma.motion import color

    win.resize(360, 600)
    win.home.loaded({"items": [{"path": "图像.png", "kind": "png", "bytes": 90}]})
    app.processEvents()
    assert win.home.work.compact
    win.home.work.group.button(1).click()
    win.home.toggle.click()
    assert win.home.start.isVisible()
    win.dispatch([sample_pdf(tmp_path)], "pdf")
    app.processEvents()
    win.pdf.work.select(2)
    assert win.pdf.save_btn.isVisible()
    for dark in (1, 0):
        win.dark.setCurrentIndex(dark)
        assert color("paper").name() == ("#20292e" if dark else "#ffffff")
        for i in range(6):
            win.goto(i)
            app.processEvents()
            assert win.width() == 360
            assert win.stack.currentWidget().size().width() <= 360
            assert all(win.rail.rect().contains(b.geometry()) for b in win.nav)
    win.resize(1160, 760)
    win.goto(2)
    app.processEvents()
    assert all(v.isVisible() for v, _ in win.pdf.work.views)


def test_edge_text_and_output_names(win, app, tmp_path, monkeypatch):
    src = tmp_path / "照片.png"
    Image.new("RGB", (420, 300), "white").save(src)
    win.dispatch([str(src)], "image")
    e = win.editor
    e.set_tool("text")
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *args: ("旅行手帐", True))
    e.perform((400, 290), (400, 290), [])
    edge = e.layers[-1].im.getbbox()
    e.perform((10, 10), (10, 10), [])
    center = e.layers[-1].im.getbbox()
    assert edge and center
    assert edge[2] - edge[0] == center[2] - center[0]
    assert edge[3] - edge[1] == center[3] - center[1]
    win.goto(0)
    h = win.home
    h.open([str(src)])
    h.name.setText("示例.JPG")
    h.folder.setText(str(tmp_path))
    h.target.setCurrentIndex(h.outputs.index("jpg"))
    (output,) = saved_files(win, app, h.start)
    assert output.name == "示例.jpg"
    assert ui.output_stem("示例.初版.pdf", "merge") == "示例.初版"
    assert ui.output_stem("v1.2", "jpg") == "v1.2"
