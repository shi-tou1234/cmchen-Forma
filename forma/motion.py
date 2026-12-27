"""Short, interruptible transitions. Widget state and hit testing always stay live."""

import ctypes
import sys
from time import perf_counter

from shiboken6 import isValid

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QLabel,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QWidget,
)

TAP, CHANGE, TRAVEL = 85, 135, 185


def color(role):
    return QColor(QApplication.instance().property("forma_" + role))


def enabled(widget):
    if not widget.isVisible() or QApplication.instance().property("reduceMotion"):
        return False
    if sys.platform == "win32":
        # SPI_GETCLIENTAREAANIMATION follows Accessibility > Animation effects.
        value = ctypes.c_int()
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(value), 0):
            return bool(value.value)
    return widget.style().styleHint(QStyle.SH_Widget_Animate, None, widget) != 0


class FrameClock(QTimer):
    """Share one precise, display-paced tick across a window's active tweens."""

    def __init__(self, window):
        super().__init__(window)
        self.setTimerType(Qt.PreciseTimer)
        self.timeout.connect(self.advance)
        self.active = {}

    def follow(self, anim, interval):
        self.active[anim] = perf_counter()
        if not self.isActive() or self.interval() != interval:
            self.start(interval)

    def advance(self):
        now = perf_counter()
        for anim, start in tuple(self.active.items()):
            if isValid(anim) and anim.state() == anim.State.Paused:
                anim.setCurrentTime(round((now - start) * 1000))
            if not isValid(anim) or anim.state() != anim.State.Paused:
                self.active.pop(anim, None)
        if not self.active:
            self.stop()


class Tween(QVariantAnimation):
    def __init__(self, owner, draw):
        super().__init__(owner)
        self.draw = draw
        owner.installEventFilter(self)
        self.setEasingCurve(QEasingCurve.OutCubic)
        self.valueChanged.connect(draw)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Hide and self.state() != self.State.Stopped:
            self.setCurrentTime(self.duration())
        return False

    def go(self, start, end, duration=CHANGE):
        self.stop()
        if start == end or not enabled(self.parent()):
            self.draw(end)
            return
        self.blockSignals(True)
        self.setDuration(duration)
        self.setStartValue(start)
        self.setEndValue(end)
        self.setCurrentTime(0)
        self.blockSignals(False)
        self.draw(start)
        self.start()
        # Qt's default animation timer runs at ~60 Hz. On faster displays keep
        # QVariantAnimation's interpolation and completion, drive time explicitly.
        window = self.parent().window()
        screen = window.screen()
        if screen and screen.refreshRate() > 65:
            self.pause()
            if not hasattr(window, "_frame_clock"):
                window._frame_clock = FrameClock(window)
            window._frame_clock.follow(self, max(4, round(1000 / screen.refreshRate())))


def snapshot(owner, rect):
    if isinstance(owner, QStackedWidget) or owner.testAttribute(Qt.WA_OpaquePaintEvent):
        return owner.grab(rect)
    # Transparent controls need the actual backdrop, including parent panels.
    window = owner.window()
    return window.grab(rect.translated(owner.mapTo(window, owner.rect().topLeft())))


class Transition(QWidget):
    """A single outgoing image, restricted to the affected visible rectangle."""

    def __init__(self, owner):
        super().__init__(owner)
        self.hide()
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.anim = Tween(self, self.frame)
        self.anim.finished.connect(self.clear)
        owner.installEventFilter(self)
        self.image = QPixmap()
        self.destination = QPixmap()
        self.pending = False
        self.prepare = QTimer(self)
        self.prepare.setSingleShot(True)
        self.prepare.timeout.connect(self.capture_page)

    def cache_region(self):
        # Let the first live frame settle. Rapid edits supersede this timer.
        self.prepare.start(8)

    def cache_page(self):
        if self.isHidden():
            return
        # Present the outgoing frame and navigation feedback before rendering
        # the arriving page. Never capture a widget recursively inside paintEvent.
        self.pending = True
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.raise_()
        QApplication.instance().installEventFilter(self)

    def capture_page(self):
        if self.isHidden():
            return
        self.pending = False
        image, self.image = self.image, QPixmap()
        parent = self.parentWidget()
        self.setAttribute(Qt.WA_OpaquePaintEvent, False)
        app = QApplication.instance()
        app.removeEventFilter(self)
        self.destination = snapshot(parent, self.geometry())
        app.installEventFilter(self)
        self.image = image
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.update()

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.Resize, QEvent.Hide) and obj is self.parentWidget():
            self.clear()
        elif kind in (QEvent.MouseButtonPress, QEvent.KeyPress, QEvent.Wheel, QEvent.DragEnter):
            if isinstance(obj, QWidget) and self.parentWidget().isAncestorOf(obj):
                self.clear()
        return False

    def clear(self):
        self.anim.stop()
        self.prepare.stop()
        if self.testAttribute(Qt.WA_OpaquePaintEvent):
            self.pending = False
            QApplication.instance().removeEventFilter(self)
            self.setAttribute(Qt.WA_OpaquePaintEvent, False)
            self.destination = QPixmap()
        self.hide()
        self.image = QPixmap()

    def frame(self, progress):
        self.progress = progress
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        if self.pending:
            p.drawPixmap(0, 0, self.image)
            p.end()
            if not self.prepare.isActive():
                self.prepare.start(0)
            return
        if not self.destination.isNull():
            p.setCompositionMode(QPainter.CompositionMode_Source)
            p.drawPixmap(0, 0, self.destination)
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setOpacity(1 - self.progress)
        p.drawPixmap(QPointF(0, self.origin + self.dy * self.progress), self.image)
        p.end()


