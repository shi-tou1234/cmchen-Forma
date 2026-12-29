"""Build the per-user Windows installer for an assembled full bundle.

Requires NSIS 3 (makensis) with the MUI2 and x64 includes. The compiler is
looked up from --makensis, the MAKENSIS environment variable or PATH.
"""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Forma"


def nsis_escape(text):
    return str(text).replace("$", "$$").replace('"', '$\\"')


def nsis_path(path):
    return nsis_escape(str(path).replace("/", "\\"))


def nsis_rel(rel):
    return nsis_escape(rel.as_posix().replace("/", "\\"))


def find_makensis(explicit=None):
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("MAKENSIS")
    if env:
        candidates.append(Path(env))
    found = shutil.which("makensis")
    if found:
        candidates.append(Path(found))
    for path in candidates:
        if path.is_file():
            return str(path)
    raise SystemExit("makensis not found. Install NSIS 3 and pass --makensis or set MAKENSIS.")


def install_files(folder):
    bundle = folder / "Forma"
    files = sorted(p.relative_to(bundle) for p in bundle.rglob("*") if p.is_file())
    dirs = sorted(
        (p.relative_to(bundle) for p in bundle.rglob("*") if p.is_dir()),
        key=lambda p: (-len(p.parts), p.as_posix()),
    )
    return files, dirs


def nsis_script(folder, version, output, icon):
    folder = Path(folder)
    files, dirs = install_files(folder)
    bundle = folder / "Forma"
    parts = tuple(map(int, version.split(".")))
    if len(parts) > 4 or any(not 0 <= part <= 65535 for part in parts):
        raise ValueError("Windows installer versions allow up to four unsigned 16-bit numbers")
    numbers = ".".join(str(part) for part in parts + (0,) * (4 - len(parts)))
    size_kb = sum(p.stat().st_size for p in bundle.rglob("*") if p.is_file()) // 1024

    lines = [
        "Unicode true",
        "RequestExecutionLevel user",
        '!include "MUI2.nsh"',
        '!include "x64.nsh"',
        f'Name "Forma {version}"',
        f'OutFile "{nsis_path(Path(output).resolve())}"',
        r'InstallDir "$LOCALAPPDATA\Programs\Forma"',
        "SetCompressor zlib",
        "SetCompress auto",
        "SetDatablockOptimize on",
        'BrandingText "Forma  ·  文件处理"',
        f'VIProductVersion "{numbers}"',
        'VIAddVersionKey /LANG=2052 "FileDescription" "Forma 文件处理安装程序"',
        'VIAddVersionKey /LANG=2052 "ProductName" "Forma"',
        f'VIAddVersionKey /LANG=2052 "ProductVersion" "{version}"',
        f'VIAddVersionKey /LANG=2052 "FileVersion" "{version}"',
        'VIAddVersionKey /LANG=2052 "LegalCopyright" "Forma contributors"',
        f'!define KEY "{KEY}"',
        f'!define MUI_ICON "{nsis_path(Path(icon).resolve())}"',
        f'!define MUI_UNICON "{nsis_path(Path(icon).resolve())}"',
        f'!define MUI_WELCOMEPAGE_TITLE "安装 Forma {version}"',
        (
            '!define MUI_WELCOMEPAGE_TEXT "本地处理图片、PDF 和办公文档。完整版包含 LibreOffice、'
            'HEIF 组件及中英文文字识别数据。$\\r$\\n$\\r$\\n安装位置$\\r$\\n$INSTDIR$\\r$\\n$\\r$\\n'
            '仅为当前用户安装，并创建桌面及开始菜单快捷方式。"'
        ),
        "!insertmacro MUI_PAGE_WELCOME",
        "!insertmacro MUI_PAGE_INSTFILES",
        '!define MUI_FINISHPAGE_RUN "$INSTDIR\\Forma.exe"',
        "!insertmacro MUI_PAGE_FINISH",
        "!insertmacro MUI_UNPAGE_CONFIRM",
        "!insertmacro MUI_UNPAGE_INSTFILES",
        '!insertmacro MUI_LANGUAGE "SimpChinese"',
        "Function .onInit",
        " SetShellVarContext current",
        " SetRegView 64",
        r' StrCpy $INSTDIR "$LOCALAPPDATA\Programs\Forma"',
        " ${IfNot} ${RunningX64}",
        '   MessageBox MB_OK|MB_ICONSTOP "此版本需要 64 位 Windows。" /SD IDOK',
        "   Abort",
        " ${EndIf}",
        r' IfFileExists "$INSTDIR\*.*" occupied',
        r' IfFileExists "$DESKTOP\Forma.lnk" occupied',
        r' IfFileExists "$SMPROGRAMS\Forma.lnk" occupied',
        ' ReadRegStr $0 HKCU "${KEY}" "UninstallString"',
        ' StrCmp $0 "" ready',
        " occupied:",
        (
            '   MessageBox MB_OK|MB_ICONSTOP "检测到已有 Forma 或同名快捷方式。请先退出并卸载旧版本，'
            '或移走同名目录和快捷方式。已有文件将保留。" /SD IDOK'
        ),
        "   Abort",
        " ready:",
        "FunctionEnd",
        "Section",
        r' SetOutPath "$INSTDIR"',
        " SetOverwrite off",
        f' File /r "{nsis_path(bundle)}\\*.*"',
        r' WriteUninstaller "$INSTDIR\Uninstall.exe"',
        r' CreateShortCut "$SMPROGRAMS\Forma.lnk" "$INSTDIR\Forma.exe" "" "$INSTDIR\Forma.exe" 0',
        r' CreateShortCut "$DESKTOP\Forma.lnk" "$INSTDIR\Forma.exe" "" "$INSTDIR\Forma.exe" 0',
        ' WriteRegStr HKCU "${KEY}" "DisplayName" "Forma"',
        f' WriteRegStr HKCU "${{KEY}}" "DisplayVersion" "{version}"',
        ' WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\\Forma.exe,0"',
        ' WriteRegStr HKCU "${KEY}" "InstallLocation" "$INSTDIR"',
        ' WriteRegStr HKCU "${KEY}" "UninstallString" \'"$INSTDIR\\Uninstall.exe"\'',
        ' WriteRegStr HKCU "${KEY}" "QuietUninstallString" \'"$INSTDIR\\Uninstall.exe" /S\'',
        f' WriteRegDWORD HKCU "${{KEY}}" "EstimatedSize" {size_kb}',
        ' WriteRegDWORD HKCU "${KEY}" "NoModify" 1',
        ' WriteRegDWORD HKCU "${KEY}" "NoRepair" 1',
        "SectionEnd",
        'Section "Uninstall"',
        " SetShellVarContext current",
        " SetRegView 64",
        ' ReadRegStr $0 HKCU "${KEY}" "InstallLocation"',
        " StrCmp $INSTDIR $0 +2",
        " Abort",
    ]
    for rel in files:
        lines.append(f' Delete "$INSTDIR\\{nsis_rel(rel)}"')
    for rel in dirs:
        lines.append(f' RMDir "$INSTDIR\\{nsis_rel(rel)}"')
    lines += [
        r' Delete "$DESKTOP\Forma.lnk"',
        r' Delete "$SMPROGRAMS\Forma.lnk"',
        r' Delete "$INSTDIR\Uninstall.exe"',
        ' DeleteRegKey HKCU "${KEY}"',
        r' RMDir "$INSTDIR"',
        "SectionEnd",
        "",
    ]
    return "\n".join(lines)


