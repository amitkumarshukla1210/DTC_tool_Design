"""Support pillars under the B plate of a mould (roadmap stage 78c, FEA fail → Fix tool design → Rev n+1).

What the flow check found (plastic sample, 1 cavity, 80 t): the strength check failed the B plate (core side) at 0.152 mm
against 0.05 mm, and the software offered no correction (stage 78a corrects only the bottom shoe of a sheet-metal die).

Root cause: the B plate (with the support plate) rests only on the two spacer blocks along its long edges and spans the
ejector box in between with nothing under its middle; the mould base is chosen by size only, so nothing sizes that span
for the clamp force. It is the same cause as the bottom shoe of stage 78a.
The FEA rests the B plate on the spacer-block strips and on a circle per pillar of d/2 + the support plate thickness: the
pillar pushes on the support plate, which spreads the load at 45° to the B plate (no support plate: the pillar's face).

The fix is what a mould maker does: support pillars (round, mould_support_pillar_d_mm) standing on the bottom clamp plate
inside the ejector box, through clearance holes in the ejector plates, under the support plate (or the B plate when there
is none). They go in rows along the long side of the mould, clear of the ejector pins, the return pins and the ejector
rod (mould_support_gap_mm), at most mould_support_pitch_mm apart along a row; one row more is added until the estimated
deflection (~ span³) is within mould_fix_target × the limits, at most mould_support_max_rows. The limits of the check are
not changed. Each correction is stored on the part (tool_inputs.mould_support) as the next tool design revision with its
reason and the run it came from; the tool cost gets the pillars as a BOM line, the tool design is made again with them,
and the FEA rests the B plate on the spacer blocks and on the pillars. All rules are Mould & die database → Design rules
(plastic and die_casting, EXAMPLE values)."""

from __future__ import annotations

import math

from . import mould_db

EX = "EXAMPLE - replace with your mould-shop practice"
TYPES = ("plastic", "die_casting")
RULES = (
    ("mould_support_pillar_d_mm", 40.0, "mm", "B-plate support (stage 78c): diameter of a support pillar under the B plate"),
    ("mould_support_gap_mm", 8.0, "mm", "B-plate support (stage 78c): clear gap between a support pillar and an ejector pin, return "
                                        "pin or the ejector rod (they pass through the ejector plates)"),
    ("mould_support_pitch_mm", 120.0, "mm", "B-plate support (stage 78c): largest distance between support pillars along a row"),
    ("mould_support_max_rows", 8.0, "rows", "B-plate support (stage 78c): most rows of support pillars across the ejector box"),
    ("mould_support_d_step_mm", 10.0, "mm", "B-plate support (stage 78c): a pillar is made larger in steps of this when no row can be added"),
    ("mould_support_d_max_mm", 70.0, "mm", "B-plate support (stage 78c): largest support pillar the correction may give"),
    ("mould_fix_target", 1.0, "-", "B-plate support (stage 78c): the correction aims at this share of the FEA limits (1 = the limits)"),
    ("mould_b_plate_step_mm", 10.0, "mm", "B-plate fix (stage 78c, Fix until pass): when no more pillars help, the B plate is made "
                                          "thicker in steps of this"),
    ("mould_b_plate_max_add_mm", 60.0, "mm", "B-plate fix (stage 78c, Fix until pass): most the B plate may be made thicker than the "
                                             "mould base's own B plate; then the next bigger mould base is tried"),
)
BOM = {"element": "Support pillar (under the B plate)", "category": "made", "quantity_rule": "pil_count",
       "material_code": "C45 / S50C", "weight_rule": "0.7854 * pil_d_mm * pil_d_mm * pil_h_mm * density / 1e6", "operations": "",
       "notes": EX + " Stage 78c: support pillars put under the B plate by the FEA correction (0 until a correction adds them)."}
BOM_PLATE = {"element": "B plate extra thickness", "category": "made", "quantity_rule": "min(1, bplate_extra_mm)",
             "material_code": "C45 / S50C", "weight_rule": "base_l * base_w * bplate_extra_mm * density / 1e6", "operations": "",
             "notes": EX + " Stage 78c: steel added to the mould base's B plate by the FEA correction (0 until a correction adds it)."}
B_PLATE = "b plate"


class SupportError(ValueError):
    pass


def seed() -> dict:
    """Add the Design rules and the BOM row of stage 78c when missing (idempotent; your rows are never changed)."""
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    added = 0
    for pt in TYPES:
        for name, value, unit, desc in RULES:
            if (pt, name) not in have:
                d["design_rules"].append({"part_type": pt, "parameter": name, "value": value, "text": "", "unit": unit,
                                          "description": desc, "is_example": True})
                added += 1
    have = {(r["part_type"], r["element"]) for r in d["bom_elements"]}
    for pt in TYPES:
        for row in (BOM, BOM_PLATE):
            if (pt, row["element"]) not in have:
                d["bom_elements"].append({"part_type": pt, "unit_cost_rule": "0", "process_code": "", "hours_rule": "0",
                                          "amount_rule": "0", "make": "", "std_part": "", "price_each_inr": 0, "is_example": True} | row)
                added += 1
    if added:
        mould_db.write(d)
    return {"added": added}