def transition(owner, dy=0, area=None, duration=CHANGE):
    if not enabled(owner):
        if hasattr(owner, "_outgoing"):
            owner._outgoing.clear()
        return
    rect = (
        owner.rect()
        if hasattr(owner, "_outgoing") and owner._outgoing.testAttribute(Qt.WA_OpaquePaintEvent)
        else owner.visibleRegion().boundingRect()
    )
    if area is not None:
        rect = rect.intersected(area)
    if rect.isEmpty():
        return
    if not hasattr(owner, "_outgoing"):
        owner._outgoing = Transition(owner)
    layer = owner._outgoing
    # A second change samples the current blend, never queues a previous page.
    image = snapshot(owner, rect)
    layer.clear()
    layer.image = image
    layer.dy = dy
    bounds = rect.united(rect.translated(0, dy)).intersected(owner.rect())
    layer.origin = rect.top() - bounds.top()
    layer.setGeometry(bounds)
    layer.raise_()
    layer.show()
    layer.anim.go(0.0, 1.0, duration)
    return layer


class Indicator(QWidget):
    """Selection moves independently of the navigation buttons' hit boxes."""

    def __init__(self, owner):
        super().__init__(owner)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.lower()
        self.anim = Tween(self, self.setGeometry)

    def select(self, button, animate=True):
        if animate:
            self.anim.go(self.geometry(), button.geometry(), TRAVEL)
        else:
            self.anim.stop()
            self.setGeometry(button.geometry())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(color("soft"))
        p.drawRoundedRect(self.rect(), 10, 10)
        p.end()


class Feedback:
    level = 0.0
    hover = False

    def respond(self, pressed=False):
        if not hasattr(self, "_feedback"):
            self._feedback = Tween(self, self.shade)
        target = 1.0 if pressed else 0.42 if self.hover else 0.0
        self._feedback.go(self.level, target if self.isEnabled() else 0.0, TAP if pressed else CHANGE)

    def shade(self, value):
        self.level = value
        self.update()

    def enterEvent(self, event):
        self.hover = True
        self.respond()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover = False
        self.respond()
        super().leaveEvent(event)

    def tint(self, p, radius):
        if not self.isEnabled():
            return
        accent = color("accent")
        focus = self.hasFocus() and self.testAttribute(Qt.WA_KeyboardFocusChange)
        if not self.level and not focus:
            return
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(accent, 1.5) if focus else Qt.NoPen)
        if self.objectName() == "primary":
            accent = color("fg")
        accent.setAlphaF(0.20 * self.level)
        p.setBrush(accent)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), radius, radius)


