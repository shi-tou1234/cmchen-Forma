"""PDF workspace, worker and output checks using local sample documents."""

import zipfile
from unittest.mock import patch

import pymupdf as fitz
import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from forma.core import PDFOUT
from forma.jobs import run
from test_ui import app as app, saved_files, wait_for, win as win


def document(folder, name, labels):
    src = folder / (name + ".pdf")
    with fitz.open() as doc:
        for label in labels:
            doc.new_page(width=300, height=400).insert_text((35, 65), label, fontsize=24)
        doc.save(src)
    return src


def choose_action(view, label, configure=None):
    found = []
    configured = []
    errors = []

    def edit():
        dialog = QApplication.activeModalWidget()
        try:
            configure(dialog)
            configured.append(True)
        except Exception as exc:
            errors.append(exc)
        finally:
            if dialog and dialog.isVisible():
                dialog.reject()

    def choose():
        menu = QApplication.activePopupWidget()
        action = next((a for a in menu.actions() if a.text() == label), None)
        menu.close()
        if action and action.isEnabled():
            found.append(label)
            if configure:
                QTimer.singleShot(30, edit)
            action.trigger()

    QTimer.singleShot(40, choose)
    view.pick_more.click()
    if errors:
        raise errors[0]
    assert found == [label]
    if configure:
        assert configured == [True]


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


def test_thumbnail_limit_is_shared_by_all_files_including_existing_pages(tmp_path):
    paths = [document(tmp_path, name, ["A", "B"]) for name in ("正面", "背面")]
    with pytest.raises(ValueError, match="最多.*500 页"):
        run(dict(paths=paths, target="probe", options={"view": "pdf", "remaining": 3}))
    result = run(dict(paths=paths, target="probe", options={"view": "pdf", "remaining": 4}))
    assert set(result["previews"]) == {"0-0", "0-1", "1-0", "1-1"}


def test_cover_reuses_document_and_does_not_block_import(tmp_path):
    from forma import engine, pdf

    path = document(tmp_path, "封面", ["A", "B"])
    job = dict(paths=[path], target="probe", options={"cover": True})
    with patch.object(fitz, "open", wraps=fitz.open) as opened:
        assert engine.execute(job, tmp_path)["items"][0]["count"] == 2
        opened.assert_called_once_with(path, filetype="pdf")
    assert (tmp_path / "cover.png").is_file()
    with patch.object(pdf, "render", side_effect=RuntimeError("thumbnail unavailable")):
        assert engine.execute(job, tmp_path)["items"][0]["count"] == 2


def test_workspace_loads_latest_page_when_previous_render_finishes(win, app, tmp_path):
    src = document(tmp_path, "预览", ["A", "B", "C"])
    win.dispatch([str(src)], "pdf")
    view = win.pdf
    view.full_page()
    first = view.loading
    assert first is not None
    view.pages.setCurrentRow(2)
    # Simulate the delay expiring while the first render is still in flight.
    view.timer.stop()
    view.full_page()
    assert view.loading is first and not view.timer.isActive()
    wait_for(app, lambda: view.cached and view.cached[0] == view.config())
    assert view.cached[0][:3] == (0, 2, 0)
    view.scale(1.25)
    assert "125%" in view.preview_msg.text()


def test_archive_accepts_more_than_500_results_and_resolves_duplicate_names(tmp_path):
    path = document(tmp_path, "表单-0001", ["A"])
    other = document(tmp_path, "表单-0001 (2)", ["B"])
    paths = [path, other] + [path] * 499
    result = run(dict(paths=paths, target="pack", name="材料", folder=str(tmp_path)))
    with zipfile.ZipFile(result["paths"][0]) as archive:
        assert len(archive.namelist()) == 501
        assert archive.read(other.name) == other.read_bytes()
        assert archive.read("表单-0001 (501).pdf") == path.read_bytes()
        assert archive.testzip() is None
    with pytest.raises(ValueError, match="500 个文件"):
        run(dict(paths=paths, target="probe"))


