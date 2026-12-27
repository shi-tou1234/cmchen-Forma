"""Read data from a pinned distribution archive without installing or running it."""

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import win32com.client

ROOT = Path(__file__).resolve().parents[1]
src = ROOT / "build/office.msi"
with src.open("rb") as f:
    if (
        hashlib.file_digest(f, "sha256").hexdigest()
        != "ee44cbdb322e78eb730ccc4f6a3363443f71918b8ac7970dd3297a44da4588db"
    ):
        raise ValueError("LibreOffice 26.8.4 x64 SHA256 mismatch")
db = win32com.client.Dispatch("WindowsInstaller.Installer").OpenDatabase(str(src), 0)


def rows(table):
    v = db.OpenView("SELECT * FROM " + table)
    v.Execute(None)
    while (r := v.Fetch()) is not None:
        yield [r._oleobj_.Invoke(1, 0, 2, True, i + 1) for i in range(3)]


def long_name(name):
    return name.split(":")[0].split("|")[-1]


dirs = {key: (parent, long_name(name)) for key, parent, name in rows("Directory")}
components = {key: folder for key, _, folder in rows("Component")}
root = ROOT / "LibreOffice"
cab = ROOT / "build/cab"
subprocess.run([sys.argv[1], "x", "-aos", str(src), "-o" + str(cab)], check=True)
for key, component, name in rows("File"):
    parent = components[component]
    dest = Path(long_name(name))
    while parent in dirs and parent != "INSTALLLOCATION":
        parent, part = dirs[parent]
        dest = part / dest
    if parent != "INSTALLLOCATION":
        continue
    out = (root / dest).resolve()
    assert out.is_relative_to(root) and Path(key).name == key
    out.parent.mkdir(parents=True, exist_ok=True)
    if not out.exists():
        shutil.copyfile(cab / key, out)
print(root)
