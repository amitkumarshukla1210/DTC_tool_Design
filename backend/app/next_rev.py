"""'Next Rev. and run' of Simulation 1 and Simulation 2 (owner, 30 Dec 2026: "if I want to run next Rev. after selecting my decision,
I should have the option for next rev and run").

A new revision only when something is changed (owner: ok):
  Simulation 2  the gate of the mould design is moved and / or more gates are given. It is the real gate of the mould: 3D, drawings,
                runner, gross weight, tool BOM and cost follow; the simulation then runs on it. (Vents, overflows, coolers, an added
                edge gate: 'Fix mould design'.)
  Simulation 1  another material grade. (Another shape: 'Fix part 3D' or a new 3D file.)
The place is kept in tool_inputs.gate_place = {dx, dy, gates, rev, history}: mm from the place the design rules give, in mould axes."""
from __future__ import annotations

import time

from . import mould_db

TYPES = ("plastic", "die_casting", "eps", "foundry")            # a blow mould has no gate
MAX_GATES = 8
COUNT = {"plastic": "gates", "eps": "fill_guns"}                # the Mould systems value that holds the number per cavity
VARS = {"gp_nozzles": "Hot-runner nozzles per cavity added by Next Rev. of Simulation 2"}
_NOTE = "EXAMPLE placeholder - replace with your supplier / catalogue value"
BOM = ({"element": "Hot runner nozzle (added gate)", "quantity_rule": "gp_nozzles * cavities", "unit_cost_rule": "45000"},
       # one cavity had no manifold: now it needs one; with more cavities the manifold gets more drops (same prices as its own line)
       {"element": "Hot runner manifold drops (added gate)", "quantity_rule": "1 if gp_nozzles > 0 else 0",
        "unit_cost_rule": "(60000 if cavities <= 1 else 0) + 15000 * cavities * gp_nozzles + (15000 * cavities if cavities <= 1 else 0)"})


class NextRevError(ValueError):
    pass


def seed() -> dict:
    """Add the two BOM rows when missing (your rows are never changed)."""
    d = mould_db.tables()
    have = {(r["part_type"], r["element"]) for r in d["bom_elements"]}
    new = [{"part_type": "plastic", "category": "bought_out", "weight_rule": "0", "hours_rule": "0", "amount_rule": "0", "make": "YUDO / Synventive",
            "price_each_inr": 0.0, "is_example": True, "notes": _NOTE} | r for r in BOM if ("plastic", r["element"]) not in have]
    if new:
        d["bom_elements"] += new
        mould_db.write(d)
    return {"added": len(new)}


# ---------- on the part ----------

def current(tool_inputs: dict | None) -> dict:
    return dict((tool_inputs or {}).get("gate_place") or {})


def validate(v) -> dict | None:
    if not v:
        return None
    if not isinstance(v, dict):
        raise NextRevError("gate_place must be an object.")
    n = v.get("gates")
    out = {"dx": round(float(v.get("dx") or 0), 2), "dy": round(float(v.get("dy") or 0), 2), "gates": int(n) if n else None,
           "rev": int(v.get("rev") or 0), "history": list(v.get("history") or [])[-50:]}
    if out["gates"] is not None and not 1 <= out["gates"] <= MAX_GATES:
        raise NextRevError(f"Gates per cavity: 1 to {MAX_GATES}.")
    return out


def typed(part_type: str, tool_inputs: dict | None) -> dict:
    """The number of gates as a typed Mould systems value."""
    n = current(tool_inputs).get("gates")
    return {COUNT[part_type]: float(n)} if n and part_type in COUNT else {}


def nozzles(gate_place: dict | None) -> float:
    return float(max(0, int((gate_place or {}).get("gates") or 1) - 1))


# ---------- the page ----------

def _design(part_id: int) -> tuple[dict, dict]:
    from . import register
    d, _, designs = register.tool_designs(part_id)
    return d, (designs[0][1] if designs else {})


def _own(des: dict) -> list[dict]:
    """The gates of the first cavity that the design itself places (not the ones added by Fix mould design)."""
    g = [x for x in des.get("gates") or [] if "mould fix" not in str(x.get("kind"))]
    return [x for x in g if tuple(x["cell"]) == tuple(g[0]["cell"])]


def _shape(des: dict):
    return next((c.shape for c in des.get("components") or [] if c.kind == "ref"), None)


def state(part_id: int) -> dict:
    """What can be changed for the next revision of Simulation 2, and where the gate is now."""
    d, des = _design(part_id)
    pt, gates, s = des.get("part_type") or "", None, _shape(des)
    if pt not in TYPES or not des.get("gates") or s is None:
        return {"can": False, "why": "This mould has no gate to move: use Fix mould design."}
    gates, bb, gp = _own(des), s.BoundingBox(), current(d.get("tool_inputs"))
    kind = gates[0]["kind"]
    top = kind in ("hot-runner nozzle", "direct sprue", "fill gun")
    along_y = not top and (kind == "ingate" or abs(abs(gates[0]["x"]) - bb.xlen / 2) < 0.6)     # an edge gate only moves along its side
    count = pt == "eps" or kind == "hot-runner nozzle" or (pt == "plastic" and kind == "edge")
    return {"can": True, "kind": kind, "gates": len(gates), "count": count, "dx": gp.get("dx") or 0.0, "dy": gp.get("dy") or 0.0,
            "move_x": top or not along_y, "move_y": top or along_y, "max_x": round(bb.xlen / 2, 1), "max_y": round(bb.ylen / 2, 1),
            "at": [[round(g["x"], 1), round(g["y"], 1)] for g in gates], "design_rev": int(des.get("design_rev") or 0),
            "count_note": "" if count else "More gates here: 'Fix mould design' adds an edge gate" + (
                ", or choose a hot runner." if kind == "direct sprue" else "."), "history": gp.get("history") or []}


