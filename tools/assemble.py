"""Package optional engines, license notices, sources and checksums."""

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import zipfile
from importlib.metadata import distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEIF = "HEIF/HEIF.exe"
OFFICE = "LibreOffice/program/soffice.exe"
PACKAGES = ("Forma-source.zip", "Forma-Windows-x64.zip", "Forma-no-Office-x64.zip")


def require_files(folder, names):
    missing = [name for name in names if not (folder / name).is_file() or not (folder / name).stat().st_size]
    if missing:
        raise SystemExit(f"Missing or empty files in {folder}: {', '.join(missing)}")


def check_layout(out, variant):
    required = [
        "Forma.exe",
        "_internal/assets/forma.svg",
        "_internal/assets/tessdata/chi_sim.traineddata",
        "_internal/assets/tessdata/eng.traineddata",
        HEIF,
        "licenses/packages.json",
    ]
    if variant == "full":
        required.extend([OFFICE, "LibreOffice/program/soffice.bin"])
    elif variant == "no-office":
        if (out / "LibreOffice").exists():
            raise SystemExit("Unexpected LibreOffice directory in no-Office package")
    else:
        raise ValueError(variant)
    require_files(out, required)


def office_files(src, dst):
    # Exclude optional bundled dictionaries, UI galleries and unused language packs.
    for p in src.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(src)
        name = rel.as_posix()
        if name.startswith(("share/extensions/", "share/gallery/", "help/")):
            continue
        if name.startswith("program/resource/") and rel.parts[2] not in ("zh_CN", "zh_TW", "en_US"):
            continue
        if name.startswith("share/registry/res/") and not name.endswith(
            ("zh-CN.xcd", "zh-TW.xcd", "en-US.xcd")
        ):
            continue
        if name.startswith("share/config/images_") and "colibre" not in name:
            continue
        out = dst / rel
        out.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(p, out)
    require_files(dst, ["program/soffice.exe", "program/soffice.bin"])


def notices(out):
    licenses = out / "licenses"
    shutil.copytree(ROOT / "licenses", licenses)
    inventory = []
    for d in distributions():
        name = d.name
        if name == "pip":
            continue
        inv = {
            "name": name,
            "version": d.version,
            "url": f"https://pypi.org/project/{name}/{d.version}/",
            "notices": [],
        }
        for f in d.files or []:
            if not any(k in f.name.lower() for k in ("license", "copyright", "copying", "notice")):
                continue
            if not f.parts[0].endswith(".dist-info"):
                continue
            rel = Path(name, *f.parts[1:])
            dest = licenses / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(d.locate_file(f), dest)
            inv["notices"].append(rel.as_posix())
        inventory.append(inv)
    (licenses / "packages.json").write_text(json.dumps(inventory, indent=2), encoding="utf-8")
    base = Path(sys.base_prefix) / "LICENSE.txt"
    if base.exists():
        shutil.copyfile(base, licenses / "Python.txt")


def archive(path, files):
    with zipfile.ZipFile(path, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p, rel in files:
            z.write(p, rel)
    with zipfile.ZipFile(path) as z:
        if z.testzip() is not None:
            raise ValueError("Archive CRC failed")
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    print(path, path.stat().st_size, digest, flush=True)
    return digest + "  " + path.name


def source_files():
    for d in ("forma", "assets", "tests", "tools", "docs", "licenses"):
        for p in (ROOT / d).rglob("*"):
            rel = p.relative_to(ROOT)
            if p.is_file() and "__pycache__" not in rel.parts:
                yield p, "Forma-src/" + rel.as_posix()
    for pat in ("*.py", "requirements*.txt", "README.md", "LICENSE", ".gitignore"):
        for p in ROOT.glob(pat):
            yield p, "Forma-src/" + p.name


def check_version(exe):
    """Read the Windows resource without starting the program."""
    import win32api

    from forma import __version__

    expected = {"ProductName": "Forma", "ProductVersion": __version__, "FileVersion": __version__}
    path = str(exe)
    try:
        translations = win32api.GetFileVersionInfo(path, r"\VarFileInfo\Translation")
        if not translations:
            raise SystemExit("Missing EXE version translation table. Rebuild Forma.")
        for language, page in translations:
            key = rf"\StringFileInfo\{language:04x}{page:04x}"
            for name, value in expected.items():
                if win32api.GetFileVersionInfo(path, key + "\\" + name) != value:
                    raise SystemExit(f"EXE version mismatch for {name}. Rebuild Forma {__version__}.")
    except win32api.error as error:
        raise SystemExit("Unable to read EXE version. Rebuild Forma.") from error
    print("Version OK", __version__, flush=True)


def package(folder):
    from forma import __version__

    out = folder / "Forma"
    check_layout(out, "full")
    check_version(out / "Forma.exe")
    destinations = [folder / name for name in (*PACKAGES, "SHA256SUMS.txt")]
    extras = ("docs", "README.md", "LICENSE")
    for path in [*destinations, *(out / name for name in extras)]:
        if path.exists():
            raise SystemExit(f"Refusing to overwrite {path}")

    # Keep incomplete archives out of the release directory until every CRC passes.
    with tempfile.TemporaryDirectory(dir=folder, prefix=".pack-") as temp:
        stage = Path(temp)
        docs = stage / "Forma"
        shutil.copytree(ROOT / "docs", docs / "docs")
        shutil.copyfile(ROOT / "LICENSE", docs / "LICENSE")
        # The portable ZIPs do not include Python source. Keep the source README untouched.
        link = "[查看当前版本](forma/__init__.py)".encode()
        readme = (ROOT / "README.md").read_bytes()
        if readme.count(link) != 1:
            raise ValueError("README.md must link to the Forma version exactly once")
        (docs / "README.md").write_bytes(readme.replace(link, f"当前版本 **{__version__}**".encode()))

        def files(office):
            yield out / "Forma.exe", "Forma/Forma.exe"
            for name in ("_internal", "HEIF", "licenses", "LibreOffice"):
                if name == "LibreOffice" and not office:
                    continue
                for p in (out / name).rglob("*"):
                    if p.is_file():
                        yield p, p.relative_to(folder)
            for p in docs.rglob("*"):
                if p.is_file():
                    yield p, p.relative_to(stage)

        hashes = [
            archive(stage / name, entries)
            for name, entries in zip(PACKAGES, (source_files(), files(True), files(False)), strict=True)
        ]
        (stage / "SHA256SUMS.txt").write_text("\n".join(hashes) + "\n", encoding="utf-8")
        for name in extras:
            (docs / name).rename(out / name)
        for dest in destinations:
            (stage / dest.name).rename(dest)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["engines", "lite", "archive", "all"])
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    out = args.folder / "Forma"
    if not (out / "Forma.exe").is_file():
        raise SystemExit("Build Forma first")
    if args.task in ("engines", "lite", "all"):
        lite = args.task == "lite"
        require_files(ROOT, ["build/addons/" + HEIF])
        if not lite:
            require_files(ROOT, [OFFICE, "LibreOffice/program/soffice.bin"])
        shutil.copytree(ROOT / "build/addons/HEIF", out / "HEIF")
        if not lite:
            office_files(ROOT / "LibreOffice", out / "LibreOffice")
        notices(out)
        check_layout(out, "no-office" if lite else "full")
    if args.task in ("archive", "all"):
        package(args.folder)


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main()
