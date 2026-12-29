"""Run from the checkout root. Add --metrics for Windows worker counters or --ui for Qt."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[2] if "--worker" in sys.argv else str(Path.cwd()))
from forma import jobs
from forma.sources import source_checks, source_info


def samples(root):
    import pymupdf
    from PIL import Image

    image = root / "photo.png"
    Image.linear_gradient("L").resize((400, 240)).convert("RGB").save(image)
    yield "cover", image, "probe", dict(cover=True)
    yield "preview", image, "probe", dict(view="preview")
    yield "jpg", image, "jpg", {}
    yield "copy", image, "rename", {}
    csv = root / "table.csv"
    csv.write_bytes(("0001,甲,=1+2,-12.3\n" * 2000).encode())
    yield "csv", csv, "xlsx", {}
    pdf = root / "pages.pdf"
    with pymupdf.open() as doc:
        for n in range(100):
            doc.new_page().insert_text((50, 50), f"Page {n}")
        doc.save(pdf)
    yield "pdf", pdf, "txt", {}
    for count in (20, 10000, 30000, 60000):
        src = root / f"{count}.txt"
        src.write_bytes(("  工单 & <记录>\t'0042'  \r\n" * count).encode())
        yield f"md{count}", src, "md", {}
        if count == 30000:
            yield "html30000", src, "html", {}


def check(name, result):
    import hashlib

    if "previews" in result:
        data, = result["previews"].values()
    else:
        path, = map(Path, result["paths"])
        data = path.read_bytes()
        if name == "csv":
            from openpyxl import load_workbook
            book = load_workbook(path, read_only=True)
            values = list(book.active.values)
            book.close()
            assert values == [("0001", "甲", "=1+2", "-12.3")] * 2000
            data = repr(values).encode()
    return hashlib.sha256(data).hexdigest()


def measure(job, metrics):
    if metrics is None:
        start = time.perf_counter()
        result = jobs.run(job)
        return result, dict(wall_ms=(time.perf_counter() - start) * 1000)

    import subprocess
    from unittest.mock import patch

    # Read counters inside the actual worker. A Windows venv may launch a shim.
    popen = subprocess.Popen

    def instrument(args, **kwargs):
        return popen([args[0], __file__, "--worker", str(Path.cwd()), str(metrics)], **kwargs)

    with patch.object(subprocess, "Popen", instrument):
        start = time.perf_counter()
        result = jobs.run(job)
        elapsed = time.perf_counter() - start
    return result, dict(json.loads(metrics.read_text()), wall_ms=elapsed * 1000)


def worker():
    from forma import engine

    engine.main()
    cpu = time.process_time()
    import win32api
    import win32process

    handle = win32api.GetCurrentProcess()
    peak = win32process.GetProcessMemoryInfo(handle)["PeakWorkingSetSize"]
    written = win32process.GetProcessIoCounters(handle)["WriteTransferCount"]
    counters = dict(cpu_ms=cpu * 1000, peak_MiB=peak / 1024**2, write_KiB=written / 1024)
    Path(sys.argv[3]).write_text(json.dumps(counters))


def measure_ui(root):
    import statistics
    from unittest.mock import patch

    from PySide6.QtCore import QSettings
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from forma.ui import Window

    app = QApplication(["Forma", "-platform", "offscreen"])
    app.setStyle("Fusion")
    window = Window(QSettings(str(root / "test.ini"), QSettings.IniFormat))
    window.show()
    home = window.home
    home.loaded(dict(items=[
        dict(path=f"test.{kind}", bytes=13000, kind=kind, mtime=0) for kind in ("docx", "xlsx", "pptx")
    ]))
    app.processEvents()
    times = []
    for _ in range(33):
        start = time.perf_counter()
        home.scope_changed()
        times.append((time.perf_counter() - start) * 1000)
    print("scope ms", statistics.median(times[3:]), home.outputs)
    times.clear()
    for i in range(18):
        home.table.selectRow(i % 3)
        app.processEvents()
        start = time.perf_counter()
        home.table.clearSelection()
        app.processEvents()
        times.append((time.perf_counter() - start) * 1000)
    print("restore mixed selection ms", statistics.median(times[3:]), home.outputs)
    window.goto(4)
    tasks = window.tasks
    for i in range(500):
        tasks.add(dict(title=f"{i}.png", state="等待中", job={"target": "jpg"}, note="", before=512), sync=False)
    tasks.sync_summary()
    tasks.table.selectAll()
    QTest.qWait(250)
    with patch.object(tasks, "next"):
        for _ in range(3):
            for action, state in [(tasks.cancel, "已取消"), (tasks.retry, "等待中")]:
                start = time.perf_counter()
                action()
                app.processEvents()
                print(action.__name__, "ms", (time.perf_counter() - start) * 1000)
                assert len(tasks.selected()) == 500 and all(r["state"] == state for r in tasks.rows)
                QTest.qWait(200)
    tasks.cancel()
    window.close()


def main():
    import argparse
    import statistics
    import tempfile

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metrics", action="store_true")
    parser.add_argument("--ui", action="store_true")
    parser.add_argument("cases", nargs="*", help="e.g. cover preview jpg copy csv pdf md20 md10000 md30000 md60000 html30000")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        if args.ui:
            return measure_ui(root)
        for name, path, target, options in samples(root):
            if name not in args.cases and (args.cases or name in ("md60000", "html30000")):
                continue
            records = []
            digests = set()
            for i in range(3):
                job = dict(
                    paths=[str(path)], target=target, options=options, name="out",
                    folder=str(root / name / str(i)), **source_checks([source_info(path)]),
                )
                result, record = measure(job, root / f"{name}-{i}.json" if args.metrics else None)
                digests.add(check(name, result))
                records.append(record)
                print(name, i, {k: round(v, 2) for k, v in record.items()}, flush=True)
            assert len(digests) == 1
            print(name, digests.pop(), {k: round(statistics.median(r[k] for r in records), 2)
                                       for k in records[0]}, flush=True)


if __name__ == "__main__":
    if "--worker" in sys.argv:
        worker()
    else:
        main()
