"""Preview generated names and compare an actual trial encoding."""

from datetime import date
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, Qt
from PySide6.QtGui import QPainter, QPen, QPixmap
from PySide6.QtWidgets import QDialog, QHeaderView, QLineEdit, QSlider, QTableView, QWidget

from .core import local, numbered_name, safe_name, size
from .motion import Check, color
from .widgets import Elided, box, btn, lbl, probe, row, spin, warn


class SplitView(QWidget):
    def __init__(self, images, slider):
        super().__init__()
        self.slider = slider
        self.frames = []
        for key in ("before", "after"):
            frame = QPixmap()
            frame.loadFromData(images[key])
            self.frames.append(frame)
        self.setCursor(Qt.SplitHCursor)
        self.setMinimumHeight(150)
        slider.valueChanged.connect(lambda _: self.update())

    def mousePressEvent(self, event):
        self.slider.setValue(round(event.position().x() * 100 / self.width()))

    mouseMoveEvent = mousePressEvent

    def paintEvent(self, event):
        x = round(self.width() * self.slider.value() / 100)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            for i, frame in enumerate(self.frames):
                painter.setClipRect(0 if not i else x, 0, x if not i else self.width() - x, self.height())
                painter.fillRect(self.rect(), color("paper"))
                rect = self.rect()
                rect.setSize(frame.size().scaled(self.size(), Qt.KeepAspectRatio))
                rect.moveCenter(self.rect().center())
                painter.drawPixmap(rect, frame)
            painter.setClipping(False)
            painter.setPen(QPen(color("accent"), 2))
            painter.drawLine(x, 0, x, self.height())


def compare(page):
    item = page.current_items()[0]
    fmt = page.target.currentData()
    data = probe(page, [item["path"]], "compare", format=fmt, settings=page.options_for_save())
    if not data:
        return
    stats = data["items"][0]
    dlg = QDialog(page)
    dlg.resize(820, 560)
    dlg.setWindowTitle("压缩对比 · " + Path(item["path"]).name)
    layout = box(dlg, m=16)
    width, height = stats["dims"]
    layout.addWidget(
        row(
            "原图 · " + size(stats["bytes"]),
            None,
            f"{fmt.upper()} · {width} × {height} · {size(stats['after'])}",
        )
    )
    slider = QSlider(Qt.Horizontal)
    slider.setRange(0, 100)
    slider.setValue(50)
    slider.setAccessibleName("原图显示比例")
    layout.addWidget(SplitView(data["previews"], slider), 1)
    layout.addWidget(slider)
    layout.addWidget(
        row(
            lbl(stats["note"] or "拖动分隔线对比，试压不会保存文件", "muted", True),
            None,
            btn("返回调整", dlg.accept),
        )
    )
    dlg.exec()
    dlg.deleteLater()