def rules(part_type: str) -> dict:
    r = mould_db.design_rules(part_type)
    missing = [k for k, *_ in RULES if k not in r or r[k].get("value") in (None, "")]
    if missing:
        raise SupportError(f"Mould & die database → Design rules has no {', '.join(missing)} for {part_type}.")
    out = {k: float(r[k]["value"]) for k, *_ in RULES}
    out["is_example"] = any(bool(r[k].get("is_example")) for k, *_ in RULES)
    return out


# ---------- where the pillars go ----------

def _clear(x, y, r, keep, gap) -> bool:
    return all(math.hypot(x - kx, y - ky) >= r + kr + gap - 1e-6 for kx, ky, kr in keep)


def _row(y: float, box: dict, d: float, R: dict) -> list:  # noqa: C901
    """Pillars along one row (y = const): evenly at most mould_support_pitch_mm apart inside the ejector box, each moved
    along the row to the nearest clear spot (ejector pins, return pins, rod); a spot with no clear place is left out."""
    r = d / 2
    x0, x1 = box["x0"] + r + R["mould_support_gap_mm"], box["x1"] - r - R["mould_support_gap_mm"]
    if x1 < x0:
        return []
    n = max(2, math.ceil((x1 - x0) / R["mould_support_pitch_mm"]) + 1)
    out = []
    for i in range(n):
        x = x0 + (x1 - x0) * i / (n - 1)
        for dx in sorted({0.0, *[s * k for k in range(1, 40) for s in (2.5, -2.5)]}, key=abs):
            if x0 - 1e-6 <= x + dx <= x1 + 1e-6 and _clear(x + dx, y, r, box["keep_out"], R["mould_support_gap_mm"]) \
                    and all(abs(x + dx - px) >= d + R["mould_support_gap_mm"] for px, _ in out):
                out.append((round(x + dx, 2), y))
                break
    return out


def _span(box: dict, ys: list) -> float:
    edges = [box["y0"]] + sorted(ys) + [box["y1"]]
    return max(b - a for a, b in zip(edges, edges[1:]))


def place(box: dict, rows: int, R: dict, d: float | None = None) -> tuple[list, float]:
    """(pillars [(x, y)] in mould coordinates, largest span across the B plate) with up to `rows` rows: each row is put
    where it shortens the largest span most (every 2.5 mm across the box is tried, a row only where a pillar fits clear of
    the ejector pins, return pins and rod - e.g. between the pin field and the spacer blocks)."""
    d = d or R["mould_support_pillar_d_mm"]
    lo, hi = box["y0"] + d / 2, box["y1"] - d / 2
    cand = {}
    y = lo
    while y <= hi + 1e-6:
        row = _row(round(y, 2), box, d, R)
        if row:
            cand[round(y, 2)] = row
        y += 2.5
    def cost(ys):                       # bending grows with span³: the sum over the spans, so one side may be done first
        edges = [box["y0"]] + sorted(ys) + [box["y1"]]
        return sum((b - a) ** 3 for a, b in zip(edges, edges[1:]))
    chosen = []
    for _ in range(rows):
        best = None
        for yc in cand:
            if any(abs(yc - y_) < d + R["mould_support_gap_mm"] for y_ in chosen):
                continue
            c_ = cost(chosen + [yc])
            if best is None or c_ < best[0] - 1e-6 or (abs(c_ - best[0]) < 1e-6 and abs(yc) < abs(best[1])):
                best = (c_, yc)
        if best is None or (chosen and best[0] >= cost(chosen) - 1e-6):
            break
        chosen.append(best[1])
    pts = [p for y_ in sorted(chosen) for p in cand[y_]]
    return pts, _span(box, chosen)


# ---------- on the part ----------

def current(tool_inputs: dict | None) -> dict:
    s = (tool_inputs or {}).get("mould_support") or {}
    return {"rev": int(s.get("rev") or 0), "pillars": [tuple(p) for p in s.get("pillars") or []], "d_mm": float(s.get("d_mm") or 0),
            "h_mm": float(s.get("h_mm") or 0), "span_mm": float(s.get("span_mm") or 0), "rows": int(s.get("rows") or 0),
            "b_plate_mm": float(s.get("b_plate_mm") or 0), "base": str(s.get("base") or ""),
            "history": list(s.get("history") or [])}


def validate(v) -> dict | None:
    if v in (None, "", {}):
        return None
    if not isinstance(v, dict):
        raise SupportError("mould_support must be an object.")
    pts = [[float(x), float(y)] for x, y in (v.get("pillars") or [])]
    d = float(v.get("d_mm") or 0)
    if pts and d <= 0:
        raise SupportError("mould_support: a support pillar needs a diameter.")
    bp = float(v.get("b_plate_mm") or 0)
    if bp < 0:
        raise SupportError("mould_support: the B plate thickness cannot be negative.")
    return {"rev": int(v.get("rev") or 0), "pillars": pts, "d_mm": d, "h_mm": float(v.get("h_mm") or 0),
            "span_mm": float(v.get("span_mm") or 0), "rows": int(v.get("rows") or 0), "b_plate_mm": bp,
            "base": str(v.get("base") or ""), "history": list(v.get("history") or [])[-50:]}


