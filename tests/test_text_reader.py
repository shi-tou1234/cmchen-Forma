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
