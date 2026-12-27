"""Use the real editor, keyboard shortcuts and the local project worker."""

from PIL import Image

from forma.editor import adjust, flatten, Layer
from forma.jobs import run
from test_layer_project import manifest, project_job
from test_ui import app as app, wait_for, win as win


def example(folder):
    raw = folder / "snapshot.rgba"
    raw.write_bytes(bytes(range(72)))
    result = run(project_job(raw))
    return result["paths"][0]


def test_reopen_project_restores_all_layers_tools_and_only_the_saved_composite(win, app, tmp_path):
    source = example(tmp_path)
    win.import_paths([source], "convert")
    wait_for(app, lambda: win.reader is None)
    ed = win.editor
    info = manifest()
    assert win.stack.currentWidget() == ed and ed.source == source
    assert len(ed.layers) == 3 and ed.index == 1 and ed.list.currentRow() == 1
    assert ed.layers_button.isChecked() and ed.opacity.value() == 35
    assert not ed.meta and ed.meta_btn.isHidden() and "打开工程" in ed.compare.toolTip()
    assert not ed.dirty() and not ed.undo and not ed.redo
    assert ed.tones == tuple(info["tones"])
    expected = []
    for idx, (layer, entry) in enumerate(zip(ed.layers, info["layers"], strict=True)):
        pixels = bytes(range(24 * idx, 24 * idx + 24))
        assert layer.name == entry["name"] and layer.visible is entry["visible"]
        assert layer.opacity == entry["opacity"] and layer.im.tobytes() == pixels
        expected.append(Layer(Image.frombytes("RGBA", (3, 2), pixels), **entry))
    opened = adjust(flatten(expected), info["tones"][1:], info["tones"][0])
    assert ed.original.tobytes() == opened.tobytes() == ed.composite().tobytes()
    ed.update_layer(1, visible=True, opacity=80)
    assert ed.dirty() and ed.original.tobytes() == opened.tobytes()
    ed.go_back()
    assert not ed.dirty() and ed.composite().tobytes() == opened.tobytes()
    image = tmp_path / "普通照片.png"
    Image.new("RGB", (90, 60), "blue").save(image)
    win.import_paths([str(image)], "image")
    wait_for(app, lambda: win.reader is None)
    assert len(ed.layers) == 1 and not any(ed.tones) and not ed.layers_button.isChecked()
    assert ed.compare.text() == "按住看原图" and ed.original.size == (90, 60)


def test_history_reopens_project_and_keeps_unsaved_changes_on_cancel(win, app, tmp_path):
    source = example(tmp_path)
    path = tmp_path / "原图.png"
    Image.new("RGB", (40, 40), "teal").save(path)
    win.dispatch([str(path)], "image")
    ed = win.editor
    ed.sliders[0].setValue(20)
    state = ed.state()
    prompts = []
    win.confirm = lambda msg: prompts.append(msg) or False
    win.goto(4)
    win.tasks.add(dict(title="工程", state="已完成", paths=[source], before=10, note=""))
    win.tasks.table.selectRow(0)
    assert win.tasks.previewbtn.text() == "继续编辑"
    win.tasks.previewbtn.click()
    wait_for(app, lambda: win.reader is None)
    assert len(prompts) == 1 and ed.source == str(path) and ed.state() == state and ed.dirty()
    win.import_paths([source, str(path)], "image")
    assert win.reader is None and len(prompts) == 1 and ed.state() == state
    bad = tmp_path / "损坏.forma"
    bad.write_bytes(b"broken")
    win.import_paths([str(bad)], "image")
    wait_for(app, lambda: win.reader is None)
    assert len(prompts) == 1 and ed.state() == state
    win.confirm = lambda msg: True
    win.goto(4)
    win.tasks.previewbtn.click()
    wait_for(app, lambda: win.reader is None)
    assert ed.source == source and not ed.dirty()
    win.goto(4)
    win.tasks.add(dict(title="照片", state="已完成", paths=[str(path)], before=10, note=""))
    win.tasks.table.selectRow(1)
    assert win.tasks.previewbtn.text() == "预览"
