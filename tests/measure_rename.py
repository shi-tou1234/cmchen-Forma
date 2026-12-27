"""Compare a previous one-worker-per-file build with a grouped build."""

import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from forma.jobs import run


def measure(exe, grouped):
    with tempfile.TemporaryDirectory(prefix="Forma-性能 ") as tmp:
        root = Path(tmp)
        files = []
        for i in range(24):
            src = root / f"原图{i}.png"
            Image.new("RGB", (400, 240), (10 + i, 50, 60)).save(src)
            files.append((src, f"照片-{i + 1:03}"))
        groups = [files] if grouped else [[item] for item in files]
        times = []
        with (
            patch.object(sys, "executable", str(exe.resolve())),
            patch.object(sys, "frozen", True, create=True),
        ):
            for iteration in range(3):
                folder = root / str(iteration)
                start = time.perf_counter()
                for group in groups:
                    names = [name for _, name in group]
                    run(
                        dict(
                            target="rename",
                            paths=[str(src) for src, _ in group],
                            mtimes=[src.stat().st_mtime_ns for src, _ in group],
                            name=names[0],
                            folder=str(folder),
                            options={"names": names} if grouped else {},
                        )
                    )
                times.append(time.perf_counter() - start)
                assert all((folder / f"{name}.png").read_bytes() == src.read_bytes() for src, name in files)
        print(exe, [round(t, 3) for t in times], "median", round(statistics.median(times), 3), flush=True)


if __name__ == "__main__":
    previous, current = map(Path, sys.argv[1:])
    measure(previous, False)
    measure(current, True)
