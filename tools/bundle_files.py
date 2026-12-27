"""Inputs shared by the source archive and the portable packages."""

import shutil
import subprocess
from pathlib import Path


# Source ZIPs are also buildable without Git. Restrict directory depth as well
# as file types. A developer's logs, caches and working documents stay local.
SOURCE_LAYOUT = (
    ".gitignore", "LICENSE", "README.md", "main.py", "heif_tool.py",
    "requirements.txt", "requirements-dev.txt", "requirements-lock.txt",
    "forma/*.py", "tools/*.py", "tests/*.py",
    "assets/*.svg", "assets/tessdata/*.traineddata", "licenses/*.txt",
    "docs/*.md", "docs/images/*.png", "docs/archive/*/*.md", "docs/archive/*/*.txt",
)


def checkout_files(root):
    # Use committed names and current source bytes, including in a linked worktree.
    # If Git is missing or HEAD cannot be read, do not guess what is public.
    try:
        listing = subprocess.check_output(
            ["git", "ls-tree", "-r", "--name-only", "-z", "HEAD"],
            cwd=root, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).decode("utf-8")
    except (OSError, subprocess.CalledProcessError, UnicodeError) as error:
        raise SystemExit("Cannot list Git HEAD. Check the checkout and Git installation.") from error
    if not listing.endswith("\0"):
        raise SystemExit("Missing or incomplete Git file list.")
    return [Path(name) for name in listing[:-1].split("\0")]


def unpacked_files(root):
    for pattern in SOURCE_LAYOUT:
        for path in root.glob(pattern):
            rel = path.relative_to(root)
            if pattern != ".gitignore" and any(part.startswith((".", "~")) for part in rel.parts):
                continue
            yield rel


def project_files(root):
    paths = sorted(checkout_files(root) if (root / ".git").exists() else unpacked_files(root))
    if len(set(paths)) != len(paths):
        raise ValueError("Duplicate project file names.")
    for rel in paths:
        path = root / rel
        if rel.anchor or ".." in rel.parts or ":" in str(rel) or not path.is_file() or path.resolve() != path:
            raise ValueError(f"Expected a regular project file: {rel}")
    return paths


def copy_section(root, paths, name, destination):
    destination.mkdir(parents=True)
    for path in paths:
        if path.parts[0] == name:
            target = destination / path.relative_to(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / path, target)
