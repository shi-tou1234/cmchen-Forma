"""Pair the front and back scans before changing the PDF workspace."""

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QTransform
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
)

from .motion import Check
from .widgets import Elided, box, btn, combo, lbl, row


class DuplexDialog(QDialog):
    def __init__(self, view, sides):
        super().__init__(view)
        self.setWindowTitle("双面扫描排序")
        # An asynchronous import may finish while this modal dialog is open.
        self.paths = tuple(view.paths)
        self.thumbs = view.thumbs
        layout = box(self, m=16, g=10)
        layout.addWidget(lbl("正反面交错排列", "h2"))
        layout.addWidget(lbl("每行是一张纸。排序会调整整个列表，保留选区。", "muted", True))
        self.front = None
        self.photo_positions = {}
        if len(sides) == 1:
            pages = sides[0]
            if view.items[pages[0][0]]["kind"] != "pdf":
                self.photo_positions = {ref[0]: n for n, ref in enumerate(pages, 1)}
            middle = (len(pages) + 1) // 2
            sides = [pages[:middle], pages[middle:]]
            layout.addWidget(
                lbl(f"按当前顺序，前 {middle} 页是正面，后 {len(pages) - middle} 页是背面。", wrap=True)
            )
        else:
            names = [
                f"{n} · {len(group)} 页 · {Path(self.paths[group[0][0]]).name}"
                for n, group in enumerate(sides, 1)
            ]
            self.front = combo(names, int(len(sides[1]) > len(sides[0])))
            self.front.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.front.setAccessibleName("正面文件")
            source = row("正面文件", self.front)
            source.layout().setStretch(1, 1)
            layout.addWidget(source)
            self.back = Elided()
            self.back.setObjectName("muted")
            layout.addWidget(self.back)
            self.front.currentIndexChanged.connect(self.refresh)
        self.sides = sides
        self.reverse = Check("背面从最后一张开始扫描")
        self.reverse.setChecked(True)
        self.flip = Check("背面旋转 180°")
        layout.addWidget(self.reverse)
        layout.addWidget(self.flip)
        self.preview = QTableWidget(0, 2)
        self.preview.setHorizontalHeaderLabels(["正面", "背面"])
        self.preview.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.preview.verticalHeader().setDefaultSectionSize(76)
        self.preview.setIconSize(QSize(50, 60))
        self.preview.setShowGrid(False)
        self.preview.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.preview.setSelectionMode(QAbstractItemView.NoSelection)
        self.preview.setAccessibleName("配对预览")
        layout.addWidget(self.preview, 1)
        self.summary = lbl("", "muted", True)
        layout.addWidget(self.summary)
        self.apply = btn("应用排序", self.accept, "primary")
        layout.addWidget(row(None, btn("取消", self.reject), self.apply))
        self.reverse.toggled.connect(self.refresh)
        self.flip.toggled.connect(self.refresh)
        self.resize(min(480, view.window().width()), min(610, view.window().height() - 24))
        self.refresh()

    def refresh(self):
        index = 0
        if self.front is not None:
            index = self.front.currentIndex()
            self.front.setToolTip(self.front.currentText())
            self.back.setText("背面文件  " + self.front.itemText(1 - index))
            self.back.setToolTip(self.back.text())
        fronts, backs = self.sides[index], self.sides[1 - index]
        if self.reverse.isChecked():
            backs = backs[::-1]
        self.plan = []
        self.preview.setRowCount(0)
        self.apply.setEnabled(len(fronts) - len(backs) in (0, 1))
        if not self.apply.isEnabled():
            self.summary.setText("请检查来源和页数。正反面页数应相同，或正面多一页。")
            return
        self.preview.setRowCount(len(fronts))
        for i, front in enumerate(fronts):
            for side, ref in enumerate([front, backs[i] if i < len(backs) else None]):
                if ref is None:
                    self.preview.setItem(i, side, QTableWidgetItem("无背面"))
                    continue
                src, page, rotation = ref
                if side and self.flip.isChecked():
                    rotation = (rotation + 180) % 360
                self.plan.append([src, page, rotation])
                icon = QIcon(self.thumbs[src, page].transformed(QTransform().rotate(rotation)))
                label = (
                    f"第 {self.photo_positions[src]} 张" if self.photo_positions else f"原第 {page + 1} 页"
                )
                cell = QTableWidgetItem(icon, label)
                cell.setToolTip(f"{Path(self.paths[src]).name} · {label}")
                cell.setTextAlignment(Qt.AlignVCenter | Qt.AlignLeft)
                self.preview.setItem(i, side, cell)
        self.summary.setText(
            f"共 {len(self.plan)} 页"
            + ("，最后一张只有正面。" if len(fronts) > len(backs) else "，可撤销排序。")
        )
