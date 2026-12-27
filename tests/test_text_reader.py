"""Long text results use bounded, plain-text worker responses."""

import pytest

from forma.engine import execute


def probe(path, **options):
    return dict(paths=[path], target="probe", options=dict(view="preview", text_only=True, **options))


def read(path, **options):
    result = execute(probe(path, **options), path.parent)
    return result["items"][0]


@pytest.mark.parametrize(
    "length,count", [(1, 1), (29_999, 1), (30_000, 1), (30_001, 2), (60_000, 2), (60_001, 3)]
)
def test_parts_reassemble_without_losing_the_last_character(tmp_path, length, count):
    path = tmp_path / "识别结果.txt"
    text = ("段落🌼\n" * 16_000)[:length]
    original = text.replace("\n", "\r\n").encode("utf-8-sig")
    path.write_bytes(original)
    chunks = [read(path, part=i) for i in range(1, count + 1)]
    assert all(item["parts"] == count and item["length"] == length for item in chunks)
    assert [item["part"] for item in chunks] == list(range(1, count + 1))
    assert [item["start"] for item in chunks] == [30_000 * i for i in range(count)]
    assert all(0 < len(item["text"]) <= 30_000 for item in chunks)
    assert "".join(item["text"] for item in chunks) == text
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("*.png"))


@pytest.mark.parametrize(
    "suffix,kind",
    [("MD", "md"), ("markdown", "md"), ("txt", "txt"), ("html", "html"), ("htm", "html"), ("log", "txt")],
)
def test_text_route_treats_markup_as_characters_without_rendering(tmp_path, suffix, kind):
    path = tmp_path / ("资料." + suffix)
    text = '# 报告\n<section lang="zh">\n<svg>\n<img src="figure.png">\n</section>\n'
    path.write_bytes(text.encode("utf-8"))
    info = read(path)
    assert info["kind"] == kind and info["text"] == text
    assert info["parts"] == info["part"] == 1
    assert not list(tmp_path.glob("*.png"))


@pytest.mark.parametrize("encoding", ["utf-8-sig", "gb18030", "utf-16"])
def test_reader_normalizes_line_endings_before_counting_characters(tmp_path, encoding):
    path = tmp_path / "表单.txt"
    path.write_bytes(("甲\r\n乙\r丙\n" + "中" * 29_994 + "末尾").encode(encoding))
    assert read(path, part=2)["text"] == "末尾"
    assert read(path)["length"] == 30_002


@pytest.mark.parametrize("part", [0, 2, -1, True, "1", None])
def test_invalid_part_never_returns_another_part(tmp_path, part):
    path = tmp_path / "小结.md"
    path.write_bytes(b"ok")
    with pytest.raises(ValueError, match="段"):
        read(path, part=part)


def test_text_result_guards_type_size_and_replacement(tmp_path):
    path = tmp_path / "资料.txt"
    with pytest.raises(ValueError, match="已移动"):
        execute(dict(probe(path), mtimes=[1]), tmp_path)
    path.write_bytes(b"plain")
    with pytest.raises(ValueError, match="已变更"):
        execute(dict(probe(path), mtimes=[0]), tmp_path)
    with pytest.raises(ValueError, match="一份"):
        execute(dict(probe(path), paths=[path, path]), tmp_path)
    for raw in [b"%PDF-1.7\n", b"\x89PNG\r\n\x1a\n", b"a\x00b", b"a\x07b"]:
        path.write_bytes(raw)
        with pytest.raises(ValueError):
            read(path)
    with path.open("wb") as stream:
        stream.truncate(16 * 1024**2 + 1)
    with pytest.raises(ValueError, match="16 MiB"):
        read(path)


