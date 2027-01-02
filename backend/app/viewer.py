"""3D / 2D viewer (stage 74): any STEP, STL or DXF output opens in a new browser window.

    strip_stl   the progressive strip in 3D: strip plate (stations × pitch × strip width × thickness) with the pilot holes,
                the holes pierced from the first station on and the part blank cut out at the last station
    step_stl    a STEP file (part, tool, die, fixture) as binary STL for the WebGL viewer
    dxf_svg     a DXF drawing (strip, blank, tool / part drawing) as SVG for the 2D viewer
Nothing here is a rule or a rate: sizes come from the strip layout and the files themselves. Converted files are kept on
disk by the hash of the source, so opening a file again is instant (the source file itself is kept under Saved files).
"""

from __future__ import annotations

import hashlib
import io
import os
import tempfile

import cadquery as cq

from . import saved_files


class ViewError(ValueError):
    pass


def _stl_of(shape) -> bytes:
    fd, path = tempfile.mkstemp(suffix=".stl")
    os.close(fd)
    try:
        # 2 Jan 2027 (a photo cup looked banded): a part under 400 mm gets a finer mesh (about 6 degrees a step round a
        # curve instead of 17), a large tool keeps the fast mesh.
        diag = shape.BoundingBox().DiagonalLength
        tol, ang = (min(0.2, max(diag / 2000, 0.02)), 0.1) if diag < 400 else (0.2, 0.3)
        cq.exporters.export(shape, path, exportType="STL", tolerance=tol, angularTolerance=ang)
        with open(path, "rb") as fh:
            return fh.read()
    finally:
        os.unlink(path)


def strip_stl(fp: dict, sl: dict, t: float) -> bytes:
    from .sheet_layout import strip_cells
    v = sl["best"]["values"]
    n = max(int(v["stations"]), 1)
    L, W = n * v["pitch_mm"], v["strip_width_mm"]
    strip = cq.Workplane("XY").box(L, W, t, centered=False)
    outs, holes = strip_cells(fp, sl, n)
    cut = None

    def prism(poly):
        pts = [tuple(map(float, p[:2])) for p in poly]
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]
        if len(pts) < 3:
            return None
        return cq.Workplane("XY").workplane(offset=-1).polyline(pts).close().extrude(t + 2).val()

    for i in range(n):
        tools = [prism(h) for h in holes[i]] if i >= 1 or n == 1 else []     # station 1 pierces
        if i == n - 1:
            tools.append(prism(outs[i]))                                     # last station cuts the blank out
        for s in tools:
            if s is not None:
                cut = s if cut is None else cut.fuse(s)
    for i in range(n + 1):                                                   # pilot holes at the pitch
        c = cq.Workplane("XY").workplane(offset=-1).center(i * v["pitch_mm"], v["edge_mm"] / 2).circle(v["pilot_dia_mm"] / 2).extrude(t + 2).val()
        cut = c if cut is None else cut.fuse(c)
    body = strip.val().cut(cut) if cut is not None else strip.val()
    return _stl_of(body)


def step_stl(data: bytes) -> bytes:
    key = "stl:" + hashlib.sha256(data).hexdigest()
    hit = saved_files.disk_get("viewer", key)
    if hit is not None:
        return hit
    fd, path = tempfile.mkstemp(suffix=".step")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        try:
            shape = cq.importers.importStep(path)
        except Exception as exc:  # noqa: BLE001 - a broken file is said in the viewer
            raise ViewError(f"This STEP file could not be read: {exc}") from None
    finally:
        os.unlink(path)
    out = _stl_of(shape.val() if len(shape.vals()) == 1 else cq.Compound.makeCompound(shape.vals()))
    saved_files.disk_put("viewer", key, out)
    return out


def dxf_svg(data: bytes) -> str:
    import ezdxf
    from ezdxf.addons.drawing import Frontend, RenderContext, layout, svg
    from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration
    key = "svg:" + hashlib.sha256(data).hexdigest()
    hit = saved_files.disk_get("viewer", key)
    if hit is not None:
        return hit
    try:
        doc = ezdxf.read(io.StringIO(data.decode("utf-8", "replace")))
    except Exception as exc:  # noqa: BLE001
        raise ViewError(f"This DXF file could not be read: {exc}") from None
    msp = doc.modelspace()
    backend = svg.SVGBackend()
    cfg = Configuration(background_policy=BackgroundPolicy.WHITE, color_policy=ColorPolicy.BLACK)
    Frontend(RenderContext(doc), backend, config=cfg).draw_layout(msp)
    out = backend.get_string(layout.Page(0, 0, layout.Units.mm, margins=layout.Margins.all(5)))
    saved_files.disk_put("viewer", key, out)
    return out