def test_overflowing_append_keeps_previous_workspace(win, app, tmp_path):
    first = document(tmp_path, "已打开", ["A", "B", "C"])
    extra = document(tmp_path, "追加", ["D"] * 498)
    win.dispatch([str(first)], "pdf")
    win.import_paths([str(extra)], "pdf")
    wait_for(app, lambda: win.reader is None)
    assert "还可添加 497 页" in win.notice_label.text()
    assert win.pdf.pages.count() == 3 and not win.pdf.dirty()


def test_three_digit_page_numbers_fit_and_stay_in_view_after_resize(win, app, tmp_path):
    src = document(tmp_path, "长文档", [str(i) for i in range(101)])
    win.set_motion(True)
    win.dispatch([str(src)], "pdf")
    view = win.pdf
    pages = view.pages
    app.processEvents()
    QTest.keyClick(pages, Qt.Key_End)
    view.rotatebtn.click()
    app.processEvents()
    assert pages.currentItem().text() == "第 101 页"
    for width, height in [(1160, 760), (360, 600), (760, 610), (1160, 760)]:
        win.resize(width, height)
        view.work.select(0)
        app.processEvents()
        assert pages.isVisible()
        assert pages.sizeHintForColumn(0) <= pages.viewport().width()
        assert pages.horizontalScrollBar().maximum() == 0
        assert pages.viewport().rect().contains(pages.visualItemRect(pages.currentItem()))
    # Manually browsing away from the current page must not snap back on resize.
    pages.scrollToTop()
    win.resize(1120, 620)
    app.processEvents()
    assert pages.verticalScrollBar().value() == 0
    assert pages.currentRow() == 100


def test_keyboard_can_preview_without_changing_the_export_selection(win, app, tmp_path):
    src = document(tmp_path, "键盘选页", ["First", "Second", "Third"])
    win.set_motion(True)
    win.dispatch([str(src)], "pdf")
    win.activateWindow()
    view = win.pdf
    pages = view.pages
    view.only.setChecked(True)
    pages.setFocus(Qt.TabFocusReason)
    app.processEvents()
    rect = pages.visualItemRect(pages.item(1))
    before = pages.viewport().grab(rect).toImage()
    QTest.keyClick(pages, Qt.Key_Down, Qt.ControlModifier)
    app.processEvents()
    assert view.pageinfo.text() == "第 2 页" and view.selection_refs() == {(0, 0)}
    assert pages.viewport().grab(rect).toImage() != before
    QTest.keyClick(pages, Qt.Key_Space, Qt.ControlModifier)
    assert view.selection_refs() == {(0, 0), (0, 1)}
    assert pages.accessibleName() and view.page_range.accessibleName()
    assert view.target.accessibleName() and view.protect.accessibleName()
    assert view.name.accessibleName() and view.folder.accessibleName()


def test_page_range_shortcut_reaches_compact_selection_and_recovers_from_errors(win, app, tmp_path):
    win.resize(360, 600)
    win.set_motion(True)
    src = document(tmp_path, "按页码", ["A", "B", "C", "D"])
    win.dispatch([str(src)], "pdf")
    win.activateWindow()
    view = win.pdf
    view.work.select(2)
    view.name.setText("保留名称")
    view.name.setFocus()
    app.processEvents()
    QTest.keyClick(view.name, Qt.Key_G, Qt.ControlModifier)
    app.processEvents()
    assert view.page_range.isVisible() and view.page_range.hasFocus()
    QTest.keyClicks(view.page_range, "4-1")
    QTest.keyClick(view.page_range, Qt.Key_Return)
    assert view.page_range.selectedText() == "4-1" and view.selection_refs() == {(0, 0)}
    QTest.keyClicks(view.page_range, "2,4")
    QTest.keyClick(view.page_range, Qt.Key_Return)
    assert view.pages.hasFocus() and view.pages.currentRow() == 1
    assert view.selection_refs() == {(0, 1), (0, 3)}
    assert view.name.text() == "保留名称"