def problems(des: dict, kind: str, wanted: int) -> list[str]:
    """Why the moved gate cannot be made (empty = it can)."""
    import cadquery as cq
    s, gates = _shape(des), _own(des) if des.get("gates") else []
    out = []
    if len(gates) != wanted or any(g["kind"] != kind for g in gates):
        out.append("a gate would miss the part")
    bb = s.BoundingBox()
    for g in gates:
        off = abs(g["x"]) > bb.xlen / 2 + 1 or abs(g["y"]) > bb.ylen / 2 + 1
        if off or s.distance(cq.Vertex.makeVertex(g["x"], g["y"], g["z"])) > 2.0:
            out.append(f"the gate at X {g['x']:.0f}, Y {g['y']:.0f} mm does not touch the part")
    return out + list(des.get("gate_clash") or [])


def save_gate(part_id: int, data: dict) -> dict:
    """Move / add gates: the next tool design revision with its cost. The design is built and checked first; a place that cannot be
    made is taken back and refused with the reason."""
    from . import auth, mould_fix, register
    from . import projects_db as db
    if auth.server_mode() and not auth.current():
        raise NextRevError("Log in to make the next revision.")
    st = state(part_id)
    if not st["can"]:
        raise NextRevError(st["why"])
    try:
        want = {k: round(float(data.get(k) if data.get(k) not in (None, "") else st[k]), 2) for k in ("dx", "dy")}
        n = int(data.get("gates") or st["gates"])
    except (TypeError, ValueError):
        raise NextRevError("Gate place and number of gates must be numbers.") from None
    for k, ax in (("dx", "x"), ("dy", "y")):
        if want[k] != st[k] and not st["move_" + ax]:
            raise NextRevError(f"This gate is on the side of the part: it moves along {'Y' if ax == 'x' else 'X'} only.")
    if n != st["gates"] and not st["count"]:
        raise NextRevError(st["count_note"])
    if want["dx"] == st["dx"] and want["dy"] == st["dy"] and n == st["gates"]:
        raise NextRevError("Nothing is changed: the same gate gives the same result. Move the gate or change the number of gates.")
    d = register.part_detail(part_id, with_rm=False)
    ti, old, who = dict(d.get("tool_inputs") or {}), current(d.get("tool_inputs")), register.user()
    rev = mould_fix.design_rev(ti) + 1
    what = [f"gate moved to X {want['dx']:g}, Y {want['dy']:g} mm" if (want["dx"], want["dy"]) != (st["dx"], st["dy"]) else "",
            f"{st['gates']} → {n} gates per cavity" if n != st["gates"] else ""]
    what = ", ".join(x for x in what if x)
    new = want | {"gates": n if st["count"] and (n != st["gates"] or old.get("gates")) else old.get("gates"), "rev": rev, "history": (old.get("history") or []) + [
        {"rev": rev, "by": who, "at": time.strftime("%Y-%m-%d %H:%M"), "fixes": [{"label": what[0].upper() + what[1:]}]}]}
    before = d.get("tool_cost_inr")
    register.update_part(part_id, {"tool_inputs": ti | {"gate_place": validate(new)}}, refresh=False)
    try:
        bad = problems(_design(part_id)[1], st["kind"], n)
    except Exception as exc:  # noqa: BLE001 - the design cannot be made with it: taken back below
        bad = [str(exc)[:200]]
    if bad:
        register.update_part(part_id, {"tool_inputs": ti | {"gate_place": old}}, refresh=False)
        raise NextRevError("Not possible: " + "; ".join(dict.fromkeys(bad)) + ". Nothing was changed; choose another place.")
    why = f"tool design Rev{rev:02d}: {what}"
    register.compute_tool(part_id, why[:300])
    try:
        register.compute_piece(part_id, why[:300])
    except Exception:  # noqa: BLE001 - the part cost follows on its own when it cannot be made now
        pass
    after = register.part_detail(part_id, with_rm=False).get("tool_cost_inr")
    with db.engine().begin() as conn:
        register._log(conn, "part", part_id, "gate_moved", {"by": who, "design_rev": rev, "what": what, "tool_before_inr": before, "tool_after_inr": after})
    return {"design_rev": rev, "what": what, "tool_before_inr": before, "tool_after_inr": after}


def save_material(part_id: int, data: dict) -> dict:
    """Simulation 1 with another grade: the part's material is changed (its costs follow) and Simulation 1 is worked out again."""
    from . import apart, register, step_revs
    new = str((data or {}).get("material") or "").strip()
    d = register.part_detail(part_id, with_rm=False)
    if not new or new == d["material"]:
        raise NextRevError("Nothing is changed: the same material gives the same result. Choose another grade, or change the 3D (Fix part 3D).")
    last = lambda st: next(x for x in st["steps"] if x["step"] == "sim1")["latest"]                              # noqa: E731
    was = last(step_revs.refresh(part_id))
    register.update_part(part_id, {"material": new})
    if step_revs.part_type(part_id) not in ("sheet_metal", "forging"):       # those two are worked out when the steps are read
        apart.call("register", "simulation_result", part_id)
    st = step_revs.refresh(part_id)
    now = last(st)
    return {"material": new, "was": d["material"], "rev": (now or {}).get("rev"), "new_rev": (now or {}).get("rev") != (was or {}).get("rev"), "status": st}
