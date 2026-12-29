"""Small Qt controls shared by all workspaces."""

import threading
from pathlib import Path

from PySide6.QtCore import (
    QByteArray, QEventLoop, QItemSelection, QItemSelectionModel, QSize, Qt, QThread, QTimer, QUrl, Signal,
)
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressDialog,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .errors import error_text
from .jobs import run
from .motion import Button, Card, Tween, color, transition
from .sources import source_checks

ICONS = {
    "chevron": "M9 6l6 6-6 6",
    "done": "M4 12l5 5L20 6",
    "error": "M12 7v6m0 4v.2M12 2a10 10 0 1 1-.01 0",
    "clock": "M12 6v6l4 2M12 2a10 10 0 1 1-.01 0",
    "cancel": "M6 6l12 12M18 6L6 18",
    "convert": "M3 7h17l-4-4M21 17H4l4 4",
    "image": "M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2M3 17l5-5 4 4 5-6 4 5M8 7a1 1 0 1 0 .01 0",
    "pdf": "M6 3h8l5 5v13H6Z M14 3v6h5M9 13h7M9 17h5",
    "doc": "M4 6v15h13M8 3h12v14H8ZM11 7h6M11 10h6M11 13h3",
    "tasks": "M9 6h12M9 12h12M9 18h12M3 5l1 1 2-2M3 11l1 1 2-2M3 17l1 1 2-2",
    "settings": "M3 6h11m4 0h3M3 12h4m4 0h10M3 18h11m4 0h3M14 4v4h4V4ZM7 10v4h4v-4ZM14 16v4h4v-4Z",
    "folder": "M2 5h8l2 3h10l-2 12H4ZM4 11h17",
    "plus": "M4 12h16M12 4v16",
    "open": "M12 16V3m-5 5 5-5 5 5M4 14v6h16v-6",
    "brush": "M8 15l11-12 2 2L11 17M8 15Q4 14 4 19L2 21Q12 22 11 17Z",
    "erase": "M11 20H8l-6-6L14 2l7 7-10 11h10M6 10l7 7",
    "crop": "M6 2v16h16M2 6h16v16",
    "text": "M4 7V4h16v3M12 4v16m-4 0h8",
    "rect": "M3 5h18v14H3Z",
    "oval": "M2 12a10 8 0 1 0 20 0a10 8 0 1 0-20 0",
    "blur": "M12 2Q4 11 5 15a7 7 0 0 0 14 0Q20 11 12 2ZM8 14q0 4 4 4",
    "mosaic": "M3 3h18v18H3ZM3 9h18M3 15h18M9 3v18M15 3v18",
    "pick": "M14 5l5 5M16 7l4-4 1 1-4 4M14 6 4 16l-1 5 5-1 10-10",
    "move": "M12 2v20M2 12h20M8 6l4-4 4 4M8 18l4 4 4-4M6 8l-4 4 4 4M18 8l4 4-4 4",
    "hand": "M6 12V6q2-3 3 0v5-8q2-2 3 0v8-7q2-2 3 0v7-5q3-2 3 1v10l-3 4H9l-6-8q-1-3 3-1Z",
    "lock": "M6 10h12v10H6ZM8 10V7a4 4 0 0 1 8 0v3M12 14v2",
    "undo": "M9 5 3 11l6 6M3 11h10q7 0 7 8",
    "redo": "M15 5l6 6-6 6M21 11H11q-7 0-7 8",
}


def icon(name, color="#64837b", size=22):
    renderer = QSvgRenderer(
        QByteArray(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{ICONS[name]}" stroke="{color}" fill="none" stroke-width="1.75" stroke-linejoin="round" stroke-linecap="round"/></svg>'.encode()
        )
    )
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    renderer.render(painter)
    painter.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


