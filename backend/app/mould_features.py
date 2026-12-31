"""Process features of a mould design (roadmap stage 28), added to the assembly made by mould_design.py.

    plastic, cold runner  one cavity: direct sprue gate to the top of the part; several: runner on the parting plane from
                          the sprue to an edge gate on the side of each cavity facing the sprue
    plastic, hot runner   manifold plate between the A plate and the top clamp plate, manifold, a nozzle per cavity to the
                          top of the part (Tool features → hot runner)
    die casting           shot sleeve and biscuit beside the cavities, runner and gate to each cavity, overflows on the far
                          side of each cavity with a vacuum vent to the insert edge
    slides                (Tool features → slides per cavity) slide block in the B side next to the part, heel (wedge) block
                          and angle pin in the A side; the undercut shape of the slide face is left to the designer
    lifters               (lifters per cavity) inclined lifter rods from the ejector retainer plate to the part
    EPS                   steam chambers with back plates behind the cavity and the core, fill injectors to the cavity,
                          steam vents on the moulding faces (count and pitch from the tool BOM and the Design rules)
    blow moulding         neck insert and base (push-up) insert cut from the two halves at the ends of the bottle, blow pin
Every tool cuts the components it crosses (plates and inserts); an insert used for several cavities becomes one item per
cavity when the cut differs. Sizes come from Mould & die database → Design rules.
"""

from __future__ import annotations

import copy
import math

import cadquery as cq

from . import mould_systems
from .tool_design import Comp, _line


def _hits(shape, x, y):
    """z of every crossing of the vertical line through (x, y) with the shape."""
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
    it = IntCurvesFace_ShapeIntersector()
    it.Load(shape.wrapped, 1e-4)
    it.Perform(gp_Lin(gp_Pnt(x, y, -1e5), gp_Dir(0, 0, 1)), 0, 2e5)
    return sorted(it.Pnt(i).Z() for i in range(1, it.NbPnt() + 1))


def cut(comps: list, names, tool, label: str = "") -> int:
    """Cut a tool solid (world coordinates) from every component whose name starts with one of `names`."""
    names = (names,) if isinstance(names, str) else names
    tb = tool.BoundingBox()
    n = 0
    for c in list(comps):
        if c.kind == "ref" or not any(c.name.startswith(x) for x in names):
            continue
        hit = []
        cb = c.shape.BoundingBox()
        for i, (x, y, z) in enumerate(c.locs):
            if not (cb.xmax + x < tb.xmin or tb.xmax < cb.xmin + x or cb.ymax + y < tb.ymin or tb.ymax < cb.ymin + y
                    or cb.zmax + z < tb.zmin or tb.zmax < cb.zmin + z):
                hit.append(i)
        if not hit:
            continue
        if c.qty > 1:      # one item per cavity: the cut differs from one cavity to the next
            k = comps.index(c)
            comps.remove(c)
            for j, loc in enumerate(c.locs, start=1):
                d = copy.copy(c)
                d.name, d.locs, d.notes = f"{c.name} {j}", [loc], list(c.notes)
                comps.insert(k + j - 1, d)
            return cut(comps, names, tool, label)
        x, y, z = c.locs[0]
        c.shape = c.shape.cut(tool.translate(cq.Vector(-x, -y, -z)))
        if label and label not in c.notes:
            c.notes = list(c.notes) + [label]          # plates share one notes list: a cut is noted on the part it cuts only
        n += 1
    return n


def _shift(comps, z_from: float, dz: float):
    for c in comps:
        if c.kind != "ref" and min(z for _, _, z in c.locs) >= z_from - 1e-6:
            c.locs = [(x, y, z + dz) for x, y, z in c.locs]


def _bar(p0, p1, d):
    """Cylinder of diameter d from p0 to p1."""
    v = cq.Vector(*p1) - cq.Vector(*p0)
    return cq.Solid.makeCylinder(d / 2, v.Length, cq.Vector(*p0), v.normalized())


def _box(x0, y0, z0, x1, y1, z1):
    return cq.Solid.makeBox(abs(x1 - x0), abs(y1 - y0), abs(z1 - z0), cq.Vector(min(x0, x1), min(y0, y1), min(z0, z1)))


def apply(ctx: dict) -> None:
    """Add the process features to ctx['comps'] and ctx['notes'] (in place)."""
    pt = ctx["part_type"]
    if pt in ("plastic", "die_casting", "blow"):
        _cooling(ctx)
    if pt in ("plastic", "die_casting"):
        _gating(ctx)
        _side_actions(ctx)
        _slides(ctx)
        _lifters(ctx)
        _unscrew(ctx)
    elif pt == "eps":
        _eps(ctx)
    elif pt == "blow":
        _blow(ctx)


# ---------- cooling circuits (stage 46) ----------

def cooling_plan(chans, part, cells, il, iw, cd, L, pocket_l, xd: float | None = None) -> list[dict]:
    """The cooling circuits of the mould from the channels drilled in the inserts (chans: (half, y, z, cylinder) in insert
    coordinates). Per insert half and row of cavities: the two channels run through every insert of the row; a cross channel
    drilled from the side of the last insert turns the water back (U-turn) so IN and OUT are both on the -X side of the mould.
    When the cross channel would hit the part, each channel is its own straight circuit (IN on -X, OUT on +X)."""
    xd = xd or cd
    rows = {}
    for cx, cy in cells:
        rows.setdefault(round(cy, 3), []).append(cx)
    out = []
    for half in ("cavity", "core"):
        hc = [c for c in chans if c[0] == half]
        if not hc:
            continue
        z = hc[0][2]
        ys = sorted(c[1] for c in hc)
        for ry, xs in sorted(rows.items()):
            xs = sorted(xs)
            through = len(xs) * il + (xs[-1] - xs[0] - (len(xs) - 1) * il) + (L / 2 - (xs[0] - il / 2))   # inserts, gaps, plate on -X
            x_u = None
            if len(ys) == 2:
                for xu in (il / 2 - 1.5 * cd, il / 2 - cd):
                    cyl = cq.Solid.makeCylinder(xd / 2, iw / 2 + 0.5 - ys[0] + xd, cq.Vector(xu, iw / 2 + 0.5, z), cq.Vector(0, -1, 0))
                    if cyl.intersect(part).Volume() <= 1e-6:
                        x_u = xu
                        break
            if x_u is not None:
                out.append({"half": half, "row_y": ry, "z": z, "ys": ys, "uturn": True, "x_u": x_u, "xs": xs,
                            "len_mm": round(2 * (through - (il / 2 - x_u)) + (ys[1] - ys[0]), 1),
                            "in": (-L / 2, ry + ys[0], z), "out": (-L / 2, ry + ys[1], z)})
            else:
                for y in ys:
                    out.append({"half": half, "row_y": ry, "z": z, "ys": [y], "uturn": False, "x_u": None, "xs": xs,
                                "len_mm": round(through + (L / 2 - (xs[-1] + il / 2)), 1),
                                "in": (-L / 2, ry + y, z), "out": (L / 2, ry + y, z)})
    for i, c in enumerate(out, start=1):
        c["no"] = i
    return out


def _plate_at(ctx, z):
    """Name of the plate that holds height z (the water passes through it to the insert)."""
    pl, ta, tb, tc = ctx["pl"], ctx["ta"], ctx["tb"], ctx["tc"]
    if z > pl:
        return "A plate" if z < pl + ta else "Top clamp plate"
    return "B plate" if z > pl - tb else "Support plate"


