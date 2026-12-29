"""Shrinkage % of a part: one rule for every tool made from the part (mould, die-casting die, pattern, forging die).

    1. the value typed on the part page (parts.shrinkage_pct)
    2. the value of the material (Mould & die database -> Material shrinkage)
    3. the rule of the process (Design rules: shrinkage_pct; forging: hot_shrink_pct)

used() is the only place that decides it: the mould and pattern design (mould_design.py) and the forging dies (forging_die.py) call it
with the part, and everything made from the tool design (3D, drawings, strength check, cooling, gate of Simulation 2, shot) follows.
The search for slides and lifters of the tool cost (side_actions.found) stays on the rule of the process, so no cost moves.
Flow and cross-flow values are kept and shown only: the cavity is made with the one value, because a cavity stretched differently in
two directions needs the flow direction confirmed by the mould designer. `Flow materials -> shrinkage_pct` is not used by anything.
"""

from __future__ import annotations

from . import mould_db

RULE = {"plastic": "shrinkage_pct", "die_casting": "shrinkage_pct", "eps": "shrinkage_pct", "blow": "shrinkage_pct",
        "foundry": "shrinkage_pct", "forging": "hot_shrink_pct"}
MAX_PCT = 10.0
_NAMES: dict = {}
OWNER = "Starting value given by the owner, Dec 2026: replace with the supplier's datasheet"
# (material, %) - the grades the owner gave a value for; every other grade is added blank
VALUES = {"PP CaCO3 30 % (mineral filled)": 1.0, "PP (polypropylene)": 1.6, "PP talc filled 20 %": 1.0, "ABS": 0.5, "PC (polycarbonate)": 0.6,
          "PC/ABS": 0.6, "HIPS (high impact polystyrene)": 0.5, "GPPS (general purpose polystyrene)": 0.5, "PMMA (acrylic)": 0.5,
          "POM (acetal)": 2.0, "PA6": 1.5, "PA66 (unfilled)": 1.5, "PA6 GF30": 0.5, "PA66 GF30": 0.5, "PBT (unfilled)": 1.8}


def seed() -> dict:
    """Add the missing Material shrinkage rows (existing rows are never changed): plastic values as Example, all others blank."""
    from . import master_data
    d = mould_db.tables()
    rows = d["material_shrinkage"]
    have = {(r["part_type"], r["material"]) for r in rows}
    out = {"filled": 0, "blank": 0}
    for m in master_data.tables()["Materials"]:
        key = (m["part_type"], m["material"])
        if m["part_type"] not in RULE or key in have:
            continue
        v = VALUES.get(m["material"]) if m["part_type"] == "plastic" else None
        rows.append({"part_type": key[0], "material": key[1], "shrinkage_pct": v, "min_pct": None, "max_pct": None, "flow_pct": None,
                     "cross_pct": None, "source": OWNER if v is not None else "", "is_example": v is not None, "notes": ""})
        have.add(key)
        out["filled" if v is not None else "blank"] += 1
    if any(out.values()):
        mould_db.write(d)
    return out


def validate(clean: dict) -> None:
    for i, r in enumerate(clean.get("material_shrinkage", []), start=2):
        where = f"Material shrinkage row {i} ({r['material']})"
        if r["part_type"] not in RULE:
            raise mould_db.MouldDbError(f"{where}: shrinkage is for {', '.join(RULE)}.")
        for c in ("shrinkage_pct", "min_pct", "max_pct", "flow_pct", "cross_pct"):
            if r.get(c) is not None and not 0 <= r[c] <= MAX_PCT:
                raise mould_db.MouldDbError(f"{where}: shrinkage must be 0 to {MAX_PCT:g} %.")
        lo, v, hi = r.get("min_pct"), r.get("shrinkage_pct"), r.get("max_pct")
        if lo is not None and hi is not None and lo > hi:
            raise mould_db.MouldDbError(f"{where}: the min value is above the max value.")
        if v is not None and ((lo is not None and v < lo) or (hi is not None and v > hi)):
            raise mould_db.MouldDbError(f"{where}: {v:g} % is outside its own min and max.")


def material_row(part_type: str, material: str) -> dict | None:
    return next((r for r in mould_db.tables().get("material_shrinkage") or [] if r["part_type"] == part_type and r["material"] == material), None)


def rule_row(part_type: str) -> dict | None:
    r = mould_db.design_rules(part_type).get(RULE.get(part_type, ""))
    return r if r and r.get("value") is not None else None


def _rule_name(part_type: str, rule: dict) -> str:
    """The code the Master data page shows for the rule (DR-135 ...), kept while the master data is unchanged."""
    from . import costing_db, item_codes
    key = (str(costing_db.stamp()), part_type)
    if key not in _NAMES:
        if len(_NAMES) > 50:
            _NAMES.clear()
        code = item_codes.known("design_rules", rule)
        _NAMES[key] = f"rule {code}" if code else "the Design rule"
    return _NAMES[key]


def used(part_type: str, part: dict) -> dict | None:
    """{pct, source: part | material | rule, text, message, ...} of the part; None = no shrinkage in this process."""
    if part_type not in RULE:
        return None
    material, typed = part.get("material") or "", part.get("shrinkage_pct")
    row, rule = material_row(part_type, material) or {}, rule_row(part_type)
    own = row.get("shrinkage_pct")
    rule_name = _rule_name(part_type, rule) if rule else ""
    msg = []
    if typed is not None:
        pct, source, text = float(typed), "part", "typed on the part page"
    elif own is not None:
        pct, source, text = float(own), "material", f"material {material}" + (", Example" if row.get("is_example") else "")
    elif rule:
        pct, source, text = float(rule["value"]), "rule", f"{rule_name} of the process" + (", Example" if rule.get("is_example") else "")
        msg.append(f"{material or 'The material'} has no shrinkage value, so {rule_name} ({pct:g} %) is used. Enter the value of your grade in "
                   "Master data (Material shrinkage) or on the part page.")
    else:
        return None
    lo, hi = row.get("min_pct"), row.get("max_pct")
    if (lo is not None and pct < lo) or (hi is not None and pct > hi):
        msg.append(f"{pct:g} % is outside the range of {material} ({'' if lo is None else f'{lo:g}'} to {'' if hi is None else f'{hi:g}'} %).")
    fl, cr = row.get("flow_pct"), row.get("cross_pct")
    if fl is not None and cr is not None and abs(fl - cr) > 1e-9:
        msg.append(f"{material} shrinks {fl:g} % along the flow and {cr:g} % across it. The cavity is made with one value ({pct:g} %): the mould "
                   "designer decides about two values.")
    return {"pct": pct, "source": source, "text": text, "label": f"{pct:g} % ({text})", "message": " ".join(msg), "material": material,
            "material_pct": own, "rule_pct": float(rule["value"]) if rule else None, "rule": rule_name, "min_pct": lo, "max_pct": hi,
            "flow_pct": fl, "cross_pct": cr, "row_source": row.get("source") or ""}


def need(part_type: str, part: dict) -> dict:
    from .tool_design import DesignError
    out = used(part_type, part)
    if out is None:
        raise DesignError(f"Mould & die database → Design rules has no '{RULE.get(part_type, 'shrinkage_pct')}'.")
    return out


def notes(info: dict) -> list[str]:
    return [info["message"]] if info["message"] else []


def stamp(part_type: str, part: dict) -> list:
    """For the fingerprint of the kept tool designs: empty while the rule of the process is used, so an update does not make the tool
    designs again of parts whose shrinkage did not change."""
    u = used(part_type, part)
    return [] if u is None or u["source"] == "rule" else [["shrinkage", u["pct"], u["source"]]]