def theme(root, dark):
    bg, paper, ink, sub, line, accent, soft, hover, fg = (
        ("#161c20", "#20292e", "#edf4f3", "#a1b2b6", "#354347", "#8addbc", "#204b42", "#303f43", "#102b23")
        if dark
        else (
            "#f5f7f9",
            "#ffffff",
            "#182d32",
            "#62737d",
            "#dfe6e9",
            "#08745f",
            "#dcf3eb",
            "#eff4f6",
            "#ffffff",
        )
    )
    app = QApplication.instance()
    for key, value in dict(
        paper=paper, ink=ink, sub=sub, accent=accent, fg=fg, soft=soft, line=line, hover=hover,
        match="#ffdf81", match_ink="#23201a",
    ).items():
        app.setProperty("forma_" + key, value)
    root.editor.view.set_tiles(dark)
    for b in root.findChildren(Button):
        if hasattr(b, "glyph"):
            tint = fg if b.objectName() == "primary" else sub
            art = icon(b.glyph, tint)
            if b.isCheckable():
                art.addPixmap(icon(b.glyph, accent).pixmap(QSize(22, 22), 2.0), QIcon.Normal, QIcon.On)
            b.setIcon(art)
    from .core import DATA

    arrow, up, check = [(DATA / (n + ".svg")).as_posix() for n in ("down", "up", "check")]
    root.setStyleSheet(f"""
QWidget {{ font-family:'Microsoft YaHei UI';font-size:14px;color:{ink}; }}
QMainWindow, QDialog, QMessageBox, #page {{background:{bg};}}
QFrame#panel, QFrame#rail {{background:{paper};border:1px solid {line};border-radius:13px;}}
QFrame#rail {{background:{"#182125" if dark else "#ffffff"};border-radius:0;border:0;border-right:1px solid {line};}}
QFrame#notice {{border-radius:8px;background:{"#263f3b" if dark else "#e1f1e9"};border:1px solid {"#305548" if dark else "#cde7da"};}}
QFrame#quick {{background:{paper};border:1px solid {line};border-radius:14px;}}

QLabel#small {{font-size:12px;font-weight:600;color:{sub};padding:4px 13px;}}
QLabel#hero {{font-weight:700;font-size:23px;}}
QLabel#guide {{font-size:14px;color:{sub};}}
QLabel#alert {{font-size:13px;color:{"#ffc795" if dark else "#9a5318"};}}
QLabel#big {{font-size:18px;font-weight:600;}}
QLabel {{background:transparent;}}
QLabel#title {{font-size:25px;font-weight:700;}}
QLabel#brand {{font-size:24px;font-weight:700;font-family:'Segoe UI';}}
QLabel#h2 {{font-size:15px;font-weight:600;}}
QLabel#muted {{color:{sub};font-size:12px;}}
QLabel#badge {{color:{accent};background:{soft};border-radius:8px;padding:5px 9px;font-size:12px;}}
QPushButton,QToolButton,QComboBox,QLineEdit,QSpinBox,QFontComboBox {{
background:{paper};border:1px solid {line};border-radius:9px;padding:6px 10px;min-height:19px;}}
QPushButton:hover,QToolButton:hover,QComboBox:hover {{background:{hover};border-color:{sub};}}
QPushButton:checked,QToolButton:checked,QPushButton#nav:checked {{background:{soft};color:{accent};}}
QPushButton#primary {{background:{accent};color:{fg};border:0;padding:11px 20px;border-radius:11px;font-size:15px;font-weight:600;}}
QPushButton#primary:hover {{background:{"#67cda6" if dark else "#0c7961"};}}
QPushButton#nav,QPushButton#link,QToolButton {{border:0;background:transparent;text-align:left;padding:9px 12px;}}
QPushButton#nav {{min-height:26px;font-size:15px;padding:9px 13px;border-radius:10px;color:{ink};font-weight:400;}}
QFrame#rail[compact=true] QPushButton#nav {{text-align:center;padding:8px 1px;}}
QFrame#rail[compact=true] {{border:none;border-top:1px solid {line};}}
QPushButton#tab {{border:0;padding:7px 3px;color:{sub};background:{hover};}}
QPushButton#tab:checked {{color:{accent};background:{soft};font-weight:600;}}
QPushButton#fold:checked {{color:{accent};}}
QPushButton#nav:checked {{background:transparent;color:{accent};font-weight:600;}}
QPushButton#tool {{text-align:left;padding:8px 7px;border:0;}}
QPushButton#tool:checked {{background:{soft};}}
QPushButton#link:checked {{background:transparent;}}
QPushButton#fold {{text-align:left;padding:5px 6px 5px 24px;border:none;color:{accent};background:transparent;}}
QPushButton#primary:pressed {{background:{"#48bc9b" if dark else "#0e4d40"};}}
QPushButton:focus {{outline:0;}}
QPushButton#quiet {{background:transparent;border:0;color:{sub};font-weight:500;}}
QPushButton#quiet:hover {{background:{hover};color:{accent};}}
QPushButton#nav:hover,QPushButton#link:hover,QToolButton:hover {{background:{hover};}}
QPushButton#link,QPushButton#order {{padding:5px;color:{accent};}}
QPushButton:disabled,QPushButton#primary:disabled,QToolButton:disabled,QComboBox:disabled {{background:{hover};color:{sub};}}
QComboBox,QSpinBox {{padding:5px 8px;}}
QComboBox::drop-down {{border:none;width:26px;}}
QComboBox::down-arrow {{image:url("{arrow}");height:11px;width:11px;}}
QSpinBox::up-button,QSpinBox::down-button {{border:none;width:18px;margin-right:4px;}}
QSpinBox::up-arrow {{image:url("{up}");height:9px;width:9px;}}
QSpinBox::down-arrow {{image:url("{arrow}");height:9px;width:9px;}}
QCheckBox::indicator,QListWidget::indicator {{border:1px solid {sub};border-radius:4px;width:14px;height:14px;background:{paper};}}
QListWidget::indicator:checked {{background:#197159;image:url("{check}");border-color:#197159;}}
QPlainTextEdit#noticeDetails {{padding:8px 10px;}}
QLineEdit:focus,QSpinBox:focus,QComboBox:focus,QPlainTextEdit#noticeDetails:focus {{border-color:{accent};}}
QScrollArea,QStackedWidget,QScrollArea>QWidget>QWidget {{border:0;background:transparent;}}
QTableWidget,QListWidget,QPlainTextEdit,QTextEdit,QAbstractItemView {{background:{paper};border:1px solid {line};border-radius:8px;selection-background-color:{soft};selection-color:{accent};outline:none;gridline-color:{line};}}
QListWidget::item {{padding:6px;border-radius:5px;}}
QListWidget#pdfPages::item:focus {{padding:4px;border:2px solid {accent};}}
QTableWidget::item {{padding:8px;border-bottom:1px solid {line};}}
QScrollBar:horizontal {{background:transparent;height:10px;}}
QScrollBar::handle:horizontal {{background:{line};min-width:30px;border-radius:4px;}}
QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal {{width:0;}}
QScrollBar:vertical {{background:transparent;width:10px;}}
QScrollBar::handle:vertical {{background:{"#4a5e60" if dark else "#c9d6d1"};min-height:30px;border-radius:4px;}}
QScrollBar::handle:vertical:hover {{background:{sub};}}
QTableWidget::item:hover,QListWidget::item:hover {{background:{hover};}}
QTableWidget::item:selected,QListWidget::item:selected {{background:{soft};color:{accent};}}
QTableWidget#sheetSample::item {{padding:4px 6px;border:none;}}
QTableWidget#sheetSample::item:focus {{border:2px solid {accent};padding:2px 4px;}}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;}}
QProgressBar {{border:0;background:{hover};border-radius:4px;text-align:center;}}
QProgressBar::chunk {{background:{accent};border-radius:4px;}}
QSlider::groove:horizontal {{height:4px;border-radius:2px;background:{line};}}
QSlider::sub-page:horizontal {{background:{accent};border-radius:2px;}}
QSlider::handle:horizontal {{width:12px;margin:-4px 0;border-radius:6px;background:{accent};}}
QFrame#drop {{background:{paper};border:1px solid {line};border-radius:19px;}}
QFrame#drop QPushButton#primary {{padding:13px 28px;}}
QHeaderView {{background:transparent;border:0;}}
QTableWidget {{font-size:13px;}}
QHeaderView::section {{font-size:13px;font-weight:500;color:{sub};border:none;background:{"#263237" if dark else "#edf2f5"};border-bottom:1px solid {line};padding:11px 8px;}}
QHeaderView::section:first {{border-top-left-radius:8px;}}
QHeaderView::section:last {{border-top-right-radius:8px;}}
QTableWidget#sheetSample QHeaderView::section {{padding:5px 6px;border-radius:0;}}
QTableWidget#sheetSample QTableCornerButton::section {{background:{"#263237" if dark else "#edf2f5"};border:none;}}
QComboBox QAbstractItemView {{padding:4px;background:{paper};}}
QComboBox {{padding:7px 23px 7px 10px;}}
QCheckBox {{spacing:7px;min-height:24px;}}
QFrame#drop[active=true] {{background:{soft};border-color:{accent};}}
QToolTip {{background:{paper};color:{ink};border:1px solid {line};padding:4px;}}
QMenu {{background:{paper};border:1px solid {line};}}
QMenu::item:selected {{background:{soft};}}
""")
    pal = app.palette()
    for role, c in [
        ("Window", bg),
        ("WindowText", ink),
        ("Base", paper),
        ("Text", ink),
        ("Button", paper),
        ("ButtonText", ink),
        ("Highlight", accent),
        ("HighlightedText", fg),
        ("PlaceholderText", sub),
    ]:
        pal.setColor(getattr(pal.ColorRole, role), QColor(c))
    app.setPalette(pal)