def test_compact_selection_count_and_action_follow_the_live_selection(win, app, tmp_path):
    win.resize(360, 600)
    win.set_motion(True)
    src = document(tmp_path, "选页", ["A", "B", "C", "D"])
    win.dispatch([str(src)], "pdf")
    view = win.pdf
    view.work.select(0)
    view.page_range.setText("1-4")
    QTest.keyClick(view.page_range, Qt.Key_Return)
    app.processEvents()
    assert win.notice.isVisible() and "已选 4 页" in win.notice_label.text()
    view.pages.setCurrentRow(2)
    assert not win.notice.isVisible()
    assert view.count.isVisible() and "已选 1 页" in view.count.text()
    assert view.count.width() >= view.count.sizeHint().width()
    view.choose_rows([0, 2])
    win.notice_action.click()
    assert view.only.isChecked() and "选中的 2 页" in view.save_btn.text()
    view.choose_rows([0, 1])
    view.pages.clearSelection()
    assert not win.notice.isVisible()
    assert "已选 0 页" in view.count.text() and not view.save_btn.isEnabled()
    assert "左侧" not in view.impact.text()
    view.choose_rows([0, 1])
    win.message("另一个任务已完成")
    view.pages.setCurrentRow(3)
    assert win.notice.isVisible() and win.notice_label.text() == "另一个任务已完成"
    actions = []
    win.message("正在读取", "取消", lambda: actions.append(True), timeout=0)
    view.choose_rows([0, 1])
    win.notice_action.click()
    assert actions == [True]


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


def test_duplex_uses_the_current_order_of_individual_photos(win, app, tmp_path):
    from PIL import Image

    paths = []
    for i in [1, 3, 5, 4, 2]:
        path = tmp_path / f"拍照-{i}.png"
        Image.new("RGB", (240, 320), (i * 40, 0, 0)).save(path)
        paths.append(str(path))
    win.dispatch(paths, "pdf")
    view = win.pdf
    view.folder.setText(str(tmp_path))

    def pair(dialog):
        assert dialog.preview.rowCount() == 3
        assert dialog.preview.item(0, 1).text() == "第 5 张"
        assert "拍照-2" in dialog.preview.item(0, 1).toolTip()
        assert dialog.preview.item(2, 1).text() == "无背面"
        dialog.apply.click()

    choose_action(view, "双面扫描排序…", pair)
    (result,) = saved_files(win, app, view.save_btn)
    with fitz.open(result) as doc:
        assert [page.get_pixmap().pixel(5, 5)[0] for page in doc] == [40, 80, 120, 160, 200]


def test_duplex_cannot_discard_pages_loaded_while_preview_is_open(win, app, tmp_path):
    first = document(tmp_path, "合扫", ["A", "C", "D", "B"])
    extra = document(tmp_path, "补充", ["E"])
    win.dispatch([str(first)], "pdf")
    view = win.pdf
    view.folder.setText(str(tmp_path))

    def finish_import(dialog):
        win.import_paths([str(extra)], "pdf")
        wait_for(app, lambda: win.reader is None)
        assert view.pages.count() == 5
        dialog.apply.click()

    choose_action(view, "双面扫描排序…", finish_import)
    assert view.pages.count() == 5
    assert "重新" in win.notice_label.text()
    (output,) = saved_files(win, app, view.save_btn)
    with fitz.open(output) as doc:
        assert [p.get_text().strip() for p in doc] == ["A", "C", "D", "B", "E"]