def test_search_crosses_parts_in_both_directions_and_wraps(tmp_path):
    src = tmp_path / "查找.md"
    query = "🌼[B].样本"
    text = "İ\n" + "甲" * 29_996 + query + "\n" + "乙" * 30_000 + query.lower()
    original = text.replace("\n", "\r\n").encode("utf-16")
    src.write_bytes(original)
    first = read(src, query=query.lower())
    last = read(src, part=first["part"], query=query, offset=first["match"][1])
    assert first["part"] == 1 and last["part"] == 3
    for item, line, pos in [(first, 2, text.index(query)), (last, 3, text.index(query.lower()))]:
        assert not item["wrapped"] and item["line"] == line
        assert item["match"] == [pos, pos + len(query)]
        i = pos - item["start"]
        assert 0 <= i and len(item["text"]) <= 30_000
        assert item["text"][i : i + len(query)] == text[pos : pos + len(query)]
    assert read(src, query=query, offset=last["match"][1]) == dict(first, wrapped=True)
    assert read(src, query=query, backward=True, offset=first["match"][0]) == dict(last, wrapped=True)
    assert read(src, query=query, backward=True, offset=last["match"][0]) == first
    assert read(src, query=query, part=2) == last
    assert read(src, query=query, part=2, backward=True) == first
    assert src.read_bytes() == original


def test_search_is_literal_and_missing_text_keeps_the_current_part(tmp_path):
    src = tmp_path / "说明.txt"
    src.write_bytes(("a" * 30_000 + "plain a.b axb end").encode())
    assert read(src, query="a.b", backward=True, part=2)["match"] == [30_006, 30_009]
    item = read(src, query=".*", part=2)
    assert item["part"] == 2 and item["text"] == "plain a.b axb end"
    assert item["match"] is None and not item["wrapped"]


@pytest.mark.parametrize(
    "options",
    [
        {"query": 3},
        {"query": "a" * 161},
        {"query": "a\nb"},
        {"offset": True},
        {"offset": -1},
        {"offset": 5},
        {"backward": "false"},
    ],
)
def test_search_rejects_invalid_query_offsets_or_direction(tmp_path, options):
    path = tmp_path / "定位.txt"
    path.write_bytes(b"abc")
    with pytest.raises(ValueError, match="查找"):
        read(path, **{"query": "a", **options})


def test_repeated_search_returns_only_one_location_and_a_bounded_text_window(tmp_path):
    path = tmp_path / "大量重复.txt"
    path.write_bytes(b"a" * 1_000_000)
    item = read(path, query="A", backward=True, offset=999_996)
    assert item["match"] == [999_995, 999_996]
    assert item["part"] == 34 and item["line"] == 1
    assert "matches" not in item and len(item["text"]) == 10_000


@pytest.mark.parametrize("prefix", ["", "日志：İ🌼"])
@pytest.mark.parametrize("backward", [False, True])
def test_literal_search_wraps_when_the_only_hit_straddles_the_offset(tmp_path, prefix, backward):
    path = tmp_path / "状态.log"
    text = prefix + "a.B[id]" + "A" * 30_000
    path.write_bytes(text.encode())
    match = [len(prefix), len(prefix) + 7]
    for offset, wrapped in [(len(prefix) + 3, True), (len(text) if backward else 0, False)]:
        item = read(path, query="A.b[ID]", offset=offset, backward=backward)
        assert item["match"] == match and item["wrapped"] is wrapped
    item = read(path, query="a" * 159 + "z", offset=200, backward=backward)
    assert item["match"] is None and not item["wrapped"]


@pytest.mark.parametrize("removed, message", [(False, "已变更"), (True, "文本文件已移动")])
def test_replacement_during_read_cannot_be_shown_as_the_original_version(tmp_path, monkeypatch, removed, message):
    from forma import textreader

    path = tmp_path / "归档.txt"
    path.write_bytes(b"first")
    read_text = textreader.read_text

    def replace_while_reading(src):
        text = read_text(src)
        if removed:
            src.rename(src.with_name("已移走.txt"))
        else:
            src.write_bytes(b"updated")
        return text

    monkeypatch.setattr(textreader, "read_text", replace_while_reading)
    with pytest.raises(ValueError, match=message):
        read(path, query="first")