def box(parent=None, h=False, m=0, g=8):
    lay = (QHBoxLayout if h else QVBoxLayout)(parent)
    lay.setContentsMargins(m, m, m, m)
    lay.setSpacing(g)
    return lay


def panel(m=15, h=False, g=9, kind="panel"):
    w = Card() if kind in ("quick", "drop") else QFrame()
    w.setObjectName(kind)
    return w, box(w, h, m, g)


def row(*widgets, g=7):
    w = QWidget()
    lay = box(w, True, g=g)
    for child in widgets:
        if child is None:
            lay.addStretch()
        elif type(child) == str:
            lay.addWidget(lbl(child))
        else:
            lay.addWidget(child)
    return w


def lbl(text, style="", wrap=False):
    w = QLabel()
    w.setTextFormat(Qt.PlainText)
    w.setText(text)
    w.setObjectName(style)
    w.setWordWrap(wrap)
    return w


def btn(text, fn, style="", pic=None):
    w = Button(text)
    w.setCursor(Qt.PointingHandCursor)
    w.setObjectName(style)
    if pic:
        w.glyph = pic
        w.setIcon(icon(pic))
    if fn:
        w.clicked.connect(lambda checked=False: fn())
    return w


def search_mark(cursor):
    mark = QTextEdit.ExtraSelection()
    mark.cursor = cursor
    mark.format.setBackground(color("match"))
    mark.format.setForeground(color("match_ink"))
    return mark


