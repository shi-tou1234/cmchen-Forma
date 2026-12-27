"""The worker-only bundle check must never start the desktop application."""

import sys
from unittest.mock import Mock

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows package")
@pytest.mark.parametrize("workers_only", [True, False])
def test_bundle_check_keeps_layout_icon_and_workers(tmp_path, monkeypatch, capsys, workers_only):
    import check_bundle

    exe = tmp_path / "Forma.exe"
    exe.touch()
    calls = Mock()
    for name in ("check_layout", "check_icon", "desktop", "check"):
        monkeypatch.setattr(check_bundle, name, getattr(calls, name))
    before = sys.executable
    options = ["--workers-only"] if workers_only else []
    check_bundle.main([str(exe), "--variant", "no-office", *options])
    calls.check_layout.assert_called_once_with(tmp_path, "no-office")
    calls.check_icon.assert_called_once_with(exe)
    calls.check.assert_called_once()
    assert calls.check.call_args.args[0] == exe and sys.executable == before
    output = capsys.readouterr().out
    if workers_only:
        calls.desktop.assert_not_called()
        assert "WORKERS OK" in output and "BUNDLE OK" not in output
    else:
        calls.desktop.assert_called_once_with(exe)
        assert "BUNDLE OK" in output
