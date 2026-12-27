"""Save editable layer copies without leaving the canvas."""

import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QLineEdit, QWidget

from .core import output_stem, safe_name
from .errors import error_text
from .project import validate
from .widgets import Location, box, btn, focus_input, lbl, row


class ProjectOptions(QWidget):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.host = editor.host
        self.submitted = self.recorded = 0
        layout = box(self, g=6)
        self.name = QLineEdit()
        self.name.setAccessibleName("图层工程文件名")
        self.name.returnPressed.connect(self.submit)
        layout.addWidget(self.name)
        self.folder = Location(self.host)
        layout.addWidget(row(self.folder, btn("更改", lambda: self.host.browse(self.folder), "link")))
        self.hint = lbl("", "muted", True)
        layout.addWidget(self.hint)
        self.save = btn("", self.submit, "primary")
        layout.addWidget(self.save)
        close = QShortcut(QKeySequence("Esc"), self)
        close.setContext(Qt.WidgetWithChildrenShortcut)
        close.activated.connect(self.collapse)

    def reset(self, src):
        self.recorded = self.submitted  # Ignore completions belonging to the previous canvas.
        self.editor.project_button.setChecked(False)
        self.name.clear()
        self.default_name = Path(src).stem
        self.name.setPlaceholderText(self.default_name + ".forma")

    def refresh(self):
        layers = self.editor.layers
        hidden = sum(not layer.visible or not layer.opacity for layer in layers)
        note = f"有 {hidden} 个图层已隐藏或不透明度为零，仍会保存。" if hidden else ""
        self.hint.setText(note + "工程保留图层、透明像素和调色参数，不含撤销记录和拍摄信息。")
        self.hint.setToolTip("分享前请检查每一层。只分享可见画面时，请用「保存图片」。")
        self.save.setText(f"保存 {len(layers)} 个图层到工程")

    def reveal(self):
        if not self.editor.layers:
            return
        self.editor.work.select(2)
        self.editor.project_button.setChecked(True)
        QTimer.singleShot(0, self.focus_name)

    def focus_name(self):
        if self.isVisible():
            focus_input(self.name)
            self.ensure_visible()

    def scroll_to_save(self, opened):
        if opened:
            QTimer.singleShot(0, self.ensure_visible)

    def ensure_visible(self):
        if self.isVisible():
            self.editor.properties.ensureWidgetVisible(self, 0, 6)

    def collapse(self):
        self.editor.project_button.setChecked(False)
        self.editor.project_button.setFocus()

    def submit(self):
        ed = self.editor
        if not ed.layers:
            return
        name = output_stem(self.name.text(), "forma") or self.default_name
        w, h = ed.layers[0].im.size
        info = dict(
            version=1, width=w, height=h, active=ed.index, tones=list(ed.tones),
            layers=[dict(name=l.name, visible=l.visible, opacity=l.opacity) for l in ed.layers],
        )
        try:
            safe_name(name + ".forma")
            size = validate(info) * len(ed.layers)
        except ValueError as error:
            self.host.message("未能保存工程 · " + error_text(error))
            return
        state = ed.state()
        path = Path(self.host.temp.name) / f"{time.time_ns()}.rgba"
        job = self.host.job(
            [dict(path=path, mtime=0, bytes=size)], "forma", dict(project=info), name, self.folder.text()
        )
        # Layer edits are copy-on-write. Only the task thread serialises these pixels.
        job["_planes"] = tuple(layer.im for layer in ed.layers)
        self.submitted += 1
        request = self.submitted

        def saved():
            # Undo may return to this revision. An older retry must not move the saved state back.
            if request > self.recorded:
                self.recorded = request
                ed.project_mode = True
                ed.saved = state
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass  # The window also owns and cleans the private directory on close.

        # Repeated clicks create different temporary paths for the same revision.
        key = (state, ed.index, name.casefold(), Path(self.folder.text()))
        self.host.enqueue([job], saved=saved, queue_key=key)
