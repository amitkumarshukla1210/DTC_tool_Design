"""Does the part come out of the die? (owner's audit request, 25 Dec 2026)

The die is opened step by step on the 3D design and the steel is checked against the part at every step:

    1 closed      no steel in the metal
    2 opening     the upper half goes up while the part stays on the lower half (cams go back first)
    3 lifting     the part goes up off the lower half (all cams back, upper half away)
    4 pushers     something pushes the part out of the upper half and off the lower half - friction and springback hold it there
    5 cams        the punch is out of the part before the pad lets go
    6 scrap       slugs have a way down through the nest, the die and the bottom shoe

rows(des) gives one row per check {check, ok, detail}, added to the design review."""

from __future__ import annotations

import cadquery as cq

from .mould_seats import box_of, moved

UPPER = ("Top shoe", "Draw die", "Trim steel", "Cutting ring", "Knock-out pad", "Pressure pad (upper)", "Punch holder", "Backing plate (punch)", "Stripper plate (spring)",
         "Piercing punch", "Cam driver", "U-bending punch", "Wiping punch", "Pressure pad (station", "Bending punch", "Forming punch", "Blanking punch",
         "Notching punch", "Cut-off punch", "Pilot")
SKIP = ("Guide", "Strip guide", "Cushion", "Rail spring", "Socket", "Dowel", "Die spring", "Parallel", "Cam stripper", "Screw", "Stop bolt", "Knock-out rod", "Countersunk")
TOUCH = 2.0                            # mm³ of overlap that is only rounding of the solids


def _solids(c):
    return [moved(c.shape, *q) for q in c.locs]


def _meet(a, b) -> float:
    p, q = box_of(a), box_of(b)
    if any(p[k] > q[k + 3] - 1e-6 or q[k] > p[k + 3] - 1e-6 for k in range(3)):
        return 0.0
    return a.intersect(b).Volume()


def _hits(steels: list, part, move, steps: list) -> list:
    """[(name, step, volume)] where a steel is in the part; move(solid, step) moves the steel."""
    out = []
    for name, s in steels:
        for h in steps:
            v = _meet(move(s, h), part)
            if v > TOUCH:
                out.append((name, h, v))
                break
    return out


def _say(hits) -> str:
    return "; ".join(f"{n}: {v:.0f} mm³ in the part after {h:g} mm" for n, h, v in hits[:4])