def preview_zoom(sheet, content):
    shrink = btn("−", lambda: sheet.scale(0.8))
    fit = btn("适应", lambda: sheet.scale(0))
    grow = btn("＋", lambda: sheet.scale(1.25))
    for button, label, keys in [
        (shrink, "缩小" + content, ["Ctrl+-"]),
        (fit, "适应窗口", ["Ctrl+0"]),
        (grow, "放大" + content, ["Ctrl++", "Ctrl+="]),
    ]:
        button.setAccessibleName(label)
        button.setToolTip(label + "  ·  " + " / ".join(keys))
        for key in keys:
            QShortcut(QKeySequence(key), button, activated=button.click)
    return row(shrink, fit, grow), fit


def combo(values, index=0):
    w = QComboBox()
    w.addItems(values)
    w.setCurrentIndex(index)
    return w


def select_rows(view, rows):
    """Apply contiguous runs together, without moving the current item."""
    ordered = sorted(rows)
    selection = QItemSelection()
    if ordered:
        index = view.model().index
        first = last = ordered[0]
        for i in ordered:
            if i > last + 1:
                selection.select(index(first, 0), index(last, 0))
                first = i
            last = i
        selection.select(index(first, 0), index(last, 0))
    view.selectionModel().select(selection, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)


def focus_input(field):
    field.setFocus(Qt.ShortcutFocusReason)
    field.selectAll()


