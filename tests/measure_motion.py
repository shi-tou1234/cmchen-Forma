"""Run from the project root with python tests/measure_motion.py.

Measures Qt event dispatch and paint timing, not monitor presentation.
The list uses synthetic metadata, excluding file I/O and conversion.
"""

import statistics as st
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QEvent, QEventLoop, QObject, QSettings, Qt, QTimer
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from forma.editor import Layer
from forma.ui import Window


def main():
    app = QApplication([])
    app.setStyle("Fusion")
    tmp = tempfile.TemporaryDirectory()
    w = Window(QSettings(tmp.name + "/a.ini", QSettings.IniFormat))
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    from forma.motion import enabled

    print("Motion enabled:", enabled(w), "DPR:", w.devicePixelRatioF())

    def flush():
        for _ in range(3):
            app.processEvents()

    def wait(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def report(n, t):
        print(
            n,
            len(t),
            "median %.2f p95 %.2f max %.2f ms" % (st.median(t), sorted(t)[int(0.95 * len(t))], max(t)),
            flush=True,
        )

    def bench(n, f, count=50):
        t = []
        for i in range(count + 5):
            a = time.perf_counter()
            f(i)
            flush()
            t.append((time.perf_counter() - a) * 1000)
        report(n, t[5:])

    flush()
    h = w.home
    start = time.perf_counter()
    h.loaded(
        dict(
            items=[
                dict(path=f"{i} - 测试图片.png", bytes=30000, dims=(200, 300), kind="png", mtime=0)
                for i in range(500)
            ]
        )
    )
    flush()
    print("load500 ms", (time.perf_counter() - start) * 1000, flush=True)
    wait(300)
    bench("move500", lambda i: h.move(i % 2, 1 - 2 * (i % 2)))
    wait(300)
    bench("scroll500", lambda i: h.table.verticalScrollBar().setValue(i + 1))
    bench("select500", lambda i: h.table.selectRow(i + 55))
    w.goto(1)
    e = w.editor
    im = Image.new("RGBA", (2400, 1600), "teal")
    e.layers = [Layer(im, "1"), Layer(Image.new("RGBA", im.size, (230, 60, 10, 100)), "2")]
    e.index = 1
    e.animated = False
    e.empty.hide()
    e.work.show()
    e.sync(True)
    flush()
    wait(300)
    bench("drag2", lambda i: e.preview_move(i * 2, i))
    e.view.drag_layers = None
    w.goto(0)
    wait(300)

    class Meter(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.UpdateRequest:
                start = time.perf_counter()
                obj.event(event)
                self.frames.append((start, (time.perf_counter() - start) * 1000))
                return True
            return False

    m = Meter()
    w.installEventFilter(m)
    for width, height in [(1160, 760), (1920, 1080)]:
        m.frames = []
        w.resize(width, height)
        wait(300)
        for name, act in [
            ("nav", lambda i: w.goto([0, 3, 4, 5][i % 4])),
            ("fold", lambda i: h.toggle.click()),
            ("move", lambda i: h.move(i % 2, 1 - 2 * (i % 2))),
        ]:
            w.goto(0)
            h.table.verticalScrollBar().setValue(0)
            wait(300)
            times = []
            gaps = []
            first = []
            for i in range(12):
                m.frames = frames = []
                a = time.perf_counter()
                act(i)
                wait(245)
                if frames:
                    first.append((frames[0][0] - a) * 1000 + frames[0][1])
                    times.extend(v for _, v in frames)
                    gaps.extend((b[0] - a[0]) * 1000 for a, b in zip(frames, frames[1:]))
            if times:
                report((width, name, "paint"), times)
            if gaps:
                report((width, name, "interval"), gaps)
            if first:
                report((width, name, "first"), first)
    w.removeEventFilter(m)
    w.confirm = lambda _: True
    w.close()
    tmp.cleanup()


if __name__ == "__main__":
    main()