class Button(Feedback, QPushButton):
    angle = None
    compact = False

    def sizeHint(self):
        if self.compact:
            return QSize(48, 46)
        return super().sizeHint()

    def minimumSizeHint(self):
        return self.sizeHint() if self.compact else super().minimumSizeHint()

    def __init__(self, text):
        super().__init__(text)
        self.pressed.connect(self.press)
        self.released.connect(self.respond)

    def press(self):
        self.respond(True)

    def paintEvent(self, event):
        if self.objectName() == "order":
            if self.isEnabled():
                p = QPainter(self)
                self.tint(p, 7)
                p.setRenderHint(QPainter.Antialiasing)
                p.translate(self.width() / 2, self.height() / 2)
                if self.text() == "↓":
                    p.rotate(180)
                p.setPen(QPen(color("accent"), 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPolyline([QPointF(-5, 2), QPointF(0, -3), QPointF(5, 2)])
                p.end()
            return
        if self.compact:
            p = QPainter(self)
            self.tint(p, 9)
            p.drawPixmap(
                (self.width() - 20) // 2,
                4,
                self.icon().pixmap(
                    QSize(20, 20),
                    self.devicePixelRatioF(),
                    QIcon.Normal,
                    QIcon.On if self.isChecked() else QIcon.Off,
                ),
            )
            font = self.font()
            font.setPixelSize(11)
            p.setFont(font)
            p.setPen(color("accent") if self.isChecked() else color("ink"))
            p.drawText(0, 23, self.width(), 20, Qt.AlignCenter, self.accessibleName())
            p.end()
            return
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        opt.state &= ~(QStyle.State_MouseOver | QStyle.State_Sunken | QStyle.State_HasFocus)
        p = QStylePainter(self)
        p.drawControl(QStyle.CE_PushButton, opt)
        self.tint(p, 8)
        if self.angle is not None:
            p.setRenderHint(QPainter.Antialiasing)
            p.translate(10, self.height() / 2)
            p.rotate(self.angle)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(color("accent"), 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline([QPointF(-1.5, -3.5), QPointF(2, 0), QPointF(-1.5, 3.5)])
        p.end()


class Card(Feedback, QFrame):
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.respond(True)

    def mouseReleaseEvent(self, event):
        self.respond()
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.activate()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.activate()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        self.tint(p, 18 if self.objectName() == "drop" else 13)
        p.end()


class Check(QCheckBox):
    amount = 0.0

    def __init__(self, text):
        super().__init__(text)
        self.anim = Tween(self, self.tick)
        self.toggled.connect(self.toggle_mark)

    def toggle_mark(self, on):
        self.anim.go(self.amount, float(on), CHANGE)

    def tick(self, amount):
        self.amount = amount
        self.update()

    def paintEvent(self, event):
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        p = QStylePainter(self)
        p.drawControl(QStyle.CE_CheckBox, opt)
        r = QRectF(self.style().subElementRect(QStyle.SE_CheckBoxIndicator, opt, self))
        if self.isEnabled():
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(color("paper"))
            p.drawRoundedRect(r, 4, 4)
            r.adjust(0.6, 0.6, -0.6, -0.6)
            accent = color("accent")
            border = accent if self.underMouse() or self.hasFocus() else color("sub")
            p.setPen(QPen(border, 1.2))
            p.drawRoundedRect(r, 4, 4)
            if self.amount:
                p.setOpacity(self.amount)
                p.setPen(QPen(accent, 1.2))
                p.setBrush(accent)
                p.drawRoundedRect(r, 4, 4)
                p.setClipRect(QRectF(r.x(), r.y(), r.width() * self.amount, r.height()))
                p.setPen(QPen(color("fg"), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.translate(r.center())
                p.drawPolyline([QPointF(-4, 0), QPointF(-1, 3), QPointF(4, -3)])
        p.end()


class Counter(QLabel):
    """Expose the final number immediately, soften only the new glyphs."""

    amount = 1.0

    def __init__(self):
        super().__init__()
        self.setObjectName("muted")
        self.setTextFormat(Qt.PlainText)
        self.anim = Tween(self, self.frame)

    def setText(self, text):
        if text == self.text():
            return
        super().setText(text)
        self.anim.go(max(0.6, self.amount) if self.anim.state() != self.anim.State.Stopped else 0.6, 1.0, TAP)

    def frame(self, amount):
        self.amount = amount
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setPen(color("sub"))
        p.setOpacity(self.amount)
        p.translate(0, (1 - self.amount) * 4)
        p.drawText(self.rect(), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        p.end()


class Progress(QProgressBar):
    """Interpolate paint only. The reported value is always the actual worker value."""

    shown = 0.0

    def __init__(self):
        super().__init__()
        self.anim = Tween(self, self.frame)
        self.valueChanged.connect(self.advance)

    def advance(self, value):
        if value <= self.shown:
            self.anim.stop()
            self.frame(float(value))
        else:
            self.anim.go(self.shown, float(value))

    def frame(self, value):
        self.shown = value
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        c = color("accent")
        p.setBrush(c)
        radius = self.height() / 2
        p.setOpacity(0.18)
        p.drawRoundedRect(self.rect(), radius, radius)
        p.setOpacity(1)
        p.setClipRect(0, 0, round(self.width() * self.shown / 100), self.height())
        p.drawRoundedRect(self.rect(), radius, radius)
        p.end()
