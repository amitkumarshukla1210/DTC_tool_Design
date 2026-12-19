"""Post processes of a part (roadmap stage 71c): gate trimming, deflashing, deburring, drilling, tapping, heat treatment,
plating, coating, painting, inspection ... chosen per part on the Part costing tab and costed into the part cost.

Every value is traceable:
    Mould & die database → Post processes   the process list: cost basis, machine, cycle time, operators, rate item
    Master data → Machines + Rates           machine hour rate (full MHR trace) and labour rate of the operator grade
    Rates (process_unit)                      price per kg / per dm² / per piece of the bought-in treatments (monthly, approved)
    Cost formulas, scope post_process         the formula (one row set, run once per chosen process)
    3D model                                  net weight, surface (dm²), drilled holes (drilling / tapping per hole)

The cost formulas use 0 / 1 basis flags so one formula set covers every basis:
    machine_cost = is_machine × (mhr + operators × labour_rate) × cycle_s × qty ÷ 3600 ÷ parts_per_cycle
    rate_cost    = (is_per_kg × net_kg + is_per_dm2 × area_dm2 + is_per_piece × qty) × rate
    post_cost    = machine_cost + rate_cost
The part cost (scope piece) adds the sum of all chosen processes as post_process_cost.
"""

from __future__ import annotations

from . import costing_setup, master_data, mould_db, rate_engine, rates
from .trace import Trace

SCOPE = "post_process"
TABLE = "post_processes"
EXAMPLE = "EXAMPLE (stage 71c) - replace with your shop's value"
BASES = ("machine_time", "per_kg_net", "per_dm2", "per_piece")
QTY_FROM = ("one", "holes")          # holes: drilled holes found in the 3D model (drilling, tapping)
RATE_CAT = "process_unit"
RATE_REF = "Heat treatment (per kg)"  # other countries: INR value × (that country's value ÷ its India value)

# code, name, part types (comma list or all), basis, machine, cycle s (per part / per hole), parts per cycle, operators, qty from,
# rate item (per kg / dm² / piece bases), INR rate, description
PROCESSES = [
    ("gate_trim", "Gate / runner trimming", "plastic,die_casting,foundry,blow", "machine_time", "PP-TRIM", 6, 1, 1, "one", "", 0,
     "Cut the gate / runner off on a trim press or by hand"),
    ("deflash", "Deflashing / fettling", "die_casting,foundry,plastic", "machine_time", "PP-GRIND", 20, 1, 1, "one", "", 0,
     "Remove flash and parting-line fins by grinding"),
    ("deburr", "Vibratory deburring (batch)", "sheet_metal,machined,die_casting,forging", "machine_time", "PP-VIBRO", 1800, 200, 0.2,
     "one", "", 0, "Batch in a vibratory bowl: cycle per batch ÷ parts per batch"),
    ("drilling", "Drilling (per hole)", "die_casting,foundry,forging,sheet_metal,plastic", "machine_time", "PP-DRILL", 12, 1, 1,
     "holes", "", 0, "Drill each hole: cycle per hole × drilled holes of the 3D (type a different count on the part)"),
    ("tapping", "Tapping (per hole)", "die_casting,foundry,forging,sheet_metal,machined", "machine_time", "PP-TAP", 10, 1, 1,
     "holes", "", 0, "Tap each hole: cycle per hole × holes (type the tapped holes on the part)"),
    ("heat_treat", "Heat treatment (hardening + tempering)", "machined,sheet_metal,foundry,die_casting", "per_kg_net", "", 0, 1, 0, "one",
     "Post: Heat treatment (per kg)", 30, "Bought-in heat treatment per kg of net part weight"),
    ("zinc_plating", "Zinc plating (Fe/Zn 8, passivated)", "sheet_metal,machined,forging,die_casting", "per_dm2", "", 0, 1, 0, "one",
     "Post: Zinc plating (per dm²)", 1.2, "Bought-in plating per dm² of part surface"),
    ("powder_coat", "Powder coating 60-80 µm", "sheet_metal,die_casting,machined,foundry", "per_dm2", "", 0, 1, 0, "one",
     "Post: Powder coating (per dm²)", 2.5, "Bought-in powder coating per dm² of part surface"),
    ("painting", "Wet painting (primer + top coat)", "plastic,sheet_metal,die_casting,foundry", "per_dm2", "", 0, 1, 0, "one",
     "Post: Wet painting (per dm²)", 3.5, "Bought-in painting per dm² of part surface"),
    ("anodising", "Anodising", "die_casting,machined", "per_dm2", "", 0, 1, 0, "one", "Post: Anodising (per dm²)", 2.0,
     "Bought-in anodising per dm² of part surface"),
    ("passivation", "Passivation (stainless steel)", "machined,sheet_metal", "per_kg_net", "", 0, 1, 0, "one",
     "Post: Passivation (per kg)", 15, "Bought-in passivation per kg of net part weight"),
    ("shear_blank", "Shear / blanking line: blank cut before the press (per stroke)", "sheet_metal", "per_piece", "", 0, 1, 0, "one",
     "Post: Shear line blank (per stroke)", 12, "Large-blank concept (b), stage 80 R5: the blank is cut on a shear / blanking line, "
     "price per stroke (one blank per part)"),
    ("inspection", "100 % visual inspection", "all", "machine_time", "PP-BENCH", 8, 1, 1, "one", "", 0,
     "Operator at an inspection bench"),
]
COLS = ("code", "name", "part_types", "basis", "machine_id", "cycle_s", "parts_per_cycle", "operators", "qty_from", "rate_item")
# machine id, name, process, kW, price INR, consumables INR/h
MACHINES = [
    ("PP-TRIM", "Trim press 10 t (gate / runner)", "Post process", 3, 450000, 15),
    ("PP-GRIND", "Fettling grinder (deflashing)", "Post process", 4, 150000, 25),
    ("PP-VIBRO", "Vibratory deburring bowl 300 l", "Post process", 5, 900000, 60),
    ("PP-DRILL", "Pillar drilling machine", "Post process", 1.5, 120000, 10),
    ("PP-TAP", "Tapping machine (servo)", "Post process", 1, 180000, 12),
    ("PP-BENCH", "Inspection bench with lighting", "Post process", 0.3, 40000, 2),
]