def _cooling(ctx):
    """Build the circuits of ctx['cooling']: plate channels to the -X (and +X) side, bridge tubes between inserts, U-turn
    cross channel with plugs in the last insert, O-rings at the insert faces, IN / OUT nipples on the plate side."""
    plan = ctx.get("cooling") or []
    if not plan:
        return
    R, comps, L, il, iw = ctx["rules"], ctx["comps"], ctx["L"], ctx["il"], ctx["iw"]
    cd = R("cooling_d_mm")
    nd, nl, pg = R("nipple_d_mm", 13), R("nipple_len_mm", 35), R("plug_len_mm", 10)
    xd = cd + R("cooling_cross_extra_mm", 1)          # equal drills crossing at 90° touch along their sides (no clean solid)
    pocket_l = ctx.get("pocket_l") or il
    tube, plugs, rings, nip_in, nip_out = [], [], [], [], []
    for c in plan:
        z, xs = c["z"], c["xs"]
        for y in c["ys"]:
            wy = c["row_y"] + y
            # plate channel from the -X side face into the pocket
            cut(comps, (_plate_at(ctx, z),), _bar((-L / 2 - 1, wy, z), (-pocket_l / 2 + 1, wy, z), cd), f"Cooling Ø{cd:g} to the inserts")
            rings.append((xs[0] - il / 2, wy, z))
            if not c["uturn"]:
                cut(comps, (_plate_at(ctx, z),), _bar((pocket_l / 2 - 1, wy, z), (L / 2 + 1, wy, z), cd), f"Cooling Ø{cd:g} to the inserts")
                rings.append((xs[-1] + il / 2, wy, z))
            # bridge tubes between the inserts of the row (and between the pocket wall and the first / last insert)
            edges = [(-pocket_l / 2, xs[0] - il / 2)] + [(a + il / 2, b - il / 2) for a, b in zip(xs, xs[1:])]
            if not c["uturn"]:
                edges.append((xs[-1] + il / 2, pocket_l / 2))
            tube += [(x0, x1, wy, z) for x0, x1 in edges if x1 - x0 > 0.5]
        if c["uturn"]:
            xu = xs[-1] + c["x_u"]
            ylo, yhi = c["row_y"] + c["ys"][0], c["row_y"] + iw / 2 + 0.5
            cut(comps, ("Cavity insert" if c["half"] == "cavity" else "Core insert",), _bar((xu, ylo - xd, z), (xu, yhi, z), xd),
                f"Cooling cross channel Ø{xd:g} (U-turn), plugged")
            plugs += [(xs[-1] + il / 2, c["row_y"] + y, z, "x") for y in c["ys"]] + [(xu, c["row_y"] + iw / 2, z, "y")]
        nip_in.append(c["in"])
        nip_out.append(c["out"])
    if tube:
        g = {}
        for x0, x1, y, z in tube:
            g.setdefault(round(x1 - x0, 1), []).append((x0, y, z))
        for ln, locs in g.items():
            comps.append(Comp(f"Cooling bridge tube Ø{cd + 4:g} × {ln:g}", cq.Solid.makeCylinder((cd + 4) / 2, ln, cq.Vector(0, 0, 0), cq.Vector(1, 0, 0)),
                              locs, kind="std", std=f"Bridge tube OD {cd + 4:g} × {ln:g} with 2 O-rings", size=(ln, cd + 4, cd + 4), color="std", drawing="none"))
    if rings:
        ring = cq.Solid.makeCylinder(cd / 2 + 3, 2, cq.Vector(-1, 0, 0), cq.Vector(1, 0, 0)).cut(cq.Solid.makeCylinder(cd / 2, 4, cq.Vector(-2, 0, 0), cq.Vector(1, 0, 0)))
        comps.append(Comp(f"O-ring {cd:g} × 2.5", ring, rings, kind="std", std=f"O-ring ID {cd:g} × 2.5 (Viton, 200 °C)",
                          size=(2, cd + 6, cd + 6), color="std", drawing="none"))
    if plugs:
        comps.append(Comp(f"Cooling plug Ø{cd:g}", cq.Solid.makeCylinder(cd / 2, pg, cq.Vector(-pg, 0, 0), cq.Vector(1, 0, 0)),
                          [(x, y, z) for x, y, z, d in plugs if d == "x"], kind="std", std=f"Pressure plug for Ø{cd:g} (brass, taper thread)",
                          size=(pg, cd, cd), color="std", drawing="none"))
        side = [(x, y, z) for x, y, z, d in plugs if d == "y"]
        if side:
            comps.append(Comp(f"Cooling plug Ø{xd:g} (cross channel)", cq.Solid.makeCylinder(xd / 2, pg, cq.Vector(0, -pg, 0), cq.Vector(0, 1, 0)),
                              side, kind="std", std=f"Pressure plug for Ø{xd:g} (brass, taper thread)", size=(xd, pg, xd), color="std", drawing="none"))
    comps.append(Comp(f"Cooling nipple IN Ø{nd:g}", cq.Solid.makeCylinder(nd / 2, nl, cq.Vector(-nl, 0, 0), cq.Vector(1, 0, 0)), nip_in, kind="std",
                      std=f"Quick-coupling nipple Ø{nd:g} marked IN (blue)", size=(nl, nd, nd), color="std", drawing="none"))
    outs_l = [p for p in nip_out if p[0] < 0]
    outs_r = [p for p in nip_out if p[0] > 0]
    if outs_l:
        comps.append(Comp(f"Cooling nipple OUT Ø{nd:g}", cq.Solid.makeCylinder(nd / 2, nl, cq.Vector(-nl, 0, 0), cq.Vector(1, 0, 0)), outs_l, kind="std",
                          std=f"Quick-coupling nipple Ø{nd:g} marked OUT (red)", size=(nl, nd, nd), color="std", drawing="none"))
    if outs_r:
        comps.append(Comp(f"Cooling nipple OUT Ø{nd:g} (far side)", cq.Solid.makeCylinder(nd / 2, nl, cq.Vector(0, 0, 0), cq.Vector(1, 0, 0)), outs_r,
                          kind="std", std=f"Quick-coupling nipple Ø{nd:g} marked OUT (red)", size=(nl, nd, nd), color="std", drawing="none"))
    row_no = {y: i for i, y in enumerate(sorted({x["row_y"] for x in plan}), start=1)}
    ctx["notes"].append("Cooling circuits: " + "; ".join(
        f"C{c['no']} {c['half']} side{' row ' + str(row_no[c['row_y']]) if len(row_no) > 1 else ''}: IN y {c['in'][1]:.0f} / OUT "
        f"{'same side' if c['uturn'] else 'far side'} y {c['out'][1]:.0f}, z {c['z'] - ctx['pl']:+.0f} from the parting plane, {c['len_mm']:.0f} mm"
        for c in plan) + ".")


# ---------- gates, runners, hot runner, shot sleeve, overflows ----------

def _gate_side(cx, cy, hx, hy):
    dx, dy = hx - cx, hy - cy
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return (0.0, -1.0)
    return (math.copysign(1, dx), 0.0) if abs(dx) >= abs(dy) else (0.0, math.copysign(1, dy))


def _on_water(ctx, points, r) -> list[str]:
    """Moved nozzles / sprue that would cut a cooling line of the cavity side. (A cooling design in use puts its lines round them.)"""
    cd, out = ctx["rules"]("cooling_d_mm"), []
    for c in ctx.get("cooling") or []:
        if c["half"] != "cavity":
            continue
        for y in c["ys"]:
            wy, need = c["row_y"] + y, r + cd / 2 + 3
            out += [f"the gate at Y {py:.0f} mm cuts the cooling line at Y {wy:.0f} mm (keep {need:.0f} mm away)" for _, py in points if abs(py - wy) < need]
    return out