def b_plate_of(des: dict):
    return next((c for c in des["components"] if c.name.lower().startswith(B_PLATE)), None)


def fea_support(des: dict, rails_w: float):
    """What the FEA rests the B plate on: the two spacer-block strips plus the pillars, in B-plate coordinates (origin at its
    corner) - hashable, so the same plate on the same support is solved once."""
    box, pts = des.get("ejector_box"), des.get("support_pillars") or []
    if not box or not pts:
        return rails_w
    # the pillar pushes on the support plate, which spreads its load at 45° to the B plate above it: the B plate is held on
    # a circle of d/2 + support plate thickness (no support plate: the pillar's own face)
    sp = next((c for c in des["components"] if c.name == "Support plate"), None)
    r = float(des["support_pillar_d"]) / 2 + (float(sp.size[2]) if sp else 0.0)
    return ("pillars", float(rails_w), tuple((round(x + box["L"] / 2, 2), round(y + box["W"] / 2, 2), r) for x, y in pts))


def refit(box: dict, sup: dict, part_type: str) -> dict | None:
    """New places for stored pillars that do not fit the mould any more: the base or the ejector pins changed after the correction (a new
    part revision, cavities, rules), so a pillar stands in a pin, outside the ejector box or leaves a wider span. None = they fit."""
    R, d = rules(part_type), float(sup["d_mm"])
    pts, r = [tuple(p) for p in sup["pillars"]], d / 2
    ys = sorted({round(y, 2) for _, y in pts})
    inside = all(box["x0"] <= x - r and x + r <= box["x1"] and box["y0"] <= y - r and y + r <= box["y1"] for x, y in pts)
    if inside and all(_clear(x, y, r, box["keep_out"], 0.0) for x, y in pts) and _span(box, ys) <= max(float(sup.get("span_mm") or 0), 1) + 5:
        return None
    new, span = place(box, max(1, int(sup.get("rows") or len(ys))), R, d)
    return {"pillars": [list(p) for p in new], "span_mm": round(span, 1), "h_mm": box["h"]}


def apply_design(des: dict, sup: dict | None) -> dict:
    """The mould design with its stored correction: support pillars on the bottom clamp plate, under the support plate,
    through clearance holes in the ejector plates; notes and item numbers follow."""
    import cadquery as cq

    from .tool_design import Comp
    box = des.get("ejector_box")
    if not sup or not sup.get("pillars") or not box:
        return des | {"design_rev": int((sup or {}).get("rev") or 0)}
    d, h, rev = float(sup["d_mm"]), float(box["h"]), int(sup.get("rev") or 0)
    moved = refit(box, sup, des.get("part_type") or "plastic")
    if moved and not moved["pillars"]:
        return des | {"design_rev": rev, "notes": list(des.get("notes") or []) + [
            "Designer review needed: the support pillars of the FEA correction find no clear place between the ejector pins any more."]}
    if moved:
        sup = sup | moved
    pts = [tuple(p) for p in sup["pillars"]]
    comps = list(des["components"])
    for c in comps:
        if c.name in ("Ejector plate", "Ejector retainer plate"):
            ox, oy, oz = c.locs[0]
            for x, y in pts:
                lx, ly = x - ox, y - oy
                c.shape = c.shape.cut(cq.Workplane("XY").workplane(offset=-0.01).center(lx, ly).circle(d / 2 + 1)
                                      .extrude(float(c.size[2]) + 0.02).val())
                c.holes = list(c.holes or []) + [{"x": round(lx, 2), "y": round(ly, 2), "d": d + 2, "kind": "thru",
                                                  "label": f"Ø{d + 2:g} support pillar clearance", "depth": None, "top": True}]
    pil = Comp(f"Support pillar Ø{d:g} × {h:g}", cq.Workplane("XY").circle(d / 2).extrude(h).val(),
               [(x, y, float(box["z_floor"])) for x, y in pts], kind="made", material="C45 / S50C", color="shoe", size=(d, d, h),
               drawing="solid", notes=[f"Under the {'support plate' if any(c.name == 'Support plate' for c in comps) else 'B plate'}, "
                                       f"on the bottom clamp plate, through the ejector plates (FEA correction, tool design Rev{rev:02d})",
                                       "Both ends ground; length = spacer block height (same tolerance)"])
    last_made = max(i for i, x in enumerate(comps) if x.kind == "made")
    comps.insert(last_made + 1, pil)
    order = [x for x in comps if x.kind == "made"] + [x for x in comps if x.kind == "std"] + [x for x in comps if x.kind == "ref"]
    for i, x in enumerate(order, start=1):
        x.no = f"{i:02d}" if x.kind != "ref" else "REF"
    notes = list(des.get("notes") or []) + [
        f"FEA correction (tool design Rev{rev:02d}): {len(pts)} support pillars Ø{d:g} in {sup.get('rows', 0)} row(s) under the B plate "
        f"(largest span {sup.get('span_mm', 0):.0f} mm), through the ejector plates; shut height unchanged."]
    if moved:
        notes.append("The mould base or the ejector pins changed after the FEA correction: the support pillars were placed again. Run the strength check again.")
        des = des | {"support_refit": moved}
    return des | {"components": order, "notes": notes, "support_pillars": pts, "support_pillar_d": d, "design_rev": rev}


