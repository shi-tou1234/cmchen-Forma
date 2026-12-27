"""Build a Windows directory bundle. Use a new destination for every build."""

import subprocess
import sys
import tempfile
from io import BytesIO
from pathlib import Path

from PIL.ImageQt import fromqimage
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]


def icon_frames(source=None):
    """Rasterize the same vector mark used by the window at Windows icon sizes."""
    renderer = QSvgRenderer(str(source or ROOT / "assets/forma.svg"))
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


def build_icon(folder):
    frames = icon_frames(folder / "assets/forma.svg")
    data = BytesIO()
    frames[-1].save(data, format="ICO", sizes=[im.size for im in frames], append_images=frames[:-1])
    path = folder / "forma.ico"
    path.write_bytes(data.getvalue())
    return path


def build_version(folder):
    """Write the same version to the numeric and translated Windows file properties."""
    from PyInstaller.utils.win32 import versioninfo as vi

    from forma import __version__

    parts = tuple(map(int, __version__.split(".")))
    if len(parts) > 4 or any(not 0 <= part <= 65535 for part in parts):
        raise ValueError("Windows file versions allow up to four unsigned 16-bit numbers")
    numbers = parts + (0,) * (4 - len(parts))
    fields = [
        vi.StringStruct("ProductName", "Forma"),
        vi.StringStruct("FileDescription", "Forma 文件处理"),
        vi.StringStruct("OriginalFilename", "Forma.exe"),
        vi.StringStruct("ProductVersion", __version__),
        vi.StringStruct("FileVersion", __version__),
    ]
    language, codepage = 0x0804, 1200  # Simplified Chinese, Unicode
    table = vi.StringTable(f"{language:04x}{codepage:04x}", fields)
    translation = vi.VarStruct("Translation", [language, codepage])
    info = vi.VSVersionInfo(
        vi.FixedFileInfo(filevers=numbers, prodvers=numbers),
        [vi.StringFileInfo([table]), vi.VarFileInfo([translation])],
    )
    path = folder / "forma-version.txt"
    path.write_text(str(info), encoding="utf-8")
    return path


def build(dest):
    from tools.bundle_files import copy_section, project_files

    dest = Path(dest).resolve()
    if (dest / "Forma").exists():
        raise SystemExit("Output already exists. Choose a new folder.")
    # A fresh work path also prevents reuse of an old EXE after an icon change.
    base = ROOT / "build"
    base.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base, prefix="freeze-") as folder:
        work = Path(folder)
        copy_section(ROOT, project_files(ROOT), "assets", work / "assets")
        freeze(dest, work)


def freeze(dest, work):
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
        str(work / "work"),
        "--specpath",
        str(work),
        "--name",
        "Forma",
        "--icon",
        str(build_icon(work)),
        "--version-file",
        str(build_version(work)),
        "--add-data",
        str(work / "assets") + ":assets",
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
    sys.path.insert(0, str(ROOT))
    build(sys.argv[1] if len(sys.argv) > 1 else "dist")