def test_duplex_preview_cannot_reorder_a_replacement_with_the_same_page_count(win, app, tmp_path):
    first = document(tmp_path, "旧文件", ["A", "C", "D", "B"])
    new = document(tmp_path, "换一份", ["E", "F", "G", "H"])
    win.dispatch([str(first)], "pdf")
    view = win.pdf

    def replace(dialog):
        win.import_paths([str(new)], "pdf", replace=True)
        wait_for(app, lambda: win.reader is None)
        dialog.flip.setChecked(True)
        assert "旧文件" in dialog.preview.item(0, 0).toolTip()
        dialog.apply.click()

    choose_action(view, "双面扫描排序…", replace)
    assert view.paths == [str(new)] and not view.dirty()
    assert not view.undo_btn.isEnabled()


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
    assert "2 份，最后一份 1 页" in view.split.summary.text()
    view.pages.clearSelection()
    assert not view.save_btn.isEnabled()
    view.choose_rows([0, 2, 4])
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


def scan_image():
    with fitz.open() as paper:
        page = paper.new_page(width=355, height=260)
        page.insert_text((36, 110), "FORMA 2026", fontsize=36)
        page.insert_text((46, 195), "中文识别", fontname="china-s", fontsize=36)
        return page.get_pixmap(dpi=144).tobytes("png")


def test_photo_and_pdf_share_page_budget_and_rotated_preview(tmp_path):
    photo = tmp_path / "附件.png"
    photo.write_bytes(scan_image())
    src = document(tmp_path, "说明", ["A", "B"])
    opts = {"view": "pdf", "remaining": 2}
    with pytest.raises(ValueError, match="还可添加 2 页"):
        run(dict(paths=[photo, src], target="probe", options=opts))
    opts["remaining"] = 3
    result = run(dict(paths=[photo, src], target="probe", options=opts))
    assert [(i["kind"], i["count"]) for i in result["items"]] == [("png", 1), ("pdf", 2)]
    assert set(result["previews"]) == {"0-0", "1-0", "1-1"}
    page = run(dict(paths=[photo], target="probe", options={"view": "page", "rotation": 90}))
    pix = fitz.Pixmap(page["previews"]["image"])
    assert pix.width < pix.height and pix.width > 700


@pytest.mark.parametrize("photo", [False, True])
def test_page_preview_rejects_a_source_changed_since_import(win, app, tmp_path, photo):
    from PIL import Image

    intro = document(tmp_path, "首页", ["Intro"])
    if photo:
        src = tmp_path / "附件.png"
        src.write_bytes(scan_image())
    else:
        src = document(tmp_path, "附件", ["Original"])
    win.dispatch([str(intro), str(src)], "pdf")
    view = win.pdf
    if photo:
        Image.new("RGB", (320, 240), "red").save(src)
    else:
        document(tmp_path, "替换", ["Replacement"]).replace(src)
    view.pages.setCurrentRow(1)
    wait_for(app, lambda: "正在" not in view.preview_msg.text())
    assert "已变更" in view.preview_msg.text()
    view.scale(1.25)
    assert "已变更" in view.preview_msg.text() and view.sheet.isHidden()
    view.pages.setCurrentRow(0)
    wait_for(app, lambda: "正在" not in view.preview_msg.text())
    assert "预览" in view.preview_msg.text() and not view.sheet.isHidden()


def test_send_mixed_selection_to_workspace_without_a_temporary_export(win, app, tmp_path):
    from PySide6.QtWidgets import QTableWidgetSelectionRange

    src = document(tmp_path, "说明", ["A", "B"])
    photo = tmp_path / "扫描.png"
    photo.write_bytes(scan_image())
    unused = document(tmp_path, "未选中", ["C"])
    home = win.home
    win.dispatch([str(photo), str(src), str(unused)], "convert")
    home.table.setRangeSelected(QTableWidgetSelectionRange(0, 0, 1, 3), True)
    assert home.inspectbtn.isVisible() and "整理 PDF" in home.inspectbtn.text()
    home.inspectbtn.click()
    wait_for(app, lambda: win.reader is None)
    assert win.stack.currentWidget() == win.pdf
    assert win.pdf.paths == [str(photo), str(src)] and win.pdf.pages.count() == 3
    assert not win.tasks.rows and len(home.items) == 3