def propose(part_id: int, only: set | None = None) -> dict:
    """What the correction would change for a B plate over a limit in the latest check of the current tool design."""
    from . import fea, register
    d, rev, designs = register.tool_designs(part_id)
    cur = current(d.get("tool_inputs"))
    # stage 80 R5 (flow check plastic_low): a mould fix (Rev01) and these corrections count ONE tool design revision; the FEA
    # run is compared with that revision, not with the pillars' own count (else every run looked old: no correction offered)
    from . import mould_fix
    cur_rev = mould_fix.design_rev(d.get("tool_inputs"))
    runs = fea.to_correct(fea.runs_now(part_id, rev["rev"], designs, cur_rev), part_id, only)
    out, stopped = [], []
    for _, des in designs:
        pt = des.get("part_type") or ""
        if pt not in TYPES or not des.get("ejector_box"):
            continue
        c = b_plate_of(des)
        run = runs.get((des["key"], c.no)) if c else None
        if not c or not run or run.get("failed") or run.get("ok") or int(run.get("design_rev") or 0) != cur_rev:
            continue
        R, lim, box = rules(pt), fea.rules(pt), des["ejector_box"]
        if des.get("support_refit"):                 # the pillars as they stand in this design
            cur = cur | des["support_refit"] | {"pillars": [tuple(p) for p in des["support_refit"]["pillars"]]}
        if run.get("limit_stress_mpa"):              # stage 78c R3: the allowed stress of the B plate's own steel
            lim = dict(lim, fea_allow_stress_mpa=float(run["limit_stress_mpa"]))
        span0 = cur["span_mm"] or (box["y1"] - box["y0"])
        tgt = R["mould_fix_target"]
        d0, s0 = float(run["max_deflection_mm"]), float(run["max_von_mises_mpa"])
        # candidates, least steel first: more rows of pillars of the present size, then larger pillars (in steps) on as many
        # rows as fit; the first one whose estimate is within the target wins, else the one with the best estimate
        dia0 = cur["d_mm"] or R["mould_support_pillar_d_mm"]
        sp = next((x for x in des["components"] if x.name == "Support plate"), None)
        spread = float(sp.size[2]) if sp else 0.0
        cands = [(r_, dia0) for r_ in range(1, int(R["mould_support_max_rows"]) + 1)]
        dd = dia0 + R["mould_support_d_step_mm"]
        while dd <= R["mould_support_d_max_mm"] + 1e-6:
            cands += [(r_, dd) for r_ in range(1, int(R["mould_support_max_rows"]) + 1)]
            dd += R["mould_support_d_step_mm"]
        best = None
        for rows_, dia_ in cands:
            pts_, span_ = place(box, rows_, R, dia_)
            if not pts_ or (sorted(pts_) == sorted(cur["pillars"]) and abs(dia_ - dia0) < 1e-6):
                continue
            k_ = span_ / span0
            # deflection ~ span³; stress ~ span² × (bearing circle now / bearing circle then)
            rb0 = (dia0 / 2 + spread) if cur["pillars"] else (dia_ / 2 + spread)
            est = (d0 * k_ ** 3, s0 * k_ ** 2 * rb0 / (dia_ / 2 + spread))
            score = max(est[0] / lim["fea_max_deflection_mm"], est[1] / lim["fea_allow_stress_mpa"])
            if score >= max(d0 / lim["fea_max_deflection_mm"], s0 / lim["fea_allow_stress_mpa"]) - 1e-9:
                continue                                   # no better than now: not offered
            if best is None or score < best[0] - 1e-9:
                best = (score, rows_, dia_, pts_, span_, est)
            if score <= tgt:
                best = (score, rows_, dia_, pts_, span_, est)
                break
        if best is None and cur["pillars"]:
            # stage 78c R3 (owner 17 Dec 2026, "thicker, then bigger"): no more pillars help, so the B plate is made thicker
            # in steps, then the next bigger mould base (thicker plates of its own) is taken
            from .die_support import thickness_no_help
            hpts = [(float(x["before"]["b_plate_mm"]), float(x["before"]["deflection_mm"]), float(x["before"]["stress_mpa"]))
                    for h in cur["history"] for x in h["dies"] if x["key"] == des["key"] and x["before"].get("b_plate_mm")]
            hpts.append((float(c.size[2]), d0, s0))
            # owner "1+2": thicker first - unless the last thicker step lowered the stress by less than 2 % (stress only)
            no_help = thickness_no_help(hpts) and run.get("ok_deflection", True)
            step = None if no_help else _plate_step(part_id, des, c, run, R, lim, cur)
            stx = _b_steel(des, c, run, R, lim, cur, step)
            if step and stx:
                # owner 18 Dec 2026, "cheapest fix first": thicker plate / bigger base or a stronger plate steel, the cheaper one
                from .die_support import cheaper
                step = cheaper(part_id, step, stx, lambda x: {"tool_inputs": _with(dict(d.get("tool_inputs") or {}), x, cur)})
            if step or stx:
                out.append(step or stx)
                continue
            # stage 78c (sample plastic_large): pillars are in and the plate is still over a limit, but no more rows and no
            # larger pillar would do better - the rules allow no further correction (not "no clear place for pillars")
            stopped.append({"key": des["key"], "name": des["name"], "item": c.no, "run_id": run["id"],
                            "why": (f"the B plate already rests on {len(cur['pillars'])} support pillars Ø{dia0:g} "
                                    f"(deflection {d0:.3f} mm, stress {s0:.0f} MPa; limits {lim['fea_max_deflection_mm']:g} mm, "
                                    f"{lim['fea_allow_stress_mpa']:g} MPa) and no more rows or larger pillars between the "
                                    "ejector pins would do better within the design rules, the B plate is at its thickest "
                                    "(mould_b_plate_max_add_mm) and no bigger mould base has a thicker B plate: a design rule "
                                    "change or Go with risk is needed")})
            continue
        if best is None:
            raise SupportError(f"{des['name']}: there is no clear place for support pillars between the ejector pins: "
                               "move pins or choose a larger mould base.")
        score, rows, dia, pts, span1, est = best
        grown = f"pillars Ø{dia0:g} → Ø{dia:g}; " if cur["pillars"] and dia > dia0 + 1e-6 else ""
        how = grown + (f"{len(pts)} support pillars Ø{dia:g} in {rows} row(s) clear of "
               f"{len(box['keep_out'])} ejector / return pin(s) and the rod: largest span {span0:.0f} → {span1:.0f} mm; "
               f"deflection {d0:.3f} → about {est[0]:.3f} mm, stress {s0:.0f} → about {est[1]:.0f} MPa "
               f"(limits {lim['fea_max_deflection_mm']:g} mm, {lim['fea_allow_stress_mpa']:g} MPa)")
        if score > tgt:
            how += "; the most the rules allow (rows, pillar size): check again, then a thicker plate, a larger mould base or Go with risk"
        out.append({"key": des["key"], "name": des["name"], "item": c.no, "run_id": run["id"],
                    "before": {"support": run.get("support"), "span_mm": round(span0, 1), "deflection_mm": d0, "stress_mpa": s0,
                               "pillars": len(cur["pillars"])},
                    "after": {"pillars": len(pts), "rows": rows, "span_mm": round(span1, 1), "pillar_d_mm": dia},
                    "support": {"pillars": [list(p) for p in pts], "d_mm": dia, "h_mm": box["h"],
                                "span_mm": round(span1, 1), "rows": rows},
                    "why": how + ".", "limits": {"deflection_mm": lim["fea_max_deflection_mm"], "stress_mpa": lim["fea_allow_stress_mpa"]}})
    if not out or only is not None:             # lines chosen by the user: every one of them in the same revision
        g_out, g_stop = _grade_steps(part_id, designs, runs, cur | {"rev": cur_rev}, every=only is not None)
        out += g_out
        stopped += g_stop
    from . import mould_fix
    drev = mould_fix.design_rev(d.get("tool_inputs"))
    return {"part_id": part_id, "rev": rev["rev"], "design_rev": drev, "next_rev": drev + 1, "dies": out,
            "kind": "mould", "stopped": stopped}