FORMULAS = [  # name, label, formula, unit, result, description
    ("machine_cost", "Machine + operator cost", "is_machine * (mhr + operators * labour_rate) * cycle_s * qty / 3600 / parts_per_cycle",
     "{cur}", 0, "Machine processes: (MHR + operators × labour rate) × cycle × quantity ÷ 3600 ÷ parts per cycle"),
    ("rate_qty", "Quantity priced", "is_per_kg * net_kg + is_per_dm2 * area_dm2 + is_per_piece * qty", "", 0,
     "Bought-in treatments: net kg, surface dm² or pieces, by the basis"),
    ("rate_cost", "Bought-in treatment cost", "rate_qty * rate", "{cur}", 0, "Quantity × price of the rate library"),
    ("post_cost", "Post process cost per part", "machine_cost + rate_cost", "{cur}", 1, "Machine cost + bought-in cost"),
]
from .post_items import POST_ITEMS as ITEMS  # noqa: E402
PIECE_OLD = ("rm_cost + preform_cost + utility_cost + process_cost + secondary_cost + insert_total + rejection_cost + overhead")
PIECE_NEW = PIECE_OLD + " + post_process_cost"


class PostError(ValueError):
    pass


def _seed_rates() -> int:
    from .material_grades import _approved, _has_rate
    refs = {r["country"]: r for r in _approved(RATE_CAT, RATE_REF)}
    base = refs.get("IN")
    n = 0
    for *_x, item, inr, _desc in PROCESSES:
        if not item or not base:
            continue
        per = "dm²" if "dm²" in item else "kg" if "kg" in item else "pc"
        for c, r in refs.items():
            if _has_rate(RATE_CAT, item, c):
                continue
            v = inr if c == "IN" else round(inr * r["value"] / base["value"], 3)
            rates.create({"category": RATE_CAT, "item": item, "country": c, "value": v, "unit": f"{r['currency']}/{per}",
                          "currency": r["currency"], "month": r["month"],
                          "source": f"EXAMPLE: INR {inr:g}/{per} scaled like '{RATE_REF}' - replace with your price", "is_example": True},
                         approve=True, origin="seed", approver="Example seed", system=True)
            n += 1
    from .forging import _scaled
    for mid, _n, _p, _kw, price, cons in MACHINES:
        n += _scaled("machine_price", mid, price, "machine price", rates.current_month())
        n += _scaled("consumables", mid, cons, "per hour", rates.current_month())
    return n


