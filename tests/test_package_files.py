"""Only ship Forma's own inputs from a checkout or an unpacked source ZIP."""

from zipfile import ZipFile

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