# stage 78c R3 (owner 17 Dec 2026, "Limit per steel grade"): an insert over its steel's allowed stress gets the next stronger
# steel. A stronger steel does not bend less (all steels are about equally stiff), so this step is for stress only.
INSERT_LINES = {"cavity insert": ("Cavity insert", "Cover die insert"), "core insert": ("Core insert", "Ejector die insert")}


def _insert_line(lines: list, comp_name: str) -> dict | None:
    names = INSERT_LINES.get(comp_name.lower().split(" (")[0].strip())
    for n in names or ():
        for ln in lines:
            if str(ln.get("element") or "").lower().startswith(n.lower()):
                return ln
    return None


def stronger_steel(code: str, stress: float, target: float) -> tuple[dict | None, dict | None]:
    """(present steel row, next steel row): the cheapest steel of the same use and type (Tool materials) whose allowed
    stress × target holds the stress; none holds it: the strongest one above the present steel; None = none stronger."""
    rows = mould_db.tables()["tool_materials"]
    now = next((r for r in rows if r["code"] == code), None)
    a0 = float((now or {}).get("allow_stress_mpa") or 0)
    if not now or a0 <= 0:
        return now, None
    # the same use and the same kind of steel (a plate steel stays a plate steel, a mould steel a mould steel); steels named for
    # another part (pins, guides, punches, wear parts) are not offered
    other = ("pin", "guide", "punch", "wear part", "non-magnetic")
    up = [r for r in rows if r["application"] == now["application"] and r.get("material_type") == now.get("material_type")
          and not any(w in r["code"].lower() for w in other) and float(r.get("allow_stress_mpa") or 0) > a0 + 1e-9]
    ok = [r for r in up if float(r["allow_stress_mpa"]) * target >= stress]
    if ok:
        return now, min(ok, key=lambda r: (float(r.get("rate_per_kg") or 0), float(r["allow_stress_mpa"])))
    return now, (max(up, key=lambda r: float(r["allow_stress_mpa"])) if up else None)


