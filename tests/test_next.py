"""Focused checks for the portable engines and batch workflows."""

from pathlib import Path
from unittest.mock import MagicMock

import pymupdf as fitz
import pytest
from PIL import Image
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QInputDialog

from forma import batch, core, office
from forma.engine import execute
from test_ui import app as app, win as win, sample_pdf, saved_files, wait_for


def test_scope_feedback_and_comparison(win, app, tmp_path, monkeypatch):
    paths = [tmp_path / f"{i}.png" for i in range(3)]
    Image.effect_noise((600, 480), 100).convert("RGB").save(paths[0])
    for p in paths[1:]:
        Image.new("RGBA", (80, 40), (80, 120, 90, 140)).save(p)
    h = win.home
    h.open(paths[:2])
    h.table.selectRow(1)
    h.target.setCurrentIndex(h.outputs.index("webp"))
    h.open([paths[2], paths[2]])
    assert len(h.items) == 3 and h.indices() == [1] and h.target.currentData() == "webp"
    assert "重复" in win.notice_label.text()
    win.notice_action.click()
    assert len(h.items) == 4
    h.clear()
    h.open(paths[:2])
    win.resize(360, 640)
    app.processEvents()
    h.work.select(1)
    h.target.setCurrentIndex(h.outputs.index("jpg"))
    h.folder.setText(str(tmp_path))
    h.kb.setValue(2)
    assert h.hint.isVisible() and "透明" in h.hint.text() and "2 KB" in h.review.text()
    seen = []

    def inspect():
        dialog = QApplication.activeModalWidget()
        if not dialog or not dialog.findChild(batch.SplitView):
            QTimer.singleShot(50, inspect)
            return
        view = dialog.findChild(batch.SplitView)
        view.slider.setValue(80)
        seen.append(all(not frame.isNull() for frame in view.frames) and not view.grab().isNull())
        dialog.accept()

    QTimer.singleShot(30, inspect)
    h.compare_btn.click()
    assert seen == [True] and not list(tmp_path.glob("*.jpg"))
    saved_files(win, app, h.start)
    assert "1 张达标" in win.notice_label.text()
    monkeypatch.setattr(QInputDialog, "getInt", lambda *a: (64, True))
    win.notice_action.click()
    wait_for(app, lambda: win.tasks.running is None)
    assert len(win.tasks.rows) == 3
    with Image.open(win.tasks.rows[-1]["paths"][0]) as im:
        assert max(im.size) == 64


def test_rename_preview_matches_numbered_long_copies(win, app, tmp_path):
    from tempfile import TemporaryDirectory

    paths = [tmp_path / f"{letter}.png" for letter in ("A", "B")]
    for i, path in enumerate(paths):
        Image.new("RGB", (22, 17), (10, i * 42, 60)).save(path)
    home = win.home
    home.open(paths)
    shown = []
    prefix = "表" * 150
    with TemporaryDirectory(prefix="Forma-") as out:
        home.folder.setText(out)
        keep = Path(out) / (prefix + "A-0001.png")
        keep.write_bytes(b"previous")

        def accept():
            dialog = QApplication.activeModalWidget()
            dialog.number.setChecked(False)
            dialog.fields[0].setText(prefix)
            dialog.fields[1].setText("-0001")
            shown.extend(name for _, name in dialog.preview.rows)
            if dialog.save.isEnabled():
                dialog.save.click()
            else:
                dialog.reject()

        QTimer.singleShot(40, accept)
        renamed = saved_files(win, app, home.rename_btn)
        assert len(shown) == 2 and shown[0].endswith("A-0001 (2).png")
        assert shown == [path.name for path in renamed]
        assert keep.read_bytes() == b"previous"
        assert all(a.read_bytes() == b.read_bytes() for a, b in zip(paths, renamed, strict=True))


