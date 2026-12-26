"""Support of the bottom shoe of a sheet-metal die: parallels under the shoe and its thickness (roadmap stage 78a).

What Amit saw (OM00123, a 0.5 mm filter panel, 4 stage dies): the strength check (FEA) passed every die plate and failed every
bottom shoe - 0.32 mm (Blanking, 31.8 t), 1.27 mm and 341 MPa (Piercing, 136.9 t), 0.12 mm (Drawing, 12 t), 0.15 mm
(Trimming, 14.5 t) against 0.05 mm and 300 MPa.

Root cause: the bottom shoe rested only on two strips along its long edges (fea_support_strip_mm, 60 mm) and spanned the
press bolster opening with nothing under its middle; every die set of the catalogue (Mould bases, sheet_metal) has a 40 mm
shoe (EXAMPLE values) and the die set is chosen by size only - nothing sized the shoe for the press force. The FEA showed
about 0.01 mm per tonne: a 40 mm shoe on that span holds 0.05 mm only up to about 5 t. The die plates passed because they
sit on their whole back face.

The fix is a design correction, made from the failed check (flow chart: FEA fail → Fix tool design → Rev n+1 → FEA again):
    parallels   2 to shoe_support_max_parallels support blocks (shoe_support_parallel_w_mm × shoe_support_parallel_h_mm,
                the length of the shoe) under the bottom shoe, along its long side, placed where no slug escape, flange
                relief or cushion-pin hole goes through (shoe_support_gap_mm clear of them, shoe_support_edge_mm in from the
                edge) so that the largest unsupported span under the loaded area is as short as it can be; slugs fall
                between them
    thickness   the shoe is made thicker (downwards: nothing above it moves) where the span alone is not enough, worked
                out from the failed run by plate bending (deflection ~ span³ / thickness³, stress ~ span / thickness²) to
                shoe_fix_target × the limits, in steps of shoe_step_mm, at most shoe_max_mm
The limits of the check are not changed. Each correction is stored on the part (sheet_inputs.die_support) as the next tool
design revision with its reason and the run it came from; the tool cost is worked out again (the parallels and the extra
shoe steel are BOM lines), the tool design is made again with them, and the FEA rests the shoe on the parallels.
All rules are Mould & die database → Design rules (sheet_metal, EXAMPLE values)."""

from __future__ import annotations

import math

from . import mould_db

EX = "EXAMPLE - replace with your die-shop practice"
RULES = (
    ("shoe_support_parallel_w_mm", 50.0, "mm", "Bottom-shoe support (stage 78a): width of a parallel (support block under the shoe)"),
    ("shoe_support_parallel_h_mm", 80.0, "mm", "Bottom-shoe support (stage 78a): height of a parallel (room for the slugs to fall)"),
    ("shoe_support_gap_mm", 10.0, "mm", "Bottom-shoe support (stage 78a): clear gap between a parallel and a slug escape, relief or "
                                        "cushion-pin hole through the shoe"),
    ("shoe_support_edge_mm", 10.0, "mm", "Bottom-shoe support (stage 78a): a parallel stays this far in from the edge of the shoe"),
    ("shoe_support_max_parallels", 4.0, "pcs", "Bottom-shoe support (stage 78a): most parallels under one shoe"),
    ("shoe_step_mm", 5.0, "mm", "Bottom-shoe support (stage 78a): the shoe is made thicker in steps of this"),
    ("shoe_max_mm", 160.0, "mm", "Bottom-shoe support (stage 78a): thickest bottom shoe the correction may give"),
    ("shoe_fix_target", 1.0, "-", "Bottom-shoe support (stage 78a): the correction aims at this share of the FEA limits (1 = the limits themselves)"),
    ("shoe_fix_max_mm", 300.0, "mm", "Bottom-shoe fix (stage 78c R3, Fix until pass): when the shoe is at shoe_max_mm and no more parallels "
                                     "fit, it may be made thicker still, in shoe_step_mm steps, up to this"),
)
BOM = [
    {"element": "Parallel (support under the bottom shoe)", "category": "made", "quantity_rule": "par_count",
     "material_code": "C45 / S50C",
     "weight_rule": "par_len_mm * shoe_support_parallel_w_mm * shoe_support_parallel_h_mm * density / 1e6", "operations": "",
     "notes": EX + " Stage 78a: parallels put under the bottom shoe by the FEA correction (0 until a correction adds them)."},
    {"element": "Bottom shoe extra thickness", "category": "made", "quantity_rule": "min(1, shoe_extra_mm)",
     "material_code": "C45 / S50C", "weight_rule": "base_l * base_w * shoe_extra_mm * density / 1e6", "operations": "",
     "notes": EX + " Stage 78a: steel added to the die set's bottom shoe by the FEA correction (0 until a correction adds it)."},
]
SHOE = "bottom shoe"


class SupportError(ValueError):
    pass


def seed() -> dict:
    """Add the Design rules and BOM rows of stage 78a when missing (idempotent; your rows are never changed)."""
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    added = 0
    for name, value, unit, desc in RULES:
        if ("sheet_metal", name) not in have:
            d["design_rules"].append({"part_type": "sheet_metal", "parameter": name, "value": value, "text": "", "unit": unit,
                                      "description": desc, "is_example": True})
            added += 1
    have = {(r["part_type"], r["element"]) for r in d["bom_elements"]}
    for n in BOM:
        if ("sheet_metal", n["element"]) not in have:
            d["bom_elements"].append({"part_type": "sheet_metal", "unit_cost_rule": "0", "process_code": "", "hours_rule": "0",
                                      "amount_rule": "0", "make": "", "std_part": "", "price_each_inr": 0, "is_example": True} | n)
            added += 1
    if added:
        mould_db.write(d)
    return {"added": added}