def update_checksums(folder, name, digest):
    path = Path(folder) / "SHA256SUMS.txt"
    lines = []
    if path.is_file():
        lines = [line for line in path.read_text("utf-8").splitlines() if line.strip()]
    lines = [line for line in lines if not line.rsplit("  ", 1)[-1].startswith("Forma-Setup-")]
    lines.append(f"{digest}  {name}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build(folder, makensis=None):
    from forma import __version__
    from tools import assemble, build_app

    folder = Path(folder).resolve()
    bundle = folder / "Forma"
    assemble.check_layout(bundle, "full")
    assemble.check_version(bundle / "Forma.exe")
    name = f"Forma-Setup-{__version__}-x64.exe"
    output = folder / name
    if output.exists():
        raise SystemExit(f"Refusing to overwrite {output}")
    compiler = find_makensis(makensis)
    with tempfile.TemporaryDirectory(prefix="forma-setup-") as temp:
        work = Path(temp)
        (work / "assets").mkdir()
        shutil.copyfile(ROOT / "assets/forma.svg", work / "assets/forma.svg")
        icon = build_app.build_icon(work)
        script = work / "setup.nsi"
        script.write_text(nsis_script(folder, __version__, output, icon), encoding="utf-8-sig")
        subprocess.run([compiler, str(script)], cwd=work, check=True)
    if not output.is_file() or not output.stat().st_size:
        raise SystemExit("Installer was not created")
    with output.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    update_checksums(folder, name, digest)
    print(output, output.stat().st_size, digest, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--makensis")
    args = parser.parse_args()
    build(args.folder, args.makensis)


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main()