def _gating(ctx):
    R, comps, notes, bb, pl, cells = ctx["rules"], ctx["comps"], ctx["notes"], ctx["bb"], ctx["pl"], ctx["cells"]
    pt, s = ctx["part_type"], ctx["part"]
    hot = pt == "plastic" and ctx["val"]("v:hot_runner", 0) > 0
    place = ctx.get("place") or {}                       # Next Rev. of Simulation 2: the gate moved, more nozzles
    dx, dy = float(place.get("dx") or 0), float(place.get("dy") or 0)
    if hot:
        mp = R("hot_manifold_plate_mm", 80)
        nd = R("hot_nozzle_d_mm", 30)
        z_tc = ctx["z_tc"]
        _shift(comps, z_tc, mp)
        ctx["z_tc"] = z_tc + mp
        ctx["stack"] += mp
        L, W = ctx["L"], ctx["W"]
        frame = _box(-L / 2, -W / 2, z_tc, L / 2, W / 2, z_tc + mp)
        n = max(1, int(place.get("gates") or 1))         # nozzles per cavity: spread over the longer side of the part
        spread = [((g + 1) / (n + 1) - 0.5) if n > 1 else 0.0 for g in range(n)]
        drops = [(dx + f * bb.xlen, dy) if bb.xlen >= bb.ylen else (dx, dy + f * bb.ylen) for f in spread]
        xs = [cx + a for cx, _ in cells for a, _ in drops] + [0.0] * bool(place)          # the manifold is fed in the middle
        ys = [cy + b for _, cy in cells for _, b in drops] + [0.0] * bool(place)
        ml, mw = max(xs) - min(xs) + 2 * nd + 80, max(ys) - min(ys) + 2 * nd + 80
        mx, my = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
        hole = _box(mx - ml / 2 - 10, my - mw / 2 - 10, z_tc, mx + ml / 2 + 10, my + mw / 2 + 10, z_tc + mp - 20)
        comps.append(Comp("Manifold plate", frame.cut(hole).translate(cq.Vector(L / 2, W / 2, -z_tc)), [(-L / 2, -W / 2, z_tc)],
                          material=ctx["base_mat"], make=ctx["base_make"], color="plate", size=(L, W, mp), drawing="solid",
                          notes=["Frame round the hot-runner manifold"]))
        ml_line = _line(ctx["lines"], "Hot runner manifold")
        comps.append(Comp("Hot runner manifold", _box(-ml / 2, -mw / 2, 0, ml / 2, mw / 2, mp - 30), [(mx, my, z_tc + 5)], kind="std",
                          make=ml_line.get("make") or "", std=" ".join(v for v in (ml_line.get("std_part") or "", ml_line.get("part_number") or "") if v)
                          or "Hot runner manifold (heated)", size=(ml, mw, mp - 30), color="std", drawing="none"))
        nz_line = _line(ctx["lines"], "Hot runner nozzle")
        locs = []
        ctx["gates"] = []
        for cx, cy in cells:
            for a, b in drops:
                zs = _hits(s, a, b)
                ztop = max(zs) if zs else bb.zmax
                locs.append((cx + a, cy + b, ztop))
                tool = _bar((cx + a, cy + b, ztop - 0.01), (cx + a, cy + b, z_tc + 5), nd + 2)
                cut(comps, ("A plate", "Cavity insert"), tool, "Hot-runner nozzle bore")
                ctx["gates"].append({"cell": (cx, cy), "x": a, "y": b, "z": ztop, "kind": "hot-runner nozzle"})
        if place:
            ctx["gate_clash"] = _on_water(ctx, [(x, y) for x, y, _ in locs], (nd + 2) / 2)
        nl = z_tc + 5 - min(z for _, _, z in locs)
        comps.append(Comp(f"Hot runner nozzle Ø{nd:g}", cq.Solid.makeCylinder(nd / 2, nl), locs, kind="std", make=nz_line.get("make") or "",
                          std=" ".join(v for v in (nz_line.get("std_part") or "", nz_line.get("part_number") or "") if v) or
                          f"Hot runner nozzle Ø{nd:g} × {nl:.0f}", size=(nd, nd, nl), color="std", drawing="none"))
        notes.append(f"Hot runner: manifold plate {mp:g} mm, {len(locs)} nozzle(s) gating on the top of the part.")
        return
    # stage 46: sizes from the Mould systems formulas (typed values win), else the Design rules
    sv = lambda k, d: mould_systems.value(ctx.get("systems"), k, d)
    rd = sv("runner_dia", R("runner_d_mm", 6))
    gw, gh = sv("gate_width", R("gate_w_mm", 3)), sv("gate_thk", R("gate_h_mm", 1.2))
    ngate = max(1, int(round(sv("gates", 1))))
    if pt == "die_casting":
        # stage 78b: the sleeve sized by the shot, as the gross weight's feed_sleeve_d formula does (before: always the largest,
        # shot_sleeve_d_mm, so the biscuit of a small part was 4 × too big): sleeve filled sleeve_fill_pct % at length / Ø
        # sleeve_len_d_ratio; shot = parts + overflows + runners (runner_min_len_mm each)
        n_ov = max(1, int(round(sv("overflows", R("overflows", 3)))))
        ov_cm3 = sv("overflow_vol", R("overflow_w_mm", 12) * R("overflow_h_mm", 6) * R("overflow_l_mm", 20) / 1000)
        shot_cm3 = len(cells) * (s.Volume() / 1000 + n_ov * ov_cm3 + math.pi / 4 * rd ** 2 * R("runner_min_len_mm", 40) / 1000)
        need = (4000 * shot_cm3 / (math.pi * R("sleeve_fill_pct", 50) / 100 * R("sleeve_len_d_ratio", 6))) ** (1 / 3)
        ssd = round(max(R("sleeve_d_min_mm", 40), min(R("shot_sleeve_d_mm", 80), need)), 1)
        hx, hy = 0.0, -(ctx["pocket_w"] / 2 + ssd * 0.75)
        if abs(hy) + ssd / 2 > ctx["W"] / 2 - 20:
            hy = -(ctx["W"] / 2 - ssd / 2 - 25)
        sleeve = _bar((hx, hy, pl), (hx, hy, ctx["z_tc"] + ctx["tc"] + 1), ssd)
        cut(comps, ("A plate", "Top clamp plate", "Cavity insert"), sleeve, "Shot sleeve bore")
        biscuit = _bar((hx, hy, pl - R("biscuit_mm", 25)), (hx, hy, pl + 0.01), ssd)
        cut(comps, ("B plate", "Core insert"), biscuit, "Biscuit pocket")
        ctx.setdefault("feed", []).append(("Biscuit", biscuit))
        ss_line = _line(ctx["lines"], "Shot sleeve")
        sl = ctx["z_tc"] + ctx["tc"] + R("shot_sleeve_out_mm", 60) - pl
        comps.append(Comp(f"Shot sleeve Ø{ssd:g}", cq.Solid.makeCylinder(ssd / 2 + 15, sl).cut(cq.Solid.makeCylinder(ssd / 2, sl)),
                          [(hx, hy, pl)], kind="std", make=ss_line.get("make") or "", std=f"Shot sleeve ID {ssd:g} × {sl:.0f} (H13, nitrided)",
                          size=(ssd + 30, ssd + 30, sl), color="std", drawing="none"))
    else:
        hx, hy = 0.0, 0.0
        if len(cells) == 1 and _hits(s, 0, 0):           # a part closed in the middle: direct sprue, on the place chosen
            zs = _hits(s, dx, dy)
            if zs:
                gd = R("sprue_bush_d_mm") * 0.375
                sprue_gate = _bar((dx, dy, max(zs) - 0.01), (dx, dy, pl + ctx["ha"] + 1), gd)
                cut(comps, ("Cavity insert",), sprue_gate, "Direct sprue gate")
                ctx.setdefault("feed", []).append(("Direct sprue gate", sprue_gate))
                if ctx.get("tc"):        # stage 78b: and the sprue on up through the top clamp plate to the nozzle (shot 3D)
                    z0, z1 = ctx["z_tc"], ctx["z_tc"] + ctx["tc"]
                    ctx["feed"].append((f"Sprue Ø{R('sprue_top_d_mm', 4):g} - Ø{gd:g}",
                                        cq.Solid.makeCone(gd / 2, R("sprue_top_d_mm", 4) / 2, z1 - z0, cq.Vector(dx, dy, z0), cq.Vector(0, 0, 1))))
                notes.append(f"Gate: direct sprue gate Ø{gd:g} on the top of the part.")
                ctx["gates"] = [{"cell": cells[0], "x": dx, "y": dy, "z": max(zs), "kind": "direct sprue"}]
                if place:
                    ctx["gate_clash"] = _on_water(ctx, [(dx, dy)], R("sprue_bush_d_mm") / 2)
                return
    gates = []
    for cx, cy in cells:
        ux, uy = _gate_side(cx, cy, hx, hy)
        ex = cx + ux * (bb.xlen / 2)
        ey = cy + uy * (bb.ylen / 2)
        side = bb.ylen if ux else bb.xlen                    # length of the side the gates are on
        for g in range(ngate):
            f = (g + 1) / (ngate + 1) - 0.5 if ngate > 1 else 0.0
            gx_, gy_ = (ex, cy + f * side + dy) if ux else (cx + f * side + dx, ey)
            out = (gx_ + ux * 3, gy_ + uy * 3)
            runner = _bar((hx, hy, pl), (out[0], out[1], pl), rd)
            cut(comps, ("A plate", "B plate", "Cavity insert", "Core insert"), runner, f"Runner Ø{rd:.1f} on the parting plane")
            ctx.setdefault("feed", []).append((f"Runner Ø{rd:.1f}", runner))
            gx0, gx1 = sorted((gx_ - ux * 0.5, out[0]))
            gy0, gy1 = sorted((gy_ - uy * 0.5, out[1]))
            if ux:
                gate = _box(gx0, gy_ - gw / 2, pl, gx1, gy_ + gw / 2, pl + gh)
            else:
                gate = _box(gx_ - gw / 2, gy0, pl, gx_ + gw / 2, gy1, pl + gh)
            cut(comps, ("Cavity insert", "Core insert"), gate, f"Edge gate {gw:.1f} × {gh:.1f}")
            ctx.setdefault("feed", []).append((f"Edge gate {gw:.1f} × {gh:.1f}", gate))
            gates.append({"cell": (cx, cy), "x": gx_ - cx, "y": gy_ - cy, "z": pl + gh / 2, "kind": "edge"})
        if pt == "die_casting":
            n = max(1, int(round(sv("overflows", R("overflows", 3)))))
            ow, oh = R("overflow_w_mm", 12), R("overflow_h_mm", 6)
            olen = sv("overflow_len", R("overflow_l_mm", 20))
            for k in range(n):
                f = (k + 1) / (n + 1) - 0.5
                if ux:
                    px = cx - ux * (bb.xlen / 2 + 2 + olen / 2)
                    py = cy + f * bb.ylen
                    ov = _box(px - olen / 2, py - ow / 2, pl - oh, px + olen / 2, py + ow / 2, pl + 0.01)
                    link = _box(min(px + ux * olen / 2, cx - ux * bb.xlen / 2), py - 2, pl - 1, max(px + ux * olen / 2, cx - ux * bb.xlen / 2),
                                py + 2, pl + 0.01)
                    vent = _box(min(px, cx - ux * ctx["il"] / 2), py - 4, pl - 0.3, max(px, cx - ux * ctx["il"] / 2), py + 4, pl + 0.01)
                else:
                    px = cx + f * bb.xlen
                    py = cy - uy * (bb.ylen / 2 + 2 + olen / 2)
                    ov = _box(px - ow / 2, py - olen / 2, pl - oh, px + ow / 2, py + olen / 2, pl + 0.01)
                    link = _box(px - 2, min(py + uy * olen / 2, cy - uy * bb.ylen / 2), pl - 1, px + 2,
                                max(py + uy * olen / 2, cy - uy * bb.ylen / 2), pl + 0.01)
                    vent = _box(px - 4, min(py, cy - uy * ctx["iw"] / 2), pl - 0.3, px + 4, max(py, cy - uy * ctx["iw"] / 2), pl + 0.01)
                cut(comps, ("Core insert",), ov.fuse(link).fuse(vent), "Overflows with vacuum vents")
                ctx.setdefault("feed", []).append(("Overflow", ov.fuse(link)))
    ctx["gates"] = gates
    if pt == "plastic" and ctx.get("tc"):              # stage 78b: the sprue (cone from the nozzle to the runner) in the shot
        top = ctx["z_tc"] + ctx["tc"]
        d_top = R("sprue_top_d_mm", 4)
        sprue = cq.Solid.makeCone(rd / 2, d_top / 2, top - pl, cq.Vector(hx, hy, pl), cq.Vector(0, 0, 1))
        ctx.setdefault("feed", []).append((f"Sprue Ø{d_top:g} - Ø{rd:.1f}", sprue))
    if pt == "die_casting":
        notes.append(f"Shot sleeve Ø{ssd:g} (sized by the shot) with biscuit beside the cavities, runner Ø{rd:.1f} and gate "
                     f"{gw:.1f} × {gh:.1f} to each cavity, {n} overflow(s) {ow:g} × {olen:.0f} × {oh:g} with vacuum vents per cavity.")
    else:
        notes.append(f"Cold runner Ø{rd:.1f} on the parting plane from the sprue, {ngate} edge gate(s) {gw:.1f} × {gh:.1f} to each cavity.")