def test_rename_and_overlap(win, app, tmp_path):
    paths = [tmp_path / f"照片{i}.png" for i in range(2)]
    for p in paths:
        Image.new("RGB", (30, 30), "green").save(p)
    h = win.home
    h.open(paths)
    h.folder.setText(str(tmp_path))

    def accept():
        dlg = QApplication.activeModalWidget()
        for field, text in zip(dlg.fields, ("A-", "-B", "照片", "样本")):
            field.setText(text)
        dlg.start.setValue(7)
        dlg.save.click()

    QTimer.singleShot(50, accept)
    renamed = saved_files(win, app, h.rename_btn)
    assert renamed[0].name == "A-样本0-B-007.png"
    assert all(p.read_bytes() == dest.read_bytes() for p, dest in zip(paths, renamed))
    h.table.selectRow(0)
    h.target.setCurrentIndex(h.outputs.index("jpg"))
    h.submit()
    h.table.clearSelection()
    h.target.setCurrentIndex(h.outputs.index("jpg"))
    h.submit()
    wait_for(app, lambda: all(r["state"] == "已完成" for r in win.tasks.rows))
    assert len(win.tasks.rows) == 3 and len(list(tmp_path.glob("*.jpg"))) == 2
    assert len(win.tasks.rows[0]["paths"]) == 2


def test_collision_and_filter(win, app, tmp_path):
    files = []
    for i in range(8):
        folder = tmp_path / str(i)
        folder.mkdir()
        path = folder / ("原图.png" if i != 3 else "其他.png")
        Image.new("RGB", (20, 16), (i, 120, 90)).save(path)
        files.append(path)
    existing = tmp_path / "新图.png"
    existing.write_bytes(b"keep")
    h = win.home
    h.open(files)
    h.folder.setText(str(tmp_path))
    dlg = batch.RenameDialog(h)
    dlg.number.setChecked(False)
    dlg.matched.setChecked(True)
    dlg.fields[2].setText("原图")
    dlg.fields[3].setText("新图")
    assert len(dlg.names) == dlg.preview.rowCount() == 7
    assert dlg.names[0] == "新图 (2)" and dlg.names[-1] == "新图 (8)"
    expected = [name for src, name in dlg.preview.rows]
    win.enqueue(list(batch.grouped_copies(h, dlg)))
    wait_for(app, lambda: win.tasks.running is None)
    copies = [Path(p) for p in win.tasks.rows[0]["paths"]]
    assert [p.name for p in copies] == expected and existing.read_bytes() == b"keep"
    assert [p.read_bytes() for p in copies] == [p.read_bytes() for p in files if p.name == "原图.png"]
    dlg.fields[2].setText("不存在")
    assert not dlg.save.isEnabled()
    dlg.deleteLater()


def test_group_limits_and_late_conflict(win, app, tmp_path):
    src = tmp_path / "原图.png"
    Image.new("RGB", (24, 24), "blue").save(src)
    home = win.home
    home.open([src])
    home.folder.setText(str(tmp_path))
    dlg = batch.RenameDialog(home)
    dlg.items = home.items * 101
    dlg.refresh()
    jobs = list(batch.grouped_copies(home, dlg))
    assert [len(job["paths"]) for job in jobs] == [100, 1]
    assert jobs[1]["options"]["names"] == ["原图-101"]
    conflict = tmp_path / "原图-101.png"
    conflict.write_bytes(b"keep")
    win.enqueue(jobs[1:])
    wait_for(app, lambda: win.tasks.running is None)
    assert conflict.read_bytes() == b"keep"
    assert (tmp_path / "原图-101 (2).png").read_bytes() == src.read_bytes()
    dlg.items = [dict(home.items[0], bytes=270 * 1024**2)] * 2
    dlg.refresh()
    assert len(list(batch.grouped_copies(home, dlg))) == 2
    dlg.deleteLater()


