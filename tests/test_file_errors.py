"""Return an actionable reason for each rejected file, without disclosing local paths."""

import subprocess
from pathlib import Path

import pytest
from PIL import Image

from forma import core, engine, ui, widgets
from forma.engine import execute
from forma.jobs import run
from test_ui import app as app, wait_for, win as win


@pytest.mark.parametrize("kind", ["HEIF", "LibreOffice"])
@pytest.mark.parametrize("code, output", [(1, b"partial"), (0, None), (0, b"")])
def test_external_converter_failures_do_not_expose_diagnostics(tmp_path, monkeypatch, kind, code, output):
    from forma import images, office
    from forma.errors import FormaError

    src = tmp_path / "个人资料.docx"
    src.write_bytes(b"before")
    result = tmp_path / "image.heic"
    calls = []

    def convert(command, **kwargs):
        calls.append(kwargs)
        target = result if kind == "HEIF" else tmp_path / "to-pdf" / src.with_suffix(".pdf").name
        if output is not None:
            target.write_bytes(output)
        diagnostic = f"internal detail, name={src.name}, directory={tmp_path}".encode()
        return subprocess.CompletedProcess(command, code, stdout=diagnostic, stderr=diagnostic)

    monkeypatch.setattr(subprocess, "run", convert)
    monkeypatch.setattr(office, "office", lambda: Path("soffice"))
    with pytest.raises(FormaError) as problem:
        if kind == "HEIF":
            images.heif(src, result)
        else:
            office.run_lo(src, "pdf", tmp_path)
    message = str(problem.value)
    assert kind in message and "请" in message
    assert all(part not in message for part in [src.name, tmp_path.name, "internal detail"])
    assert len(calls) == 1 and src.read_bytes() == b"before"
    assert calls[0]["stdout"] == calls[0]["stderr"] == subprocess.DEVNULL


@pytest.mark.parametrize("view", [None, "image", "preview"])
def test_real_unreadable_heic_hides_source_paths_in_conversion_edit_and_preview(tmp_path, view):
    path = tmp_path / "原件.heic"
    data = b"\0\0\0\x18ftypheic" + b"\0" * 4 + b"mif1heic" + b"\0" * 32
    path.write_bytes(data)
    assert core.detect(path) == "heic"
    job = dict(target="probe", options={"view": view}) if view else dict(target="png", folder=str(tmp_path), name="输出")
    with pytest.raises(ValueError) as problem:
        run(dict(paths=[path], **job))
    message = str(problem.value)
    assert "HEIF" in message and "请" in message
    assert all(part not in message for part in [path.name, tmp_path.name, "cannot identify", "\\", "/"])
    assert list(tmp_path.iterdir()) == [path] and path.read_bytes() == data


def test_missing_empty_folder_and_oversize_are_distinct_before_decoding(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "MAX_SIZE", 1024**2)
    missing = tmp_path / "未同步.pdf"
    empty = tmp_path / "空白.xlsx"
    empty.touch()
    big = tmp_path / "过大.dat"
    full = tmp_path / "刚好.dat"
    full.write_bytes(b"%PDF-" + bytes(core.MAX_SIZE - 5))
    big.write_bytes(full.read_bytes() + b"x")
    assert core.binary_kind(full) == "pdf"
    paths = [missing, empty, tmp_path, big]
    rows = execute(dict(target="probe", paths=paths), tmp_path)["items"]
    assert [row["path"] for row in rows] == list(map(str, paths))
    errors = [row["error"] for row in rows]
    assert len(set(errors)) == 4
    assert "移动" in errors[0] and "目录" in errors[0]
    assert "为空" in errors[1] and "重新" in errors[1]
    assert "文件夹" in errors[2]
    assert "1 MiB" in errors[3] and "较小" in errors[3]
    assert all(tmp_path.name not in reason for reason in errors)
    assert not missing.exists() and not empty.stat().st_size and big.stat().st_size == core.MAX_SIZE + 1


@pytest.mark.parametrize("signature, kind, view", [
    (b"%PDF-1.7\ntruncated", "PDF", "pdf"),
    (b"\x89PNG\r\n\x1a\n", "图片", "image"),
    (b"\xff\xd8\xff", "图片", "image"),
])
def test_corrupt_files_keep_only_the_reason_in_batch_and_single_worker_errors(tmp_path, signature, kind, view):
    folder = tmp_path / "不应显示的目录"
    folder.mkdir()
    bad = folder / "损坏.dat"
    bad.write_bytes(signature)
    good = folder / "正常.png"
    Image.new("RGB", (11, 7), "teal").save(good)
    rows = run(dict(target="probe", paths=[bad, good], options={}))["items"]
    assert rows[1]["kind"] == "png" and rows[1]["dims"] == [11, 7]
    assert rows[0]["path"] == str(bad)
    with pytest.raises(ValueError) as exc:
        run(dict(target="probe", paths=[bad], options={"view": view}))
    for reason in (rows[0]["error"], str(exc.value)):
        assert kind in reason and "完整" in reason and "请" in reason
        assert folder.name not in reason and bad.name not in reason
    assert bad.read_bytes() == signature