def spin(value=0, maxi=30000, suffix="", mini=0):
    w = QSpinBox()
    w.setRange(mini, maxi)
    w.setSuffix(suffix)
    w.setValue(value)
    w.setKeyboardTracking(False)
    return w


def scroll(w, width=0):
    s = QScrollArea()
    s.setWidgetResizable(True)
    s.setWidget(w)
    viewport = s.viewport()

    def cancel_transition():
        if hasattr(viewport, "_outgoing"):
            viewport._outgoing.clear()

    s.verticalScrollBar().valueChanged.connect(cancel_transition)
    if width:
        s.setFixedWidth(width)
    return s


def fold(layout, text, content, opened=False):
    b = btn(text, None, "fold")
    b.setCheckable(True)
    b.angle = 0.0

    def rotate(angle):
        b.angle = angle
        b.update()

    b.rotation = Tween(b, rotate)

    def changed(v):
        if b.isVisible():
            parent = b.parentWidget()
            while parent.parentWidget() and not isinstance(parent.parentWidget(), QScrollArea):
                parent = parent.parentWidget()
            rect = parent.rect()
            rect.setTop(b.mapTo(parent, b.rect().bottomLeft()).y() + 1)
            layer = transition(parent, 5 if v else -5, rect)
            if layer:
                layer.cache_region()
        content.setVisible(v)
        b.rotation.go(b.angle, 90.0 if v else 0.0)

    b.toggled.connect(changed)
    b.setChecked(opened)
    changed(opened)
    layout.addWidget(b)
    layout.addWidget(content)
    return b


class Panes(QWidget):
    """Keep the same live views and focus chain when columns no longer fit."""

    def __init__(self, titles, threshold, initial=0, gap=8):
        super().__init__()
        self.threshold = threshold
        self.index = initial
        self.compact = False
        layout = box(self)
        self.tabs = QWidget()
        tabs = box(self.tabs, True, g=4)
        self.group = QButtonGroup(self)
        for i, title in enumerate(titles):
            b = btn(title, lambda n=i: self.select(n), "tab")
            b.setCheckable(True)
            self.group.addButton(b, i)
            tabs.addWidget(b, 1)
        self.group.button(initial).setChecked(True)
        self.tabs.hide()
        layout.addWidget(self.tabs)
        self.body = QWidget()
        self.columns = box(self.body, True, g=gap)
        layout.addWidget(self.body, 1)
        self.views = []

    def add(self, view, width=0):
        self.views.append((view, width))
        self.columns.addWidget(view, 0 if width else 1)
        if width:
            view.setFixedWidth(width)

    def select(self, index):
        if self.index == index:
            return
        if self.compact:
            transition(self.body, -5 if index > self.index else 5)
        self.index = index
        self.group.button(index).setChecked(True)
        self.arrange()

    def arrange(self):
        for i, (view, width) in enumerate(self.views):
            if width:
                view.setMinimumWidth(0 if self.compact else width)
                view.setMaximumWidth(16777215 if self.compact else width)
            view.setVisible(not self.compact or i == self.index)

    def resizeEvent(self, event):
        compact = self.width() < self.threshold
        if compact != self.compact:
            self.compact = compact
            self.tabs.setVisible(compact)
            self.arrange()
        super().resizeEvent(event)


