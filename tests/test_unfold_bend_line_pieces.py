"""A bend line that crosses a cut-out meets the flat outline in two pieces: the part page must still open (stage 77q)."""
from shapely.geometry import LineString, Polygon

from backend.app import register
from backend.app.unfold import _line_ends


def _cut(line, poly):
    return LineString(line).intersection(Polygon(poly).buffer(0.5))


def test_a_bend_line_across_a_notch_keeps_its_two_outer_ends():
    # U-shaped flat: the bend line at y = 7 crosses the notch between x = 4 and x = 6, so it comes in two pieces
    u = [(0, 0), (10, 0), (10, 10), (6, 10), (6, 4), (4, 4), (4, 10), (0, 10)]
    seg = _cut([(-50, 7), (50, 7)], u)
    assert seg.geom_type == "MultiLineString"          # the case that raised NotImplementedError before
    ends = _line_ends(seg, [-50, 7], [50, 7])
    assert ends == [[-0.5, 7.0], [10.5, 7.0]]
    # the same line drawn the other way round keeps its direction
    assert _line_ends(seg, [50, 7], [-50, 7]) == [[10.5, 7.0], [-0.5, 7.0]]


def test_a_plain_bend_line_is_unchanged():
    seg = _cut([(-50, 3), (50, 3)], [(0, 0), (10, 0), (10, 10), (0, 10)])
    assert _line_ends(seg, [-50, 3], [50, 3]) == [[-0.5, 3.0], [10.5, 3.0]]


def test_a_line_that_misses_the_outline_keeps_the_full_line():
    seg = _cut([(-50, 30), (50, 30)], [(0, 0), (10, 0), (10, 10), (0, 10)])
    assert _line_ends(seg, [-50, 30], [50, 30]) == [[-50, 30], [50, 30]]


def test_an_unexpected_tool_cost_fault_does_not_stop_the_part_page(monkeypatch):
    def boom(part_id, *a, **k):
        raise NotImplementedError("Sub-geometries may have coordinate sequences, but multi-part geometries do not")
    monkeypatch.setattr(register, "tool_eligibility", lambda d: "")
    monkeypatch.setattr(register, "tool_versions", lambda part_id: [])
    monkeypatch.setattr(register, "_tool_compute", boom)
    out = register.tool_summary({"id": 999})
    assert out["applicable"] is True
    assert "could not be worked out" in out["problem"] and "NotImplementedError" in out["problem"]
