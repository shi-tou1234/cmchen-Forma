"""Build a Windows directory bundle. Use a new destination for every build."""

import subprocess
import sys
from pathlib import Path

from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


def build(dest):
    dest = Path(dest).resolve()
    if (dest / "Forma").exists():
        raise SystemExit("Output already exists. Choose a new folder.")
    Path("build").mkdir(exist_ok=True)
    renderer = QSvgRenderer("assets/forma.svg")
    im = QImage(256, 256, QImage.Format_ARGB32)
    im.fill(0)
    painter = QPainter(im)
    renderer.render(painter)
    painter.end()
    assert im.save("build/forma.ico")
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onedir",
        "--windowed",
        "--noupx",
        "--distpath",
        str(dest),
        "--workpath",
        "build/freeze",
        "--specpath",
        "build",
        "--name",
        "Forma",
        "--icon",
        str(Path("build/forma.ico").resolve()),
        "--add-data",
        str(Path("assets").resolve()) + ":assets",
        "--collect-data",
        "docx",
        "--collect-data",
        "psd_tools",
        "--collect-binaries",
        "rawpy",
        "--exclude-module",
        "pillow_heif",
        "--hidden-import",
        "markdown.extensions.tables",
        "--hidden-import",
        "markdown.extensions.fenced_code",
        "--hidden-import",
        "markdown.extensions.codehilite",
        "--hidden-import",
        "pymupdf",
        "--exclude-module",
        "tkinter",
        "--exclude-module",
        "pytest",
        "--exclude-module",
        "openpyxl",
        "--exclude-module",
        "pptx",
        str(Path("main.py").resolve()),
    ]
    subprocess.run(cmd, check=True)


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else "dist")