class NamePreview(QAbstractTableModel):
    """Keep an entire list inspectable without constructing a widget per cell."""

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []

    def rowCount(self, parent=None):
        return len(self.rows)

    def columnCount(self, parent=None):
        return 2

    def headerData(self, section, orientation, role):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return ("原文件名", "副本名称")[section]

    def data(self, index, role):
        if index.isValid() and role in (Qt.DisplayRole, Qt.ToolTipRole):
            return self.rows[index.row()][index.column()]

    def replace(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()


class RenameDialog(QDialog):
    def __init__(self, page):
        super().__init__(page)
        self.setWindowTitle("批量重命名 · 保存副本")
        self.items = page.current_items().copy()
        self.folder = local(page.folder.text())
        try:
            self.existing = {p.name.casefold() for p in self.folder.iterdir()}
        except OSError:
            self.existing = set()
        layout = box(self, m=16, g=12)
        self.fields = []
        for labels in (("前缀", "后缀"), ("查找文字", "替换为")):
            a, b = QLineEdit(), QLineEdit()
            for field, label in zip((a, b), labels):
                field.setPlaceholderText(label)
                field.setAccessibleName(label)
                self.fields.append(field)
            layout.addWidget(row(a, b))
        self.today = Check("加日期")
        self.number = Check("加序号")
        self.number.setChecked(True)
        self.start = spin(1, 999999)
        self.start.setFixedWidth(100)
        layout.addWidget(row(self.today, self.number, None, "起始序号", self.start))
        self.matched = Check("仅处理匹配项")
        self.matched.toggled.connect(self.refresh)
        self.summary = lbl("", "muted", True)
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        status = row(self.matched, self.summary)
        status.layout().setStretch(1, 1)
        layout.addWidget(status)
        self.preview = NamePreview(self)
        view = QTableView()
        view.setModel(self.preview)
        view.setSelectionMode(QTableView.NoSelection)
        view.setShowGrid(False)
        view.verticalHeader().hide()
        view.verticalHeader().setDefaultSectionSize(35)
        view.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        view.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        view.setStyleSheet("QTableView::item { padding: 0 9px; }")
        view.setTextElideMode(Qt.ElideMiddle)
        layout.addWidget(view, 1)
        dest = Elided()
        dest.setObjectName("muted")
        dest.setText(f"保存到  {self.folder}")
        dest.setToolTip(str(self.folder))
        layout.addWidget(dest)
        self.save = btn(f"另存 {len(self.items)} 个副本", self.accept, "primary")
        self.save.setDefault(True)
        layout.addWidget(
            row(lbl("保留原件，重名自动编号", "muted"), None, btn("取消", self.reject), self.save)
        )
        for field in self.fields:
            field.textChanged.connect(self.refresh)
        for check in (self.today, self.number):
            check.toggled.connect(self.refresh)
        self.start.valueChanged.connect(self.refresh)
        self.resize(620, 520)
        self.refresh()

    def refresh(self, *_):
        prefix, suffix, old, new = [field.text() for field in self.fields]
        stamp = date.today().isoformat() + "-" if self.today.isChecked() else ""
        self.start.setEnabled(self.number.isChecked())
        self.matched.setEnabled(bool(old))
        self.selected = []
        self.names = []
        lines = []
        collisions = 0
        used = set()
        counters = {}
        try:
            for item in self.items:
                src = Path(item["path"])
                if not src.suffix:
                    raise ValueError(f"缺少扩展名 · {src.name}")
                if self.matched.isChecked() and old and old not in src.stem:
                    continue
                stem = src.stem.replace(old, new) if old else src.stem
                seq = f"-{self.start.value() + len(lines):03}" if self.number.isChecked() else ""
                name = safe_name(f"{stamp}{prefix}{stem}{suffix}{seq}")
                original = safe_name(name + src.suffix)
                key = original.casefold()
                n = counters.get(key, 1)
                while True:
                    filename = numbered_name(original, n)
                    folded = filename.casefold()
                    if folded not in used and folded not in self.existing:
                        break
                    n += 1
                counters[key] = n + 1
                collisions += int(n > 1)
                used.add(folded)
                self.selected.append(item)
                self.names.append(filename.removesuffix(src.suffix))
                lines.append((src.name, filename))
            info = f"共 {len(lines)} 项" if lines else "没有匹配的文件"
            if collisions:
                info += f"  ·  {collisions} 项将自动编号"
        except ValueError as exc:
            info = str(exc)
            lines = []
        self.summary.setText(info)
        self.preview.replace(lines)
        self.save.setText(f"另存 {len(lines)} 个副本" if lines else "另存副本")
        self.save.setEnabled(bool(lines))


def grouped_copies(page, dialog):
    """Cap work per worker so a large import stays cancellable and retryable."""
    items, names, total = [], [], 0
    for item, name in zip(dialog.selected, dialog.names, strict=True):
        if items and (len(items) == 100 or total + item["bytes"] > 512 * 1024**2):
            yield page.host.job(items, "rename", {"names": names}, names[0], str(dialog.folder))
            items, names, total = [], [], 0
        items.append(item)
        names.append(name)
        total += item["bytes"]
    if items:
        yield page.host.job(items, "rename", {"names": names}, names[0], str(dialog.folder))


def rename(page):
    try:
        if not Path(page.folder.text()).is_absolute():
            raise ValueError("请设置完整的输出目录")
        dlg = RenameDialog(page)
    except (OSError, ValueError) as error:
        return warn(page, error)
    if dlg.exec():
        page.host.enqueue(list(grouped_copies(page, dlg)))
    dlg.deleteLater()
