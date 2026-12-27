"""Page-only PDF bookmarks follow exported pages, never input filenames."""

from pathlib import Path

import pymupdf as fitz
import pytest
from PIL import Image

from forma.jobs import run


def pdf_file(root, name, count, toc, password=""):
    path = root / f"{name}.pdf"
    with fitz.open() as doc:
        for i in range(count):
            doc.new_page(width=300, height=400).insert_text((24, 44), f"{name} page {i + 1}")
        if toc:
            doc.set_toc(toc)
        opts = dict(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw=password)
        doc.save(path, **(opts if password else {}))
    return path


def export(root, paths, target="pdf", **options):
    data = run(dict(paths=paths, target=target, folder=str(root), name="成品", options=options))
    return [Path(p) for p in data["paths"]], data["note"]


def test_bookmarks_are_opt_in_and_follow_rotated_reordered_pages(tmp_path):
    toc = [[1, "目录", 1], [2, "正文", 2], [2, "补充 (说明)", 3], [1, "索引", 3]]
    source = pdf_file(tmp_path, "Materials", 3, toc)
    original = source.read_bytes()
    pages = [[0, 2, 90], [0, 0, 0], [0, 1, 180]]
    (plain,), note = export(tmp_path, [source], pages=pages)
    assert "书签" not in note
    (output,), note = export(tmp_path, [source], pages=pages, bookmarks=True)
    with fitz.open(plain) as normal, fitz.open(output) as result:
        assert not normal.get_toc()
        assert result.get_toc() == [[1, "目录", 2], [2, "正文", 3], [2, "补充 (说明)", 1], [1, "索引", 1]]
        assert [p.rotation for p in result] == [90, 0, 180]
        assert all(a.get_pixmap().samples == b.get_pixmap().samples for a, b in zip(normal, result, strict=True))
    assert "保留 4 条书签" in note
    assert source.read_bytes() == original


def test_skipped_ancestors_do_not_expose_their_titles_or_capture_later_siblings(tmp_path):
    toc = [
        [1, "甲", 1], [2, "删去的分组", 2], [3, "甲的内容", 3],
        [1, "删去的另一组", 4], [2, "独立章节", 5], [3, "子项", 6],
    ]
    src = pdf_file(tmp_path, "Private", 6, toc)
    pages = [[0, i, 0] for i in (5, 4, 2, 0)]
    (output,), _ = export(tmp_path, [src], pages=pages, bookmarks=True)
    with fitz.open(output) as result:
        assert result.get_toc() == [[1, "甲", 4], [2, "甲的内容", 3], [1, "独立章节", 2], [2, "子项", 1]]


def test_combined_sources_follow_first_exported_page_and_skip_photos(tmp_path):
    a = pdf_file(tmp_path, "A", 2, [[1, "同名", 1], [2, "附件", 2]])
    b = pdf_file(tmp_path, "B", 2, [[1, "同名", 1], [1, "另一份", 2]])
    photo = tmp_path / "照片.png"
    Image.new("RGB", (60, 80), "gray").save(photo)
    (quick,), _ = export(tmp_path, [a, photo, b], "merge", bookmarks=True)
    with fitz.open(quick) as result:
        assert result.get_toc() == [[1, "同名", 1], [2, "附件", 2], [1, "同名", 4], [1, "另一份", 5]]
    pages = [[2, 1, 0], [1, 0, 0], [0, 0, 0], [2, 0, 0], [0, 0, 0]]
    (mixed,), _ = export(tmp_path, [a, photo, b], pages=pages, bookmarks=True)
    with fitz.open(mixed) as result:
        assert result.get_toc() == [[1, "同名", 4], [1, "另一份", 1], [1, "同名", 3]]
        assert len(result) == 5 and result[2].get_text() == result[4].get_text()
        assert result[1].get_pixmap().pixel(5, 5) == (128, 128, 128)


@pytest.mark.parametrize("split", [dict(split_after="2,4"), dict(split_every=2)])
def test_split_remaps_each_part_independently_and_preserves_output_password(tmp_path, split):
    source = pdf_file(tmp_path, "A", 4, [[1, "章一", 1], [2, "正文", 2], [1, "章二", 3]], "source")
    pages = [[0, n, 0] for n in (1, 0, 2, 1, 3)]
    files, note = export(
        tmp_path, [source], "split", bookmarks=True, pages=pages, pw="source", newpw="output", **split
    )
    assert len(files) == 3
    expected = [[[1, "章一", 2], [2, "正文", 1]], [[1, "正文", 2], [1, "章二", 1]], []]
    for file, bookmarks in zip(files, expected, strict=True):
        with fitz.open(file) as result:
            assert result.needs_pass and result.authenticate("output")
            assert result.get_toc() == bookmarks
    assert "3 份 PDF" in note and "保留 4 条书签" in note


def test_only_local_page_destinations_are_rebuilt(tmp_path):
    toc = [
        [1, "外部网页", -1, {"kind": fitz.LINK_URI, "uri": "https://example.invalid/"}],
        [2, "内部章节", 2],
        [1, "外部文件", -1, {"kind": fitz.LINK_GOTOR, "file": "other.pdf", "page": 0, "zoom": 0}],
        [1, "空分组", -1],
        [2, "保留同页标题", 2],
    ]
    source = pdf_file(tmp_path, "Mixed", 2, toc)
    (output,), _ = export(tmp_path, [source], bookmarks=True)
    with fitz.open(output) as result:
        assert result.get_toc() == [[1, "内部章节", 2], [1, "保留同页标题", 2]]
        assert all(dest["kind"] == fitz.LINK_GOTO for _, _, _, dest in result.get_toc(simple=False))
    (none,), note = export(tmp_path, [source], pages=[[0, 0, 0]], bookmarks=True)
    with fitz.open(none) as result:
        assert result.get_toc() == []
    assert "没有指向导出页面的书签" in note