def seed() -> dict:
    """Add the post-process master data that is missing; existing rows are never changed. The part-cost row before_profit gets
    '+ post_process_cost' only while it is still the shipped text. Idempotent."""
    out = {"post_processes": 0, "machines": 0, "formulas": 0, "inputs": 0, "piece": 0, "rates": 0}
    d = mould_db.tables()
    have = {r["code"] for r in d.get(TABLE, [])}
    rows = list(d.get(TABLE, []))
    for code, name, pts, basis, mid, cyc, ppc, ops, qf, item, _inr, desc in PROCESSES:
        if code not in have:
            rows.append({"code": code, "name": name, "part_types": pts, "basis": basis, "machine_id": mid, "cycle_s": cyc,
                         "parts_per_cycle": ppc, "operators": ops, "qty_from": qf, "rate_item": item, "description": desc,
                         "is_example": True, "notes": EXAMPLE})
            out["post_processes"] += 1
    if out["post_processes"]:
        d[TABLE] = rows
        mould_db.write(d)
    s = costing_setup.tables()
    have = {r["machine_id"] for r in s["machines"]}
    for mid, name, proc, kw, *_ in MACHINES:
        if mid not in have:
            s["machines"].append({"machine_id": mid, "name": name, "process": proc, "power_kw": kw, "load_factor_pct": 60,
                                  "floor_area_m2": 4, "life_years": 10, "residual_pct": 5, "maintenance_pct": 3, "tonnage_t": 0,
                                  "length_mm": 0, "width_mm": 0, "is_example": True,
                                  "notes": "EXAMPLE machine data (stage 71c post processes) - replace with your machine"})
            out["machines"] += 1
    have = {(r["scope"], r["name"]) for r in s["cost_formulas"]}
    for name, label, f, unit, res, desc in FORMULAS:
        if (SCOPE, name) not in have:
            s["cost_formulas"].append({"scope": SCOPE, "name": name, "label": label, "formula": f, "unit": unit, "is_result": bool(res),
                                       "description": desc})
            out["formulas"] += 1
    have = {(r["scope"], r["variable"]) for r in s["formula_inputs"]}
    rows = [(SCOPE, k, v.split(" (")[0].split(":")[0], SCOPE, k, k in ("mhr", "labour_rate", "rate"), "") for k, v in ITEMS.items()]
    rows.append(("piece", "post_process_cost", "Post processes per part (stage 71c)", "piece", "post_process_cost", True, ""))
    for scope, var, label, source, item, money, unit in rows:
        if (scope, var) not in have:
            s["formula_inputs"].append({"scope": scope, "variable": var, "label": label, "source": source, "category": "",
                                        "item": item, "is_money": bool(money), "unit": unit})
            out["inputs"] += 1
    for r in s["cost_formulas"]:
        if r["scope"] == "piece" and r["name"] == "before_profit" and r["formula"] == PIECE_OLD:
            r["formula"] = PIECE_NEW
            r["description"] = ((r.get("description") or "").rstrip(". ") + ". + post processes (stage 71c; 0 when none chosen)").lstrip(". ")
            out["piece"] += 1
    if out["machines"] or out["formulas"] or out["inputs"] or out["piece"]:
        costing_setup.write(s)
    out["rates"] = _seed_rates()
    return out


# ---------- lookups ----------

def table() -> list[dict]:
    return list(mould_db.tables().get(TABLE, []))


def offered(part_type: str) -> list[dict]:
    """Post processes offered for a part type (part_types 'all' or a list holding it)."""
    out = []
    for r in table():
        pts = {x.strip() for x in str(r["part_types"] or "").split(",") if x.strip()}
        if "all" in pts or part_type in pts:
            out.append(r)
    return out


def _holes(rev: dict) -> tuple[int, str]:
    from . import machining
    try:
        f = machining.features_of(rev)
    except Exception as exc:  # noqa: BLE001 - a 3D model without readable holes counts 0 holes, said in the trace
        return 0, f"holes could not be read from the 3D ({exc})"
    hs = f.get("holes") or []
    return len(hs), ", ".join(f"Ø{h['dia_mm']:g}" for h in hs) or "no drilled holes in the 3D"


def chosen(d: dict) -> list[dict]:
    return list(((d.get("piece_inputs") or {}).get("post_processes")) or [])