# ---------- slides and lifters ----------

def joined(first, *more):
    """Solids made one. Curved faces that only just touch can make the 3D kernel give nothing back ("Null TopoDS_Shape") or a wrong
    block without a word, so the answer is checked: valid, not smaller than the largest piece, not larger than all together.
    When no way of joining gives that, the pieces are kept side by side as they are."""
    if not more:
        return first
    vols = [abs(s.Volume()) for s in (first, *more)]
    for tol in (None, 1e-3, 1e-2):
        try:
            out = first.fuse(*more, tol=tol) if tol else first.fuse(*more)
            neat = out.clean()
        except Exception:  # noqa: BLE001 - no answer from the kernel: the next way
            continue
        for s in (neat, out):
            if s.isValid() and max(vols) * 0.999 - 1 <= s.Volume() <= sum(vols) * 1.001 + 1:
                return s
    return cq.Compound.makeCompound([q for s in (first, *more) for q in s.Solids()])


def _side_slides(ctx) -> tuple:
    """Stage 78d: one slide per group of side holes (same side, within undercut_merge_mm): the side core is the steel in the
    holes (their exact shape, from the core / cavity split), carried by a slide block from the part's outside face to
    slide_depth_mm past the insert, on the parting plane; pockets in the inserts and the A plate."""
    import math
    R, comps, pl, cells, part = ctx["rules"], ctx["comps"], ctx["pl"], ctx["cells"], ctx["part"]
    depth = R("slide_depth_mm", 60)
    merge = 120.0
    try:
        from . import mould_db
        merge = float((mould_db.sizing_rules(ctx["part_type"]).get("undercut_merge_mm") or {}).get("value") or merge)
    except Exception:  # noqa: BLE001
        pass
    from . import side_actions
    acts = ctx.get("actions")
    if acts is not None:
        items = acts["slides"]
    else:
        items = [{"dir": tuple(h["dir"]), "core": h["core"], "centre": tuple(h["centre"]), "kind": "hole", "stroke": None}
                 for h in ctx["side_holes"]]
    groups = [{"dir": g["dir"], "holes": [a for a in g["items"] if a["kind"] == "hole"],
               "shaped": [a for a in g["items"] if a["kind"] != "hole"], "items": g["items"]}
              for g in side_actions.counts({"slides": items, "lifters": []}, merge)["groups"]]
    made = []
    for cx, cy in cells:
        for g in groups:
            ux, uy = g["dir"]
            cores = [h["core"].translate(cq.Vector(cx, cy, 0)) for h in g["items"]]
            core = joined(*cores)
            b = core.BoundingBox()
            z1 = b.zmax + 10
            e1 = (ctx["il"] if ux else ctx["iw"]) / 2 + depth
            if ux:
                x0 = b.xmax - 0.01 if ux > 0 else b.xmin + 0.01
                body = _box(x0, b.ymin - 10, pl, cx + ux * e1, b.ymax + 10, z1)
                span = (b.ymin - 10, b.ymax + 10)
            else:
                y0 = b.ymax - 0.01 if uy > 0 else b.ymin + 0.01
                body = _box(b.xmin - 10, y0, pl, b.xmax + 10, cy + uy * e1, z1)
                span = (b.xmin - 10, b.xmax + 10)
            shell = part.translate(cq.Vector(cx, cy, 0))
            # a shaped piece that ends inside the front face of the block (a handle beside a foot): the block reaches in to it
            for h in cores:
                c = h.BoundingBox()
                if ux and abs((c.xmax if ux > 0 else c.xmin) - (x0 + 0.01 * ux)) > 0.1:
                    body = joined(body, _box((c.xmax if ux > 0 else c.xmin) - 0.01 * ux, c.ymin, c.zmin, x0 + 0.01 * ux, c.ymax, c.zmax))
                elif uy and abs((c.ymax if uy > 0 else c.ymin) - (y0 + 0.01 * uy)) > 0.1:
                    body = joined(body, _box(c.xmin, (c.ymax if uy > 0 else c.ymin) - 0.01 * uy, c.zmin, c.xmax, y0 + 0.01 * uy, c.zmax))
            steel = body.cut(shell)
            pieces = steel.Solids()
            if len(pieces) > 1:
                # the wall of a tapered part (a cup on a foot) runs through the block: what is behind it is the inside of the
                # part and stays with the core; the slide is the steel that reaches the outer end
                end = [max(ux * v.X + uy * v.Y for v in q.Vertices()) for q in pieces]
                outer = [q for q, e in zip(pieces, end) if e >= max(end) - 0.01]
                slide = pocket = joined(*outer, core)
            else:
                slide, pocket = joined(steel, core), joined(body, core)
            cut(comps, ("Cavity insert", "Core insert", "A plate", "B plate"), pocket, "Slide pocket")
            strokes = [a["stroke"] for a in g["shaped"] if a.get("stroke")]
            made.append({"slide": slide, "dir": (ux, uy), "cell": (cx, cy), "span": span, "e1": e1, "z1": z1,
                         "holes": len(g["holes"]), "shaped": len(g["shaped"]), "stroke": max(strokes) if strokes else None,
                         "scrape": sum(a.get("scrape_mm3") or 0.0 for a in g["shaped"]),
                         "ring": max((a.get("ring") or 0) for a in g["shaped"]) if g["shaped"] else 0})
    return made, groups


def _open(ctx) -> tuple[int, int]:
    """(slides, lifters) per cavity for places no shaped side action frees (they still count in the cost)."""
    from . import mould_db, side_actions
    acts = ctx.get("actions")
    if not acts:
        return 0, 0
    merge = float((mould_db.sizing_rules(ctx["part_type"]).get("undercut_merge_mm") or {}).get("value") or 120.0)
    return tuple(side_actions.open_counts(acts, merge, ctx["part_type"]))


def _side_actions(ctx):
    """R6 part 2: the slides and lifters worked out from the part (side_actions.analyse) for this mould."""
    from . import mould_systems, side_actions
    ctx["actions"] = None
    sp = ctx.get("split")
    if not sp:
        return
    try:
        stroke = mould_systems.value(ctx["systems"], "eject_stroke", None)
        ctx["actions"] = side_actions.analyse(sp, ctx["part_type"], eject_stroke=stroke)
    except Exception as exc:  # noqa: BLE001 - no analysis: slides and lifters as before (counted, plain blocks)
        ctx["notes"].append(f"Side actions could not be shaped from the part ({exc}): slides and lifters as plain blocks.")


