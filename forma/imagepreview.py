"""Read-only, size-bounded preview of a saved image."""

from pathlib import Path

from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import QDialog, QPushButton, QScrollArea

from .core import size
from .pdfview import Sheet
from .widgets import Elided, box, btn, lbl, open_folder, row


class ImagePreview(QDialog):
    def __init__(self, parent, data):
        super().__init__(parent)
        info = data["items"][0]
        self.path = info["path"]
        name = Path(self.path).name
        self.setWindowTitle("结果预览  ·  " + name)
        layout = box(self, m=14, g=9)
        self.name = Elided(name)
        self.name.setToolTip(name)
        layout.addWidget(self.name)
        self.scroll = QScrollArea()
        self.sheet = Sheet(self.scroll)
        self.sheet.setAccessibleName("图片预览")
        layout.addWidget(self.scroll, 1)
        self.status = lbl("", "muted", True)
        layout.addWidget(self.status)
        shrink = btn("−", lambda: self.sheet.scale(0.8))
        shrink.setAccessibleName("缩小图片")
        self.fit = btn("适应", lambda: self.sheet.scale(0))
        grow = btn("＋", lambda: self.sheet.scale(1.25))
        grow.setAccessibleName("放大图片")
        self.folder = btn("打开所在目录", lambda: open_folder(self.path), "link")
        layout.addWidget(row(shrink, self.fit, grow, None, self.folder))
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        for key, button in [("Ctrl+-", shrink), ("Ctrl+0", self.fit), ("Ctrl+=", grow), ("Ctrl++", grow)]:
            QShortcut(QKeySequence(key), self, activated=button.click)
        self.resize(min(860, parent.window().width()), min(740, parent.window().height() - 26))
        self.display(data)

    def display(self, data):
        info = data["items"][0]
        width, height = info["dims"]
        pm = QPixmap()
        pm.loadFromData(data["previews"]["image"])
        self.sheet.display(pm)
        text = f"{info['kind'].upper()}  ·  {width} × {height} 像素  ·  {size(info['bytes'])}"
        if info.get("animated"):
            text += "  ·  仅预览第一页" if info["kind"] == "tiff" else "  ·  仅预览首帧"
        if pm.width() < width or pm.height() < height:
            text += "  ·  预览已缩小"
        self.status.setText(text)