def rules() -> dict:
    r = mould_db.design_rules("sheet_metal")
    missing = [k for k, *_ in RULES if k not in r or r[k].get("value") in (None, "")]
    if missing:
        raise SupportError(f"Mould & die database → Design rules has no {', '.join(missing)} for sheet_metal.")
    out = {k: float(r[k]["value"]) for k, *_ in RULES}
    out["is_example"] = any(bool(r[k].get("is_example")) for k, *_ in RULES)
    return out


# ---------- where the parallels go ----------

def blocked(comp, gap: float) -> tuple[str, float, float, list]:
    """(long axis 'x' | 'y', shoe length along it, width across it, [(lo, hi)] across-intervals a parallel must keep clear of):
    every opening through the shoe (slug escapes, flange reliefs, channels) and every plain through hole (cushion pins)."""
    L, W = float(comp.size[0]), float(comp.size[1])
    axis = "x" if L >= W else "y"
    k = 1 if axis == "x" else 0
    out = []
    for o in comp.openings or []:
        if o.get("clamp"):                              # clamp slots are placed after the parallels, clear of them
            continue
        if "deep from the top" in str(o.get("label", "")):
            continue                                     # a blind pocket from the top: nothing falls through
        vals = [p[k] for p in o["pts"]]
        out.append((min(vals) - gap, max(vals) + gap))
    for h in comp.holes or []:
        if h.get("kind") == "thru" and h.get("depth") is None:
            c, r = (h["y"] if axis == "x" else h["x"]), h["d"] / 2
            out.append((c - r - gap, c + r + gap))
    return axis, (L if axis == "x" else W), (W if axis == "x" else L), sorted(out)


def _free(across: float, block: list, edge: float, w: float) -> list:
    """Free intervals across the shoe where a parallel of width w fits."""
    free, at = [], edge
    for lo, hi in block:
        if lo > at:
            free.append((at, min(lo, across - edge)))
        at = max(at, hi)
    if at < across - edge:
        free.append((at, across - edge))
    return [(a, b) for a, b in free if b - a >= w - 1e-6]


def _score(bands: list, load: tuple) -> float:
    """The largest unsupported length under the loaded area: spans between parallels and overhangs past the outer ones
    (an overhang bends like a span of twice its length)."""
    lo, hi = load
    worst = 0.0
    bs = sorted(bands)
    for (a0, a1), (b0, b1) in zip(bs, bs[1:]):
        s0, s1 = max(a1, lo), min(b0, hi)
        if s1 > s0:
            worst = max(worst, b0 - a1)
    if lo < bs[0][0]:
        worst = max(worst, 2 * (bs[0][0] - lo))
    if hi > bs[-1][1]:
        worst = max(worst, 2 * (hi - bs[-1][1]))
    return worst