def _slides(ctx):
    n = int(round(ctx["val"]("v:slides_per_cavity", 0)))
    acts = ctx.get("actions")
    if acts is not None and acts["slides"]:
        return _slides_from_holes(ctx, n)
    if acts is not None and not acts["slides"] and n > 0:
        unshaped = _open(ctx)[0]
        if n != unshaped:
            ctx["notes"].append(f"Designer review needed: the tool cost has {n} slide(s) per cavity, the 3D model needs "
                                f"{unshaped or 'none'} (Tool features → slides per cavity).")
        return
    if ctx.get("side_holes"):
        return _slides_from_holes(ctx, n)
    if n <= 0:
        return
    R, comps, bb, pl, cells = ctx["rules"], ctx["comps"], ctx["bb"], ctx["pl"], ctx["cells"]
    depth, ang, apd = R("slide_depth_mm", 60), math.radians(R("slide_angle_deg", 18)), R("angle_pin_d_mm", 16)
    sides = [(1, 0), (-1, 0), (0, 1), (0, -1)][:min(n, 4)]
    sh = min(ctx["hb"] * 0.8, R("slide_h_mm", 60))
    slide_shapes, wedge_shapes, pin_locs = [], [], []
    for cx, cy in cells:
        for ux, uy in sides:
            span = 0.6 * (bb.ylen if ux else bb.xlen)
            e0 = (bb.xlen if ux else bb.ylen) / 2 + 0.5
            e1 = (ctx["il"] if ux else ctx["iw"]) / 2 + depth
            if ux:
                sl = _box(cx + ux * e0, cy - span / 2, pl - sh, cx + ux * e1, cy + span / 2, pl)
                wd = _box(cx + ux * (e1 - depth * 0.3), cy - span / 2, pl, cx + ux * (e1 + 30), cy + span / 2, pl + min(ctx["ta"] * 0.6, 60))
                px, py = cx + ux * (e0 + e1) / 2, cy
            else:
                sl = _box(cx - span / 2, cy + uy * e0, pl - sh, cx + span / 2, cy + uy * e1, pl)
                wd = _box(cx - span / 2, cy + uy * (e1 - depth * 0.3), pl, cx + span / 2, cy + uy * (e1 + 30), pl + min(ctx["ta"] * 0.6, 60))
                px, py = cx, cy + uy * (e0 + e1) / 2
            cut(comps, ("Core insert", "B plate", "Cavity insert"), sl.translate(cq.Vector(0, 0, 0)), "Slide pocket")
            cut(comps, ("A plate",), wd, "Heel block pocket")
            slide_shapes.append(sl)
            wedge_shapes.append(wd)
            top = (px - ux * math.tan(ang) * ctx["ta"], py - uy * math.tan(ang) * ctx["ta"], pl + ctx["ta"])
            pin = _bar((px + ux * math.tan(ang) * sh * 0.8, py + uy * math.tan(ang) * sh * 0.8, pl - sh * 0.8), top, apd)
            cut(comps, ("A plate",), _bar((px + ux * math.tan(ang) * sh * 0.8, py + uy * math.tan(ang) * sh * 0.8, pl - sh * 0.8), top, apd + 1),
                "Angle pin bore")
            pin_locs.append(pin)
    sm = _line(ctx["lines"], "Slide block")
    for k, (sl, wd) in enumerate(zip(slide_shapes, wedge_shapes), start=1):
        b = sl.BoundingBox()
        comps.append(Comp(f"Slide {k}", sl.translate(cq.Vector(-b.xmin, -b.ymin, -b.zmin)), [(b.xmin, b.ymin, b.zmin)],
                          material=sm.get("grade") or ctx["core_mat"], hardness="", color="hard", size=(b.xlen, b.ylen, b.zlen), drawing="solid",
                          notes=["Moulding face of the slide (the undercut shape) to be cut by the designer from the part",
                                 f"Angle pin {math.degrees(ang):g}°, wear plates and lock as Slide mechanism"]))
        w = wd.BoundingBox()
        comps.append(Comp(f"Heel block {k}", wd.translate(cq.Vector(-w.xmin, -w.ymin, -w.zmin)), [(w.xmin, w.ymin, w.zmin)],
                          material=ctx["core_mat"], color="hard", size=(w.xlen, w.ylen, w.zlen), drawing="solid",
                          notes=["Locks the slide when the mould is closed"]))
    am = _line(ctx["lines"], "Slide mechanism")
    for k, pin in enumerate(pin_locs, start=1):
        b = pin.BoundingBox()
        comps.append(Comp(f"Angle pin {k}", pin.translate(cq.Vector(-b.xmin, -b.ymin, -b.zmin)), [(b.xmin, b.ymin, b.zmin)], kind="std",
                          make=am.get("make") or "", std=f"Angle pin Ø{apd:g} at {math.degrees(ang):g}°", size=(b.xlen, b.ylen, b.zlen),
                          color="std", drawing="none"))
    ctx["notes"].append(f"Slides: {len(slide_shapes)} slide(s) with heel blocks and {math.degrees(ang):g}° angle pins "
                        "(the undercut shape of each slide face is cut by the designer).")


def _slides_from_holes(ctx, n: int):
    import math
    R, comps, pl = ctx["rules"], ctx["comps"], ctx["pl"]
    ang, apd = math.radians(R("slide_angle_deg", 18)), R("angle_pin_d_mm", 16)
    made, groups = _side_slides(ctx)
    sm = _line(ctx["lines"], "Slide block")
    am = _line(ctx["lines"], "Slide mechanism")
    for k, m in enumerate(made, start=1):
        ux, uy = m["dir"]
        cx, cy = m["cell"]
        sl = m["slide"]
        b = sl.BoundingBox()
        comps.append(Comp(f"Slide {k}", sl.translate(cq.Vector(-b.xmin, -b.ymin, -b.zmin)), [(b.xmin, b.ymin, b.zmin)],
                          material=sm.get("grade") or ctx["core_mat"], hardness="", color="hard", size=(b.xlen, b.ylen, b.zlen),
                          drawing="solid",
                          notes=_slide_notes(m, ux, uy, ang)))
        e1, (s0, s1) = m["e1"], m["span"]
        ta = ctx["ta"]
        if ux:
            wd = _box(cx + ux * (e1 - 18), s0, m["z1"], cx + ux * (e1 + 30), s1, pl + min(ta * 0.9, m["z1"] - pl + 60))
            px, py = cx + ux * (e1 - 30), (s0 + s1) / 2
        else:
            wd = _box(s0, cy + uy * (e1 - 18), m["z1"], s1, cy + uy * (e1 + 30), pl + min(ta * 0.9, m["z1"] - pl + 60))
            px, py = (s0 + s1) / 2, cy + uy * (e1 - 30)
        cut(comps, ("A plate",), wd, "Heel block pocket")
        w = wd.BoundingBox()
        comps.append(Comp(f"Heel block {k}", wd.translate(cq.Vector(-w.xmin, -w.ymin, -w.zmin)), [(w.xmin, w.ymin, w.zmin)],
                          material=ctx["core_mat"], color="hard", size=(w.xlen, w.ylen, w.zlen), drawing="solid",
                          notes=["Locks the slide when the mould is closed"]))
        h0 = pl + (m["z1"] - pl) * 0.5
        top = (px - ux * math.tan(ang) * (pl + ta - h0), py - uy * math.tan(ang) * (pl + ta - h0), pl + ta)
        pin = _bar((px, py, h0), top, apd)
        cut(comps, ("A plate",), _bar((px, py, h0), top, apd + 1), "Angle pin bore")
        pb = pin.BoundingBox()
        comps.append(Comp(f"Angle pin {k}", pin.translate(cq.Vector(-pb.xmin, -pb.ymin, -pb.zmin)), [(pb.xmin, pb.ymin, pb.zmin)],
                          kind="std", make=am.get("make") or "", std=f"Angle pin Ø{apd:g} at {math.degrees(ang):g}°",
                          size=(pb.xlen, pb.ylen, pb.zlen), color="std", drawing="none"))
    per = len(groups)
    nh = sum(len(g["holes"]) for g in groups)
    ns = sum(1 for g in groups if g["shaped"])
    what = ([f"{nh} hole(s) through the side walls"] if nh else []) + \
        ([f"{ns} shaped from the part (groove, thread, hook)"] if ns else [])
    ctx["notes"].append(f"Slides: {per} per cavity for {' and '.join(what)}, each with its side core cut from the part, a "
                        f"heel block and a {math.degrees(ang):g}° angle pin.")
    scrape = sum(m["scrape"] for m in made) / max(len(ctx["cells"]), 1)
    if scrape > 0:
        ctx["notes"].append(f"Split slides: the part is scraped by {scrape:.1f} mm³ per cavity where the slides part "
                            "(a thread is flattened there by the designer, within slide_scrape_max_pct).")
    need = per + _open(ctx)[0]                  # owner's decision: a slide not shaped still counts in the cost
    if n != need:
        ctx["notes"].append(f"Designer review needed: the tool cost has {n} slide(s) per cavity, the 3D model needs {need} "
                            "(Tool features → slides per cavity).")


def _slide_notes(m, ux, uy, ang) -> list:
    move = f"Moves {'+' if (ux or uy) > 0 else '-'}{'X' if ux else 'Y'} on {math.degrees(ang):g}° angle pin"
    if m.get("stroke"):
        move += f", stroke {m['stroke']:g} mm"
    out = []
    if m["holes"]:
        out.append(f"Side core of {m['holes']} hole(s) through the side wall: the exact hole shape, from the part (stage 78d)")
    if m.get("shaped"):
        out.append("Side core shaped from the part (R6): the steel that locks the cavity (groove, thread, hook)"
                   + (f"; one of {m['ring']} pieces round the part" if m.get("ring") else ""))
    return out + [move + "; wear plates and lock as Slide mechanism"]


