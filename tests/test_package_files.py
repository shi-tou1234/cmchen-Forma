"""Only ship Forma's own inputs from a checkout or an unpacked source ZIP."""

import subprocess
from zipfile import ZipFile

import pytest

from tools import assemble


def staging(tmp_path, monkeypatch):
    root = tmp_path / "项目"
    out = root / "dist" / "Forma"
    out.mkdir(parents=True)
    (out / "Forma.exe").write_bytes(b"test")
    (root / "README.md").write_bytes((assemble.ROOT / "README.md").read_bytes())
    (root / "LICENSE").write_bytes(b"project license")
    monkeypatch.setattr(assemble, "ROOT", root)
    monkeypatch.setattr(assemble, "check_layout", lambda *_: None)
    monkeypatch.setattr(assemble, "check_version", lambda *_: None)
    return root, out


def add_files(root, names, marker):
    for name in names:
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(marker)


def test_unpacked_project_omits_unrelated_files_from_all_three_archives(tmp_path, monkeypatch):
    root, out = staging(tmp_path, monkeypatch)
    expected = {
        "main.py", "heif_tool.py", "requirements-lock.txt", ".gitignore", "forma/__init__.py",
        "assets/forma.svg", "assets/tessdata/eng.traineddata", "tools/assemble.py", "tests/test_engine.py",
        "docs/使用说明.md", "docs/archive/1.0/回归日志.txt", "docs/images/report-wide.png", "licenses/GPL-3.0.txt",
    }
    private = {
        "local.py", "requirements-private.txt", "forma/.env", "assets/trace.log", "tests/临时.xlsx",
        "docs/报价草稿.docx", "docs/images/记录.tmp", "tools/reports/late.log", "licenses/订单.csv",
        "tests/__pycache__/unrelated.py", "docs/.notes/草稿.md", "docs/.env", "assets/.backup/old.svg",
    }
    add_files(root, expected, b"project")
    add_files(root, private, b"unrelated")
    assemble.package(out.parent)
    for name in assemble.PACKAGES:
        with ZipFile(out.parent / name) as bundle:
            assert bundle.testzip() is None
            assert all(bundle.read(path) != b"unrelated" for path in bundle.namelist())
            if name == "Forma-source.zip":
                assert set(bundle.namelist()) == {"Forma-src/" + path for path in expected | {"LICENSE", "README.md"}}
            else:
                assert bundle.read("Forma/docs/使用说明.md") == b"project"
    assert all((root / path).read_bytes() == b"unrelated" for path in private)
    assert not (out / "docs/报价草稿.docx").exists()
    assert not (out / "docs/images/记录.tmp").exists()


@pytest.mark.parametrize("worktree", [False, True])
def test_checkout_omits_same_extension_drafts_even_in_linked_worktrees(tmp_path, monkeypatch, worktree):
    root, out = staging(tmp_path, monkeypatch)
    if worktree:
        (root / ".git").write_text("gitdir: example")
    else:
        (root / ".git").mkdir()
    tracked = ["README.md", "LICENSE", "main.py", "docs/使用 说明.md", "docs/images/示例.png"]
    add_files(root, tracked[2:], b"published")
    drafts = ["tools/local.py", "docs/未发布.md", "docs/images/draft.png", "assets/test.svg"]
    add_files(root, drafts, b"draft")

    def listed(command, **kwargs):
        assert command[0] == "git" and "HEAD" in command and "-z" in command
        assert kwargs["cwd"] == root and kwargs["stdin"] == subprocess.DEVNULL
        return ("\0".join(tracked) + "\0").encode()

    monkeypatch.setattr(subprocess, "check_output", listed)
    assemble.package(out.parent)
    for name in assemble.PACKAGES:
        with ZipFile(out.parent / name) as bundle:
            assert all(bundle.read(path) != b"draft" for path in bundle.namelist())
            assert any(path.endswith("/docs/使用 说明.md") for path in bundle.namelist())
            if name == "Forma-source.zip":
                assert set(bundle.namelist()) == {"Forma-src/" + path for path in tracked}
    assert all((root / draft).read_bytes() == b"draft" for draft in drafts)


@pytest.mark.parametrize("result", [None, b"", b"README.md\0LICENSE\0missing.py\0", b"../outside\0"])
def test_broken_checkout_never_falls_back_to_copying_untracked_files(tmp_path, monkeypatch, result):
    root, out = staging(tmp_path, monkeypatch)
    (root / ".git").mkdir()
    add_files(root, ["docs/未发布.md"], b"private")
    (tmp_path / "outside").write_bytes(b"other")

    def broken(*args, **kwargs):
        if result is None:
            raise FileNotFoundError("git")
        return result

    monkeypatch.setattr(subprocess, "check_output", broken)
    with pytest.raises((ValueError, SystemExit), match="Git|project file"):
        assemble.package(out.parent)
    assert list(out.parent.iterdir()) == [out] and list(out.iterdir()) == [out / "Forma.exe"]
    assert (tmp_path / "outside").read_bytes() == b"other"