@pytest.mark.parametrize("failure, expected", [
    (PermissionError, "权限"),
    (FileNotFoundError, "已移动"),
    (MemoryError, "内存"),
    (RuntimeError, "请"),
    (ValueError, "请"),
])
def test_unexpected_backend_text_is_never_part_of_batch_feedback(tmp_path, monkeypatch, failure, expected):
    source = tmp_path / "一份文件.pdf"
    source.write_bytes(b"%PDF-1.7")
    attempts = []

    def fail(path):
        attempts.append(path)
        raise failure(f"组件内部信息 invalid data at {path}")

    monkeypatch.setattr(engine, "detect", fail)
    items = execute(dict(target="probe", paths=[source]), tmp_path)["items"]
    assert attempts == [source]
    assert expected in items[0]["error"]
    assert all(secret not in items[0]["error"] for secret in ("内部信息", "invalid", tmp_path.name))


def test_user_instructions_survive_worker_boundary(tmp_path):
    path = tmp_path / "空文件"
    path.touch()
    with pytest.raises(ValueError, match="文件为空"):
        run(dict(target="probe", paths=[path], options={"view": "image"}))


@pytest.mark.parametrize("name, data, hint", [
    ("数据.csv", b"\0\x02", "UTF-8"),
    ("导出.csv", b"a,b\n1,\x0b", "控制字符"),
    ("记录.txt", b"\x01\x02\x03", "控制字符"),
    ("日志.txt", b"\xff", "编码"),
])
def test_unreadable_text_suggests_a_recovery_without_changing_the_source(tmp_path, name, data, hint):
    path = tmp_path / name
    path.write_bytes(data)
    item = execute(dict(target="probe", paths=[path]), tmp_path)["items"][0]
    assert hint in item["error"] and "请" in item["error"]
    if path.suffix == ".txt":
        from forma.textreader import read_part

        with pytest.raises(ValueError) as error:
            read_part(path, {})
        assert str(error.value) == item["error"]
    assert path.read_bytes() == data


def test_text_keeps_form_feeds_and_vertical_tabs_that_xlsx_would_reject(tmp_path):
    from forma.textreader import read_part

    path = tmp_path / "分段.txt"
    text = "首页\f下一页\v末行"
    path.write_text(text, encoding="utf-8")
    assert core.detect(path) == "txt" and read_part(path, {})["text"] == text


def test_unreadable_destination_hides_system_paths_before_a_job_starts(win, tmp_path, monkeypatch):
    def denied(path):
        raise PermissionError(13, "access denied", str(path))

    monkeypatch.setattr(ui, "local", denied)
    job = dict(name="副本", folder=str(tmp_path))
    assert not win.enqueue([job])
    assert not win.tasks.rows and "权限" in win.notice_label.text()
    assert tmp_path.name not in win.notice_label.text() + win.notice_label.toolTip()


def test_failed_publish_stays_private_and_can_retry_in_place(win, app, tmp_path, monkeypatch):
    import errno

    path = tmp_path / "原图.png"
    Image.new("RGB", (36, 18), "teal").save(path)
    original = path.read_bytes()
    source = dict(path=str(path), bytes=len(original), mtime=path.stat().st_mtime_ns)
    job = win.job([source], "jpg", {}, "成品", str(tmp_path))

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "internal diagnostic", str(path))

    with monkeypatch.context() as patch:
        patch.setattr(widgets, "run", full)
        assert win.enqueue([job])
        wait_for(app, lambda: win.tasks.worker is None)
    (record,) = win.tasks.rows
    assert record["state"] == "失败" and "空间不足" in record["note"]
    for text in (record["note"], win.notice_label.text(), win.tasks.detail.text()):
        assert "internal" not in text and tmp_path.name not in text
    win.goto(4)
    win.tasks.table.selectRow(0)
    win.tasks.retry()
    wait_for(app, lambda: win.tasks.worker is None)
    assert record["state"] == "已完成" and len(win.tasks.rows) == 1
    with Image.open(record["paths"][0]) as image:
        assert image.format == "JPEG" and image.size == (36, 18)
    assert path.read_bytes() == original
