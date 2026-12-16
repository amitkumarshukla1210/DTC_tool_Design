"""The shot of a mould or casting tool in 3D (roadmap stage 78b, owner's request 16 Dec 2026): the parts of every cavity with
the feed system of the tool design (plastic: sprue, runner, gates; die casting: biscuit, runner, gates, overflows; foundry:
sprue, runner, ingates, risers), measured in 3D, as a STEP file and the gross weight of the RM cost.

    feed volume    the feed solids of the tool design joined together, minus the parts (a gate reaches 0.5 mm into its part)
    feed per part  feed volume ÷ cavities → × density = feed (g) in the gross weight, instead of the feed-system formulas
                   (stage 69); the formulas stay for parts whose tool design was not made yet
Hot runner, EPS and blow moulds have no feed system in the shot (gross weight = net weight, as before). Sheet metal: the gross
weight is the strip layout (pitch × strip width × thickness), not a shot.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import cadquery as cq
from sqlalchemy import select

from . import projects_db as db

TOOL_KEYS = ("mould", "pattern")


class ShotError(ValueError):
    pass


def _design(designs: list) -> dict | None:
    return next((des for _, des in designs if des.get("key") in TOOL_KEYS), None)


def _parts(des: dict) -> list:
    ref = next((c for c in des["components"] if c.kind == "ref"), None)
    if ref is None:
        return []
    return [ref.shape.translate(cq.Vector(*loc)) for loc in ref.locs]


def measure(des: dict) -> dict | None:
    """{cavities, part_cm3, feed_cm3, shot_cm3, items, method} of a mould / pattern design, None without a feed system."""
    feed = des.get("feed") or []
    parts = _parts(des)
    if not parts:
        return None
    part_cm3 = parts[0].Volume() / 1000
    if not feed:
        return {"cavities": len(parts), "part_cm3": part_cm3, "feed_cm3": 0.0, "shot_cm3": part_cm3 * len(parts), "items": [],
                "method": "no feed system in the tool design (hot runner, EPS or blow mould)"}
    items = [{"name": n, "cm3": round(s.Volume() / 1000, 4)} for n, s in feed]
    try:
        joined = feed[0][1]
        for _, s in feed[1:]:
            joined = joined.fuse(s)
        joined = joined.clean()
        inside = cq.Compound.makeCompound(parts)
        only = joined.cut(inside)
        feed_cm3 = only.Volume() / 1000
        method = "feed solids joined, the parts taken out (OpenCascade booleans)"
        if not (0 < feed_cm3 <= sum(i["cm3"] for i in items) * 1.001):
            raise ValueError("boolean result out of range")
    except Exception:  # noqa: BLE001 - a failed boolean: the sum of the pieces (overlaps counted twice, a little more)
        feed_cm3 = sum(i["cm3"] for i in items)
        method = "sum of the feed pieces (the join failed: overlaps counted twice)"
    return {"cavities": len(parts), "part_cm3": part_cm3, "feed_cm3": feed_cm3, "shot_cm3": part_cm3 * len(parts) + feed_cm3,
            "items": items, "method": method}


def store(part_id: int, rev: dict, designs: list) -> dict | None:
    """Write a shot row for the revision when the shot changed (called when the tool design is made); never raises."""
    try:
        des = _design(designs)
        m = measure(des) if des else None
        if not m:
            return None
        row = latest(part_id, rev["id"])
        same = row and row["cavities"] == m["cavities"] and abs(row["feed_cm3"] - m["feed_cm3"]) < 1e-3 \
            and abs(row["part_cm3"] - m["part_cm3"]) < 1e-3 and row["tool_key"] == des["key"]
        if same:
            return row
        with db.engine().begin() as conn:
            conn.execute(db.shot_weights.insert().values(part_id=part_id, revision_id=rev["id"], tool_key=des["key"],
                                                         cavities=m["cavities"], part_cm3=m["part_cm3"], feed_cm3=m["feed_cm3"],
                                                         shot_cm3=m["shot_cm3"], items=m["items"], method=m["method"]))
        return latest(part_id, rev["id"])
    except Exception:  # noqa: BLE001 - the shot never stops a tool design; the RM cost keeps its formulas
        return None


def latest(part_id: int, revision_id: int) -> dict | None:
    with db.engine().connect() as conn:
        r = conn.execute(select(db.shot_weights).where(db.shot_weights.c.part_id == part_id,
                                                       db.shot_weights.c.revision_id == revision_id)
                         .order_by(db.shot_weights.c.id.desc()).limit(1)).mappings().first()
    return dict(r) if r else None


def step(part_id: int) -> tuple[bytes, str]:
    """The shot as one STEP file: the part of every cavity and the feed system, as the tool design places them."""
    from . import register
    d, rev, designs = register.tool_designs(part_id)
    des = _design(designs)
    if not des:
        raise ShotError("The shot 3D is made for moulds and casting tools that are filled (plastic, die casting, foundry, "
                        "EPS, blow moulding).")
    solids = _parts(des) + [s for _, s in des.get("feed") or []]
    if not solids:
        raise ShotError("The tool design has no moulded part to show.")
    asm = cq.Assembly(name="shot")
    for i, s in enumerate(_parts(des), start=1):
        asm.add(s, name=f"part_{i}", color=cq.Color(0.55, 0.65, 0.85))
    for i, (n, s) in enumerate(des.get("feed") or [], start=1):
        asm.add(s, name=f"feed_{i}", color=cq.Color(0.9, 0.55, 0.2))
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "shot.step"
        asm.save(str(f), exportType="STEP")
        data = f.read_bytes()
    return data, f"{d['part_code']}_rev{rev['rev']}_shot.step"