def _lifters(ctx):
    n = int(round(ctx["val"]("v:lifters_per_cavity", 0)))
    acts = ctx.get("actions")
    if acts is not None and ctx["part_type"] == "plastic":
        return _shaped_lifters(ctx, n, acts["lifters"])
    if n <= 0 or not ctx.get("ejection"):
        return
    R, comps, bb, cells, s = ctx["rules"], ctx["comps"], ctx["bb"], ctx["cells"], ctx["part"]
    lw, ang = R("lifter_w_mm", 12), math.radians(R("lifter_angle_deg", 8))
    z0 = ctx["z_ret"] + ctx["ej_ret_h"]
    made = []
    for cx, cy in cells:
        for k in range(min(n, 4)):
            ux, uy = [(1, 0), (-1, 0), (0, 1), (0, -1)][k]
            lx, ly = ux * (bb.xlen / 2 - lw * 1.5), uy * (bb.ylen / 2 - lw * 1.5)
            zs = [z for z in _hits(s, lx, ly) if z > ctx["pl"] - 1]
            if not zs:
                continue
            ztop = min(zs)
            h = ztop - z0
            off = math.tan(ang) * h
            bot = (cx + lx - ux * off, cy + ly - uy * off, z0)
            top = (cx + lx, cy + ly, ztop)
            rod = _bar(bot, top, lw)
            cut(comps, ("Core insert", "B plate", "Support plate"), _bar(bot, top, lw + 1), "Lifter bore")
            made.append(rod)
    lm = _line(ctx["lines"], "Lifter")
    for k, rod in enumerate(made, start=1):
        b = rod.BoundingBox()
        comps.append(Comp(f"Lifter {k}", rod.translate(cq.Vector(-b.xmin, -b.ymin, -b.zmin)), [(b.xmin, b.ymin, b.zmin)],
                          material=lm.get("grade") or ctx["core_mat"], color="hard", size=(b.xlen, b.ylen, b.zlen), drawing="solid",
                          notes=[f"Inclined {math.degrees(ang):g}°: moves inwards while ejecting; head shaped by the designer to the undercut"]))
    if made:
        ctx["notes"].append(f"Lifters: {len(made)} inclined lifter(s) {math.degrees(ang):g}° from the ejector retainer plate.")


def _shaped_lifters(ctx, n: int, lifters: list):
    """R6 part 2: each lifter = the core steel locked over an inside undercut (its head, shaped from the part) on an
    inclined bar beside the undercut, from the ejector retainer plate; it moves inwards by its stroke while the ejectors
    push (angle from the stroke and the ejector stroke)."""
    R, comps, cells = ctx["rules"], ctx["comps"], ctx["cells"]
    if not lifters:
        unshaped = _open(ctx)[1]
        if n > 0 and n != unshaped:
            ctx["notes"].append(f"Designer review needed: the tool cost has {n} lifter(s) per cavity, the 3D model needs "
                                f"{unshaped or 'none'} (Tool features → lifters per cavity).")
        return
    if not ctx.get("ejection"):
        ctx["notes"].append("Designer review needed: lifters are needed but this mould has no ejector plates.")
        return
    lw = R("lifter_w_mm", 12)
    z0 = ctx["z_ret"] + ctx["ej_ret_h"]
    lm = _line(ctx["lines"], "Lifter")
    k = 0
    for cx, cy in cells:
        for a in lifters:
            dx, dy = a["dir"]
            x0, y0, zf, x1, y1, _ = a["box"]
            ang = math.radians(a["angle_deg"])
            # the bar runs beside the undercut, on its inner side, up to the face the head sits on
            ex = (x0 if dx < 0 else x1 if dx > 0 else (x0 + x1) / 2) + dx * (lw / 2 + 0.5)
            ey = (y0 if dy < 0 else y1 if dy > 0 else (y0 + y1) / 2) + dy * (lw / 2 + 0.5)
            head = a["head"].translate(cq.Vector(cx, cy, 0))
            hz = head.BoundingBox().zmin
            top = (cx + ex, cy + ey, hz + min(5.0, head.BoundingBox().zlen / 2))
            h = top[2] - z0
            off = math.tan(ang) * h
            bot = (top[0] - dx * off, top[1] - dy * off, z0)
            body = head.fuse(_bar(bot, top, lw)).clean()
            cut(comps, ("Core insert",), head, "Lifter head pocket")
            cut(comps, ("Core insert", "B plate", "Support plate"), _bar(bot, top, lw + 1), "Lifter bore")
            b = body.BoundingBox()
            k += 1
            comps.append(Comp(f"Lifter {k}", body.translate(cq.Vector(-b.xmin, -b.ymin, -b.zmin)), [(b.xmin, b.ymin, b.zmin)],
                              material=lm.get("grade") or ctx["core_mat"], color="hard", size=(b.xlen, b.ylen, b.zlen),
                              drawing="solid",
                              notes=["Lifter head shaped from the part (R6): the core steel over the inside undercut",
                                     f"Inclined {a['angle_deg']:g}°: moves {a['stroke']:g} mm inwards "
                                     f"({'+' if (dx or dy) > 0 else '-'}{'X' if dx else 'Y'}) while ejecting"]))
    ctx["notes"].append(f"Lifters: {len(lifters)} per cavity, heads shaped from the part, on inclined bars from the ejector "
                        "retainer plate.")
    if n != len(lifters) + _open(ctx)[1]:
        ctx["notes"].append(f"Designer review needed: the tool cost has {n} lifter(s) per cavity, the 3D model needs "
                            f"{len(lifters) + _open(ctx)[1]} (Tool features → lifters per cavity).")