def place(across: float, block: list, load: tuple, R: dict, more: bool = False) -> tuple[list, float]:
    """([(lo, hi)] of the parallels across the shoe, largest unsupported span) - the fewest parallels (at least 2) that give
    the shortest span; a further parallel is added only when it shortens the span by a fifth or more (more=True: whenever it
    shortens the span at all - used once the shoe is at shoe_max_mm)."""
    w, edge = R["shoe_support_parallel_w_mm"], R["shoe_support_edge_mm"]
    free = _free(across, block, edge, w)
    cands = []
    for a, b in free:
        n = max(1, int((b - a - w) // 5) + 1)
        cands += [(a + i * (b - a - w) / max(1, n - 1), a + i * (b - a - w) / max(1, n - 1) + w) for i in range(n)] if n > 1 else [(a, a + w)]
    cands = sorted(set((round(x, 2), round(y, 2)) for x, y in cands))
    if len(cands) < 2:
        raise SupportError("There is no room for two parallels under the bottom shoe clear of its slug escapes: "
                           "a larger die set or a thicker shoe is needed.")
    best, best_s = None, math.inf
    for i, a in enumerate(cands):
        for b in cands[i + 1:]:
            if b[0] < a[1]:
                continue
            s = _score([a, b], load)
            if s < best_s - 1e-6:
                best, best_s = [a, b], s
    bands = best
    while len(bands) < int(R["shoe_support_max_parallels"]):
        nxt, nxt_s = None, best_s
        for c in cands:
            if any(not (c[1] <= b[0] or c[0] >= b[1]) for b in bands):
                continue
            s = _score(bands + [c], load)
            if s < nxt_s - 1e-6:
                nxt, nxt_s = c, s
        if nxt is None or nxt_s > best_s * (1.0 - 1e-6 if more else 0.8):
            break
        bands, best_s = sorted(bands + [nxt]), nxt_s
    if more:
        # one at a time a further parallel often cannot help (the worst span is on both sides), so the sets of 3 and 4 are
        # searched as a whole: every 3, then the best 3 plus one and the best 2 plus a pair
        free_of = lambda bs: all(x[1] <= y[0] + 1e-6 for x, y in zip(bs, bs[1:]))          # noqa: E731
        n_max = int(R["shoe_support_max_parallels"])
        def triples():
            for i, a in enumerate(cands):
                for j in range(i + 1, len(cands)):
                    b = cands[j]
                    if b[0] >= a[1]:
                        for c in cands[j + 1:]:
                            if c[0] >= b[1]:
                                yield [a, b, c]
        best3 = min(triples(), key=lambda bs: _score(bs, load), default=None) if n_max >= 3 else None
        sets = [best3] if best3 else []
        if sets and _score(sets[0], load) < best_s - 1e-6:
            bands, best_s = sets[0], _score(sets[0], load)
        if n_max >= 4 and sets:
            tries = [sorted(sets[0] + [c]) for c in cands]
            two = sorted(min(([a, b] for i, a in enumerate(cands) for b in cands[i + 1:] if b[0] >= a[1]),
                             key=lambda bs: _score(bs, load)))
            tries += [sorted(two + [a, b]) for i, a in enumerate(cands) for b in cands[i + 1:]]
            tries = [t for t in tries if free_of(t)]
            if tries:
                t = min(tries, key=lambda bs: _score(bs, load))
                if _score(t, load) < best_s - 1e-6:
                    bands, best_s = t, _score(t, load)
    return sorted(bands), best_s


# How fast deflection and stress fall with the shoe thickness. Plate theory says h³ and h², but a shoe with slug escapes on
# parallels falls slower (OM00123-type check: about h² and h^1.5), so the first correction starts from these and every
# later correction of the same die learns the real rate from its two checks (bounded 1 … 3).
DEFL_EXP, STRESS_EXP = 2.0, 1.5


def learned(points: list) -> tuple[float, float, str]:
    """(deflection exponent, stress exponent, note) from two checks of the same die on the same span: [(h, defl, stress), ...]."""
    if len(points) < 2:
        return DEFL_EXP, STRESS_EXP, ""
    (h0, d0, s0), (h1, d1, s1) = points[-2], points[-1]
    if h1 <= h0 or min(d0, d1, s0, s1) <= 0:
        return DEFL_EXP, STRESS_EXP, ""
    nd = min(3.0, max(1.0, math.log(d0 / d1) / math.log(h1 / h0)))
    # stage 78c R3 (real test die, C45 shoe at 120 MPa): the stress where the shoe rests on its parallels falls much slower than
    # 1/h (131 -> 125 MPa over several steps); holding the learned rate at >= 1 made every step too small. The real rate is kept
    # down to 0.25, so the next step goes straight to the thickness needed (or the max, then a stronger steel)
    ns = min(3.0, max(0.25, math.log(s0 / s1) / math.log(h1 / h0))) if s1 < s0 else 0.25
    return nd, ns, f"learned from the checks at {h0:g} and {h1:g} mm: deflection ~ 1/h^{nd:.2f}, stress ~ 1/h^{ns:.2f}"


STRESS_GAIN_MIN = 0.02     # stage 78c R3: a thicker step that lowers the stress by less than this share helps no more


def thickness_no_help(points: list) -> bool:
    """True when the last thicker step of the same die on the same span ([(h, defl, stress), ...]) lowered the stress by less
    than STRESS_GAIN_MIN: the stress sits where the part rests on its supports, more steel there does not lower it (real test
    die, C45 shoe at 120 MPa: 120 -> 124, 140 -> 121.4, 150 -> 121.3 MPa)."""
    if len(points) < 2:
        return False
    (h0, _, s0), (h1, _, s1) = points[-2:]
    return h1 > h0 and s0 > 0 and (s0 - s1) / s0 < STRESS_GAIN_MIN


def thickness(h0: float, span0: float, span1: float, defl0: float, stress0: float, R: dict, limits: dict,
              nd: float = DEFL_EXP, ns: float = STRESS_EXP) -> tuple[float, str]:
    """(shoe thickness, how) that brings the failed result under shoe_fix_target × the limits on the new span: deflection
    ~ span³ / h^nd and stress ~ span / h^ns."""
    tgt = R["shoe_fix_target"]
    ratio = span1 / span0 if span0 > 0 else 1.0
    d1 = defl0 * ratio ** 3
    s1 = stress0 * ratio
    need_d = h0 * (d1 / (tgt * limits["fea_max_deflection_mm"])) ** (1 / nd) if d1 > 0 else h0
    need_s = h0 * (s1 / (tgt * limits["fea_allow_stress_mpa"])) ** (1 / ns) if s1 > 0 else h0
    need = max(h0, need_d, need_s)
    step = R["shoe_step_mm"]
    h1 = math.ceil((need - 1e-6) / step) * step if need > h0 + 1e-6 else h0
    how = (f"span {span0:.0f} → {span1:.0f} mm: deflection {defl0:.3f} → about {d1:.3f} mm, stress {stress0:.0f} → about {s1:.0f} MPa "
           f"at {h0:g} mm; {'enough' if h1 <= h0 else f'{need:.1f} mm needed for {tgt:g} × the limits → {h1:g} mm'}")
    if h1 > R["shoe_max_mm"]:
        how += f"; above shoe_max_mm {R['shoe_max_mm']:g} mm: the correction stops at {R['shoe_max_mm']:g} mm (check again, then a " \
               "larger die set, more support or Go with risk)"
        h1 = R["shoe_max_mm"]
    return h1, how


# ---------- on the part ----------

def current(sheet_inputs: dict | None) -> dict:
    """The corrections stored on the part: {"rev": n, "dies": {die key: {...}}, "history": [...]}."""
    s = (sheet_inputs or {}).get("die_support") or {}
    return {"rev": int(s.get("rev") or 0), "dies": dict(s.get("dies") or {}), "history": list(s.get("history") or []),
            "concepts": dict(s.get("concepts") or {})}


def validate(v) -> dict | None:
    """sheet_inputs.die_support as stored (register._sheet_inputs)."""
    if v in (None, "", {}):
        return None
    if not isinstance(v, dict):
        raise SupportError("die_support must be an object.")
    dies = {}
    for key, s in (v.get("dies") or {}).items():
        bands = [[float(a), float(b)] for a, b in (s.get("bands") or [])]
        if any(b <= a for a, b in bands):
            raise SupportError(f"die_support {key}: a parallel needs a width.")
        dies[str(key)] = {"bands": bands, "axis": s.get("axis") if s.get("axis") in ("x", "y") else "x",
                          "shoe_mm": float(s.get("shoe_mm") or 0), "shoe_base_mm": float(s.get("shoe_base_mm") or 0),
                          "parallel_h_mm": float(s.get("parallel_h_mm") or 0), "length_mm": float(s.get("length_mm") or 0),
                          "span_mm": float(s.get("span_mm") or 0), "rev": int(s.get("rev") or 0)} | (
            {"across_mm": float(s["across_mm"])} if s.get("across_mm") else {})
    from .blank_concepts import KINDS                  # stage 80 R5: the large-blank concept chosen per die
    con = {str(k): str(c) for k, c in (v.get("concepts") or {}).items()}
    bad = [c for c in con.values() if c not in KINDS]
    if bad:
        raise SupportError(f"die_support concept '{bad[0]}' is not one of {', '.join(KINDS)}.")
    return {"rev": int(v.get("rev") or 0), "dies": dies, "history": list(v.get("history") or [])[-50:]} | ({"concepts": con} if con else {})


def shoe_of(des: dict):
    return next((c for c in des["components"] if c.name.lower().startswith(SHOE)), None)


def _through(shape, pts: list, depth: float):
    """The tool that carries an opening of the shoe on through the steel added under it, made from the opening's own edges on the
    shoe's bottom face (None = no such edges there). The listed points are rounded to 0.001 mm for the drawing: cut from them (26 Dec
    2026, 45 slots), the added steel met the shoe in a 0.001 mm step round every slot, with edges of no length; the strength check
    then meshed flat elements along the slot walls, CalculiX did not settle and the coarser mesh showed false stress (174 MPa)."""
    import cadquery as cq
    want = (min(p[0] for p in pts), max(p[0] for p in pts), min(p[1] for p in pts), max(p[1] for p in pts))
    z = shape.BoundingBox().zmin
    for f in shape.Faces():
        b = f.BoundingBox()
        if f.geomType() != "PLANE" or b.zmax - z > 1e-4:
            continue
        for w in f.innerWires():
            b = w.BoundingBox()
            if max(abs(u - v) for u, v in zip(want, (b.xmin, b.xmax, b.ymin, b.ymax))) < 0.01:
                return cq.Solid.extrudeLinear(w, [], cq.Vector(0, 0, depth + 0.01)).translate(cq.Vector(0, 0, -z))
    return None


def apply_design(des: dict, sup: dict | None, R: dict | None = None) -> dict:
    """The die design with its stored correction: the bottom shoe made thicker downwards (nothing above it moves) and the
    parallels under it; shut height and notes follow; item numbers made again (made parts first)."""
    import cadquery as cq

    from .tool_design import Comp, Plate, _prism
    if not sup or not sup.get("bands"):
        return des
    c = shoe_of(des)
    if c is None:
        return des
    L, W, H = (float(v) for v in c.size)
    extra = max(0.0, float(sup.get("shoe_mm") or H) - H)
    x0, y0, z0 = c.locs[0]
    if extra > 1e-6:
        slab = cq.Workplane("XY").box(L, W, extra, centered=False).val()
        for o in c.openings or []:
            if o.get("clamp"):
                continue
            if "deep from the top" not in str(o.get("label", "")):
                slab = slab.cut(_through(c.shape, o["pts"], extra) or _prism(o["pts"], -0.01, extra + 0.02).val())
        for h in c.holes or []:
            if h.get("kind") == "thru" and h.get("depth") is None:
                slab = slab.cut(cq.Workplane("XY").workplane(offset=-0.01).center(h["x"], h["y"]).circle(h["d"] / 2)
                                .extrude(extra + 0.02).val())
        c.shape = c.shape.translate(cq.Vector(0, 0, extra)).fuse(slab).clean()
        c.size = (L, W, H + extra)
        c.locs = [(x, y, z - extra) for x, y, z in c.locs]
        c.notes = list(c.notes) + [f"Made {extra:g} mm thicker than the die set's shoe ({H:g} → {H + extra:g} mm) by the FEA correction "
                                   f"(tool design Rev{int(sup.get('rev') or 0):02d})"]
        z0 -= extra
    ph = float(sup.get("parallel_h_mm") or 0) or (R or rules())["shoe_support_parallel_h_mm"]
    axis = sup.get("axis") or ("x" if L >= W else "y")
    pars = []
    for i, (a, b) in enumerate(sup["bands"], start=1):
        w = b - a
        if axis == "x":
            p = Plate(L, w, ph)
            loc = (x0, y0 + a, z0 - ph)
        else:
            p = Plate(w, W, ph)
            loc = (x0 + a, y0, z0 - ph)
        pars.append(p.comp(f"Parallel {i} (support under the bottom shoe)", [loc], material="C45 / S50C", color="shoe",
                           notes=[f"Under the bottom shoe, {w:g} mm wide, {ph:g} mm high, clear of the slug escapes "
                                  f"(FEA correction, tool design Rev{int(sup.get('rev') or 0):02d})", "Ground both faces parallel"]))
    comps = list(des["components"])
    last_made = max(i for i, x in enumerate(comps) if x.kind == "made")
    comps[last_made + 1:last_made + 1] = pars
    order = [x for x in comps if x.kind == "made"] + [x for x in comps if x.kind == "std"] + [x for x in comps if x.kind == "ref"]
    for i, x in enumerate(order, start=1):
        x.no = f"{i:02d}" if x.kind != "ref" else "REF"
    shut = float(des.get("shut_height") or 0) + extra + ph
    spans = f"largest span {sup.get('span_mm', 0):.0f} mm" if sup.get("span_mm") else ""
    notes = list(des.get("notes") or []) + [
        f"FEA correction (tool design Rev{int(sup.get('rev') or 0):02d}): {len(pars)} parallels under the bottom shoe"
        + (f" ({spans})" if spans else "") + (f", bottom shoe {H:g} → {H + extra:g} mm" if extra > 1e-6 else "")
        + f"; shut height {des.get('shut_height', 0):.1f} → {shut:.1f} mm (bottom of the parallels to the top of the upper shoe)."]
    return des | {"components": order, "notes": notes, "shut_height": round(shut, 1),
                  "support_bands": [tuple(b) for b in sup["bands"]], "support_axis": axis, "design_rev": int(sup.get("rev") or 0)}


def refit(des: dict, sup: dict | None, R: dict | None = None) -> dict:
    """The stored parallels were worked out for one die set. When the die is on another one now (new blank size, new rules, part revision) or
    an opening came where a parallel stands, they are placed again on the shoe as it is; runs last, when every hole is in the shoe."""
    from .tool_design import Plate
    if not sup or not sup.get("bands") or not des.get("support_bands"):
        return des
    c, R = shoe_of(des), R or rules()
    axis, length, across, block = blocked(c, R["shoe_support_gap_mm"])
    now = [tuple(float(v) for v in b) for b in des["support_bands"]]
    clear = all(b[0] >= hi - 1 or b[1] <= lo + 1 for b in now for lo, hi in blocked(c, 0.0)[3])
    if (axis == des.get("support_axis") and abs(length - float(sup.get("length_mm") or length)) < 1 and clear
            and abs(across - float(sup.get("across_mm") or across)) < 1 and max(b[1] for b in now) <= across):
        return des
    notes = list(des.get("notes") or [])
    try:
        bands, span = place(across, block, _load_band(des, c, axis), R)
    except SupportError as exc:
        return des | {"notes": notes + [f"Designer review needed: the parallels of the FEA correction do not fit this die set any more. {exc}"]}
    comps, (x0, y0, z0) = list(des["components"]), c.locs[0]
    at = next(i for i, x in enumerate(comps) if x.name.startswith("Parallel "))
    old = [x for x in comps if x.name.startswith("Parallel ")]
    ph, new = float(old[0].size[2]), []
    for i, (a, b) in enumerate(bands, start=1):
        p = Plate(length, b - a, ph) if axis == "x" else Plate(b - a, length, ph)
        new.append(p.comp(f"Parallel {i} (support under the bottom shoe)", [(x0, y0 + a, z0 - ph) if axis == "x" else (x0 + a, y0, z0 - ph)],
                          material="C45 / S50C", color="shoe", notes=[f"Under the bottom shoe, {b - a:g} mm wide, {ph:g} mm high, clear of the slug "
                                                                       "escapes (placed again for this die set)", "Ground both faces parallel"]))
    comps = [x for x in comps[:at] if x not in old] + new + [x for x in comps[at:] if x not in old]
    order = [x for k in ("made", "std", "ref") for x in comps if x.kind == k]
    for i, x in enumerate(order, start=1):
        x.no = f"{i:02d}" if x.kind != "ref" else "REF"
    fit = {"bands": [[round(a, 2), round(b, 2)] for a, b in bands], "axis": axis, "length_mm": length, "across_mm": across, "span_mm": round(span, 1)}
    return des | {"components": order, "support_bands": [tuple(b) for b in bands], "support_axis": axis, "support_refit": fit,
                  "notes": notes + [f"The die set or its openings changed after the FEA correction: {len(bands)} parallels placed again on the "
                                    f"{length:g} × {across:g} mm shoe (largest span {span:.0f} mm). Run the strength check again."]}


def _load_band(des: dict, c, axis: str) -> tuple:
    """The loaded area across the shoe (the part's outline, centred on the die), in shoe coordinates."""
    ref = next((x for x in des["components"] if x.kind == "ref"), None)
    W = float(c.size[1] if axis == "x" else c.size[0])
    if not ref:
        return 0.0, W
    w = float(ref.size[1] if axis == "x" else ref.size[0])
    return max(0.0, W / 2 - w / 2), min(W, W / 2 + w / 2)


def propose(part_id: int, only: set | None = None) -> dict:
    """What the correction would change: per die whose bottom shoe is over a limit in the latest check of the current tool
    design, the parallels, the shoe thickness and why (nothing is changed here)."""
    from . import fea, register
    d, rev, designs = register.tool_designs(part_id)
    R = rules()
    cur = current(d.get("sheet_inputs"))
    runs = fea.to_correct(fea.runs_now(part_id, rev["rev"], designs, cur["rev"]), part_id, only)
    out, stopped = [], []
    for _, des in designs:
        if des.get("part_type") != "sheet_metal":
            continue
        c = shoe_of(des)
        run = runs.get((des["key"], c.no)) if c else None
        if not c or not run or run.get("failed") or run.get("ok"):
            continue
        if int(run.get("design_rev") or 0) != cur["rev"]:
            continue                            # checked on an older tool design: check the current one first
        lim = fea.rules("sheet_metal")
        if run.get("limit_stress_mpa"):              # stage 78c R3: the allowed stress of the shoe's own steel
            lim = dict(lim, fea_allow_stress_mpa=float(run["limit_stress_mpa"]))
        old = cur["dies"].get(des["key"]) or {}
        old = old | (des.get("support_refit") or {}) if old else old         # the parallels as they stand in this design
        H = float(c.size[2])
        axis, length, across, block = blocked(c, R["shoe_support_gap_mm"])
        load = _load_band(des, c, axis)
        if old.get("bands"):
            bands, span1 = [tuple(b) for b in old["bands"]], float(old.get("span_mm") or 0) or _score(old["bands"], load)
            span0, how_b = span1, f"keeps its {len(bands)} parallels"
        else:
            strip = float(run.get("strip_mm") or lim["fea_support_strip_mm"])
            span0 = across - 2 * strip
            bands, span1 = place(across, block, load, R)
            how_b = (f"{len(bands)} parallels {R['shoe_support_parallel_w_mm']:g} × {R['shoe_support_parallel_h_mm']:g} mm clear of "
                     f"{len(block)} opening(s) through the shoe: largest span {span0:.0f} → {span1:.0f} mm")
        # checks of this die on the same span (earlier corrections, then this one): the real rate of thickness → stiffness
        pts = [(float(x["before"]["shoe_mm"]), float(x["before"]["deflection_mm"]), float(x["before"]["stress_mpa"]))
               for h in cur["history"] for x in h["dies"]
               if x["key"] == des["key"] and abs(float(x["before"].get("span_mm") or 0) - span1) < 1 and "parallel" in str(x["before"].get("support"))]
        pts.append((H, float(run["max_deflection_mm"]), float(run["max_von_mises_mpa"])))
        nd, ns, note_n = learned(pts) if old.get("bands") else (DEFL_EXP, STRESS_EXP, "")
        if old.get("bands") and thickness_no_help(pts):
            # owner "1+2": thicker first - but the last thicker step changed the stress by less than 2 %: thickness is used up
            st_ = _steel_step(des, c, run, R, lim, old, f"the last thicker step ({pts[-2][0]:g} → {pts[-1][0]:g} mm) lowered the stress "
                                                        f"by less than {STRESS_GAIN_MIN:.0%} ({pts[-2][2]:.1f} → {pts[-1][2]:.1f} MPa)")
            if st_:
                out.append(st_)
                continue
        h1, how_h = thickness(H, span0, span1, float(run["max_deflection_mm"]), float(run["max_von_mises_mpa"]), R, lim, nd, ns)
        if note_n:
            how_h += f" ({note_n})"
        if old.get("bands") and h1 <= H:          # same span and the estimate says enough, yet it failed: one step more
            h1 = min(R["shoe_max_mm"], H + R["shoe_step_mm"])
            how_h += f"; the check still failed on this span, so one step more ({h1:g} mm)"
        if old.get("bands") and h1 <= H:
            # stage 78c (real part SMBPT090, stage die 2 piercing): the shoe was at shoe_max_mm and corrections Rev03-Rev05
            # changed nothing, yet were offered. Next lever: more parallels (any shorter span); if none fits, nothing is offered.
            more, span_m = place(across, block, load, R, more=True)
            if (len(more) <= len(bands) or span_m >= span1 - 1e-6) and H + R["shoe_step_mm"] <= R["shoe_fix_max_mm"] + 1e-6:
                # stage 78c R3 (owner 17 Dec 2026, "thicker, then bigger"): no further parallel fits, so the shoe is made
                # thicker beyond shoe_max_mm, up to shoe_fix_max_mm. A bigger die set does not help here: the catalogue
                # shoes are thinner than this shoe and the span is set by the openings of the die, not by the die set
                Rx = R | {"shoe_max_mm": R["shoe_fix_max_mm"]}
                h1, how_h = thickness(H, span1, span1, float(run["max_deflection_mm"]), float(run["max_von_mises_mpa"]), Rx, lim, nd, ns)
                if note_n:
                    how_h += f" ({note_n})"
                h1 = max(h1, min(R["shoe_fix_max_mm"], H + R["shoe_step_mm"]))
                how_b = (f"keeps its {len(bands)} parallels (no further one fits clear of {len(block)} opening(s)); the shoe is made "
                         f"thicker beyond shoe_max_mm {R['shoe_max_mm']:g} mm, up to shoe_fix_max_mm {R['shoe_fix_max_mm']:g} mm")
                span0 = span1
            elif len(more) <= len(bands) or span_m >= span1 - 1e-6:
                st_ = _steel_step(des, c, run, R, lim, old)
                if st_:
                    out.append(st_)
                    continue
                stopped.append({"key": des["key"], "name": des["name"], "item": c.no,
                                "why": f"the bottom shoe is at shoe_fix_max_mm {R['shoe_fix_max_mm']:g} mm and no further parallel fits "
                                       f"clear of its {len(block)} opening(s) (span {span1:.0f} mm): a larger die set, a design rule "
                                       "change or Go with risk is needed"})
                continue
            else:
                how_b = (f"{len(bands)} → {len(more)} parallels (the shoe is at shoe_max_mm {R['shoe_max_mm']:g} mm): largest span "
                         f"{span1:.0f} → {span_m:.0f} mm")
                h1, how_h = thickness(H, span1, span_m, float(run["max_deflection_mm"]), float(run["max_von_mises_mpa"]), R, lim)
                bands, span0, span1 = more, span1, span_m
        base_h = float(old.get("shoe_base_mm") or H)
        cand = {"key": des["key"], "name": des["name"], "item": c.no, "run_id": run["id"],
                    "before": {"shoe_mm": H, "support": run.get("support"), "span_mm": round(span0, 1),
                               "deflection_mm": run["max_deflection_mm"], "stress_mpa": run["max_von_mises_mpa"]},
                    "after": {"shoe_mm": h1, "parallels": len(bands), "span_mm": round(span1, 1),
                              "parallel_mm": [R["shoe_support_parallel_w_mm"], R["shoe_support_parallel_h_mm"]]},
                    "support": {"bands": [[round(a, 2), round(b, 2)] for a, b in bands], "axis": axis, "shoe_mm": h1,
                                "shoe_base_mm": base_h, "parallel_h_mm": R["shoe_support_parallel_h_mm"], "length_mm": length, "across_mm": across,
                                "span_mm": round(span1, 1)},
                    "why": f"{how_b}; {how_h}.",
                    "limits": {"deflection_mm": lim["fea_max_deflection_mm"], "stress_mpa": lim["fea_allow_stress_mpa"]}}
        if old.get("bands") and len(bands) == len(old["bands"]) and h1 > H:
            # a thicker shoe on the same parallels: when the shoe is over its stress only, a stronger steel may cost less
            st_ = _steel_step(des, c, run, R, lim, old, lead=f"bottom shoe {H:g} mm: instead of a thicker shoe ({H:g} → {h1:g} mm)")
            if st_:
                cand = cheaper(part_id, cand, st_, lambda x: _patch(d, cur, x))
        out.append(cand)
    return {"part_id": part_id, "rev": rev["rev"], "design_rev": cur["rev"], "next_rev": cur["rev"] + 1, "dies": out,
            "stopped": stopped, "rules_are_examples": R["is_example"]}


def _patch(d: dict, cur: dict, x: dict) -> dict:
    """The part's inputs with correction `x` applied, as apply() stores them (for a what-if tool cost)."""
    si = dict(d.get("sheet_inputs") or {})
    dies = dict(cur["dies"])
    if not (x.get("lever") == "grade" and not x["support"]):
        dies[x["key"]] = x["support"] | {"rev": cur["rev"] + 1}
    si["die_support"] = {"rev": cur["rev"] + 1, "dies": dies, "history": cur["history"]} | (
        {"concepts": cur["concepts"]} if cur["concepts"] else {})
    out = {"sheet_inputs": si}
    if x.get("lever") == "grade":
        ti = dict(d.get("tool_inputs") or {})
        bom = {k: dict(v) for k, v in (ti.get("bom") or {}).items()}
        bom[x["line_key"]] = dict(bom.get(x["line_key"]) or {}) | {"grade": x["after"]["steel"]}
        out["tool_inputs"] = ti | {"bom": bom}
    return out


def cheaper(part_id: int, thick: dict, steel: dict, patch_of) -> dict:
    """Stage 78c R3 (owner 18 Dec 2026, "cheapest fix first"): a plate / shoe over its steel's stress only (it bends little) can
    be made thicker or of a stronger steel; the one that costs less is offered. Both are priced by the same tool cost
    calculation as the stored tool cost (nothing stored); on a tie, or when one cannot be priced, thicker (owner "1+2")."""
    from . import register
    try:
        now = register.tool_cost_if(part_id, {})
        c_t = register.tool_cost_if(part_id, patch_of(thick)) - now
        c_s = register.tool_cost_if(part_id, patch_of(steel)) - now
    except Exception:  # noqa: BLE001 - not priced: keep the order "thicker first"
        return thick
    t_lab, s_lab = "thicker", f"stronger steel {steel['after']['steel']}"
    if c_s < c_t - 0.5:
        pick, note = steel, f" Cheapest fix first: {s_lab} +₹{c_s:,.0f} on the tool cost, against {t_lab} +₹{c_t:,.0f}."
    else:
        pick, note = thick, f" Cheapest fix first: {t_lab} +₹{c_t:,.0f} on the tool cost, against {s_lab} +₹{c_s:,.0f}."
    return pick | {"why": pick["why"] + note, "cost_options": {"thicker_inr": round(c_t, 2), "steel_inr": round(c_s, 2)}}


def _steel_step(des: dict, c, run: dict, R: dict, lim: dict, old: dict, used_up: str = "", lead: str = "") -> dict | None:
    """Stage 78c R3 (owner 17 Dec 2026, "1+2"): the shoe is at its thickest (shoe_fix_max_mm) and no further parallel fits, but
    it is still over its steel's allowed stress: the die set plate steel is made stronger (the cheapest plate steel of the same
    kind that holds the stress). Bending is not helped by a stronger steel: only when the deflection is within its limit."""
    from .mould_support import stronger_steel
    if run.get("ok_stress", True) or not run.get("ok_deflection", True):
        return None
    code = run.get("steel") or getattr(c, "material", "") or ""
    s0, allow = float(run["max_von_mises_mpa"]), float(lim["fea_allow_stress_mpa"])
    now, nxt = stronger_steel(code, s0, R["shoe_fix_target"])
    if not nxt:
        return None
    a1 = float(nxt["allow_stress_mpa"])
    return {"key": des["key"], "name": des["name"], "item": c.no, "run_id": run["id"], "lever": "grade",
            "line_key": f"{des['key']}|__base__",
            "before": {"steel": code, "stress_mpa": s0, "allow_mpa": allow, "shoe_mm": float(c.size[2]),
                       "deflection_mm": float(run["max_deflection_mm"]), "support": run.get("support"),
                       "span_mm": float(old.get("span_mm") or 0)},
            "after": {"steel": nxt["code"], "allow_mpa": a1},
            "support": dict(old),
            "why": ((lead or (f"bottom shoe {float(c.size[2]):g} mm: thicker helps no more - {used_up}" if used_up else
                     f"bottom shoe at its thickest ({float(c.size[2]):g} mm, shoe_fix_max_mm {R['shoe_fix_max_mm']:g}) with no further "
                     "parallel")) + f"; deflection {float(run['max_deflection_mm']):.3f} mm is within the limit, stress {s0:.0f} MPa is over the "
                    f"{allow:g} MPa allowed for steel {code}: die set plate steel {code} → {nxt['code']} (allowed {a1:g} MPa, "
                    f"{nxt.get('rate_per_kg') or 0:g} ₹/kg against {(now or {}).get('rate_per_kg') or 0:g} ₹/kg)"
                    + ("" if a1 * R["shoe_fix_target"] >= s0 else " - the strongest plate steel, still short: check again")
                    + ". A stronger steel does not bend less: stress only."),
            "limits": {"deflection_mm": lim["fea_max_deflection_mm"], "stress_mpa": allow}}


def apply(part_id: int, keys: list | None = None, note: str = "", only: set | None = None) -> dict:
    """Store the proposed correction as the next tool design revision, work the tool cost and part cost out again; the tool
    design is then made again with it (its data changed) and the FEA is to be run again on it."""
    from . import register
    p = propose(part_id, only)
    chosen = [x for x in p["dies"] if not keys or x["key"] in keys]
    if not chosen:
        if p.get("stopped"):
            raise SupportError("No further correction within the design rules: "
                               + "; ".join(f"{x['name']}: {x['why']}" for x in p["stopped"]) + ".")
        raise SupportError("Nothing to correct: no bottom shoe over a limit in the latest strength check of the current tool design. "
                           "(A line at Go with risk is not corrected: choose Do correction for it on the FEA page first.)")
    d = register.part_detail(part_id, with_rm=False)
    si = dict(d.get("sheet_inputs") or {})
    cur = current(si)
    new_rev = cur["rev"] + 1
    dies = dict(cur["dies"])
    for x in chosen:
        if x.get("lever") == "grade" and not x["support"]:
            continue                                     # a steel change only: no parallels / thicker shoe stored
        dies[x["key"]] = x["support"] | {"rev": new_rev}
    grades = [x for x in chosen if x.get("lever") == "grade"]
    if grades:
        # the die set plate steel you would pick on the Tool BOM page (tool cost → die set line grade)
        ti = dict(d.get("tool_inputs") or {})
        bom = {k: dict(v) for k, v in (ti.get("bom") or {}).items()}
        for x in grades:
            bom[x["line_key"]] = dict(bom.get(x["line_key"]) or {}) | {"grade": x["after"]["steel"]}
        ti["bom"] = bom
        register.update_part(part_id, {"tool_inputs": ti}, refresh=False)
        d = register.part_detail(part_id, with_rm=False)
    hist = cur["history"] + [{"rev": new_rev, "by": register.user(), "note": note.strip(),
                              "dies": [{"key": x["key"], "name": x["name"], "run_id": x["run_id"], "before": x["before"],
                                        "after": x["after"], "why": x["why"]} for x in chosen]}]
    si["die_support"] = {"rev": new_rev, "dies": dies, "history": hist} | ({"concepts": cur["concepts"]} if cur["concepts"] else {})
    register.update_part(part_id, {"sheet_inputs": si}, refresh=False)
    cost = register.compute_tool(part_id, f"tool design Rev{new_rev:02d}: FEA correction of the bottom shoe")
    # the new tool cost may choose another die set (cost worked out by older rules): the parallels follow it, stored and costed
    fits = {des["key"]: des["support_refit"] for _, des in register.tool_designs(part_id)[2] if des.get("support_refit")}
    if fits:
        si["die_support"]["dies"] = {k: v | fits.get(k, {}) for k, v in dies.items()}
        for x in si["die_support"]["history"][-1]["dies"]:
            f = fits.get(x["key"])
            if f and x["after"].get("parallels"):
                x["after"] = x["after"] | {"parallels": len(f["bands"]), "span_mm": f["span_mm"]}
                x["why"] += f" The new tool cost chose another die set: {len(f['bands'])} parallels placed again on it."
        register.update_part(part_id, {"sheet_inputs": si}, refresh=False)
        cost = register.compute_tool(part_id, f"tool design Rev{new_rev:02d}: parallels placed again for the new die set")
    try:
        register.compute_piece(part_id, f"tool design Rev{new_rev:02d}: FEA correction of the bottom shoe")
    except Exception:  # noqa: BLE001 - the part cost follows on its own when it cannot be made now
        pass
    return {"part_id": part_id, "design_rev": new_rev, "dies": chosen, "tool_cost_version": cost.get("version"),
            "tool_cost_stored": cost.get("stored")}