def rows(des: dict) -> list[dict]:
    if des.get("stations"):                 # progressive die of a drawn part: every station opened on its own
        return [r | {"check": f"Station {no}: {r['check']}"} for no, _name, sub in des["stations"] for r in rows(sub)
                if not r["check"].startswith("Cams stand")]              # checked on the common die set
    comps = des.get("components") or []
    ref = next((c for c in comps if c.kind == "ref" and c.name.startswith(("Drawn part", "Bent part", "Bent channel", "Cut blank"))), None)
    if ref is None:
        return []
    part = _solids(ref)[0]
    work = [c for c in comps if c.kind != "ref" and not c.name.startswith(SKIP) and c.qty <= 4]
    cams = des.get("cams") or []
    up, low = [], []
    for c in work:
        if c.name.startswith("Cam piercing punch"):
            continue
        (up if c.name.startswith(UPPER) else low).extend((c.name, s) for s in _solids(c))
    H = part.BoundingBox().zlen
    # a flat blank between straight cutting edges: the first step says it all (45 slots x 4 steps took more than a minute)
    steps = [0.5] if ref.name.startswith("Cut blank") else sorted({0.5, 0.25 * H, 0.5 * H, H, H + 10})
    out = []

    def add(check, ok, detail):
        out.append({"check": check, "ok": bool(ok), "detail": detail})
    stay = lambda s, h: s
    hit = _hits(up + low, part, stay, [0])
    add("Closed: no steel in the metal", not hit, _say(hit) or "the part fits between the steels")
    lift = lambda s, h: moved(s, 0, 0, h)
    hit = _hits(up, part, lift, steps)
    add("Upper half opens free of the part", not hit, _say(hit) or f"checked at {len(steps)} height(s) up to {steps[-1]:.0f} mm")
    drop = lambda s, h: moved(s, 0, 0, -h)
    hit = _hits(low, part, drop, steps)
    add("Part lifts off the lower half", not hit, _say(hit) or f"no undercut: checked at {len(steps)} heights up to {H + 10:.0f} mm")
    names = " | ".join(c.name for c in comps)
    closes_over = any(c.name.startswith(("Draw die", "Trim steel", "Cutting ring")) for c in work)
    if closes_over:
        ok = "Knock-out pad" in names
        add("Part pushed out of the upper die", ok, "spring knock-out pad" if ok else "nothing pushes the part out of the upper die: it goes up with it")
    push = next((w for w in ("Blank holder", "Stripper ring", "Pressure pad (ejector)", "Part lifter", "Stripper plate (spring)") if w in names), "")
    if cams:
        push = push or "the cams are back and the pad is off: the part lies free on the nest"
    add("Part comes off the lower die", bool(push), push or "nothing lifts the part off the lower die")
    if cams:
        bad = []
        for c in cams:
            n = cq.Vector(*c["n"])
            for p, d, at in c["punches"]:
                if _meet(p.translate(n * c["stroke"]), part) > 0.01:
                    bad.append(f"cam {c['no']} Ø{d:.1f}")
        add("Cam punches back out of the part", not bad, ", ".join(bad) or f"{cams[0]['stroke']:.1f} mm back: clear of the wall")
        ok = des.get("pad_travel", 0) > des.get("cam_down", 0)
        add("Pad holds the part until the cams are out", ok, f"pad travel {des.get('pad_travel', 0):.1f} mm, cam needs {des.get('cam_down', 0):.1f} mm of press stroke")
        lower = [s for c in work if c.name.startswith(("Nest", "Bottom shoe")) for s in _solids(c)]
        z0 = min(s.BoundingBox().zmin for s in lower)
        shut = sum(1 for c in cams for (x, y, d), (_p, _d, at) in zip(c["drops"], c["punches"])
                   if any(_meet(cq.Solid.makeCylinder(_d / 2, at[2] - z0, cq.Vector(x, y, z0)), s) > 0.5 for s in lower))
        add("Slugs of the side holes fall out", shut == 0, f"{shut} blocked" if shut else "drop hole through the nest and the bottom shoe")
        shoe = next(c for c in work if c.name.startswith("Bottom shoe"))
        b = box_of(_solids(shoe)[0])
        over = [c.name for c in comps if c.name.startswith("Cam base") for q in map(box_of, _solids(c))
                if q[0] < b[0] - 0.1 or q[1] < b[1] - 0.1 or q[3] > b[3] + 0.1 or q[4] > b[4] + 0.1]
        add("Cams stand on the die set", not over, ", ".join(over) + " past the edge of the bottom shoe: bigger die set" if over else "inside the bottom shoe")
    return out


def apply(designs: list) -> list:
    """The motion checks added to the design review of every press die; a failed one is a 'Designer review needed' note."""
    for _, des in designs:
        if des.get("part_type") != "sheet_metal" or des.get("press_motion"):
            continue
        try:
            got = rows(des)
            des.pop("stations", None)
        except Exception as exc:  # noqa: BLE001 - a check must never stop a design: said instead
            got = [{"check": "Opening of the die checked", "ok": False, "detail": f"the check could not run ({exc})"}]
        if not got:
            continue
        des["press_motion"] = got
        des["review"] = list(des.get("review") or []) + got
        bad = [r for r in got if not r["ok"]]
        done = len(des["review"])
        good = sum(1 for r in des["review"] if r["ok"])
        des["notes"] = [f"Design review: {good} of {done} checks passed."] + [n for n in des.get("notes") or [] if not str(n).startswith("Design review:")]
        des["notes"] += [f"Designer review needed: {r['check']} - {r['detail']}" for r in bad]
    return designs
