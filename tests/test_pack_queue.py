"""Stage 77j: the line of output packs.

The packs run one at a time. Before 77j the line was strictly oldest first, also after a restart, so a pack you asked for
waited behind every older automatic revision and every pack started again after a restart, and the Files tab showed only
"waiting · 0 %" with no reason (a sheet-metal part was queued for a day at 0 of 30 files). Now: moved to the front ("Make this pack
next") first, then the packs a person asked for, then automatic revisions; the same order after a restart; a waiting pack
says its place in the line and which pack is being made now.
"""

import pytest
from fastapi.testclient import TestClient

from backend.app import output_pack, projects_db as db
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)
CHEAP = [{"group": "rm", "kind": "get", "path": "rm-cost/export.xlsx", "label": "RM cost (Excel)", "weight": 1.0}]


@pytest.fixture(autouse=True)
def line(monkeypatch):
    """A clean line, quick packs (one file each), and the worker held until the test lets it go."""
    with output_pack._LOCK:
        output_pack._QUEUE.clear()
    output_pack._PENDING.clear()
    output_pack._STOP.clear()
    monkeypatch.setattr(output_pack, "catalogue", lambda pt: [dict(x) for x in CHEAP])
    real = output_pack._take_next
    monkeypatch.setattr(output_pack, "_take_next", lambda: None)          # held: nothing starts yet
    order: list[int] = []
    run = output_pack._run
    monkeypatch.setattr(output_pack, "_run", lambda pid: (order.append(pid), run(pid)))

    def release():
        monkeypatch.setattr(output_pack, "_take_next", real)
        output_pack._ensure_threads()
        output_pack._WAKE.set()
    yield order, release
    monkeypatch.setattr(output_pack, "_take_next", real)
    with output_pack._LOCK:
        output_pack._QUEUE.clear()


def _part(code):
    return add_part(project(code), code=f"{code}-1")


def _code(pid):
    with db.engine().connect() as conn:
        return conn.execute(db.parts.select().where(db.parts.c.id == pid)).mappings().first()["part_code"]


def test_the_pack_you_asked_for_runs_before_older_automatic_and_restarted_packs(line):
    """The case that showed it: older automatic revisions of other parts (one was running when the app stopped), then the app
    restarts; the pack you asked for runs first, and while it waits the Files tab says why."""
    order, release = line
    others = [_part(c) for c in ("AU1", "AU2", "AU3")]
    autos = [output_pack.start(pid, {"username": "auto"}, auto=True, force=True)["id"] for pid in others]
    om = _part("OM")
    mine = client.post(f"/api/parts/{om}/output-packs", json={"force": True}).json()["id"]
    assert mine > max(autos)                                                    # asked for last

    output_pack._update(autos[0], status="running", progress=39.0)            # the app stopped while it ran …
    with output_pack._LOCK:
        output_pack._QUEUE.clear()                                             # … and the line in memory is gone
    assert output_pack.resume() == 4
    assert output_pack.get_pack(others[0], autos[0])["step"] == "Started again after the app restarted"

    o = client.get(f"/api/parts/{om}/outputs").json()                          # the Files tab of the waiting part
    assert o["latest"]["status"] == "queued" and o["latest"]["place"] == 1
    assert o["latest"]["line_text"] == "Next in line: starts in a moment."
    cards = [it for g in o["groups"] for it in g["items"]]
    assert cards and all(it["reason"] == "in line, place 1" for it in cards)
    assert all(it["pct"] == 0 and it["band"] == "wait" for it in cards)        # 0 % = white card, black text
    auto_view = output_pack.overview(others[2])["packs"][0]
    assert auto_view["place"] == 4 and auto_view["line_text"].startswith("Waiting in line: 3 packs before this one")

    release()
    assert output_pack.wait(om, mine, 900)["status"] == "done"
    for pid, x in zip(others, autos):
        assert output_pack.wait(pid, x, 900)["status"] == "done"
    assert order == [mine, *autos]                                             # asked for first, then the automatic ones oldest first
    o = client.get(f"/api/parts/{om}/outputs").json()
    assert o["latest"]["status"] == "done" and o["files_ready"] == o["files_total"] == 1
    assert [it["band"] for g in o["groups"] for it in g["items"]] == ["done"]   # 100 % = green card, white text


