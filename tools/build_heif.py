import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

if __name__ == "__main__":
    dest = Path(sys.argv[1]).resolve()
    if (dest / "HEIF").exists():
        raise SystemExit("Choose a new destination")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--onedir",
            "--console",
            "--noupx",
            "--distpath",
            str(dest),
            "--workpath",
            "build/heif",
            "--specpath",
            "build",
            "--name",
            "HEIF",
            "--collect-binaries",
            "pillow_heif",
            "--exclude-module",
            "numpy",
            "--exclude-module",
            "PySide6",
            "--exclude-module",
            "tkinter",
            "--exclude-module",
            "pymupdf",
            "--exclude-module",
            "pytest",
            str(ROOT / "heif_tool.py"),
        ],
        cwd=ROOT,
        check=True,
    )