class Elided(QLabel):
    def __init__(self, text=""):
        super().__init__(text)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def paintEvent(self, event):
        p = QPainter(self)
        p.drawText(
            self.rect(),
            Qt.AlignVCenter | Qt.AlignLeft,
            self.fontMetrics().elidedText(self.text(), Qt.ElideMiddle, self.width()),
        )
        p.end()


class Location(QLineEdit):
    """Choose a folder without showing an unreadable truncated path."""

    def __init__(self, host):
        super().__init__(host.default())
        self.host = host
        self.setAccessibleName("保存文件夹")
        self.setReadOnly(True)
        self.setCursor(Qt.PointingHandCursor)
        self.textChanged.connect(self.setToolTip)
        self.setToolTip(self.text())
        self.folder_icon = icon("folder").pixmap(16, 16)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.host.browse(self)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = self.rect().adjusted(0, 0, -1, -1)
        p.setPen(QColor(QApplication.instance().property("forma_line")))
        p.drawRoundedRect(rect, 8, 8)
        p.setPen(self.palette().text().color())
        p.drawPixmap(8, (self.height() - 16) // 2, self.folder_icon)
        path = Path(self.text())
        from PySide6.QtCore import QStandardPaths

        docs = Path(QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation))
        desc = (
            ("文档  /  " + str(path.relative_to(docs)))
            if path.is_relative_to(docs) and path != docs
            else str(path)
        )
        name = self.fontMetrics().elidedText(desc, Qt.ElideMiddle, max(28, self.width() - 42))
        p.drawText(rect.adjusted(29, 0, -8, 0), Qt.AlignVCenter | Qt.AlignLeft, name)
        p.end()


def symbol(key, fg="#247e69", bg="#e4f4ed", size=40):
    mark = lbl("")
    mark.setFixedSize(size, size)
    mark.setAlignment(Qt.AlignCenter)
    mark.setStyleSheet(f"background:{bg};border-radius:{size // 3}px;")
    mark.setPixmap(icon(key, fg, 22).pixmap(22, 22))
    return mark


def warn(parent, text):
    reason = str(text)
    parent.window().message(reason.partition("\n")[0], details=reason)


def open_folder(path):
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))


class Worker(QThread):
    progress = Signal(int)

    def __init__(self, job, timeout):
        super().__init__()
        self.job = job
        self.timeout = timeout
        self.stop = threading.Event()
        self.error = ""
        self.result = {}

    def run(self):
        try:
            self.result = run(self.job, self.progress.emit, self.stop, self.timeout)
        except Exception as e:
            self.error = error_text(e)


class PreviewReader:
    """Keep at most one active worker and one pending read per preview."""

    def setup_reader(self, interval):
        self.worker = self.pending_read = None
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.setInterval(interval)
        self.delay.timeout.connect(self.start_read)

    def cancel_read(self, *, wait=False):
        self.delay.stop()
        self.pending_read = None
        if self.worker:
            self.worker.stop.set()
            if wait:
                self.worker.wait()
                self.worker = None

    def request_read(self, path, version, **options):
        self.cancel_read()
        self.pending_read = dict(target="probe", paths=[path], options=options)
        if version is not None:
            self.pending_read.update(source_checks([version._asdict()]))
        self.delay.start()

    def start_read(self):
        if self.worker or not self.pending_read:
            return
        self.worker = Worker(self.pending_read, 60)
        self.pending_read = None
        self.worker.finished.connect(self.read_finished)
        self.worker.start()

    def read_finished(self):
        task, self.worker = self.worker, None
        if not task:
            return
        if task.stop.is_set():
            # The delay can expire before the cancelled worker exits.
            if not self.delay.isActive():
                self.start_read()
        elif task.error:
            self.load_error(task.error)
        else:
            self.display(task.result)

    def load_error(self, message):
        self.status.setText(message[:160])


