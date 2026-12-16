"""How long each step of a job takes (speed work): STEP import, wall thickness, simulation, flow simulation, FEA, and every
output of a Tool / Mould pack (drawings, videos, reports). Only measures - no result changes.

Each finished step adds one line (JSON) to data/logs/timing.jsonl (or the file named by DTC_TIMING_LOG):
    {"at": "2026-12-15T13:01:02", "step": "Wall thickness (ray casting)", "seconds": 1.234, "rays": 5000, "pid": 1234}
scripts/timing_table.py turns the file into a table of seconds per step. Writing the line never stops the work: a log that
cannot be written is skipped. DTC_TIMING=0 switches the log off."""
from __future__ import annotations

import functools
import json
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

_LOCK = threading.Lock()
_DEPTH = threading.local()          # a step inside the same step (thickness_hits called by itself) is counted once


def log_path() -> Path:
    p = os.environ.get("DTC_TIMING_LOG")
    return Path(p) if p else Path(__file__).resolve().parents[2] / "data" / "logs" / "timing.jsonl"


def enabled() -> bool:
    return os.environ.get("DTC_TIMING", "1") != "0"


def record(step: str, seconds: float, **meta) -> None:
    """Add one line for a finished step."""
    if not enabled():
        return
    row = {"at": datetime.now().isoformat(timespec="seconds"), "step": step, "seconds": round(float(seconds), 4),
           "pid": os.getpid()} | {k: v for k, v in meta.items() if v is not None}
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, default=str) + "\n")
    except OSError:
        pass


@contextmanager
def step(name: str, **meta):
    """with timing.step("FEA", part_id=3): ...  - records the seconds when the block ends (also when it fails)."""
    depth = getattr(_DEPTH, name, 0)
    setattr(_DEPTH, name, depth + 1)
    t0 = time.perf_counter()
    ok = False
    try:
        yield meta
        ok = True
    finally:
        setattr(_DEPTH, name, depth)
        if depth == 0:
            record(name, time.perf_counter() - t0, ok=ok, **meta)


def timed(name: str, meta=None):
    """Decorator: time every call of the function as step `name`; meta(args, kwargs) -> dict of extra fields."""
    def wrap(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            extra = {}
            if meta is not None:
                try:
                    extra = meta(args, kwargs) or {}
                except Exception:  # noqa: BLE001 - measuring never breaks the work
                    extra = {}
            with step(name, **extra):
                return fn(*args, **kwargs)
        return inner
    return wrap


def read(path: Path | None = None) -> list[dict]:
    p = path or log_path()
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out