def test_make_this_pack_next_and_the_place_in_line(line):
    order, release = line
    a, b, c = (_part(x) for x in ("NA", "NB", "NC"))
    pa, pb, pc = (client.post(f"/api/parts/{p}/output-packs", json={"force": True}).json()["id"] for p in (a, b, c))

    output_pack._update(pa, status="running", progress=42.0)                  # a is being made now
    o = client.get(f"/api/parts/{c}/outputs").json()
    assert o["latest"]["place"] == 2
    assert o["latest"]["line_text"] == f"Waiting in line: 1 pack before this one. Now making {_code(a)} Rev.00 (42 %)."
    page = client.get("/api/output-packs").json()                             # the Output packs page shows the same
    row = next(p for p in page["parts"] if p["id"] == c)
    assert row["packs"][0]["place"] == 2 and "Now making" in row["packs"][0]["line_text"]
    output_pack._update(pa, status="queued", progress=0.0)

    r = client.post(f"/api/parts/{c}/output-packs/{pc}/next")                  # "Make this pack next"
    assert r.status_code == 200, r.text
    assert r.json()["place"] == 1 and r.json()["line_text"].startswith("Next in line")
    assert client.get(f"/api/parts/{b}/outputs").json()["latest"]["place"] == 3

    release()
    for pid, x in ((a, pa), (b, pb), (c, pc)):
        assert output_pack.wait(pid, x, 900)["status"] == "done"
    assert order == [pc, pa, pb]

    r = client.post(f"/api/parts/{c}/output-packs/{pc}/next")                  # only a waiting pack can move
    assert r.status_code == 404 and "only a waiting pack" in r.json()["detail"]


def test_the_newest_press_goes_first_and_the_order_holds_after_a_restart(line):
    order, release = line
    parts = [_part(x) for x in ("RA", "RB", "RC", "RD")]
    ids = [client.post(f"/api/parts/{p}/output-packs", json={"force": True}).json()["id"] for p in parts]
    auto_part = _part("RE")
    auto = output_pack.start(auto_part, {"username": "auto"}, auto=True, force=True)["id"]
    client.post(f"/api/parts/{parts[2]}/output-packs/{ids[2]}/next")
    client.post(f"/api/parts/{parts[3]}/output-packs/{ids[3]}/next")           # pressed last: goes first
    with output_pack._LOCK:
        output_pack._QUEUE.clear()
    output_pack.resume()
    with output_pack._LOCK:
        assert output_pack._QUEUE == [ids[3], ids[2], ids[0], ids[1], auto]
    release()
    for p, x in zip([*parts, auto_part], [*ids, auto]):
        assert output_pack.wait(p, x, 900)["status"] == "done"
    assert order == [ids[3], ids[2], ids[0], ids[1], auto]


def test_a_stopped_pack_leaves_the_line(line):
    order, release = line
    a, b = _part("SA"), _part("SB")
    pa = client.post(f"/api/parts/{a}/output-packs", json={"force": True}).json()["id"]
    pb = client.post(f"/api/parts/{b}/output-packs", json={"force": True}).json()["id"]
    assert client.post(f"/api/parts/{a}/output-packs/{pa}/stop").json()["status"] == "stopped"
    assert client.get(f"/api/parts/{b}/outputs").json()["latest"]["place"] == 1
    release()
    assert output_pack.wait(b, pb, 900)["status"] == "done" and order == [pb]


def test_part_codes_outside_your_tool_groups_are_not_shown(line):
    a = _part("GA")
    pa = client.post(f"/api/parts/{a}/output-packs", json={"force": True}).json()["id"]
    output_pack._update(pa, status="running", progress=10.0)
    assert output_pack.line()["running"][0]["part_code"] == _code(a)
    assert output_pack.line(set())["running"][0]["part_code"] == "another part"   # a user limited to no tool group of it
    output_pack._update(pa, status="stopped")


def test_card_colour_follows_the_percent_shown():
    """Amit's rule for the Files tab cards: 100 % green with white text, 1 % to 99.99 % dark grey with white text,
    below 1 % white with black text."""
    import re
    from pathlib import Path
    from backend.app.part_pages import pct_band
    assert [pct_band(x) for x in (100, 99.99, 50, 1, 0.99, 0, None)] == ["done", "run", "run", "run", "wait", "wait", "wait"]
    css = (Path(__file__).resolve().parent.parent / "frontend" / "register.css").read_text()

    def rule(cls):
        m = re.search(r"\.of-card\.of-" + cls + r" \{([^}]*)\}", css)
        assert m, cls
        return m.group(1).replace(" ", "")
    assert "background:#1e7b45" in rule("done") and "color:#fff" in rule("done")
    assert "background:#4a4f57" in rule("run") and "color:#fff" in rule("run")
    assert "background:#fff" in rule("wait") and "color:#000" in rule("wait")
    js = (Path(__file__).resolve().parent.parent / "frontend" / "part-extra.js").read_text()
    assert 'of-${esc(it.band || "wait")}' in js                              # the card takes its colour class
