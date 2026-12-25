"""Owner's audit, 25 Dec 2026 (part with 4 dies and hundreds of holes): the earlier revisions stayed on "Opening the revision…",
the FEA had reached Rev.06 after two checks, and the tool cost said "Run again" while the Tool BOM made from it said Pass.

Root causes: every read of the steps worked the crack check out again from the 3D, and that measured the whole perforated face once per
hole; while one FEA ran, every finished die was recorded as a Fail revision of its own; saving the tool cost gave the unchanged tool
design one more revision, which made the cost just saved out of date."""
import cadquery as cq
import pytest

from backend.app import crack_check, fea, register, sim_jobs, step_revs, tool_design
from tests.test_fea_all_dies import _sheet_part
from tests.test_fix_until_pass import _fake
from tests.test_part_page_flow import _next_rev, _steps, client


def _revs(s, k):
    return [(r["rev"], r["result"]) for r in reversed(s[k]["revisions"])]


def test_one_fea_check_is_one_revision_however_often_the_page_reads_the_steps(monkeypatch):
    _fake(monkeypatch, "Bottom shoe", 500.0)
    pid = _sheet_part("RC1")
    register.compute_rm(pid, "test")
    register.compute_tool(pid, "test")
    seen, real = [], fea.run

    def run(part_id, progress=None):
        def say(pct, text):
            seen.append(_steps(part_id)["fea"])                      # the open page reads the steps while the check runs
            if progress:
                progress(pct, text)
        return real(part_id, say)
    monkeypatch.setattr(fea, "run", run)

    def check():
        job = client.post(f"/api/parts/{pid}/fea").json()
        assert sim_jobs.wait(job["id"], 300)["status"] == "done"
    check()
    n = len([p for t in client.get(f"/api/parts/{pid}/fea").json()["tools"] for p in t["parts"]])
    assert n >= 4 and len(seen) >= n
    assert any("over the limit so far" in s["now"] for s in seen)
    assert _revs(_steps(pid), "fea") == [(0, "Fail")]
    _next_rev(pid)
    check()
    assert _revs(_steps(pid), "fea") == [(0, "Fail"), (1, "Fail")]
    check()                                                         # the same check once more: the same result, no new revision
    assert _revs(_steps(pid), "fea") == [(0, "Fail"), (1, "Fail")]


def test_a_saved_tool_cost_does_not_make_the_same_design_a_new_revision(monkeypatch):
    pid = _sheet_part("RC2")
    register.compute_rm(pid, "test")
    register.compute_tool(pid, "test")
    client.get(f"/api/parts/{pid}/tool-design")
    s = _steps(pid)
    assert _revs(s, "tool_design")[-1][0] == 0 and s["tool_cost"]["state"] == "Pass" and s["tool_bom"]["state"] == "Pass"
    # the next month's rates: a new tool cost version of the same design
    real = register._tool_compute
    with monkeypatch.context() as m:
        m.setattr(register, "_tool_compute", lambda *a, **k: (lambda r: r | {"key": r["key"] | {"inputs": dict(r["key"]["inputs"], test_rate=1)}})(real(*a, **k)))
        assert register.compute_tool(pid, "new month")["stored"]
    client.get(f"/api/parts/{pid}/tool-design")
    s = _steps(pid)
    assert [r for r, _ in _revs(s, "tool_design")] == [0], s["tool_design"]["revisions"][0]["change"]
    assert s["tool_cost"]["state"] == "Pass" and s["tool_bom"]["state"] == "Pass"
    # a real change of the design is one
    client.put(f"/api/parts/{pid}", json={"material": "Stainless steel 304"})
    client.get(f"/api/parts/{pid}/tool-design")
    assert [r for r, _ in _revs(_steps(pid), "tool_design")][:2] == [0, 1]


def test_the_bom_of_an_out_of_date_tool_cost_is_out_of_date_too(monkeypatch):
    pid = _sheet_part("RC3")
    register.compute_rm(pid, "test")
    register.compute_tool(pid, "test")
    client.get(f"/api/parts/{pid}/tool-design")
    assert _steps(pid)["tool_bom"]["state"] == "Pass"
    real = step_revs.OBSERVE["tool_design"]
    monkeypatch.setitem(step_revs.OBSERVE, "tool_design", lambda *a: real(*a) | {"sig": "another design"})
    monkeypatch.setattr(step_revs, "_unchanged", lambda *a: set())
    monkeypatch.setattr(step_revs, "_cost_is_current", lambda *a: False)
    s = _steps(pid)
    assert s["tool_cost"]["state"] == "Out of date" and s["tool_bom"]["state"] == "Out of date"
    assert [r for r, _ in _revs(s, "tool_bom")] == [0]


def test_the_tool_cost_of_a_correction_is_not_out_of_date_when_the_new_design_is_made(monkeypatch):
    _fake(monkeypatch, "Bottom shoe", 500.0)
    pid = _sheet_part("RC5")
    register.compute_rm(pid, "test")
    register.compute_tool(pid, "test")
    fea.run(pid, lambda *a: None)
    _steps(pid)
    _next_rev(pid)                                                  # stores the correction and its tool cost
    _steps(pid)                                                     # read before the new 3D is made
    client.get(f"/api/parts/{pid}/tool-design")
    s = _steps(pid)
    assert [r for r, _ in _revs(s, "tool_design")] == [0, 1] and [r for r, _ in _revs(s, "tool_cost")] == [0, 1]
    assert s["tool_cost"]["state"] == "Pass" and s["tool_cost"]["latest"]["made_from"]["tool_design"] == 1
    assert s["tool_bom"]["state"] == "Pass"


def test_a_moved_hole_is_another_design():
    def des(x):
        b = cq.Workplane("XY").box(100, 60, 10).faces(">Z").workplane().center(x, 0).hole(8)
        return [(1, {"key": "d", "design_rev": 0, "components": [tool_design.Comp("Plate", b.val(), [(0, 0, 0)], size=(100, 60, 10), no="01")]})]
    from backend.app import step_view
    assert step_view._digest(des(5)) == step_view._digest(des(5)) != step_view._digest(des(6))


@pytest.mark.parametrize("nx", [4, 12])
def test_a_perforated_face_is_measured_once_not_once_per_hole(monkeypatch, nx):
    t = 1.0
    pts = [(10 * i, 10 * j) for i in range(nx) for j in range(5)]
    shape = cq.Workplane("XY").box(300, 200, t).faces(">Z").workplane().pushPoints(pts).hole(4).val()
    face = max((f for f in shape.Faces() if f.geomType() == "PLANE"), key=lambda f: f.Area())
    calls, real = [], cq.Face.Center

    def center(self):
        if self.geomType() == "PLANE":
            calls.append(1)
        return real(self)
    monkeypatch.setattr(cq.Face, "Center", center)
    assert len(tool_design.through_holes(face, tool_design.edge_face_map(shape), t, formed=True)) == len(pts)
    assert len(calls) <= 4, f"{len(calls)} measurements for {len(pts)} holes"


def test_reading_the_steps_does_not_work_the_crack_check_out_again(monkeypatch):
    pid = _sheet_part("RC4")
    runs, real = [], crack_check.run
    monkeypatch.setattr(crack_check, "run", lambda *a, **k: runs.append(1) or real(*a, **k))
    first = _steps(pid)["sim1"]["state"]
    n = len(runs)
    assert n >= 1
    for _ in range(3):
        assert _steps(pid)["sim1"]["state"] == first
    assert len(runs) == n
    client.put(f"/api/parts/{pid}", json={"material": "Stainless steel 304"})
    _steps(pid)
    assert len(runs) > n                                            # another material: worked out again
