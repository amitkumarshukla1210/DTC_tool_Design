"""The RM and tool cost of imported parts, worked out behind (owner's request, 31 Dec 2026).

Adding a part from a 3D file waited until its costs were ready: a minute for a part with curved faces. Now the part is in the
list at once; its costs are worked out one part after the other in the background and the list shows "working…" in between.
Opening a part whose costs are still to do puts it first in the row. The parts still to do are kept in a small file, so
closing the app in between loses nothing: resume() goes on at the next start. DTC_COSTS_LATER=0: at once, as before."""

from __future__ import annotations

import contextvars
import json
import logging
import os
import threading

_COND = threading.Condition()
_TODO: list = []                 # {"id", "reason", "ctx" (the user who imported)}
_NOW: dict = {}                  # the one being worked out
_WORKER: list = []


def _file():
    from . import register_setup
    return register_setup.storage_root() / "costs_to_do.json"


def _save() -> None:
    try:
        rows = [{"id": x["id"], "reason": x["reason"]} for x in ([_NOW] if _NOW else []) + _TODO]
        p = _file()
        if rows:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(rows), encoding="utf-8")
        else:
            p.unlink(missing_ok=True)
    except OSError:                                       # only the memory over a restart is lost
        logging.getLogger(__name__).warning("costs to do could not be written", exc_info=True)


def refresh(part_ids, reason: str) -> list[int]:
    """Work out the costs of these parts behind; returns the parts still to do ([] = done already)."""
    from . import register
    ids = list(dict.fromkeys(part_ids))
    if os.environ.get("DTC_COSTS_LATER", "1").strip() == "0":
        register.refresh_costs(ids, reason)
        return []
    _add([(i, reason) for i in ids])
    return ids


def _add(rows) -> None:
    """All of them in one step: the file never holds only some of the parts still to do."""
    with _COND:
        have = {x["id"] for x in _TODO}
        _TODO.extend({"id": i, "reason": why, "ctx": contextvars.copy_context()} for i, why in rows if i not in have)
        _save()
        if rows and not _WORKER:
            t = threading.Thread(target=_work, name="costs-later", daemon=True)
            _WORKER.append(t)
            t.start()


def _work() -> None:
    from . import register
    while True:
        with _COND:
            _NOW.clear()
            _save()
            _COND.notify_all()
            if not _TODO:
                _WORKER.clear()
                return
            _NOW.update(_TODO.pop(0))
        try:
            _NOW["ctx"].run(register.refresh_costs, [_NOW["id"]], _NOW["reason"])
        except Exception:  # noqa: BLE001 - one part must not stop the others; its page shows what is wrong
            logging.getLogger(__name__).exception("costs of part %s", _NOW["id"])


def to_do() -> list[int]:
    with _COND:
        return ([_NOW["id"]] if _NOW else []) + [x["id"] for x in _TODO]


def ready(part_id: int, timeout: float = 600) -> bool:
    """Wait until the costs of this part are worked out; it goes first in the row."""
    with _COND:
        _TODO.sort(key=lambda x: x["id"] != part_id)
        return _COND.wait_for(lambda: _NOW.get("id") != part_id and all(x["id"] != part_id for x in _TODO), timeout)


def resume() -> None:
    """At app start: go on with what was still to do when the app was closed."""
    try:
        rows = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    _add([(int(r["id"]), str(r["reason"])) for r in rows])