def run(d: dict, rev: dict, part_type: str, net_kg: float, country: str, as_of: str, cur: str, overrides: dict | None = None) -> dict:
    """The traced post-process cost of a part: one formula run per chosen process, summed into post_process_cost."""
    picks = chosen(d)
    t = Trace(cur, overrides)
    setup = costing_setup.tables()
    rows = {r["code"]: r for r in table()}
    you = {"type": "user", "note": f"Typed in the part register for {d['part_code']}"}
    cad = {"type": "cad", "file": rev.get("original_name", ""), "rev": rev.get("rev", ""), "sha256": rev.get("sha256", "")}
    area_dm2 = (rev.get("geometry") or {}).get("surface_area_mm2", 0) / 1e4
    if not picks:
        t.add_input("post_process_cost", "Post processes per part", 0.0, cur,
                    {"type": "register", "note": "No post process chosen for the part (Part costing tab)"}, money=True)
        return t.to_dict("post_process_cost") | {"lines": [], "missing": []}
    grade = master_data.parameters(part_type).get("operator_grade")
    total, lines, missing = [], [], []
    for i, pick in enumerate(picks, start=1):
        r = rows.get(pick.get("code"))
        if not r:
            raise PostError(f"Post process '{pick.get('code')}' is not in Mould & die database → Post processes.")
        sub = Trace(cur, (overrides or {}).get(f"pp{i}") if overrides else None)
        src = lambda c, r=r: {"type": "master", "sheet": "Mould & die database → Post processes", "row": f"{r['code']} / {c}",  # noqa: E731
                              "is_example": r.get("is_example")}
        names = {}
        for flag, basis in (("is_machine", "machine_time"), ("is_per_kg", "per_kg_net"), ("is_per_dm2", "per_dm2"),
                            ("is_per_piece", "per_piece")):
            names[flag] = f"in:{flag}"
            sub.add_input(names[flag], ITEMS[flag].split(" (")[0], 1.0 if r["basis"] == basis else 0.0, "", src("basis"))
        machine = r["basis"] == "machine_time"
        if machine:
            if not r.get("machine_id"):
                raise PostError(f"Post process '{r['code']}': machine_time needs a machine (Post processes → machine).")
            if not grade:
                raise PostError(f"Master data → Parameters has no 'operator_grade' for {part_type}.")
            try:
                names["mhr"] = graft(sub, rate_engine.mhr(r["machine_id"], country, as_of), "mhr:")
                names["labour_rate"] = graft(sub, rate_engine.labour_rate(grade, country, as_of), "lab:")
            except (rate_engine.EngineError, rates.RateError) as exc:
                raise PostError(f"Post process '{r['name']}': {exc}") from None
        else:
            for k in ("mhr", "labour_rate"):
                names[k] = f"in:{k}"
                sub.add_input(names[k], ITEMS[k].split(" (")[0], 0.0, f"{cur}/h", src("basis") | {"note": "bought-in treatment: no machine"},
                              money=True)
        for k, col_ in (("operators", "operators"), ("parts_per_cycle", "parts_per_cycle")):
            names[k] = f"in:{k}"
            sub.add_input(names[k], ITEMS[k].split(" (")[0], float(r[col_] or (1 if k == "parts_per_cycle" else 0)), "", src(col_))
        names["cycle_s"] = "in:cycle_s"
        if pick.get("cycle_s"):
            sub.add_input("in:cycle_s", "Cycle (s)", float(pick["cycle_s"]), "s", you)
        else:
            sub.add_input("in:cycle_s", "Cycle (s)", float(r["cycle_s"] or 0), "s", src("cycle_s"))
        names["qty"] = "in:qty"
        if pick.get("qty"):
            sub.add_input("in:qty", "Quantity", float(pick["qty"]), "", you)
        elif r["qty_from"] == "holes":
            n, note = _holes(rev)
            sub.add_input("in:qty", "Holes", float(n), "holes", cad | {"note": note})
        else:
            sub.add_input("in:qty", "Quantity", 1.0, "", src("qty_from"))
        names["net_kg"] = "in:net_kg"
        sub.add_input("in:net_kg", "Net part weight", net_kg, "kg", cad | {"note": "Body + inserts weight from the 3D model"})
        names["area_dm2"] = "in:area_dm2"
        sub.add_input("in:area_dm2", "Part surface", round(area_dm2, 4), "dm²", cad | {"note": "Measured from the STEP file"})
        names["rate"] = "in:rate"
        if machine or not r.get("rate_item"):
            sub.add_input("in:rate", "Price", 0.0, cur, src("rate_item") | {"note": "machine process: no bought-in price"}, money=True)
        else:
            try:
                sub.add_rate("in:rate", f"Price: {r['rate_item']}", rates.lookup(RATE_CAT, r["rate_item"], country, as_of), money=True)
            except rates.RateMissing as exc:
                missing.append(str(exc))
                sub.add_input("in:rate", f"Price: {r['rate_item']}", 0.0, cur, {"type": "missing", "note": str(exc)}, money=True)
        try:
            res, _comp, _order = rate_engine.evaluate_scope(sub, setup, SCOPE, names, cur, as_of, inr=False)
        except rate_engine.EngineError as exc:
            raise PostError(str(exc)) from None
        root = graft(t, sub.to_dict(res), f"pp{i}:")
        t.nodes[root]["label"] = f"{r['name']} per part"
        total.append(root)
        lines.append({"code": r["code"], "name": r["name"], "basis": r["basis"], "node": root, "value": t.value(root),
                      "is_example": bool(r.get("is_example"))})
    expr = " + ".join(f"p{i}" for i in range(1, len(total) + 1))
    t.compute("post_process_cost", "Post processes per part", expr, cur, money=True,
              description="Σ of the chosen post processes (Part costing tab)", names={f"p{i}": n for i, n in enumerate(total, start=1)})
    return t.to_dict("post_process_cost") | {"lines": lines, "missing": missing}


def graft(t: Trace, sub: dict, prefix: str) -> str:
    from .piece_cost import graft as g
    return g(t, sub, prefix)