def _grade_steps(part_id: int, designs: list, runs: dict, cur: dict, every: bool = False) -> tuple[list, list]:
    from . import fea, register
    try:
        lines = (register.tool_trace(part_id) or {}).get("lines") or []
    except Exception:  # noqa: BLE001 - no tool cost: no grade step
        return [], []
    out, stopped = [], []
    for _, des in designs:
        pt = des.get("part_type") or ""
        if pt not in TYPES:
            continue
        lim, tgt = fea.rules(pt), rules(pt)["mould_fix_target"]
        for c in des["components"]:
            if c.name.lower().split(" (")[0] not in INSERT_LINES:
                continue
            run = runs.get((des["key"], c.no))
            if not run or run.get("failed") or run.get("ok_stress", True) or int(run.get("design_rev") or 0) != cur["rev"]:
                continue
            s0, allow = float(run["max_von_mises_mpa"]), float(run.get("limit_stress_mpa") or lim["fea_allow_stress_mpa"])
            ln = _insert_line(lines, c.name)
            code = (ln or {}).get("grade") or run.get("steel") or ""
            now, nxt = stronger_steel(code, s0, tgt)
            if not ln or not nxt:
                stopped.append({"key": des["key"], "name": des["name"], "item": c.no, "run_id": run["id"],
                                "why": (f"{c.name}: stress {s0:.0f} MPa over the {allow:g} MPa allowed for steel {code or '(none)'}"
                                        + ("; no stronger steel of the same use in Tool materials (allow_stress_mpa)" if ln else
                                           "; no Tool BOM line found for this insert") + ": a design change or Go with risk is needed")})
                continue
            a1 = float(nxt["allow_stress_mpa"])
            why = (f"{c.name}: stress {s0:.0f} MPa over the {allow:g} MPa allowed for steel {code}; steel {code} → {nxt['code']} "
                   f"({nxt.get('hardness') or ''}, allowed {a1:g} MPa, {nxt.get('rate_per_kg') or 0:g} ₹/kg against "
                   f"{(now or {}).get('rate_per_kg') or 0:g} ₹/kg): the cheapest steel of the same use whose allowed stress × "
                   f"{tgt:g} (mould_fix_target) holds it" if a1 * tgt >= s0 else
                   f"{c.name}: stress {s0:.0f} MPa over the {allow:g} MPa allowed for steel {code}; steel {code} → {nxt['code']} "
                   f"(allowed {a1:g} MPa), the strongest steel of the same use - still short of the stress: check again")
            out.append({"key": des["key"], "name": des["name"], "item": c.no, "run_id": run["id"], "lever": "grade",
                        "line_key": ln["key"], "before": {"steel": code, "stress_mpa": s0, "allow_mpa": allow,
                                                          "deflection_mm": float(run["max_deflection_mm"])},
                        "after": {"steel": nxt["code"], "allow_mpa": a1},
                        "support": {k: v for k, v in cur.items() if k not in ("rev", "history")},
                        "why": why + ". A stronger steel does not bend less: stress only.",
                        "limits": {"deflection_mm": lim["fea_max_deflection_mm"], "stress_mpa": allow}})
            if not every:
                return out, stopped                   # one insert per step
    return out, stopped



def _base_rows(part_type: str) -> list:
    return sorted((b for b in mould_db.tables()["mould_bases"] if b["part_type"] == part_type),
                  key=lambda b: (float(b["length_mm"]) * float(b["width_mm"]), float(b.get("cost") or 0)))