def test_insert_photo_between_pdf_pages_then_split_in_the_workspace(win, app, tmp_path):
    src = document(tmp_path, "说明", ["First", "Last"])
    photo = tmp_path / "扫描.png"
    original = scan_image()
    photo.write_bytes(original)
    win.dispatch([str(src)], "pdf")
    win.import_paths([str(photo)], "pdf")
    wait_for(app, lambda: win.reader is None)
    view = win.pdf
    view.pages.setCurrentRow(2)
    view.up.click()
    view.undo_btn.click()
    assert view.pages.currentRow() == 2
    view.redo_btn.click()
    assert view.pages.currentRow() == 1
    view.searchable.setChecked(True)
    view.target.setCurrentIndex(PDFOUT.index("split"))
    view.split.every.setValue(2)
    view.folder.setText(str(tmp_path))
    first, second = saved_files(win, app, view.save_btn)
    with fitz.open(first) as doc:
        assert len(doc) == 2 and doc[0].get_text().strip() == "First"
        assert doc[1].search_for("2026") and doc[1].rect == fitz.Rect(0, 0, 355, 260)
    with fitz.open(second) as doc:
        assert len(doc) == 1 and doc[0].get_text().strip() == "Last"
    assert photo.read_bytes() == original


def test_photo_only_selection_uses_the_workspace_rotation_and_output_resolution(win, app, tmp_path):
    photo = tmp_path / "横向.png"
    photo.write_bytes(scan_image())
    src = document(tmp_path, "其他", ["A"])
    win.dispatch([str(photo), str(src)], "pdf")
    view = win.pdf
    view.folder.setText(str(tmp_path))
    view.rotatebtn.click()
    view.only.click()
    view.target.setCurrentIndex(PDFOUT.index("png"))
    view.dpi.setValue(72)
    src.rename(tmp_path / "已移走.pdf")
    (image,) = saved_files(win, app, view.save_btn)
    pix = fitz.Pixmap(str(image))
    assert (pix.width, pix.height) == (260, 355)


def test_merge_mixed_files_in_order_without_flattening_existing_pages(tmp_path):
    photo = tmp_path / "扫描.png"
    photo.write_bytes(scan_image())
    src = document(tmp_path, "说明", ["Introduction", "Appendix"])
    original = src.read_bytes()
    result = run(
        dict(
            paths=[photo, src, photo],
            target="merge",
            name="汇总",
            folder=str(tmp_path),
            options={"dpi": 144, "searchable": True},
        )
    )
    with fitz.open(result["paths"][0]) as doc:
        assert len(doc) == 4
        assert doc[0].rect == doc[3].rect == fitz.Rect(0, 0, 355, 260)
        assert doc[0].search_for("2026") and doc[3].search_for("2026")
        assert doc[1].get_text().strip() == "Introduction" and not doc[1].get_images()
        assert doc[2].get_text().strip() == "Appendix"
    assert src.read_bytes() == original


def test_quick_mixed_merge_keeps_encryption_and_allows_reordering(win, app, tmp_path, monkeypatch):
    plain = document(tmp_path, "说明", ["Editable"])
    locked = tmp_path / "加密.pdf"
    with fitz.open(plain) as doc:
        doc.save(locked, encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="secret", user_pw="secret")
    photo = tmp_path / "封面.png"
    photo.write_bytes(scan_image())
    files = iter([locked, photo])
    monkeypatch.setattr(win, "files", lambda mode: [str(next(files))])
    h = win.home
    h.quick_open("merge")
    wait_for(app, lambda: win.reader is None)
    h.start.click()
    wait_for(app, lambda: win.reader is None)
    assert h.target.currentData() == "merge" and not h.table.isColumnHidden(3)
    assert h.searchable.isVisible() and h.password.isVisible() and "保留原密码" in h.hint.text()
    h.move(1, -1)
    h.password.setText("secret")
    h.searchable.click()
    h.folder.setText(str(tmp_path))
    (output,) = saved_files(win, app, h.start)
    with fitz.open(output) as doc:
        assert doc.needs_pass and doc.authenticate("secret")
        assert len(doc) == 2 and doc[0].search_for("2026")
        assert doc[1].get_text().strip() == "Editable"
    assert "secret" not in win.settings.value("history")


