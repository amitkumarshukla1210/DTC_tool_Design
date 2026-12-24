"""Windows-kit ASGI runner with a graceful authenticated-update shutdown hook.

Owner's report 23 Dec 2026: "the part is taking too much time for loading" - every page (part, dashboard, parts list) stayed on
"Loading" for minutes or for ever, with the PC's CPU low. Root cause: the server wrote a line into its black console window
for every request (uvicorn's access log) and its other messages there too, from the one thread that answers all pages. A
Windows console stops taking text while it is paused - a click in the window starts 'Select' mode (QuickEdit), the window
title then begins with 'Select', and it stays so until Esc / Enter - and the write waits until then: the whole app hangs.
Now nothing the server says waits for the window: every line goes to DTC_Data/logs/server-<date>.txt and, through a small
queue that a helper thread empties, to the window; while the window is paused the queue fills and further lines are left
out of the window (never out of the file). The kit also switches QuickEdit off for its window (windows/dtc_manager.py).
"""

from __future__ import annotations

import asyncio
import io
import os
import queue
import sys
import threading
import time
from datetime import date
from pathlib import Path

import uvicorn

CONSOLE_QUEUE = 2000                     # lines kept for the window while it is paused; more are left out of the window


class ConsoleWriter(io.TextIOBase):
    """A stream that never waits for the console: a line goes to the log file at once and to the console through a queue."""

    def __init__(self, console, log_dir: Path | None, name: str):
        self._console = console
        self._q: queue.Queue = queue.Queue(CONSOLE_QUEUE)
        self._dir = log_dir
        self._name = name
        self._file_lock = threading.Lock()
        self.dropped = 0
        threading.Thread(target=self._pump, name=f"console-{name}", daemon=True).start()

    def writable(self) -> bool:
        return True

    @property
    def encoding(self):
        return getattr(self._console, "encoding", None) or "utf-8"

    def isatty(self) -> bool:            # uvicorn colours its lines only on a real terminal; the file must stay plain
        return False

    def write(self, s: str) -> int:
        if not s:
            return 0
        self._to_file(s)
        try:
            self._q.put_nowait(s)
        except queue.Full:
            self.dropped += 1            # the window is paused: the line is in the file only
        return len(s)

    def flush(self) -> None:             # never waits for the console
        pass

    def _to_file(self, s: str) -> None:
        if self._dir is None:
            return
        try:
            with self._file_lock, open(self._dir / f"server-{date.today():%Y-%m-%d}.txt", "a", encoding="utf-8") as fh:
                fh.write(s)
        except OSError:
            pass                         # a full disk or a locked file never stops the app

    def _pump(self) -> None:
        while True:
            s = self._q.get()
            try:
                self._console.write(s)   # may wait while the window is paused: only this helper thread waits
                self._console.flush()
            except Exception:  # noqa: BLE001 - a closed console never stops the app
                time.sleep(0.5)


def _log_dir() -> Path | None:
    base = os.environ.get("DTC_DATA_FOLDER", "").strip()
    if not base:
        return None
    d = Path(base) / "logs"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return d


def detach_console() -> None:
    """sys.stdout / sys.stderr of this process never wait for the console window (before uvicorn sets up its logging)."""
    d = _log_dir()
    if not isinstance(sys.stdout, ConsoleWriter) and sys.stdout is not None:
        sys.stdout = ConsoleWriter(sys.stdout, d, "out")
    if not isinstance(sys.stderr, ConsoleWriter) and sys.stderr is not None:
        sys.stderr = ConsoleWriter(sys.stderr, d, "err")


async def run() -> None:
    from . import server_control
    from .main import app
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=int(os.environ.get("DTC_PORT", "8100"))))

    async def watch_shutdown() -> None:
        while not server.should_exit:
            if server_control.stop_requested():
                server.should_exit = True
                return
            await asyncio.sleep(0.1)

    watcher = asyncio.create_task(watch_shutdown())
    try:
        await server.serve()
    finally:
        watcher.cancel()
        try:
            await watcher
        except asyncio.CancelledError:
            pass


if __name__ == "__main__":
    detach_console()
    asyncio.run(run())