def _unscrew(ctx):
    """R6 stage 82b: an unscrewing core per thread inside the part (plastic): the threaded core steel, shaped from the
    part, on a shaft to a gear in a pocket under the core insert; driven by a rack and gear, an electric servo motor or a
    hydraulic motor (the drive of the tool cost: your choice under Tool features, else the rule)."""
    acts = ctx.get("actions")
    threads = (acts or {}).get("threads") or []
    val, notes, comps, cells, pl, R = ctx["val"], ctx["notes"], ctx["comps"], ctx["cells"], ctx["pl"], ctx["rules"]
    cost_cores = int(round(val("v:us_cores", 0)))
    if not threads:
        if cost_cores:
            notes.append(f"Designer review needed: the tool cost has {cost_cores} unscrewing core(s) per cavity, the 3D "
                         "model has no thread inside the part.")
        return
    from . import side_actions
    SR = side_actions.rules("plastic")
    drive = "rack" if val("v:us_rack", 0) else "servo" if val("v:us_servo", 0) else "hydraulic" if val("v:us_hyd", 0) else ""
    if not drive:
        drive, _ = side_actions.drive(len(cells), None, max(t["turns"] for t in threads))
    hb = ctx["hb"]
    gt = SR["unscrew_gear_t_mm"]
    z_gear = pl - hb - gt - 2                              # gear in a pocket at the top of the B plate, under the core insert
    gears = []
    for cx, cy in cells:
        for k, th in enumerate(threads, start=1):
            tx, ty = th["centre"]
            gx, gy = cx + tx, cy + ty
            steel = th["steel"].translate(cq.Vector(cx, cy, 0))
            sb = steel.BoundingBox()
            r_sh = max(6.0, 0.6 * th["r_out"])
            gd = SR["unscrew_gear_factor"] * 2 * th["r_out"]
            shaft = cq.Solid.makeCylinder(r_sh, sb.zmin - z_gear + 1, cq.Vector(gx, gy, z_gear))
            gear = cq.Solid.makeCylinder(gd / 2, gt, cq.Vector(gx, gy, z_gear))
            body = steel.fuse(shaft).clean()
            cut(comps, ("Core insert",), steel, "Unscrewing core pocket")
            cut(comps, ("Core insert", "B plate"), cq.Solid.makeCylinder(r_sh + 0.5, sb.zmin - z_gear + 2,
                                                                         cq.Vector(gx, gy, z_gear - 1)), "Unscrewing core bore")
            cut(comps, ("B plate", "Core insert"), cq.Solid.makeCylinder(gd / 2 + 3, gt + 4, cq.Vector(gx, gy, z_gear - 2)),
                "Gear pocket")
            b = body.BoundingBox()
            comps.append(Comp(f"Unscrewing core {len(gears) + 1}", body.translate(cq.Vector(-b.xmin, -b.ymin, -b.zmin)),
                              [(b.xmin, b.ymin, b.zmin)], material="H13 (1.2344)", color="hard", size=(b.xlen, b.ylen, b.zlen),
                              drawing="solid",
                              notes=[f"Threaded core shaped from the part (R6): pitch {th['pitch']:g} mm, thread length "
                                     f"{th['length']:g} mm, turns out {th['turns']:g} turns",
                                     "The part must be held against turning (ribs or knurl on the cavity side): check"]))
            comps.append(Comp(f"Unscrewing gear {len(gears) + 1} Ø{gd:.0f}", gear.translate(cq.Vector(-gx + gd / 2, -gy + gd / 2, -z_gear)),
                              [(gx - gd / 2, gy - gd / 2, z_gear)], kind="std", std=f"Spur gear Ø{gd:.0f} × {gt:g}, bearings",
                              size=(gd, gd, gt), color="std", drawing="none"))
            gears.append((gx, gy, gd, th))
    turns = max(g[3]["turns"] for g in gears)
    if drive == "rack":
        # the rack drives a pinion on the shaft of a step-up drive gear, which turns the core gear
        dp, up = SR["unscrew_pinion_d_mm"], SR["unscrew_step_up"]
        travel = side_actions.rack_travel(turns)
        racks: dict = {}
        for k, (gx, gy, gd, th) in enumerate(gears, start=1):
            dD = gd * up
            sx, sy = gx, gy + (gd + dD) / 2
            drive_gear = cq.Solid.makeCylinder(dD / 2, gt, cq.Vector(sx, sy, z_gear))
            pinion = cq.Solid.makeCylinder(dp / 2, gt, cq.Vector(sx, sy, z_gear - gt - 2))
            cut(comps, ("B plate",), cq.Solid.makeCylinder(dD / 2 + 3, 2 * gt + 6, cq.Vector(sx, sy, z_gear - gt - 4)),
                "Step-up gear pocket")
            dg = drive_gear.fuse(pinion).clean()
            b = dg.BoundingBox()
            comps.append(Comp(f"Step-up gear {k} Ø{dD:.0f} / pinion Ø{dp:g}", dg.translate(cq.Vector(-b.xmin, -b.ymin, -b.zmin)),
                              [(b.xmin, b.ymin, b.zmin)], kind="std", std=f"Step-up gear Ø{dD:.0f} with pinion Ø{dp:g}, "
                              f"ratio {up:g}, on bearings", size=(b.xlen, b.ylen, b.zlen), color="std", drawing="none"))
            racks.setdefault(round(sy + dp / 2, 1), []).append(sx)
        for k, (ry, xs) in enumerate(sorted(racks.items()), start=1):
            x0, x1 = min(xs) - dp, max(xs) + dp + travel
            z0 = z_gear - gt - 2
            rack = _box(x0, ry, z0, x1, ry + 20, z0 + gt)
            cut(comps, ("B plate",), _box(x0 - 2, ry - 1, z0 - 2, x1 + 2, ry + 22, z0 + gt + 2), "Rack slot")
            rb = rack.BoundingBox()
            comps.append(Comp(f"Unscrewing rack {k}", rack.translate(cq.Vector(-rb.xmin, -rb.ymin, -rb.zmin)),
                              [(rb.xmin, rb.ymin, rb.zmin)], kind="std", std=f"Rack {rb.xlen:.0f} mm with guide, travel "
                              f"{travel:.0f} mm, driven by the mould opening", size=(rb.xlen, rb.ylen, rb.zlen), color="std",
                              drawing="none"))
        opening = mould_systems.value(ctx["systems"], "opening_stroke", None)
        if opening and travel > opening:
            notes.append(f"Designer review needed: the unscrewing rack must travel {travel:.0f} mm ({turns:g} turns, pinion "
                         f"Ø{dp:g}, step-up {up:g}) but the mould opens only {opening:.0f} mm: choose a motor drive under "
                         "Tool features, or a longer opening.")
    else:
        md_, ml = (80.0, 160.0) if drive == "servo" else (100.0, 120.0)
        mx = ctx["L"] / 2
        motor = cq.Solid.makeCylinder(md_ / 2, ml, cq.Vector(mx, 0, z_gear + gt / 2), cq.Vector(1, 0, 0))
        mb = motor.BoundingBox()
        comps.append(Comp("Unscrewing motor (" + ("electric servo" if drive == "servo" else "hydraulic") + ")",
                          motor.translate(cq.Vector(-mb.xmin, -mb.ymin, -mb.zmin)), [(mb.xmin, mb.ymin, mb.zmin)], kind="std",
                          std=side_actions.DRIVES[drive] + ", mounted on the mould side, drive pinion to the gears",
                          size=(mb.xlen, mb.ylen, mb.zlen), color="std", drawing="none"))
    notes.append(f"Unscrewing: {len(threads)} threaded core(s) per cavity shaped from the part, {turns:g} turns; drive: "
                 f"{side_actions.DRIVES[drive]}.")
    if cost_cores != len(threads):
        notes.append(f"Designer review needed: the tool cost has {cost_cores} unscrewing core(s) per cavity, the 3D model "
                     f"needs {len(threads)}.")


# ---------- EPS ----------

