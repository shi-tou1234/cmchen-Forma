"""Read-only, size-bounded preview of a saved image."""

from pathlib import Path

from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QComboBox, QPushButton, QScrollArea

from .core import size
from .pdfview import Sheet
from .resultpreview import ResultPreview
from .widgets import Elided, box, btn, combo, focus_input, lbl, open_folder, row, spin


class ImagePreview(ResultPreview):
    def __init__(self, parent, data=None, *, series=()):
        super().__init__(parent)
        self.series = series
        layout = box(self, m=14, g=9)
        if series:
            self.files = combo([Path(path).name for path in series])
            self.files.setAccessibleName("按文件名切换图片")
            self.files.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            layout.addWidget(self.files)
            self.position = spin(1, len(series), "", 1)
            self.position.setAccessibleName("图片序号")
            self.position.setToolTip("Ctrl + G 输入序号，回车跳转")
            self.position.setMinimumWidth(76)
            self.previous = btn("上一张", self.position.stepDown)
            self.next = btn("下一张", self.position.stepUp)
            self.previous.setToolTip("Page Up")
            self.next.setToolTip("Page Down")
            layout.addWidget(row(self.previous, None, self.position, lbl(f"/ {len(series)} 张"), None, self.next))
            self.files.currentIndexChanged.connect(lambda i: self.position.setValue(i + 1))
            self.position.valueChanged.connect(self.change)
            QShortcut(QKeySequence("PgUp"), self, activated=self.position.stepDown)
            QShortcut(QKeySequence("PgDown"), self, activated=self.position.stepUp)
            QShortcut(QKeySequence("Ctrl+G"), self, activated=lambda: focus_input(self.position))
        else:
            self.path = data["items"][0]["path"]
            name = Path(self.path).name
            self.setWindowTitle("结果预览  ·  " + name)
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
        if series:
            self.change(1)
        else:
            self.display(data)

    def change(self, number):
        self.path = self.series[number - 1]
        self.files.setCurrentIndex(number - 1)
        self.files.setToolTip(self.files.currentText())
        self.setWindowTitle("结果预览  ·  " + self.files.currentText())
        self.previous.setEnabled(number > 1)
        self.next.setEnabled(number < len(self.series))
        self.status.setText(f"正在读取第 {number} 张图片…")
        self.schedule()

    def preview_options(self):
        return dict(image_only=True)

    def display(self, data):
        info = data["items"][0]
        width, height = info["dims"]
        pm = self.show_image(data)
        text = f"{info['kind'].upper()}  ·  {width} × {height} 像素  ·  {size(info['bytes'])}"
        if info.get("animated"):
            text += "  ·  仅预览第一页" if info["kind"] == "tiff" else "  ·  仅预览首帧"
        if pm.width() < width or pm.height() < height:
            text += "  ·  预览已缩小"
        self.status.setText(text)
