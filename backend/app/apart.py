"""Slow 3D work in its own process, so the pages answer meanwhile.

Root cause (owner's report 25 Dec 2026, "too much time to load", part page): OpenCascade, the mesher's preparation and the flow
solver hold Python's GIL for seconds at a time. The automatic re-run of out-of-date steps, the FEA and the flow simulation ran
inside the app, so a plain list from the database waited up to 14 s on a sample part (minutes on a large one). Output packs and
the Tool design tab already work this way (stage 77m); call() is the same for any function of the app.

DTC_PACK_PROCESS=0 (the tests; a PC that cannot start a second process) or DTC_NO_DISK_KEEP: worked out in the app as before."""

from __future__ import annotations

import importlib
import os
import threading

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


def _child(conn, module: str, func: str, args: tuple, wants_progress: bool, user: dict | None) -> None:
    _step_back()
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
    from . import auth
    ctx = multiprocessing.get_context("spawn")
    with _AT_ONCE:
        here, there = ctx.Pipe(duplex=False)
        proc = ctx.Process(target=_child, args=(there, module, func, args, progress is not None, auth.current()),
                           name=f"{module}-{func}", daemon=True)
        proc.start()
        there.close()
        try:
            while True:
                try:
                    msg = here.recv()
                except EOFError:
                    proc.join(10)
                    raise RuntimeError(f"Its own process ended before it was ready (exit code {proc.exitcode}; most likely the PC ran "
                                       "out of memory). Try again.") from None
                if msg[0] == "progress":
                    progress(msg[1], msg[2])
                elif msg[0] == "done":
                    return msg[1]
                else:
                    cls = getattr(mod, msg[1], None)
                    raise (cls if isinstance(cls, type) and issubclass(cls, Exception) else RuntimeError)(msg[2])
        finally:
            here.close()
            proc.join(10)