def _b_steel(des: dict, c, run: dict, R: dict, lim: dict, cur: dict, instead: dict | None = None) -> dict | None:
    """Stage 78c R3 (owner "1+2", then 18 Dec 2026 "cheapest fix first"): the B plate bends little but is over its steel's stress:
    the mould base plate steel made stronger (the cheapest plate steel that holds it). None when it bends too much or no stronger
    plate steel is known. `instead`: the thicker-plate / bigger-base step it is weighed against."""
    if run.get("ok_stress", True) or not run.get("ok_deflection", True):
        return None
    code = run.get("steel") or getattr(c, "material", "") or ""
    s0, allow = float(run["max_von_mises_mpa"]), float(lim["fea_allow_stress_mpa"])
    now, nxt = stronger_steel(code, s0, R["mould_fix_target"])
    if not nxt:
        return None
    a1 = float(nxt["allow_stress_mpa"])
    lead = (f"B plate {float(c.size[2]):g} mm: instead of {'a thicker B plate' if instead.get('lever') == 'b_plate' else 'a bigger mould base'}"
            if instead else "B plate at its thickest, no bigger mould base")
    return {"key": des["key"], "name": des["name"], "item": c.no, "run_id": run["id"], "lever": "grade",
            "line_key": "__base__", "before": {"steel": code, "stress_mpa": s0, "allow_mpa": allow,
                                               "deflection_mm": float(run["max_deflection_mm"])},
            "after": {"steel": nxt["code"], "allow_mpa": a1},
            "support": {k: v for k, v in cur.items() if k not in ("rev", "history")},
            "why": (f"{lead}: deflection {float(run['max_deflection_mm']):.3f} mm is within the limit, stress {s0:.0f} MPa "
                    f"is over the {allow:g} MPa allowed for steel {code}: mould base plate steel {code} → {nxt['code']} "
                    f"(allowed {a1:g} MPa). A stronger steel does not bend less: stress only."),
            "limits": {"deflection_mm": lim["fea_max_deflection_mm"], "stress_mpa": allow}}


def _with(ti: dict, x: dict, cur: dict, by: str = "", note: str = "") -> dict:
    """The tool inputs with correction `x` stored as the next tool design revision (as apply() stores it)."""
    from . import mould_fix                      # stage 80: mould fixes count the same tool design revision
    new_rev = mould_fix.design_rev(ti) + 1
    hist = cur["history"] + [{"rev": new_rev, "by": by, "note": note.strip(),
                              "dies": [{"key": x["key"], "name": x["name"], "run_id": x["run_id"], "before": x["before"],
                                        "after": x["after"], "why": x["why"]}]}]
    ti = dict(ti)
    ti["mould_support"] = x["support"] | {"rev": new_rev, "history": hist}
    if x.get("lever") in ("grade", "base"):
        # the steel / the mould base you would pick on the Tool BOM page (tool cost → line grade / __base__ base)
        bom = {k: dict(v) for k, v in (ti.get("bom") or {}).items()}
        bom[x.get("line_key") or "__base__"] = (dict(bom.get(x.get("line_key") or "__base__") or {})
                                                | ({"grade": x["after"]["steel"]} if x.get("lever") == "grade"
                                                   else {"base": x["support"]["base"]}))
        ti["bom"] = bom
    return ti


def _plate_step(part_id: int, des: dict, c, run: dict, R: dict, lim: dict, cur: dict) -> dict | None:
    """Stage 78c R3: the next step when pillars no longer help: the B plate thicker (in mould_b_plate_step_mm steps, at most
    mould_b_plate_max_add_mm over the base's own B plate; deflection ~ 1 / thickness^n, n learned from the earlier steps),
    else the next bigger mould base whose own B plate is thicker than the present one. None = no step left."""
    import math

    from . import die_support, register
    tr = register.tool_trace(part_id) or {}
    base = tr.get("base") or {}
    own = float(base.get("b_plate_mm") or 0)
    H = float(c.size[2])
    d0, s0 = float(run["max_deflection_mm"]), float(run["max_von_mises_mpa"])
    tgt = R["mould_fix_target"]
    top = own + R["mould_b_plate_max_add_mm"]
    before = {"support": run.get("support"), "span_mm": cur["span_mm"], "deflection_mm": d0, "stress_mpa": s0,
              "pillars": len(cur["pillars"]), "b_plate_mm": H, "base": base.get("size_code") or ""}
    keep = {"pillars": [list(p) for p in cur["pillars"]], "d_mm": cur["d_mm"], "h_mm": cur["h_mm"], "span_mm": cur["span_mm"],
            "rows": cur["rows"]}
    limits = {"deflection_mm": lim["fea_max_deflection_mm"], "stress_mpa": lim["fea_allow_stress_mpa"]}
    if H + R["mould_b_plate_step_mm"] <= top + 1e-6:
        pts = [(float(x["before"]["b_plate_mm"]), float(x["before"]["deflection_mm"]), float(x["before"]["stress_mpa"]))
               for h in cur["history"] for x in h["dies"] if x["key"] == des["key"] and x["before"].get("b_plate_mm")
               and x["before"].get("base", "") == (base.get("size_code") or "")]
        nd, ns, note_n = die_support.learned(pts + [(H, d0, s0)])
        need_d = H * (d0 / (tgt * lim["fea_max_deflection_mm"])) ** (1 / nd) if d0 > 0 else H
        need_s = H * (s0 / (tgt * lim["fea_allow_stress_mpa"])) ** (1 / ns) if s0 > 0 else H
        need = max(need_d, need_s, H + R["mould_b_plate_step_mm"])
        st = R["mould_b_plate_step_mm"]
        h1 = min(top, H + math.ceil((need - H - 1e-6) / st) * st)
        why = (f"B plate {H:g} → {h1:g} mm (the pillars help no more): deflection {d0:.3f} mm, stress {s0:.0f} MPa at {H:g} mm; "
               f"about {need:.1f} mm needed for {tgt:g} × the limits (deflection ~ 1/h^{nd:.2f}"
               + (f", {note_n}" if note_n else "") + f"); at most {top:g} mm on base {base.get('size_code', '')} "
               f"(its own {own:g} mm + mould_b_plate_max_add_mm {R['mould_b_plate_max_add_mm']:g})")
        if h1 >= top - 1e-6 and need > top + 1e-6:
            why += "; next: a bigger mould base if this is not enough"
        return {"key": des["key"], "name": des["name"], "item": c.no, "run_id": run["id"], "lever": "b_plate",
                "before": before, "after": {"b_plate_mm": h1, "pillars": len(cur["pillars"]), "base": base.get("size_code") or ""},
                "support": keep | {"b_plate_mm": h1, "base": cur.get("base") or ""}, "why": why + ".", "limits": limits}
    # the next bigger mould base with a thicker B plate of its own (its plates, spacer blocks and weight are priced from Mould bases)
    area = float(base.get("length_mm") or 0) * float(base.get("width_mm") or 0)
    nxt = next((b for b in _base_rows(des.get("part_type") or "plastic")
                if float(b["length_mm"]) * float(b["width_mm"]) > area + 1e-6 and float(b.get("b_plate_mm") or 0) > H + 1e-6), None)
    if not nxt:
        return None
    return {"key": des["key"], "name": des["name"], "item": c.no, "run_id": run["id"], "lever": "base",
            "before": before, "after": {"b_plate_mm": float(nxt["b_plate_mm"]), "pillars": len(cur["pillars"]), "base": nxt["size_code"]},
            "support": keep | {"b_plate_mm": 0.0, "base": nxt["size_code"]},
            "why": (f"the B plate is at its thickest on base {base.get('size_code', '')} ({H:g} mm): next bigger mould base "
                    f"{nxt.get('series', '')} {nxt['size_code']} ({nxt['length_mm']:g} × {nxt['width_mm']:g} mm, its own B plate "
                    f"{float(nxt['b_plate_mm']):g} mm, support plate {float(nxt.get('support_plate_mm') or 0):g} mm); the pillars stay"
                    f" (the ejector box is the same width). Deflection {d0:.3f} mm, stress {s0:.0f} MPa now."),
            "limits": limits}

