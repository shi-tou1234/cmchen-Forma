"""Inputs shared by the source archive and the portable packages."""

import shutil


# Source ZIPs are also buildable without Git. Restrict directory depth as well
# as file types. A developer's logs, caches and working documents stay local.
SOURCE_LAYOUT = (
    ".gitignore", "LICENSE", "README.md", "main.py", "heif_tool.py",
    "requirements.txt", "requirements-dev.txt", "requirements-lock.txt",
    "forma/*.py", "tools/*.py", "tests/*.py",
    "assets/*.svg", "assets/tessdata/*.traineddata", "licenses/*.txt",
    "docs/*.md", "docs/images/*.png", "docs/archive/*/*.md", "docs/archive/*/*.txt",
)


def project_files(root):
    paths = []
    for pattern in SOURCE_LAYOUT:
        for path in root.glob(pattern):
            rel = path.relative_to(root)
            if pattern != ".gitignore" and any(part.startswith((".", "~")) for part in rel.parts):
                continue
            if not path.is_file() or path.resolve() != path:
                raise ValueError(f"Expected a regular project file: {rel}")
            paths.append(rel)
    return sorted(paths)


def copy_section(root, paths, name, destination):
    destination.mkdir(parents=True)
    for path in paths:
        if path.parts[0] == name:
            target = destination / path.relative_to(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / path, target)
