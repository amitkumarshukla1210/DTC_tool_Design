"""Slow 3D work in its own process, so the pages answer meanwhile.

Root cause (owner's report 25 Dec 2026, "too much time to load", part page): OpenCascade, the mesher's preparation and the flow
solver hold Python's GIL for seconds at a time. The automatic re-run of out-of-date steps, the FEA and the flow simulation ran
inside the app, so a plain list from the database waited up to 14 s on a sample part (minutes on a large one). Output packs and
the Tool design tab already work this way (stage 77m); call() is the same for any function of the app.

DTC_PACK_PROCESS=0 (the tests; a PC that cannot start a second process) or DTC_NO_DISK_KEEP: worked out in the app as before."""

from __future__ import annotations

import importlib
import os
import shutil
import signal
import subprocess
import tempfile
import threading
from pathlib import Path

_AT_ONCE = threading.BoundedSemaphore(2)          # heavy processes side by side at most (memory of the PC)


def on() -> bool:
    return os.environ.get("DTC_PACK_PROCESS", "1").strip() != "0" and not os.environ.get("DTC_NO_DISK_KEEP")


def _step_back() -> None:
    """The pages go first when the processor is busy."""
    try:
        if os.name == "nt":
            import ctypes
            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = ctypes.c_void_p
            k.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            k.SetPriorityClass(k.GetCurrentProcess(), 0x4000)         # BELOW_NORMAL_PRIORITY_CLASS
        else:
            os.nice(5)
    except Exception:  # noqa: BLE001 - only a preference
        pass


def _children(pid: int) -> list[int]:
    """Every process started by pid, and by those (Linux)."""
    kids: dict[int, list[int]] = {}
    for p in Path("/proc").glob("[0-9]*/stat"):
        try:
            kids.setdefault(int(p.read_text().rsplit(")", 1)[1].split()[1]), []).append(int(p.parent.name))
        except (OSError, ValueError, IndexError):
            continue
    out, todo = [], [pid]
    while todo:
        new = kids.get(todo.pop(), [])
        out += new
        todo += new
    return out


def _end(proc) -> None:
    """End the process with the programs it started (the mesher, the solver), which would go on calculating without it."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=30,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        for pid in [proc.pid, *_children(proc.pid)]:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    proc.join(10)


def _end_with(parent) -> None:
    """The process that asked for this work was ended (a pack stopped, the app closed): end too, with the programs started here."""
    parent.join()
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(os.getpid()), "/T", "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for pid in _children(os.getpid()) if os.name != "nt" else ():
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    os._exit(1)


def _child(conn, module: str, func: str, args: tuple, wants_progress: bool, user: dict | None, tmp: str = "") -> None:
    _step_back()
    import multiprocessing
    if multiprocessing.parent_process() is not None:
        threading.Thread(target=_end_with, args=(multiprocessing.parent_process(),), daemon=True).start()
    if tmp:                                         # its working files: taken away by the app when it is stopped
        os.environ.update(TMPDIR=tmp, TEMP=tmp, TMP=tmp)
        tempfile.tempdir = tmp
    try:
        from . import auth
        auth.set_current(user)
        kw = {"progress": lambda pct, text: conn.send(("progress", pct, text))} if wants_progress else {}
        conn.send(("done", getattr(importlib.import_module(f".{module}", __package__), func)(*args, **kw)))
    except BaseException as exc:  # noqa: BLE001 - the app says the reason
        conn.send(("failed", exc.__class__.__name__, str(exc) or exc.__class__.__name__))
    finally:
        conn.close()


def call(module: str, func: str, *args, progress=None):
    """backend.app.<module>.<func>(*args[, progress=...]) in its own process; its result, or its error raised here."""
    mod = importlib.import_module(f".{module}", __package__)
    if not on():
        return getattr(mod, func)(*args, **({"progress": progress} if progress else {}))
    import multiprocessing
    from . import auth, sim_jobs
    ctx = multiprocessing.get_context("spawn")
    # An output pack is itself such a process, and Python lets none of them start another ("daemonic processes are not allowed to
    # have children"): the flow simulation, the video and the FEA of every pack failed (30 Dec 2026). Safe here: _child ends with us.
    multiprocessing.current_process()._config["daemon"] = False
    while not _AT_ONCE.acquire(timeout=0.5):
        if sim_jobs.stopping():
            raise sim_jobs.Stopped("Stopped")
    try:
        here, there = ctx.Pipe(duplex=False)
        tmp = tempfile.mkdtemp(prefix="dtc_fea_") if module == "fea" else ""
        proc = ctx.Process(target=_child, args=(there, module, func, args, progress is not None, auth.current(), tmp),
                           name=f"{module}-{func}", daemon=True)
        proc.start()
        there.close()
        try:
            while True:
                if sim_jobs.stopping():
                    _end(proc)
                    raise sim_jobs.Stopped("Stopped")
                if not here.poll(0.5):
                    continue
                try:
                    msg = here.recv()
                except EOFError:
                    proc.join(10)
                    raise RuntimeError(f"Its own process ended before it was ready (exit code {proc.exitcode}; most likely the PC ran "
                                       "out of memory). Try again.") from None
                if msg[0] == "progress":
                    try:
                        progress(msg[1], msg[2])
                    except BaseException:                # Stop was pressed as this message came in: nothing may be left running
                        _end(proc)
                        raise
                elif msg[0] == "done":
                    return msg[1]
                else:
                    cls = getattr(mod, msg[1], None)
                    raise (cls if isinstance(cls, type) and issubclass(cls, Exception) else RuntimeError)(msg[2])
        finally:
            here.close()
            proc.join(10)
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
    finally:
        _AT_ONCE.release()