def apply(part_id: int, note: str = "", only: set | None = None) -> dict:
    from . import register
    p = propose(part_id, only)
    if not p["dies"] and p.get("stopped"):
        raise SupportError("No further correction within the design rules: "
                           + "; ".join(f"{x['name']}: {x['why']}" for x in p["stopped"]) + ".")
    if not p["dies"]:
        raise SupportError("Nothing to correct: no B plate over a limit in the latest strength check of the current tool design. "
                           "(A line at Go with risk is not corrected: choose Do correction for it on the FEA page first.)")
    x = p["dies"][0]
    d = register.part_detail(part_id, with_rm=False)
    ti = dict(d.get("tool_inputs") or {})
    cur = current(ti)
    from . import mould_fix
    new_rev = mould_fix.design_rev(ti) + 1
    ti = _with(ti, x, cur, register.user(), note)
    rest = p["dies"][1:] if only is not None else []
    for y in rest:                                         # stronger steels of other lines chosen with it: the same revision
        ti["bom"] = {k: dict(v) for k, v in (ti.get("bom") or {}).items()}
        ti["bom"][y["line_key"]] = ti["bom"].get(y["line_key"], {}) | {"grade": y["after"]["steel"]}
        ti["mould_support"]["history"][-1]["dies"].append({k: y[k] for k in ("key", "name", "run_id", "before", "after", "why")})
    what = {"b_plate": "B plate made thicker", "base": "next bigger mould base",
            "grade": f"stronger steel {x.get('after', {}).get('steel', '')}"}.get(x.get("lever"), "support pillars")
    register.update_part(part_id, {"tool_inputs": ti}, refresh=False)
    if rest:
        what += "; " + ", ".join(f"item {y['item']} steel {y['after']['steel']}" for y in rest)
    part_ = ("the B plate" if x.get("line_key") == "__base__" else "an insert") if x.get("lever") == "grade" else "the B plate"
    cost = register.compute_tool(part_id, f"tool design Rev{new_rev:02d}: FEA correction of {part_} ({what})")
    fit = next((des["support_refit"] for _, des in register.tool_designs(part_id)[2] if des.get("support_refit")), None)
    if fit:                                                # the new tool cost chose another base: the pillars are stored and costed as they stand
        ti["mould_support"] = ti["mould_support"] | fit
        register.update_part(part_id, {"tool_inputs": ti}, refresh=False)
        cost = register.compute_tool(part_id, f"tool design Rev{new_rev:02d}: support pillars placed again for the new mould base")
    try:
        register.compute_piece(part_id, f"tool design Rev{new_rev:02d}: FEA correction of {part_}")
    except Exception:  # noqa: BLE001 - the part cost follows on its own when it cannot be made now
        pass
    return {"part_id": part_id, "design_rev": new_rev, "dies": [x, *rest], "tool_cost_version": cost.get("version"),
            "tool_cost_stored": cost.get("stored")}
