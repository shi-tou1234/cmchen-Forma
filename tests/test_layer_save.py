"""Save editable copies through the inline editor controls and real task queue."""

import json
from pathlib import Path
from zipfile import ZipFile

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from forma.editor import Layer
from test_ui import app as app, saved_files, wait_for, win as win


def edit(win, app, root):
    path = root / "封面.png"
    Image.new("RGBA", (28, 23), (10, 20, 30, 255)).save(path)
    win.dir.setText(str(root))
    win.change_dir()
    win.import_paths([str(path)], "image")
    wait_for(app, lambda: win.reader is None)
    ed = win.editor
    note = Layer(Image.new("RGBA", (28, 23), (123, 100, 77, 0)), "内部批注", False, 65)
    ed.commit([*ed.layers, note], 1)
    ed.sliders[0].setValue(11)
    return ed, path


def test_save_editable_copy_keeps_hidden_pixels_and_never_overwrites_source(win, app, tmp_path):
    ed, src = edit(win, app, tmp_path)
    original = src.read_bytes()
    existing = src.with_suffix(".forma")
    existing.write_bytes(b"unrelated")
    ed.project_button.click()
    panel = ed.project_save
    assert panel.isVisible() and "隐藏" in panel.hint.text() and "2" in panel.save.text()
    assert not app.activeModalWidget() and panel.folder.text() == str(tmp_path)
    (saved,) = saved_files(win, app, panel.save)
    assert saved.name == "封面 (2).forma"
    assert existing.read_bytes() == b"unrelated" and src.read_bytes() == original
    assert not ed.dirty() and win.stack.currentWidget() == ed
    with ZipFile(saved) as z:
        assert z.namelist() == ["project.json", "layers/00.rgba", "layers/01.rgba"]
        raw = z.read("project.json").decode("utf-8")
        data = json.loads(raw)
        assert "封面.png" not in raw and str(tmp_path) not in raw
        assert data["layers"][1] == {"name": "内部批注", "visible": False, "opacity": 65}
        assert data["tones"][1] == 11 and data["active"] == 1
        assert z.read("layers/01.rgba") == bytes((123, 100, 77, 0)) * (28 * 23)
    src.rename(tmp_path / "移开.png")
    win.import_paths([str(saved)], "image")
    wait_for(app, lambda: win.reader is None)
    assert ed.source == str(saved) and ed.index == 1 and len(ed.layers) == 2
    assert ed.layers[1].im.getpixel((0, 0)) == (123, 100, 77, 0)
    assert ed.sliders[0].value() == 11
    assert not ed.undo and not ed.redo and not ed.dirty()
    assert "内部批注" not in win.settings.value("history", "")
    assert not list(Path(win.temp.name).glob("*.rgba"))


def test_project_shortcut_and_inline_validation_work_without_visible_layers(win, app, tmp_path):
    win.resize(360, 600)
    win.set_motion(True)
    ed, _ = edit(win, app, tmp_path)
    ed.update_layer(0, visible=False)
    assert not ed.export.isEnabled()
    ed.view.setFocus()
    app.processEvents()
    QTest.keyClick(ed.view, Qt.Key_S, Qt.ControlModifier | Qt.ShiftModifier)
    QTest.keyRelease(ed.view, Qt.Key_Shift)
    app.processEvents()
    panel = ed.project_save
    assert ed.work.index == 2 and panel.isVisible() and panel.name.hasFocus()
    assert not app.activeModalWidget() and win.width() == 360
    QTest.keyClick(panel.name, Qt.Key_Escape)
    assert not panel.isVisible() and ed.dirty() and not win.tasks.rows
    ed.project_button.click()
    panel.name.setText("../错误")
    QTest.keyClick(panel.name, Qt.Key_Return)
    assert not win.tasks.rows and "文件名" in win.notice_label.text() and ed.dirty()
    panel.name.setText("私有草稿.forma")
    QTest.keyClick(panel.name, Qt.Key_Return)
    wait_for(app, lambda: win.tasks.rows and win.tasks.rows[-1]["state"] == "已完成")
    (saved,) = win.tasks.rows[-1]["paths"]
    assert saved == str(tmp_path / "私有草稿.forma") and not ed.dirty()
    with ZipFile(saved) as z:
        assert all(not layer["visible"] for layer in json.loads(z.read("project.json"))["layers"])
    assert not ed.export.isEnabled() and not app.activeModalWidget()


def test_save_captures_only_the_clicked_revision_while_editing_continues(win, app, tmp_path):
    ed, _ = edit(win, app, tmp_path)
    first = ed.layers[0].im.tobytes()
    ed.project_button.click()
    ed.project_save.save.click()
    ed.sliders[0].setValue(40)
    ed.update_layer(0, im=Image.new("RGBA", (28, 23), "red"))
    wait_for(app, lambda: win.tasks.rows[-1]["state"] == "已完成")
    record = win.tasks.rows[-1]
    assert ed.dirty() and "_planes" not in record["job"]
    with ZipFile(record["paths"][0]) as z:
        info = json.loads(z.read("project.json"))
        assert info["tones"][1] == 11 and z.read("layers/00.rgba") == first
    assert ed.sliders[0].value() == 40 and ed.layers[0].im.getpixel((0, 0)) == (255, 0, 0, 255)


def test_repeated_submit_only_queues_new_edits_and_still_allows_later_copies(win, app, tmp_path):
    ed, _ = edit(win, app, tmp_path)
    ed.project_button.click()
    panel = ed.project_save
    panel.save.click()
    panel.save.click()
    assert len(win.tasks.rows) == 1 and "重复" in win.notice_label.text()
    ed.sliders[0].setValue(22)
    panel.save.click()
    assert len(win.tasks.rows) == 2
    wait_for(app, lambda: all(row["state"] == "已完成" for row in win.tasks.rows))
    assert not ed.dirty()
    for record, value in zip(win.tasks.rows, (11, 22), strict=True):
        with ZipFile(record["paths"][0]) as z:
            assert json.loads(z.read("project.json"))["tones"][1] == value
    (copy,) = saved_files(win, app, panel.save)
    assert copy.name == "封面 (3).forma"


def test_invalid_project_name_and_folder_stay_inline(win, app, tmp_path, monkeypatch):
    ed, _ = edit(win, app, tmp_path)
    warnings = []
    monkeypatch.setattr("forma.ui.warn", lambda parent, msg: warnings.append(str(msg)))
    ed.project_button.click()
    panel = ed.project_save
    panel.name.setText("封面.")
    panel.save.click()
    assert not warnings and "文件名" in win.notice_label.text()
    panel.name.setText("封面")
    panel.folder.setText("相对目录")
    panel.save.click()
    assert not warnings and "目录" in win.notice_label.text()
    assert not win.tasks.rows and ed.dirty() and panel.isVisible() and not app.activeModalWidget()


def test_project_mouse_open_shows_the_save_action_without_a_second_scroll(win, app, tmp_path):
    win.resize(360, 600)
    win.set_motion(True)
    ed, _ = edit(win, app, tmp_path)
    ed.work.select(2)
    ed.properties.ensureWidgetVisible(ed.project_button)
    app.processEvents()
    QTest.mouseClick(ed.project_button, Qt.LeftButton)
    app.processEvents()
    button = ed.project_save.save
    viewport = ed.properties.viewport()
    assert button.isVisible() and viewport.rect().contains(button.mapTo(viewport, button.rect().bottomRight()))
    assert ed.project_button.hasFocus()
    assert win.width() == 360