def _eps(ctx):
    R, comps, bb, pl, cells, s = ctx["rules"], ctx["comps"], ctx["bb"], ctx["pl"], ctx["cells"], ctx["part"]
    L, W = ctx["L"], ctx["W"]
    ch, wall, back = R("steam_chamber_mm", 120), R("steam_chamber_wall_mm", 20), R("steam_back_plate_mm", 15)
    z_top = pl + ctx["ta"]
    z_bot = pl - ctx["tb"]
    for name, z in (("Steam chamber frame (cavity side)", z_top), ("Steam chamber frame (core side)", z_bot - ch)):
        frame = _box(-L / 2, -W / 2, 0, L / 2, W / 2, ch).cut(_box(-L / 2 + wall, -W / 2 + wall, -1, L / 2 - wall, W / 2 - wall, ch + 1))
        comps.append(Comp(name, frame.translate(cq.Vector(L / 2, W / 2, 0)), [(-L / 2, -W / 2, z)], material=ctx["base_mat"],
                          color="plate", size=(L, W, ch), drawing="solid", notes=["Steam chamber; steam, drain and cooling valves on its sides"]))
    for name, z in (("Steam chamber back plate (cavity side)", z_top + ch), ("Steam chamber back plate (core side)", z_bot - ch - back)):
        comps.append(Comp(name, _box(0, 0, 0, L, W, back), [(-L / 2, -W / 2, z)], material=ctx["base_mat"], color="shoe",
                          size=(L, W, back), drawing="solid"))
    place = ctx.get("place") or {}                                          # Next Rev. of Simulation 2: the guns moved
    guns = mould_systems.value(ctx.get("systems"), "fill_guns", None)       # stage 46: fill guns per cavity by formula
    if guns is None:
        nfill = int(_line(ctx["lines"], "Fill gun").get("quantity") or len(cells))
        per = max(1, round(nfill / max(len(cells), 1)))
    else:
        per = max(1, int(round(guns)))
    idd = R("injector_d_mm", 20)
    locs, gates = [], []
    for cx, cy in cells:
        cols_ = max(1, int(math.ceil(math.sqrt(per))))
        for k in range(per):
            fx = ((k % cols_) + 0.5) / cols_ - 0.5
            fy = ((k // cols_) + 0.5) / max(1, math.ceil(per / cols_)) - 0.5
            x, y = cx + fx * bb.xlen * 0.6 + float(place.get("dx") or 0), cy + fy * bb.ylen * 0.6 + float(place.get("dy") or 0)
            zs = _hits(s, x - cx, y - cy)
            if not zs:
                continue
            zt = max(zs)
            cut(comps, ("Cavity insert", "A plate"), _bar((x, y, zt - 0.01), (x, y, z_top + 0.01), idd + 1), "Fill injector bore")
            locs.append((x, y, zt))
            gates.append({"cell": (cx, cy), "x": x - cx, "y": y - cy, "z": zt, "kind": "fill gun"})
    ctx["gates"] = gates
    fl = _line(ctx["lines"], "Fill gun")
    if locs:
        h = z_top + ch - min(z for _, _, z in locs)
        comps.append(Comp(f"Fill injector Ø{idd:g}", cq.Solid.makeCylinder(idd / 2, h), locs, kind="std", make=fl.get("make") or "",
                          std=f"EPS fill injector (fill gun) Ø{idd:g}", size=(idd, idd, h), color="std", drawing="none"))
    # stage 46: pneumatic ejectors from the core-side chamber to the part (count and stroke: Mould systems)
    nej = mould_systems.value(ctx.get("systems"), "eps_ejectors", None)
    elocs = []
    if nej:
        per = max(1, int(round(nej)))
        ed = R("ejector_pin_d_mm", 20)
        cols_ = max(1, int(math.ceil(math.sqrt(per))))
        rows_ = max(1, math.ceil(per / cols_))
        for cx, cy in cells:
            for k in range(per):
                x = ((k % cols_) + 0.5) / cols_ - 0.5
                y = ((k // cols_) + 0.5) / rows_ - 0.5
                x, y = x * bb.xlen * 0.7, y * bb.ylen * 0.7
                zs = _hits(s, x, y)
                if not zs:
                    continue
                zb = min(zs)
                cut(comps, ("Core insert", "B plate"), _bar((cx + x, cy + y, z_bot - 0.01), (cx + x, cy + y, zb + 0.01), ed + 1), "Pneumatic ejector bore")
                elocs.append((cx + x, cy + y, zb))
        if elocs:
            h = min(z for _, _, z in elocs) - (z_bot - ch / 2)
            comps.append(Comp(f"Pneumatic ejector Ø{ed:g}", cq.Solid.makeCylinder(ed / 2, h), [(x, y, z - h) for x, y, z in elocs], kind="std",
                              std=f"Pneumatic ejector Ø{ed:g}, stroke {mould_systems.value(ctx.get('systems'), 'eject_stroke', 0):.0f} mm, with air ejection",
                              size=(ed, ed, h), color="std", drawing="none"))
            ctx["notes"].append(f"EPS ejection: {len(elocs)} pneumatic ejector(s) Ø{ed:g} from the core-side chamber, air ejection through the vents.")
    vd, vp = R("vent_d_mm", 8), R("vent_pitch_mm", 25)
    vlocs = []
    # 31 Dec 2026 (separate inserts, Step 4): a steam vent keeps clear of the thin pins of the blocks, as an ejector pin does in a
    # plastic mould, so that a pin can be made separate (its shank and shoulder need the room behind it)
    from . import separate_inserts
    cx0, cy0 = cells[0]
    thin = {}
    for name, up, face in (("Core insert", 1, bb.zmin), ("Cavity insert", -1, bb.zmax)):
        c = next((c for c in comps if c.kind == "made" and c.name == name), None)
        q = c.locs[0] if c else None
        thin[up] = separate_inserts.feet(c.shape.translate(cq.Vector(q[0] - cx0, q[1] - cy0, q[2])), face, up, "eps") if c else []
    for cx, cy in cells:
        nx, ny = max(1, int(bb.xlen // vp)), max(1, int(bb.ylen // vp))
        for i in range(nx):
            for j in range(ny):
                x = bb.xmin + (i + 0.5) * bb.xlen / nx
                y = bb.ymin + (j + 0.5) * bb.ylen / ny
                zs = _hits(s, x, y)
                # the whole vent lies on one flat face, not half under a core pin or over an edge
                rim = [_hits(s, x + dx * vd / 2, y + dy * vd / 2) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
                flat = lambda f: all(q and abs(f(q) - f(zs)) < 0.5 for q in rim)
                if zs:
                    if flat(max) and all(math.dist((cx + x, cy + y), q[:2]) > (vd + idd) / 2 + 3 for q in locs) and \
                            separate_inserts.clear_of(x, y, vd, thin[-1], "eps"):
                        vlocs.append((cx + x, cy + y, max(zs)))
                    if flat(min) and all(math.dist((cx + x, cy + y), q[:2]) > (vd + R("ejector_pin_d_mm", 20)) / 2 + 3 for q in elocs) and \
                            separate_inserts.clear_of(x, y, vd, thin[1], "eps"):
                        vlocs.append((cx + x, cy + y, min(zs) - 6))          # a vent never cuts into an ejector or a fill gun
    vl = _line(ctx["lines"], "Steam vent")
    if vlocs:
        comps.append(Comp(f"Steam vent Ø{vd:g}", cq.Solid.makeCylinder(vd / 2, 6), vlocs, kind="std", make=vl.get("make") or "",
                          std=f"Steam vent plug Ø{vd:g} (slotted, stainless), pitch {vp:g} mm on the cavity and core faces",
                          size=(vd, vd, 6), color="std", drawing="none"))
    ctx["stack"] += 2 * (ch + back)
    ctx["notes"].append(f"EPS: steam chambers {ch:g} mm with back plates on both halves, {len(locs)} fill injector(s), "
                        f"{len(vlocs)} steam vents at {vp:g} mm pitch.")


# ---------- blow moulding ----------

def _blow(ctx):
    R, comps, bb, s, cells, pl = ctx["rules"], ctx["comps"], ctx["bb"], ctx["part"], ctx["cells"], ctx["pl"]
    along_x = bb.xlen >= bb.ylen
    from .mould_design import _section_area_axis
    a0 = _section_area_axis(s, "x" if along_x else "y", 0.03)
    a1 = _section_area_axis(s, "x" if along_x else "y", 0.97)
    neck_low = a0 <= a1
    nl, bl = R("neck_insert_mm", 30), R("base_insert_mm", 25)
    zl, zh = pl - ctx["hb"], pl + ctx["ha"]
    # the inside of the bottle is air: the neck is opened with its own bore, then the steel the part encloses is taken out
    ax, tip0 = (1 if neck_low else -1), (bb.xmin if neck_low else bb.xmax) if along_x else (bb.ymin if neck_low else bb.ymax)
    at = lambda u: cq.Vector(u, 0, pl) if along_x else cq.Vector(0, u, pl)
    rn = min(s.distance(cq.Vertex.makeVertex(*at(tip0 + ax * u).toTuple())) for u in (1, nl / 2, nl))
    for cx, cy in cells:
        if rn > 0.5:
            cut(comps, ("Cavity insert", "Core insert"),
                cq.Solid.makeCylinder(rn + 0.02, nl + 2, at(tip0 - ax), cq.Vector(ax, 0, 0) if along_x else cq.Vector(0, ax, 0)).translate(cq.Vector(cx, cy, 0)))
    for c in comps:
        if c.kind == "made" and c.name.startswith(("Cavity insert", "Core insert")) and len(c.shape.Solids()) > 1:
            c.shape = max(c.shape.Solids(), key=lambda x: x.Volume())
    made = []
    for k, (cx, cy) in enumerate(cells, start=1):
        lo = (bb.xmin if along_x else bb.ymin)
        hi = (bb.xmax if along_x else bb.ymax)
        for name, at_lo, length in (("Neck insert", neck_low, nl), ("Base (push-up) insert", not neck_low, bl)):
            if along_x:
                x0 = (cx - ctx["il"] / 2) if at_lo else (cx + hi - length)
                x1 = (cx + lo + length) if at_lo else (cx + ctx["il"] / 2)
                box = _box(x0, cy - ctx["iw"] / 2, zl, x1, cy + ctx["iw"] / 2, zh)
            else:
                y0 = (cy - ctx["iw"] / 2) if at_lo else (cy + hi - length)
                y1 = (cy + lo + length) if at_lo else (cy + ctx["iw"] / 2)
                box = _box(cx - ctx["il"] / 2, y0, zl, cx + ctx["il"] / 2, y1, zh)
            # one half in each mould half (it opens at the parting plane), with the cooling channels of the block it is cut from
            for half in ("Cavity insert", "Core insert"):
                parts = [x for c in comps if c.kind == "made" and c.name.startswith(half) for q in c.locs
                         for x in c.shape.translate(cq.Vector(*q)).intersect(box).Solids()]
                if parts:
                    made.append((f"{name} ({'cavity' if half.startswith('Cav') else 'core'} half)" + (f" {k}" if len(cells) > 1 else ""), max(parts, key=lambda x: x.Volume())))
            cut(comps, ("Cavity insert", "Core insert"), box, f"{name} seat")
    for name, ins in made:
        b = ins.BoundingBox()
        comps.append(Comp(name, ins.translate(cq.Vector(-b.xmin, -b.ymin, -b.zmin)),
                          [(b.xmin, b.ymin, b.zmin)], material=ctx["core_mat"], color="hard", size=(b.xlen, b.ylen, b.zlen),
                          drawing="solid", notes=["Cooled; vents at the parting line"]))
    # the blow nozzle reaches the neck from outside the mould, through a channel in both plates
    bp = R("blow_pin_d_mm", 20)
    k, edge = (0, ctx["L"] / 2) if along_x else (1, ctx["W"] / 2)
    side = -1 if neck_low else 1
    neck = (bb.xmin if neck_low else bb.xmax) if along_x else (bb.ymin if neck_low else bb.ymax)
    front = [c[k] for c in cells if abs(c[k] * side - max(x[k] * side for x in cells)) < 0.1][0]
    locs = [c for c in cells if abs(c[k] - front) < 0.1]                       # the cavities on the edge the nozzle comes from
    out = side * (edge + 30)
    tip = front + neck - side * 5
    d_ = cq.Vector(-side, 0, 0) if along_x else cq.Vector(0, -side, 0)
    comps.append(Comp(f"Blow pin / stretch rod Ø{bp:g}", cq.Solid.makeCylinder(bp / 2, abs(out - tip), cq.Vector(0, 0, 0), d_),
                      [((out, c[1], pl) if along_x else (c[0], out, pl)) for c in locs], kind="std",
                      std="Blow nozzle with stretch rod", size=(bp, bp, abs(out - tip)), color="std", drawing="none"))
    if len(locs) < len(cells):
        ctx["notes"].append("Designer review needed: the necks of the inner cavities are not at the edge of the mould: turn the cavities or use one row.")
    ctx["notes"].append(f"Blow mould: neck insert ({nl:g} mm) and base push-up insert ({bl:g} mm) per cavity, blow nozzle / stretch rod at the neck.")