def test_searchable_pdf_preserves_pixels_and_existing_text(tmp_path):
    src = tmp_path / "扫描与原生文字.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=355, height=260)
        page.insert_image(page.rect, stream=scan_image())
        doc.new_page().insert_text((54, 90), "Existing 2026")
        doc.new_page()
        doc.save(src)
    original = src.read_bytes()
    result = run(
        dict(paths=[src], name="可搜索", folder=str(tmp_path), target="pdf", options={"searchable": True})
    )
    with fitz.open(src) as before, fitz.open(result["paths"][0]) as after:
        assert after[0].search_for("FORMA") and after[0].search_for("中文")
        assert len(after[0].get_images()) == 1
        assert after[1].get_text().strip() == "Existing 2026"
        assert not after[2].get_text().strip()
        assert [p.get_pixmap().samples for p in before] == [p.get_pixmap().samples for p in after]
    assert src.read_bytes() == original
    assert "新增文字层 1 页" in result["note"] and "未识别出文字 1 页" in result["note"]


def test_searchable_split_applies_marks_after_recognition(tmp_path):
    src = tmp_path / "表单.pdf"
    with fitz.open() as doc:
        for _ in range(2):
            page = doc.new_page(width=355, height=260)
            page.insert_image(page.rect, stream=scan_image())
        doc.save(src)
    result = run(
        dict(
            paths=[src],
            target="split",
            name="扫描件",
            folder=str(tmp_path),
            options={"searchable": True, "water": "COPY", "margin": 8, "highlight": "FORMA", "scope": [1]},
        )
    )
    with fitz.open(result["paths"][0]) as a, fitz.open(result["paths"][1]) as b:
        assert a[0].search_for("2026") and b[0].search_for("2026")
        assert "COPY" not in a[0].get_text() and "COPY" in b[0].get_text().replace(" ", "")
        assert not list(a[0].annots())
        assert [annot.type[0] for annot in b[0].annots()] == [fitz.PDF_ANNOT_HIGHLIGHT]
        assert b[0].search_for("FORMA")[0].x0 == pytest.approx(31, abs=3)


def test_ocr_matches_visible_position_on_rotated_cropped_pages(tmp_path):
    src = tmp_path / "旋转.pdf"
    with fitz.open() as doc:
        for angle in (0, 90, 180, 270):
            w, h = (260, 355) if angle in (90, 270) else (355, 260)
            page = doc.new_page(width=w + 42, height=h + 38)
            box = fitz.Rect(17, 13, 17 + w, 13 + h)
            page.insert_image(box, stream=scan_image(), rotate=angle)
            page.set_cropbox(box)
            page.set_rotation(angle)
        doc.save(src)
    result = run(
        dict(
            paths=[src],
            target="pdf",
            name="对齐",
            folder=str(tmp_path),
            options={"searchable": True},
        )
    )
    with fitz.open(src) as before, fitz.open(result["paths"][0]) as after:
        for a, b in zip(before, after, strict=True):
            assert a.rotation == b.rotation and a.cropbox == b.cropbox
            assert a.get_pixmap().samples == b.get_pixmap().samples
            (hit,) = b.search_for("FORMA")
            assert tuple(hit * b.rotation_matrix) == pytest.approx((39, 84, 165, 111), abs=3)