def probe(parent, paths, view="", *, on_error=None, checks=None, **opts):
    job = dict(target="probe", paths=list(map(str, paths)), options=dict(view=view, **opts), **(checks or {}))
    task = Worker(job, 180)
    dialog = QProgressDialog("正在本机读取文件…", "取消", 0, 100, parent)
    dialog.setWindowTitle("Forma")
    dialog.setWindowModality(Qt.ApplicationModal)
    # QProgressDialog's built-in estimate can show after the next dialog opens.
    dialog.setMinimumDuration(2_147_483_647)
    dialog.setAutoReset(False)
    delay = QTimer(dialog)
    delay.setSingleShot(True)
    delay.timeout.connect(dialog.show)
    delay.start(280)
    dialog.canceled.connect(task.stop.set)
    task.progress.connect(dialog.setValue)
    loop = QEventLoop()
    task.finished.connect(loop.quit)
    task.start()
    loop.exec()
    task.wait()
    delay.stop()
    dialog.canceled.disconnect()
    dialog.reset()
    dialog.hide()
    dialog.deleteLater()
    if task.error:
        if task.stop.is_set():
            return None
        if "PDF 需要正确的打开密码" in task.error and not (on_error and opts.get("pw")):
            from PySide6.QtWidgets import QInputDialog, QLineEdit

            password, ok = QInputDialog.getText(
                parent, "已加密 PDF", "请输入正确的打开密码", QLineEdit.Password
            )
            if ok and password:
                opts["pw"] = password
                return probe(parent, paths, view, on_error=on_error, checks=checks, **opts)
        elif on_error:
            on_error(task.error)
        else:
            warn(parent, task.error)
        return None
    task.result["pw"] = opts.get("pw", "")
    return task.result


def _show_preview(dialog):
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()


def preview_images(parent, data=None, *, series=()):
    from .imagepreview import ImagePreview

    _show_preview(ImagePreview(parent, data, series=series))


def preview_text(parent, series):
    from .textpreview import TextPreview

    _show_preview(TextPreview(parent, series))


def preview_csv(parent, series):
    from .csvpreview import CSVPreview

    _show_preview(CSVPreview(parent, series))


def preview(parent, path, pw="", *, series=(), source=None):
    from .core import IMAGE
    from .textreader import text_kind

    # Imported documents have an inspected type even when their suffix is misleading.
    kind = source["kind"] if source else Path(path).suffix.lower().lstrip(".")
    pdf_only = bool(series) or kind == "pdf"
    issues = []
    if kind == "zip":
        return open_folder(path)
    if not series and kind == "csv" and not source:
        return preview_csv(parent, [path])
    if not series and not source and text_kind(Path(path)):
        return preview_text(parent, [path])
    data = probe(
        parent, [path], "preview", pw=pw, pdf_only=pdf_only, on_error=issues.append if pdf_only else None,
        checks=source_checks([source]) if source else None,
        include_bookmarks=True, engine=getattr(parent.window(), "engine", "auto"),
    )
    if not data and not issues:
        return
    kind = "pdf" if issues else data["items"][0]["kind"]
    if kind == "pdf":
        from .pdfpreview import PDFPreview

        dialog = PDFPreview(parent, str(path), data["pw"] if data else pw, series=series)
        if issues:
            dialog.load_error(issues[0])
        else:
            dialog.display(data)
        return _show_preview(dialog)
    if kind in IMAGE:
        return preview_images(parent, data)
    dialog = QDialog(parent)
    dialog.setWindowTitle("结果预览  ·  " + Path(path).name)
    lay = box(dialog, m=15)
    if data["previews"]:
        pm = QPixmap()
        pm.loadFromData(data["previews"]["image"])
        w = lbl("")
        w.setPixmap(pm.scaled(900, 620, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        w.setAlignment(Qt.AlignCenter)
        lay.addWidget(w)
    else:
        w = QPlainTextEdit()
        w.setPlainText(data["items"][0].get("text", ""))
        w.setReadOnly(True)
        lay.addWidget(w)
        dialog.resize(680, 480)
    lay.addWidget(
        row(
            lbl("静态预览 · 多页文件显示首页", "muted"),
            None,
            btn("打开所在目录", lambda: open_folder(path)),
        )
    )
    _show_preview(dialog)
