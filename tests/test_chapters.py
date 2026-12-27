"""Place split boundaries before retained top-level PDF bookmark destinations."""

import json

import pymupdf as fitz
import pytest

from forma.engine import execute
from test_bookmarks import pdf_file


def manual(root, password=""):
    toc = [
        [1, "归档", 5],
        [2, "凭证", 6],
        [1, "登记", 2],
        [2, "清单", 3],
        [1, "同页另一标题", 2],
        [1, "外部目标", -1, {"kind": fitz.LINK_URI, "uri": "https://example.invalid/"}],
        [2, "外链下的子标题", 4],
        [1, "  ", 7],
    ]
    return pdf_file(root, "Packet", 7, toc, password)


def test_chapter_metadata_is_only_page_numbers_for_the_unlocked_workspace(tmp_path):
    src = manual(tmp_path, "protected")
    job = dict(paths=[src], target="probe")
    locked = execute(job, tmp_path)["items"][0]
    assert locked["locked"] and "chapter_pages" not in locked
    with pytest.raises(ValueError, match="密码"):
        execute(dict(job, options=dict(view="pdf", pw="wrong")), tmp_path)
    info = execute(dict(job, options=dict(view="pdf", pw="protected")), tmp_path)["items"][0]
    assert info["chapter_pages"] == [2, 5]
    assert "登记" not in json.dumps(info, ensure_ascii=False)
    assert "protected" not in str(info)


def test_bad_or_oversize_outline_never_blocks_thumbnail_validation(tmp_path, monkeypatch):
    src = manual(tmp_path)
    calls = []

    def unreadable(*args):
        calls.append(True)
        raise RecursionError("unavailable")

    monkeypatch.setattr(fitz.Document, "get_toc", unreadable)
    job = dict(paths=[src], target="probe")
    assert execute(job, tmp_path)["items"][0]["has_bookmarks"]
    with pytest.raises(ValueError, match="最多整理"):
        execute(dict(job, options=dict(view="pdf", remaining=6)), tmp_path)
    assert not calls
    info = execute(dict(job, options=dict(view="pdf")), tmp_path)["items"][0]
    assert not info.get("chapter_pages") and info["count"] == 7
    assert len(calls) == 1 and (tmp_path / "0-6.png").is_file()
