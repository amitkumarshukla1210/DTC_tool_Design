"""Owner, 30 Dec 2026: "not able to see progress in %, each tab should show progress in %". The strength check stood at 35 % for the
11 minutes of one part, and other tabs said only "Working…"."""
import re
import time

import pytest

from backend.app import fea
from tests.test_fea_decisions import _browser, _tool


def test_the_strength_check_moves_while_one_part_is_calculated(monkeypatch):
    said = []
    say = fea._Steady(lambda pct, text: said.append((pct, text)))
    monkeypatch.setattr(say._stop, "wait", lambda s: time.sleep(0.01) or say._stop.is_set())
    say(5, "part 1 of 3")
    say.go(30, [100.0, 100.0, 100.0])
    start = say._since
    for back, low, high in ((10, 6, 9), (50, 17, 20), (99, 30, 33), (290, 33, 34.99)):       # seconds on this part -> percent
        say._since = start - back
        time.sleep(0.05)
        assert low <= said[-1][0] <= high, (back, said[-1])
    assert "min on this part" in said[-1][1]
    say.part(1)
    time.sleep(0.05)
    assert 35 <= said[-1][0] < 36
    say._since = time.time() - 5000                        # hung: it must stand still, so that an output pack ends it
    time.sleep(0.05)
    n = len(said)
    time.sleep(0.1)
    assert len(said) == n
    say.end()
    assert not say._thread.is_alive()


def test_the_time_a_part_took_before_is_used():
    from sqlalchemy import insert
    from backend.app import projects_db as db
    pid = _tool("PP1")
    assert fea._usual_s("Cavity insert zz") == 300
    with db.engine().begin() as conn:
        for s in (600, 700, 686):
            conn.execute(insert(db.tool_fea_runs).values(part_id=pid, rev="A", tool_key="mould", item="09", name="Cavity insert zz", result={"ok": True, "seconds": s}, by="x"))
    assert fea._usual_s("Cavity insert zz") == 686


def test_stop_still_works_and_an_error_in_the_ticker_ends_nothing(monkeypatch):
    def stopped(pct, text):
        raise RuntimeError("Stopped")
    say = fea._Steady(stopped)
    monkeypatch.setattr(say._stop, "wait", lambda s: time.sleep(0.01) or say._stop.is_set())
    say._text = "x"
    say.go(30, [10.0])
    time.sleep(0.05)
    say.end()
    with pytest.raises(RuntimeError):                       # the check itself is told at its next word
        say(40, "next part")


def test_every_tab_shows_percent_in_the_browser():
    _browser("progress_check.js", _tool("PP2"))


def test_every_page_with_waiting_lines_has_the_script():
    from pathlib import Path
    for f in (Path(__file__).parent.parent / "frontend").glob("*.html"):
        t = f.read_text(encoding="utf-8")
        assert ("/static/common.js" in t) == ("/static/wait-progress.js" in t), f.name
    assert re.search(r"data-wait-pct", (Path(__file__).parent.parent / "frontend" / "parts.js").read_text(encoding="utf-8"))