def test_quick_pages(win, app, tmp_path):
    from PySide6.QtCore import Qt

    pdf = win.pdf
    win.dispatch([sample_pdf(tmp_path, "甲"), sample_pdf(tmp_path, "乙")], "pdf")

    def action(number):
        def choose():
            menu = QApplication.activePopupWidget()
            menu.actions()[number].trigger()
            menu.close()

        QTimer.singleShot(60, choose)
        pdf.pick_more.click()
        return sorted(i.row() for i in pdf.pages.selectedIndexes())

    assert action(0) == [0, 2, 4]
    assert action(1) == [1, 3, 5]
    pdf.pages.setCurrentRow(4)
    pdf.move(-1)
    pdf.move(-1)
    assert action(2) == [2, 4, 5]
    assert all(i.data(Qt.UserRole)[0] == 1 for i in pdf.pages.selectedItems())


def test_ranges(win, app, tmp_path):
    win.dispatch([sample_pdf(tmp_path)], "pdf")
    pdf = win.pdf
    pdf.page_range.setText("1-1，3,3")
    pdf.select_range()
    pdf.page_range.setText("3-1")
    pdf.select_range()
    assert sorted(i.row() for i in pdf.pages.selectedIndexes()) == [0, 2]
    pdf.invert()
    assert [i.row() for i in pdf.pages.selectedIndexes()] == [1]
    pdf.invert()
    assert sorted(i.row() for i in pdf.pages.selectedIndexes()) == [0, 2]
    pdf.only.setChecked(True)
    pdf.folder.setText(str(tmp_path))
    (result,) = saved_files(win, app, pdf.save_btn)
    with fitz.open(result) as doc:
        assert len(doc) == 2 and "Chapter 3" in doc[1].get_text()


@pytest.mark.parametrize(
    "kind,collection,method",
    [
        ("docx", "Documents", "ExportAsFixedFormat"),
        ("xlsx", "Workbooks", "ExportAsFixedFormat"),
        ("pptx", "Presentations", "SaveAs"),
    ],
)
def test_wps_protocol(kind, collection, method, tmp_path, monkeypatch):
    import pythoncom
    import win32ts
    from win32com.client import dynamic

    app = MagicMock()
    docs = getattr(app, collection)
    docs.Count = 0
    output = tmp_path / "test.pdf"
    export = getattr(docs.Open.return_value, method)
    export.side_effect = lambda *args: output.write_bytes(b"mock")
    monkeypatch.setattr(win32ts, "WTSEnumerateProcesses", lambda *_: [])
    create = MagicMock()
    monkeypatch.setattr(pythoncom, "CoCreateInstance", create)
    monkeypatch.setattr(dynamic, "Dispatch", lambda _: app)
    office.desktop_pdf(tmp_path / ("in." + kind), kind, "wps", output)
    assert create.call_args.args[0] == core.COM_APPS["wps"][kind]
    assert export.called and app.AutomationSecurity == 3 and app.Quit.called
    docs.Count = 1
    app.reset_mock()
    with pytest.raises(ValueError, match="已有文档"):
        office.desktop_pdf(tmp_path / ("in." + kind), kind, "wps", output)
    assert not docs.Open.called and not app.Quit.called


def test_offline_sheets(tmp_path, monkeypatch):
    from openpyxl import load_workbook

    monkeypatch.setattr(core, "office", lambda: None)
    monkeypatch.setattr(office, "office", lambda: None)
    monkeypatch.setattr(core, "registered", lambda _: False)
    p = tmp_path / "a.csv"
    p.write_text("编号,内容\n001,=1+1\n", encoding="utf8")

    def convert(path, target):
        result = execute(dict(paths=[path], target=target, name="result"), tmp_path)
        return tmp_path / result["files"][0][0]

    x = convert(p, "xlsx")
    b = load_workbook(x)
    assert b.active["A2"].value == "001" and b.active["B2"].data_type != "f"
    assert "001" in convert(x, "csv").read_text(encoding="utf-8-sig")
