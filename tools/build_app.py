"""Build a Windows directory bundle. Use a new destination for every build."""

import hashlib
import subprocess
import sys
from io import BytesIO
from pathlib import Path

from PIL.ImageQt import fromqimage
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]


def icon_frames():
    """Rasterize the same vector mark used by the window at Windows icon sizes."""
    renderer = QSvgRenderer(str(ROOT / "assets/forma.svg"))
    if not renderer.isValid():
        raise ValueError("Invalid Forma SVG")
    frames = []
    for size in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256):
        image = QImage(size, size, QImage.Format_ARGB32)
        image.fill(0)
        with QPainter(image) as painter:
            renderer.render(painter)
        frames.append(fromqimage(image))
    return frames


def build_icon():
    frames = icon_frames()
    data = BytesIO()
    frames[-1].save(data, format="ICO", sizes=[im.size for im in frames], append_images=frames[:-1])
    # PyInstaller compares icon paths, so a fixed filename can reuse an EXE with the old icon.
    digest = hashlib.sha256(data.getvalue()).hexdigest()[:16]
    path = ROOT / "build" / f"forma-{digest}.ico"
    path.write_bytes(data.getvalue())
    return path


def build(dest):
    dest = Path(dest).resolve()
    if (dest / "Forma").exists():
        raise SystemExit("Output already exists. Choose a new folder.")
    (ROOT / "build").mkdir(exist_ok=True)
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
        str(build_icon()),
        "--add-data",
        str(ROOT / "assets") + ":assets",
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
        "--hidden-import",
        "win32timezone",
        "--exclude-module",
        "tkinter",
        "--exclude-module",
        "pytest",
        "--collect-data",
        "pptx",
        str(ROOT / "main.py"),
    ]
    subprocess.run(cmd, cwd=ROOT, check=True)


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else "dist")
