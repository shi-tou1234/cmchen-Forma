"""The worker-only bundle check must never start the desktop application."""

import sys
from zipfile import ZipFile
from unittest.mock import Mock

import pytest


def test_source_and_portable_readmes_share_the_package_version(tmp_path, monkeypatch):
    from forma import __version__
    from tools import assemble

    # A source checkout links to the package. Portable readers need the value offline.
    readme = (assemble.ROOT / "README.md").read_bytes()
    link = "[查看当前版本](forma/__init__.py)"
    assert readme.decode("utf-8").count(link) == 1
    (tmp_path / "README.md").write_bytes(readme)
    (tmp_path / "docs").mkdir()
    (tmp_path / "LICENSE").write_bytes(b"license")
    folder = tmp_path / "dist"
    out = folder / "Forma"
    out.mkdir(parents=True)
    (out / "Forma.exe").write_bytes(b"sample")
    monkeypatch.setattr(assemble, "ROOT", tmp_path)
    monkeypatch.setattr(assemble, "check_layout", Mock())
    verify = Mock()
    monkeypatch.setattr(assemble, "check_version", verify)
    assemble.package(folder)
    verify.assert_called_once_with(out / "Forma.exe")
    expected = readme.replace(link.encode(), f"当前版本 **{__version__}**".encode())
    source, *portable = assemble.PACKAGES
    with ZipFile(folder / source) as archive:
        assert archive.read("Forma-src/README.md") == readme
    for name in portable:
        with ZipFile(folder / name) as archive:
            assert archive.read("Forma/README.md") == expected
    assert (tmp_path / "README.md").read_bytes() == readme


@pytest.mark.skipif(sys.platform != "win32", reason="Windows package")
@pytest.mark.parametrize("workers_only", [True, False])
def test_bundle_check_keeps_layout_icon_and_workers(tmp_path, monkeypatch, capsys, workers_only):
    import check_bundle

    exe = tmp_path / "Forma.exe"
    exe.touch()
    calls = Mock()
    for name in ("check_layout", "check_icon", "check_version", "desktop", "check"):
        monkeypatch.setattr(check_bundle, name, getattr(calls, name))
    before = sys.executable
    options = ["--workers-only"] if workers_only else []
    check_bundle.main([str(exe), "--variant", "no-office", *options])
    calls.check_layout.assert_called_once_with(tmp_path, "no-office")
    calls.check_icon.assert_called_once_with(exe)
    calls.check_version.assert_called_once_with(exe)
    calls.check.assert_called_once()
    assert calls.check.call_args.args[0] == exe and sys.executable == before
    output = capsys.readouterr().out
    if workers_only:
        calls.desktop.assert_not_called()
        assert "WORKERS OK" in output and "BUNDLE OK" not in output
    else:
        calls.desktop.assert_called_once_with(exe)
        assert "BUNDLE OK" in output


@pytest.mark.skipif(sys.platform != "win32", reason="Windows package")
def test_build_version_is_a_portable_exe_resource(tmp_path):
    from PyInstaller.utils.win32.versioninfo import load_version_info_from_text_file

    from forma import __version__
    from tools.build_app import build_version

    path = build_version(tmp_path)
    info = load_version_info_from_text_file(path)
    major, minor, patch, build = (list(map(int, __version__.split("."))) + [0, 0, 0])[:4]
    assert info.ffi.fileVersionMS == info.ffi.productVersionMS == (major << 16) + minor
    assert info.ffi.fileVersionLS == info.ffi.productVersionLS == (patch << 16) + build
    fields = {item.name: item.val for item in info.kids[0].kids[0].kids}
    assert fields["FileVersion"] == fields["ProductVersion"] == __version__
    assert fields["OriginalFilename"] == "Forma.exe" and fields["ProductName"] == "Forma"
    assert info.toRaw()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows package")
@pytest.mark.parametrize("stale", [False, True])
def test_missing_or_stale_exe_metadata_blocks_packaging(tmp_path, monkeypatch, stale):
    import check_bundle

    monkeypatch.chdir(tmp_path)
    exe = tmp_path / "相对路径" / "Forma.exe"

    def details(path, key):
        assert path == str(exe)
        if key.endswith("Translation"):
            return ((2052, 1200),) if stale else ()
        return "Forma" if key.endswith("ProductName") else "old"

    monkeypatch.setattr(check_bundle.win32api, "GetFileVersionInfo", details)
    with pytest.raises(SystemExit, match="version"):
        check_bundle.check_version(exe.relative_to(tmp_path))
