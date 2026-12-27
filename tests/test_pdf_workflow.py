"""PDF workspace, worker and output checks using local sample documents."""

import pymupdf as fitz

from test_ui import app as app, saved_files, win as win


def document(folder, name, labels):
    src = folder / (name + ".pdf")
    with fitz.open() as doc:
        for label in labels:
            doc.new_page(width=300, height=400).insert_text((35, 65), label, fontsize=24)
        doc.save(src)
    return src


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