def test_merge_photos_as_searchable_pdf_is_opt_in(win, app, tmp_path):
    photos = [tmp_path / f"扫描{i}.png" for i in range(2)]
    for path in photos:
        path.write_bytes(scan_image())
    h = win.home
    h.open(photos)
    h.folder.setText(str(tmp_path))
    assert h.target.currentData() == "merge"
    assert h.searchable.isVisible() and not h.searchable.isChecked()
    h.searchable.click()
    h.target.setCurrentIndex(h.outputs.index("jpg"))
    assert h.searchable.isHidden() and not h.options_for_save().get("searchable")
    h.target.setCurrentIndex(h.outputs.index("merge"))
    (output,) = saved_files(win, app, h.start)
    with fitz.open(output) as doc:
        assert len(doc) == 2 and all(page.search_for("2026") for page in doc)
    assert "新增文字层 2 页" in win.tasks.rows[-1]["note"]
    h.clear()
    h.open(photos[:1])
    h.target.setCurrentIndex(h.outputs.index("pdf"))
    assert not h.searchable.isChecked()


def test_workspace_searchable_split_preview_and_reset(win, app, tmp_path):
    src = tmp_path / "两页.pdf"
    with fitz.open() as doc:
        for _ in range(2):
            page = doc.new_page(width=355, height=260)
            page.insert_image(page.rect, stream=scan_image())
        doc.save(src)
    win.dispatch([str(src)], "pdf")
    view = win.pdf
    view.folder.setText(str(tmp_path))
    view.target.setCurrentIndex(PDFOUT.index("split"))
    assert view.searchable.isVisible() and not view.searchable.isChecked()
    view.searchable.click()
    view.target.setCurrentIndex(PDFOUT.index("txt"))
    assert view.searchable.isHidden()
    view.target.setCurrentIndex(PDFOUT.index("split"))
    view.toggle.click()
    view.highlight.setText("FORMA")
    files = saved_files(win, app, view.save_btn)
    assert len(files) == 2
    with fitz.open(files[0]) as a, fitz.open(files[1]) as b:
        assert a[0].search_for("2026") and b[0].search_for("2026")
        assert [annot.type[0] for annot in a[0].annots()] == [fitz.PDF_ANNOT_HIGHLIGHT]
        assert not list(b[0].annots())
    view.highlight.clear()
    win.dispatch([str(src)], "pdf", replace=True)
    assert not view.searchable.isChecked()


def test_large_physical_page_bounds_ocr_raster_only(tmp_path):
    src = tmp_path / "大幅扫描.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=2840, height=2080)
        page.insert_image(page.rect, stream=scan_image())
        doc.save(src)
    result = run(
        dict(
            paths=[src],
            name="保留页面尺寸",
            folder=str(tmp_path),
            target="pdf",
            options={"searchable": True},
        )
    )
    with fitz.open(result["paths"][0]) as doc:
        assert doc[0].rect == fitz.Rect(0, 0, 2840, 2080)
        assert doc[0].search_for("2026")
        assert doc[0].get_images()[0][2:4] == (710, 520)


def test_ocr_prefers_native_resolution_only_for_full_page_scans():
    from forma.pdf import ocr_dpi

    with fitz.open() as doc:
        scan = scan_image()
        for angle in (0, 90, 180, 270):
            w, h = (208, 284) if angle in (90, 270) else (284, 208)
            page = doc.new_page(width=w, height=h)
            page.insert_image(page.rect, stream=scan, rotate=angle)
            page.set_cropbox(page.rect + (8, 8, -8, -8))
            page.set_rotation(angle)
            assert ocr_dpi(page) == 180
        page = doc.new_page(width=355, height=260)
        page.insert_image(page.rect, stream=scan)
        assert ocr_dpi(page) == 144
        page.insert_image(fitz.Rect(5, 5, 40, 35), stream=scan)
        assert ocr_dpi(page) == 240
        page = doc.new_page(width=595, height=842)
        page.insert_image(fitz.Rect(0, 0, 355, 260), stream=scan)
        assert ocr_dpi(page) == 240
        for scale in (0.4, 1.5):
            page = doc.new_page(width=355 * scale, height=260 * scale)
            page.insert_image(page.rect, stream=scan)
            assert ocr_dpi(page) == 240
