"""Bounded subprocess, progress, no-clobber publishing."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .core import HOME, MAX_NAME, MAX_OUTPUT, local, numbered_name, require, safe_name
from .errors import CANCELLED, TIMEOUT, FormaError

MAX_COPIES = 10_000
LEGACY_PATH_UNITS = 260
TOO_MANY_COPIES = "同名文件过多，请换一个名称"


def bind_process(proc):
    import win32api
    import win32con
    import win32job

    job = win32job.CreateJobObject(None, "")
    info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    info["BasicLimitInformation"]["LimitFlags"] |= (
        win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | win32job.JOB_OBJECT_LIMIT_JOB_MEMORY
    )
    info["JobMemoryLimit"] = 3 * 1024**3
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
    handle = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, proc.pid)
    win32job.AssignProcessToJobObject(job, handle)
    return job


def preflight_numbers(folder, files, cancel):
    """Check actual near-limit Windows destinations before publishing any file."""
    # Leave ordinary paths on the no-clobber rename fast path. Include enough
    # room for the largest automatic suffix, even when a conflict arises late.
    extra = len(f" ({MAX_COPIES})")

    def needs_check(name):
        if len(name) > MAX_NAME - extra and len(Path(name).suffix) >= MAX_NAME - extra:
            return True  # The extension alone may leave no room for a numbered stem.
        return os.name == "nt" and len(str(folder / name).encode("utf-16-le")) >= 2 * (LEGACY_PATH_UNITS - extra)

    if not any(needs_check(name) for _, name in files):
        return [1] * len(files)
    numbers = []
    taken = set()
    counters = {}
    for _, name in files:
        key = name.casefold()
        for n in range(counters.get(key, 1), MAX_COPIES + 1):
            if cancel.is_set():
                raise InterruptedError(CANCELLED)
            filename = name if n == 1 else numbered_name(name, n)
            folded = filename.casefold()
            if folded in taken:
                continue
            dest = folder / filename
            try:
                dest.lstat()
            except OSError as exc:
                # The parent already exists. Distinguish a missing file from
                # an inaccessible path; some hosts allow long paths normally.
                if (
                    os.name == "nt"
                    and exc.winerror in (3, 206)
                    and len(str(dest).encode("utf-16-le")) >= 2 * LEGACY_PATH_UNITS
                ):
                    raise FormaError("输出路径过长，请缩短文件名或选择较短的保存目录。") from exc
                if not isinstance(exc, FileNotFoundError):
                    raise
                taken.add(folded)
                counters[key] = n + 1
                numbers.append(n)
                break
        else:
            raise FormaError(TOO_MANY_COPIES)
    return numbers


def publish(work, files, folder, cancel):
    folder = local(folder)
    folder.mkdir(parents=True, exist_ok=True)
    files = [(src, safe_name(name)) for src, name in files]
    numbers = preflight_numbers(folder, files, cancel)
    results = []
    resolved_work = work.resolve()
    with tempfile.TemporaryDirectory(prefix=".forma-", dir=folder) as cache:
        for i, (src, _) in enumerate(files):
            require((work / src).resolve().parent == resolved_work, "任务输出路径异常")
            if cancel.is_set():
                raise InterruptedError(CANCELLED)
            shutil.copyfile(work / src, Path(cache) / str(i))
        if cancel.is_set():
            raise InterruptedError(CANCELLED)
        for i, (_, name) in enumerate(files):
            tmp = Path(cache) / str(i)
            for n in range(numbers[i], MAX_COPIES + 1):
                dest = folder / (name if n == 1 else numbered_name(name, n))
                try:
                    if os.name == "nt":
                        tmp.rename(dest)
                    else:
                        os.link(tmp, dest)
                except FileExistsError:
                    continue
                results.append(str(dest))
                break
            else:
                raise FormaError(TOO_MANY_COPIES)
    return results


def run(job, callback=lambda n: None, cancel=None, timeout=300):
    """Start the same executable in worker mode. Secrets only travel through stdin."""
    cancel = cancel or threading.Event()
    if job["target"] == "forma" and "_planes" in job:
        from .project import prepare_snapshot

        try:
            prepare_snapshot(job, cancel)
        except InterruptedError:
            raise
        except (OSError, MemoryError) as error:
            raise FormaError("未能准备图层工程，请检查本机可用空间后重试。") from error
    job = dict(job, paths=[str(local(p)) for p in job["paths"]])
    with tempfile.TemporaryDirectory(prefix="forma-", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        args = [sys.executable]
        if not getattr(sys, "frozen", False):
            args.append(str(HOME / "main.py"))
        args.append("--worker")
        env = {
            **os.environ,
            "TEMP": tmp,
            "TMP": tmp,
            "TMPDIR": tmp,
            "OMP_NUM_THREADS": "3",
            "OPENBLAS_NUM_THREADS": "1",
        }
        proc = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=tmp,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=os.name != "nt",
        )
        group = None
        start = time.monotonic()
        try:
            if os.name == "nt":
                group = bind_process(proc)
            proc.stdin.write(json.dumps(job, ensure_ascii=False).encode() + b"\n")
            proc.stdin.close()
            last = -1
            next_check = start + 2
            while proc.poll() is None:
                if cancel.wait(0.075):
                    raise InterruptedError(CANCELLED)
                now = time.monotonic()
                if now - start > timeout:
                    raise TimeoutError(TIMEOUT)
                if now > next_check:
                    next_check = now + 2
                    try:
                        total = sum(p.stat().st_size for p in work.rglob("*") if p.is_file())
                    except OSError:
                        total = 0
                    require(total <= MAX_OUTPUT + 600 * 1024**2, "临时空间超限")
                try:
                    n = int((work / "progress").read_text())
                except (OSError, ValueError):
                    continue
                if n != last:
                    callback(n)
                    last = n
        finally:
            if group is not None:
                group.Close()
            if proc.poll() is None:
                if os.name != "nt":
                    import signal

                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            proc.wait()
        if cancel.is_set():
            raise InterruptedError(CANCELLED)
        require((work / "result.json").exists(), "处理进程异常退出，请检查文件或内存限制")
        result = json.loads((work / "result.json").read_text(encoding="utf-8"))
        if "error" in result:
            raise FormaError(result["error"])
        if job["target"] == "probe":
            result["previews"] = {p.stem: p.read_bytes() for p in work.glob("*.png")}
            if result["items"] and "project" in result["items"][0]:
                from .project import read_planes

                result["layers"] = read_planes(work / "layers.rgba", result["items"][0]["project"], cancel)
        else:
            callback(99)
            result["paths"] = publish(work, result.pop("files"), job["folder"], cancel)
        return result
