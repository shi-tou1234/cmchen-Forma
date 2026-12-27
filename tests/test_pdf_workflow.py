"""PDF workspace, worker and output checks using local sample documents."""

import pymupdf as fitz
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from forma.core import PDFOUT
from forma.jobs import run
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


def test_split_pairs_keep_short_tail_password_and_existing_files(tmp_path):
    src = document(tmp_path, "原件", ["A", "B", "C", "D", "E"])
    previous = tmp_path / "表单-0001.pdf"
    previous.write_bytes(b"existing")
    result = run(
        dict(
            paths=[src],
            target="split",
            name="表单",
            folder=str(tmp_path),
            options={"split_every": 2, "newpw": "sample"},
        )
    )
    assert result["paths"] == [
        str(tmp_path / "表单-0001 (2).pdf"),
        str(tmp_path / "表单-0002.pdf"),
        str(tmp_path / "表单-0003.pdf"),
    ]
    assert previous.read_bytes() == b"existing"
    groups = []
    for path in result["paths"]:
        with fitz.open(path) as doc:
            assert doc.needs_pass and doc.authenticate("sample")
            groups.append([page.get_text().strip() for page in doc])
    assert groups == [["A", "B"], ["C", "D"], ["E"]]


def test_split_after_exported_positions_only(tmp_path):
    src = document(tmp_path, "原件", ["A", "B", "C", "D", "E", "F"])
    result = run(
        dict(
            paths=[src],
            target="split",
            name="结果",
            folder=str(tmp_path),
            options={"pages": [[0, i, 0] for i in [5, 1, 3, 2, 0]], "split_after": " 1， 4 "},
        )
    )
    groups = []
    for path in result["paths"]:
        with fitz.open(path) as doc:
            groups.append("".join(p.get_text().strip() for p in doc))
    assert groups == ["F", "BDC", "A"]


@pytest.mark.parametrize("after", ["", "2,2", "3,1", "0", "-1", "4", "1,", "1-3", "1.5"])
def test_invalid_split_leaves_no_copies(tmp_path, after):
    src = document(tmp_path, "原件", ["A", "B", "C", "D"])
    with pytest.raises(ValueError, match="拆分"):
        run(
            dict(
                paths=[src],
                target="split",
                name="结果",
                folder=str(tmp_path),
                options={"split_after": after},
            )
        )
    assert list(tmp_path.glob("*.pdf")) == [src]


def test_pdf_split_controls_follow_selected_count_and_reset(win, app, tmp_path):
    src = document(tmp_path, "报名", ["A", "B", "C", "D", "E", "F"])
    win.dispatch([str(src)], "pdf")
    view = win.pdf
    view.folder.setText(str(tmp_path))
    assert view.split.isHidden()
    view.target.setCurrentIndex(PDFOUT.index("split"))
    view.split.every.setValue(2)
    assert "3 份" in view.split.summary.text()
    view.page_range.setText("1,3,5")
    view.select_range()
    view.only.click()
    assert "2 份" in view.split.summary.text()
    view.split.mode.setCurrentIndex(1)
    view.split.after.setText("3")
    assert not view.save_btn.isEnabled()
    view.split.after.setText("1")
    assert view.save_btn.isEnabled() and "2 份" in view.split.summary.text()
    files = saved_files(win, app, view.save_btn)
    assert len(files) == 2
    with fitz.open(files[1]) as doc:
        assert [p.get_text().strip() for p in doc] == ["C", "E"]
    view.split.after.setText("1,1")
    assert not view.save_btn.isEnabled()
    view.target.setCurrentIndex(PDFOUT.index("pdf"))
    assert view.save_btn.isEnabled() and view.split.isHidden()
    win.dispatch([str(src)], "pdf", replace=True)
    assert view.split.mode.currentIndex() == 0 and view.split.every.value() == 1


def test_batch_splits_each_source_separately_and_keeps_password(win, app, tmp_path):
    src = document(tmp_path, "甲", ["A", "B", "C"])
    other = document(tmp_path, "乙", ["D", "E"])
    locked = tmp_path / "乙加密.pdf"
    with fitz.open(other) as doc:
        doc.save(locked, encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="sample", user_pw="sample")
    h = win.home
    h.open([src, other])
    h.target.setCurrentIndex(h.outputs.index("split"))
    h.folder.setText(str(tmp_path))
    h.split.every.setValue(2)
    assert h.split.mode.isHidden() and "3 份" in h.split.summary.text()
    h.open([locked])
    assert "3 份" not in h.split.summary.text()
    h.password.setText("sample")
    files = saved_files(win, app, h.start)
    assert len(files) == 4
    with fitz.open(files[1]) as doc:
        assert len(doc) == 1 and doc[0].get_text().strip() == "C"
    with fitz.open(files[-1]) as doc:
        assert doc.needs_pass and doc.authenticate("sample") and len(doc) == 2
    h.target.setCurrentIndex(h.outputs.index("pdf"))
    assert h.split.isHidden()
    h.clear()
    h.open([src])
    assert h.split.every.value() == 1
