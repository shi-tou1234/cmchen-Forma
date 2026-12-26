"""Package optional engines, license notices, sources and checksums."""

import argparse
import hashlib
import json
import shutil
import sys
import zipfile
from importlib.metadata import distributions
from pathlib import Path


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
    assert (dst / "program/soffice.exe").exists()


def notices(out):
    licenses = out / "licenses"
    shutil.copytree("licenses", licenses)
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
    for d in ("forma", "assets", "tests", "docs", "licenses"):
        for p in Path(d).rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts:
                yield p, "Forma-src/" + p.as_posix()
    for pat in ("*.py", "requirements*.txt", "README.md", ".gitignore"):
        for p in Path(".").glob(pat):
            yield p, "Forma-src/" + p.name


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["engines", "archive", "all"])
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    out = args.folder / "Forma"
    if not (out / "Forma.exe").is_file():
        raise SystemExit("Build Forma first")
    if args.task in ("engines", "all"):
        shutil.copytree("build/addons/HEIF", out / "HEIF")
        office_files(Path("LibreOffice"), out / "LibreOffice")
        notices(out)
    if args.task in ("archive", "all"):
        shutil.copytree("docs", out / "docs")
        shutil.copyfile("README.md", out / "README.md")
        hashes = [archive(args.folder / "Forma-source.zip", source_files())]

        def files(office):
            for p in out.rglob("*"):
                if p.is_file() and (office or "LibreOffice" not in p.parts):
                    yield p, p.relative_to(out.parent)

        hashes.append(archive(args.folder / "Forma-Windows-x64.zip", files(True)))
        hashes.append(archive(args.folder / "Forma-no-Office-x64.zip", files(False)))
        (args.folder / "SHA256SUMS.txt").write_text("\n".join(hashes) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
