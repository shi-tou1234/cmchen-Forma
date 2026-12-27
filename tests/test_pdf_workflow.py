"""PDF workspace, worker and output checks using local sample documents."""

import pymupdf as fitz
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from test_ui import app as app, saved_files, win as win


def document(folder, name, labels):
    src = folder / (name + ".pdf")
    with fitz.open() as doc:
        for label in labels:
            doc.new_page(width=300, height=400).insert_text((35, 65), label, fontsize=24)
        doc.save(src)
    return src


def choose_action(view, label, configure=None):
    found = []

    def choose():
        menu = QApplication.activePopupWidget()
        action = next((a for a in menu.actions() if a.text() == label), None)
        menu.close()
        if action and action.isEnabled():
            found.append(label)
            if configure:
                QTimer.singleShot(30, lambda: configure(QApplication.activeModalWidget()))
            action.trigger()

    QTimer.singleShot(40, choose)
    view.pick_more.click()
    assert found == [label]


def test_extract_does_not_require_unselected_sources(win, app, tmp_path):
    unused = document(tmp_path, "未选中", ["Skip"])
    keep = document(tmp_path, "保留", ["First", "Second"])
    win.dispatch([str(unused), str(keep)], "pdf")
    view = win.pdf
    view.folder.setText(str(tmp_path))
    view.pages.setCurrentRow(2)
    view.only.click()
    unused.rename(tmp_path / "已移走.pdf")
    (output,) = saved_files(win, app, view.save_btn)
    with fitz.open(output) as doc:
        assert [p.get_text().strip() for p in doc] == ["Second"]


def test_move_blocks_keeps_focus_selection_and_marks(win, app, tmp_path):
    src = document(tmp_path, "排序", ["A", "B", "C", "D", "E", "F"])
    win.dispatch([str(src)], "pdf")
    view = win.pdf
    view.folder.setText(str(tmp_path))
    view.pages.setCurrentRow(3)
    view.water.setText("DRAFT")
    view.page_range.setText("1,3-4,6")
    view.select_range()
    view.up.click()
    assert sorted(i.row() for i in view.pages.selectedIndexes()) == [0, 1, 2, 4]
    assert "第 3 页" in view.impact.text()
    view.undo_btn.click()
    assert sorted(i.row() for i in view.pages.selectedIndexes()) == [0, 2, 3, 5]
    view.redo_btn.click()
    view.down.click()
    assert sorted(i.row() for i in view.pages.selectedIndexes()) == [1, 2, 3, 5]
    assert view.pages.currentRow() == 1
    (output,) = saved_files(win, app, view.save_btn)
    with fitz.open(output) as doc:
        assert [p.get_text()[0] for p in doc] == ["B", "A", "C", "D", "E", "F"]
        assert [p.number for p in doc if "DRAFT" in p.get_text().replace(" ", "")] == [3]


def test_reverse_only_selected_positions(win, app, tmp_path):
    src = document(tmp_path, "倒序", ["A", "B", "C", "D", "E", "F"])
    win.dispatch([str(src)], "pdf")
    view = win.pdf
    view.folder.setText(str(tmp_path))
    view.page_range.setText("2,4,6")
    view.select_range()
    choose_action(view, "倒排选中页")
    assert view.pages.currentRow() == 5
    (output,) = saved_files(win, app, view.save_btn)
    with fitz.open(output) as doc:
        assert [p.get_text().strip() for p in doc] == ["A", "F", "C", "D", "E", "B"]


def test_duplex_scans_pair_in_reverse_with_unpaired_last_front(win, app, tmp_path):
    front = document(tmp_path, "正面", ["A", "C", "E"])
    back = document(tmp_path, "背面", ["D", "B"])
    win.dispatch([str(front), str(back)], "pdf")
    view = win.pdf
    view.folder.setText(str(tmp_path))
    view.pages.setCurrentRow(4)
    view.water.setText("COPY")
    view.pages.setCurrentRow(3)
    view.rotatebtn.click()
    preview = []

    def pair(dialog):
        dialog.flip.setChecked(True)
        preview.append(dialog.preview.rowCount())
        dialog.apply.click()

    choose_action(view, "双面扫描排序…", pair)
    assert preview == [3]
    assert view.pages.currentRow() == 3 and "第 2 页" in view.impact.text()
    view.undo_btn.click()
    assert "第 5 页" in view.impact.text()
    view.redo_btn.click()
    (output,) = saved_files(win, app, view.save_btn)
    with fitz.open(output) as doc:
        assert [p.get_text()[0] for p in doc] == ["A", "B", "C", "D", "E"]
        assert [p.number for p in doc if "COPY" in p.get_text().replace(" ", "")] == [1]
        assert doc[3].rotation == 270


def test_duplex_single_stacked_scan_in_forward_order(win, app, tmp_path):
    src = document(tmp_path, "整叠", ["A", "C", "E", "B", "D", "F"])
    win.dispatch([str(src)], "pdf")
    view = win.pdf
    view.folder.setText(str(tmp_path))

    def forward(dialog):
        dialog.reverse.setChecked(False)
        dialog.apply.click()

    choose_action(view, "双面扫描排序…", forward)
    (output,) = saved_files(win, app, view.save_btn)
    with fitz.open(output) as doc:
        assert [p.get_text().strip() for p in doc] == ["A", "B", "C", "D", "E", "F"]


def test_unbalanced_scans_cannot_drop_pages(win, app, tmp_path):
    front = document(tmp_path, "正面", ["A", "C", "E"])
    back = document(tmp_path, "缺页", ["B"])
    win.dispatch([str(front), str(back)], "pdf")
    view = win.pdf
    states = []

    def inspect(dialog):
        states.append(dialog.apply.isEnabled())
        dialog.front.setCurrentIndex(1)
        states.append(dialog.apply.isEnabled())
        dialog.reject()

    choose_action(view, "双面扫描排序…", inspect)
    assert states == [False, False]
    assert view.pages.count() == 4 and not view.dirty() and not view.undo_btn.isEnabled()
