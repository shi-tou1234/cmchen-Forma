"""Read-only, size-bounded preview of a saved image."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QWidget

from .core import size
from .resultpreview import ResultPreview
from .widgets import box, btn, lbl, open_folder, preview_zoom, row


class ImagePreview(ResultPreview):
    def __init__(self, parent, data=None, *, series=()):
        super().__init__(parent, series or [data["items"][0]["path"]])
        layout = box(self, m=14, g=9)
        self.caption = []
        self.setup_files(layout, "图片", "张")
        self.sheet.setAccessibleName("图片预览")
        layout.addWidget(self.scroll, 1)
        self.feedback = QWidget()
        message = box(self.feedback, g=8)
        message.addStretch()
        self.problem = lbl("", "h2")
        self.problem.setAlignment(Qt.AlignCenter)
        message.addWidget(self.problem)
        self.status = lbl("", "muted", True)
        message.addWidget(self.status)
        self.retry = btn("重新读取", self.reload)
        self.retry.setToolTip("F5 读取原路径当前的图片")
        message.addWidget(self.retry, 0, Qt.AlignCenter)
        message.addStretch()
        layout.addWidget(self.feedback)
        self.zoom, self.fit = preview_zoom(self.sheet, "图片")
        self.folder = btn("打开所在目录", lambda: open_folder(self.path), "link")
        layout.addWidget(row(self.zoom, None, self.folder))
        QShortcut(QKeySequence("F5"), self.retry, activated=self.retry.click)
        self.setup_navigation(self.position)
        self.select_file(1)
        if data:
            self.display(data)
        else:
            self.read_image()

    def change(self, number):
        self.select_file(number)
        self.read_image()

    def read_image(self):
        self.set_feedback(loading=True)
        name = f"第 {self.position.value()} 张图片" if self.position else "图片"
        self.status.setText(f"正在读取{name}…")
        self.schedule()

    def set_feedback(self, *, loading=False, error=False):
        self.caption.clear()
        self.scroll.setVisible(not error)
        self.layout().setStretchFactor(self.feedback, int(error))
        self.problem.setVisible(error)
        self.retry.setVisible(error)
        self.zoom.setEnabled(not (error or loading))
        self.status.setAlignment(Qt.AlignCenter if error else Qt.AlignLeft)

    def load_error(self, message):
        self.set_feedback(error=True)
        self.problem.setText(
            f"第 {self.position.value()} 张暂时无法预览" if self.position else "暂时无法预览这张图片"
        )
        if "已变更" in message:
            message = "图片已变更。重新读取将显示原位置的新文件。"
        super().load_error(message)

    def reload(self):
        # A replacement must not silently take the place of a viewed result.
        self.versions.pop(self.path, None)
        self.read_image()

    def preview_options(self):
        return dict(image_only=True)

    def display(self, data):
        info = data["items"][0]
        width, height = info["dims"]
        self.set_feedback()
        pm = self.show_image(data)
        self.caption.append(f"{info['kind'].upper()}  ·  {width} × {height} 像素  ·  {size(info['bytes'])}")
        if info.get("animated"):
            self.caption.append("仅预览第一页" if info["kind"] == "tiff" else "仅预览首帧")
        if pm.width() < width or pm.height() < height:
            self.caption.append("预览已缩小")
        self.update_caption()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_caption()

    def update_caption(self):
        if not self.caption:
            return
        sep = "  ·  "
        text = sep.join(self.caption)
        if len(self.caption) > 1 and self.status.fontMetrics().horizontalAdvance(text) > self.status.width():
            text = self.caption[0] + "\n" + sep.join(self.caption[1:])
        self.status.setText(text)
