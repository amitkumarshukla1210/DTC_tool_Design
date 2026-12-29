"""Part (piece) cost per part, fully traced (roadmap stage 8).

    piece cost = RM + process (cycle × MHR of the selected machine + operators × labour rate) + secondary operations
               + inserts (BOP price × quantity + handling) + rejection (incl. inserts lost with a reject)
               + overhead + profit + packing + tool amortisation + logistics

    tool amortisation (stage 41) = cost of one tool ÷ parts per tool,
    parts per tool = min(tool / mould life shots × cavities, programme parts ÷ tools running side by side for capacity)

The steps are the Cost formulas of scope "piece" (Countries, machines & formulas). Their inputs are Formula inputs
of that scope: Parameters rows (source parameter), the rate library (source rate) or a value worked out here
(source piece, see costing_setup.PIECE_ITEMS): the stored RM and tool cost versions of the current revision, the
machine picked by the tool clamp force with its MHR and the operator labour rate (both grafted with their full
trace), the inserts and the Insert moulding rules. Every value you can type over per part is in PIECE_TYPED.
"""

from __future__ import annotations

import hashlib
import json

from . import costing_setup, master_data, mould_db, rate_engine, rates, register_setup
from .trace import Trace

SCOPE = "piece"
PIECE_TYPED = {"cycle_s": "Cycle time (s)", "cavities": "Cavities per tool", "secondary_ops_pct": "Secondary operations (% of process)"}


# Press speed rules of sheet-metal parts (Design rules rows of part type sheet_metal, EXAMPLE until you replace them).
CYCLE_RULES = {
    "press_spm": (40, "1/min", "Press strokes per minute of a progressive die with automatic feed (part-cost cycle time, stage 42)"),
    "press_spm_manual": (20, "1/min", "Press strokes per minute of single-stage dies fed by hand or robot (multi-stage: one stroke per die)"),
    "press_spm_draw_factor": (0.6, "-", "Press speed factor for a drawn part (deeper draws run slower)"),
}


class PieceError(ValueError):
    pass


def seed() -> int:
    """Add the press-speed Design rules rows that are missing (existing rows are never changed)."""
    d = mould_db.tables()
    have = {(r["part_type"], r["parameter"]) for r in d["design_rules"]}
    add = [{"part_type": "sheet_metal", "parameter": k, "value": v, "text": "", "unit": u, "description": desc, "is_example": True}
           for k, (v, u, desc) in CYCLE_RULES.items() if ("sheet_metal", k) not in have]
    if add:
        d["design_rules"] += add
        mould_db.write(d)
    return len(add)


def _cycle_rule(key: str) -> tuple[float, bool]:
    """(value, is_example) of a press-speed row; no built-in number: the row must be in Master data → Design rules."""
    r = mould_db.design_rules("sheet_metal").get(key)
    if not r or r["value"] is None:
        raise ValueError(f"Master data → Design rules has no sheet_metal / {key} row (run the master-data update to add it).")
    v = float(r["value"])
    if v <= 0:
        raise ValueError(f"Master data → Design rules sheet_metal / {key} must be above 0 (it is {v:g}).")
    return v, bool(r.get("is_example"))


def calculated_cycle(part_id: int, part_type: str, dies: list | None = None) -> tuple[float | None, str, bool]:
    """The cycle time worked out for this part (s), where it comes from and whether it rests on EXAMPLE rules;
    (None, reason, False) when it cannot be worked out.

    Moulds, dies, EPS and blow tools: the cycle of the simulation (fill + cooling + open / eject, insert loading).
    Sheet metal: strokes per part ÷ press speed (Design rules press_spm*), slower for drawn parts. Stage dies: one stroke per die
    (dies = the dies of the tool cost in use, else the dies planned now)."""
    from . import register
    try:
        if part_type == "sheet_metal":
            res = register.sheet_tools_result(part_id)
            n_dies = len(dies or res.get("stage_dies") or res.get("operations") or [])
            prog = dies[0]["key"] == "progressive" if dies else res.get("mode") == "progressive"
            drawn = float((res.get("features") or {}).get("draw_depth") or 0) > 0
            spm, ex1 = _cycle_rule("press_spm" if prog else "press_spm_manual")
            strokes = 1 if prog else max(n_dies, 1)
            factor, ex2 = _cycle_rule("press_spm_draw_factor") if drawn else (1.0, False)
            return strokes * 60 / (spm * factor), (
                f"Press speed rule: {strokes} stroke(s) per part ({'progressive die' if prog else 'one stroke per die'}) at "
                f"{spm * factor:g} strokes/min{' (drawn part)' if drawn else ''}: Master data → Design rules press_spm*"), ex1 or ex2
        if part_type == "plastic":                     # the cooling design in use ("Use this cooling design") gives the cycle
            from . import cooling_design
            use = cooling_design.applied(register.part_detail(part_id, with_rm=False))
            if use:
                return float(use["cycle_s"]), f"Cooling design in use: cycle {float(use['cycle_s']):.1f} s (Tool design → Mould cooling)", True
        _, rev, res = register._simulate(part_id)
        from . import process_basis                    # stage 78b: Simulation 2 (mould design's gates) when it was run
        b = process_basis.basis(part_id, part_type, rev["rev"], res["results"])
        if b["cycle_s"]:
            return b["cycle_s"], f"{b['label']}: {b['cycle_note']}", False
        cyc = res["results"].get("cycle_s")
        if cyc and cyc > 0:
            return float(cyc), ("Cycle time of the part's simulation (fill + cooling + open / eject, insert loading), not the target"
                                + (f". {process_basis.PROVISIONAL}" if b["provisional"] else "")), False
        return None, "the simulation gave no cycle time", False
    except (register.RegisterError, register.ToolNotApplicable, ValueError, KeyError, ZeroDivisionError) as exc:
        return None, str(exc), False


def _core_out(part_id: int, t: Trace, names: dict, order: list, result: str) -> dict | None:
    """The part cost if the thick sections were cored out to the nominal wall: the same piece formulas (as in this trace, your
    changes included) with the cycle of Simulation rules → cycle_cored_s instead of cycle_s. None when it would not be shorter."""
    from . import formula, register
    try:
        res = register._simulate(part_id)[2]["results"]
    except (register.RegisterError, register.ToolNotApplicable, ValueError, KeyError):
        return None
    cored, now = res.get("cycle_cored_s"), t.value(names["cycle_s"]) if "cycle_s" in names else None
    if not cored or not now or cored >= now - 0.5:
        return None
    env = {v: t.value(nid) for v, nid in names.items()} | {"cycle_s": float(cored)}
    try:
        for r in order:
            env[r["name"]] = formula.evaluate(t.nodes[f"calc:{r['name']}"]["formula"], env)
    except (formula.FormulaError, ArithmeticError):
        return None
    fx = t.value("result:inr") / t.value(result) if t.value(result) else 1.0
    value = env[next(r["name"] for r in order if r["is_result"])]
    return {"cycle_s": float(cored), "cycle_now_s": float(now), "value_inr": value * fx, "saving_inr": t.value("result:inr") - value * fx,
            "note": "Same part cost formulas with the cycle if the thick sections are cored out to the nominal wall "
                    "(Simulation rules → cycle_cored_s); the tool design keeps the part as drawn until it is changed."}


def _post(t: Trace, d: dict, part_type: str, weight_g: float, country: str, as_of: str, cur: str) -> str:
    """Stage 71c: the post processes chosen on the part (Part costing tab), traced per process (scope post_process)."""
    from . import post_process
    rev = next((r for r in d["revisions"] if r["id"] == d["current_revision_id"]), {}) or {}
    try:
        sub = post_process.run(d, rev, part_type, weight_g / 1000, country, as_of, cur,
                               (d.get("trace_overrides") or {}).get("post"))
    except post_process.PostError as exc:
        raise PieceError(str(exc)) from None
    if sub["missing"]:
        raise PieceError(" ".join(sub["missing"]))
    t.post_lines = sub["lines"]
    return graft(t, sub, "pp:")


def graft(t: Trace, sub: dict, prefix: str) -> str:
    """Copy another trace's nodes into t under a prefix; returns the copied root node id."""
    for nid, n in sub["nodes"].items():
        n = dict(n, id=prefix + nid)
        if "inputs" in n:
            n["inputs"] = [dict(i, node=prefix + i["node"]) for i in n["inputs"]]
        t.nodes[prefix + nid] = n
    for r in sub.get("rates_used", []):
        t.rates_used[r["id"]] = r
    return prefix + sub["root"]


def _family(part_id: int, country: str | None, rev_id) -> dict | None:
    """Stage 68: the family tool the part uses (switch "family tool" and a calculated version), with its share;
    in a country comparison the family is worked out live in that country."""
    from . import families
    f = families.uses_family(part_id)
    if not f:
        return None
    if country:
        try:
            tr = families.live(f["family_id"], country)
        except Exception as exc:   # noqa: BLE001 - shown as the part-cost problem
            raise PieceError(f"Family tool {f['code']} in {country}: {exc}") from None
        share = next(s for s in tr["shares"] if s["part_id"] == part_id)
        f = f | {"share": share, "version": "live"}
    else:
        tr = families.trace(f["family_id"], f["version"])
        if f["share"].get("revision_id") not in (None, rev_id):
            raise PieceError(f"Family tool {f['code']} version {f['version']} was calculated with another revision of this part: "
                             "recalculate the family tool.")
    return f | {"trace": tr, "same_shot": f["mode"] == "same_shot"}


def _post_hash(typed: dict) -> str:
    """Post process rows the part uses: a changed cycle, machine or rate item makes the stored part cost out of date."""
    from . import post_process
    codes = {x.get("code") for x in typed.get("post_processes") or []}
    rows = sorted((r for r in post_process.table() if r["code"] in codes), key=lambda r: r["code"])
    return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()[:16]


def master_hash(part_type: str) -> str:
    """Fingerprint of the master data the part cost uses (piece / MHR / labour formulas and inputs, machines, labour grades,
    Parameters of the part type, Insert moulding rules): a change marks the stored part cost outdated and lets it be recalculated."""
    setup = costing_setup.tables()
    data = {"formulas": [r for k in ("cost_formulas", "formula_inputs") for r in setup[k] if r["scope"] in (SCOPE, "mhr", "labour")],
            "machines": setup["machines"], "grades": setup["labour_grades"], "parameters": master_data.parameters(part_type),
            "insert_rules": register_setup.insert_rules()}
    return hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:12]


def run(part_id: int, country: str | None = None) -> dict:
    from . import register
    d = register.part_detail(part_id, with_rm=False)
    if d["is_assembly"]:                             # stage 72a: children + joining + line + roll-up (assembly.py)
        from . import assembly, joint_detect
        try:
            return assembly.run(part_id, country)
        except (assembly.AssemblyError, joint_detect.JointError) as exc:
            raise PieceError(str(exc)) from None
    if register.tool_eligibility(d):
        raise PieceError(register.tool_eligibility(d))
    part_type = register_setup.processes()[d["process"]]["part_type"]
    if part_type == "fin":                           # stage 60: the fin pack cost (Cost formulas fin_part)
        from . import fin_die, fin_design, fin_part
        try:
            return fin_part.piece(part_id, country)
        except (fin_part.FinPartError, fin_die.FinDieError, fin_design.ReadError, ValueError) as exc:
            raise PieceError(str(exc)) from None
    rev_id = d["current_revision_id"]
    if country:   # country comparison: RM and tool worked out live in that country
        from .tool_cost import ToolCostError
        from .rm_cost import RMError
        try:
            rl, tl = register._rm_compute(part_id, country), register._tool_compute(part_id, country)
        except (register.RegisterError, register.RMNotApplicable, register.ToolNotApplicable, RMError, ToolCostError) as exc:
            raise PieceError(str(exc)) from None
        if rl["missing"] or tl["missing"]:
            raise PieceError(" ".join(rl["missing"] + tl["missing"]))
        rm = {"net_rm_cost": rl["value"], "version": "live", "rev": d["rev"], "country": rl["country"], "currency": rl["currency"],
              "as_of": rl["as_of"], "revision_id": rev_id}
        tool = {"cavities": tl["cavities"], "tool_capex_inr": tl["capex_inr"], "tool_cost_inr": tl["value_inr"], "version": "live",
                "trace": tl}
    else:
        rm = next((v for v in register.rm_versions(part_id) if v["revision_id"] == rev_id), None)
        tool = next((v for v in register.tool_versions(part_id) if v["revision_id"] == rev_id), None)
    if not rm:
        raise PieceError("Calculate the RM cost of the current revision first.")
    if not tool:
        raise PieceError("Calculate the tool cost of the current revision first (it selects the machine).")
    fam = _family(part_id, country, rev_id)       # stage 68: the part's share of its family tool (switch "family tool")
    country, as_of, cur = rm["country"], rm["as_of"], rm["currency"]
    setup = costing_setup.tables()
    t = Trace(cur, (d.get("trace_overrides") or {}).get("piece"))
    typed = d.get("piece_inputs") or {}
    you = {"type": "user", "note": f"Typed in the part register for {d['part_code']}"}
    reg = lambda note: {"type": "register", "note": note}
    params = master_data.parameters(part_type)
    tool_tr = tool["trace"] if "trace" in tool else register.tool_trace(part_id, tool["version"])
    machine = (tool_tr.get("trial") or {}).get("machine")
    if fam and fam["same_shot"]:                  # all parts every shot: the family's moulding / press machine
        machine = (fam["trace"].get("trial") or {}).get("machine") or machine
    from . import process_basis                    # stage 78b: the chosen production machine, else the one Simulation 2 needs
    basis = process_basis.basis(part_id, part_type, d["rev"]) if not (tool_tr.get("cycle_node") or (fam and fam["same_shot"])) else None
    if basis and (basis["machine"] or {}).get("machine_id"):
        machine = {"machine_id": basis["machine"]["machine_id"], "name": basis["machine"]["name"],
                   "tonnage_t": basis["machine"]["tonnage_t"], "why": basis["machine"]["why"]}
    if not machine:
        raise PieceError("The tool cost has no moulding / casting machine (clamp force). Check Master data → Machines.")
    grade = params.get("operator_grade")
    if not grade:
        raise PieceError(f"Master data → Parameters has no 'operator_grade' for {part_type}.")
    # stage dies: every die makes its stroke on its own press, so the hour rate is the average of those presses (before, all strokes
    # were charged at the press of the first die); a production machine chosen by the user keeps that one press
    dies = ((fam["trace"] if fam and fam["same_shot"] else tool_tr).get("dies") or []) if part_type == "sheet_metal" else []
    presses = [x["press"] for x in dies if (x.get("press") or {}).get("machine_id")]
    if len(presses) != len(dies) or (basis and (basis["machine"] or {}).get("machine_id")):
        presses = []
    try:
        if len({x["machine_id"] for x in presses}) > 1:
            each = [graft(t, rate_engine.mhr(x["machine_id"], country, as_of), f"mhr{i}:") for i, x in enumerate(presses, start=1)]
            mhr = t.compute("in:mhr_dies", "MHR: average of the presses of the stage dies",
                            f"({' + '.join(f'm{i}' for i in range(1, len(each) + 1))}) / {len(each)}", t.nodes[each[0]]["unit"], money=True,
                            description=", ".join(f"{x['name'].split(':')[0]} {x['press']['machine_id']}" for x in dies),
                            names={f"m{i}": n for i, n in enumerate(each, start=1)}) and "in:mhr_dies"
        else:
            mhr = graft(t, rate_engine.mhr(machine["machine_id"], country, as_of), "mhr:")
        lab = graft(t, rate_engine.labour_rate(grade, country, as_of), "lab:")
    except (rate_engine.EngineError, rates.RateError) as exc:
        raise PieceError(str(exc)) from None
    volume, vnote = register._annual_volume(d)
    volume = volume or params.get("annual_volume")
    years = d["programme_life_years"] or params.get("programme_years")
    gt = register._geometry_trace(part_id)[0]
    if "total_weight" not in gt.nodes and "weight" not in gt.nodes:
        raise PieceError(f"'{d['material'] or '(no material)'}' has no density in Master data → Materials: set the part's material "
                         "(with a density there) to cost the part.")
    weight_g = gt.value("total_weight") if "total_weight" in gt.nodes else gt.value("weight")
    ins_cost, notes = 0.0, []
    for i in d["inserts"]:
        x = i["insert"]
        if x["unit_price"] is None:
            raise PieceError(f"Insert {x['part_code']} has no price per piece.")
        fx = 1.0
        if (x["price_currency"] or cur) != cur:
            try:
                f_in = rates.lookup("forex", x["price_currency"], "", as_of)["value"] if x["price_currency"] != "INR" else 1.0
                f_out = rates.lookup("forex", cur, "", as_of)["value"] if cur != "INR" else 1.0
            except rates.RateMissing as exc:
                raise PieceError(str(exc)) from None
            fx = f_in / f_out
        ins_cost += i["quantity"] * x["unit_price"] * fx
        notes.append(f"{i['quantity']:g} × {x['part_code']} {x['unit_price']:g} {x['price_currency']}")
    if fam and fam["same_shot"]:                  # the machine hour and the crew are shared by the parts of every shot
        pct = fam["share"]["pct"]
        t.add_input("fam:pct", f"Share of family tool {fam['code']} (machine hour shared by the parts of a shot)", pct, "%",
                    {"type": "register", "note": f"Family tool {fam['code']} version {fam['version']}: "
                                                 + ("your %" if fam["share"]["typed"] else "by weight × cavities")})
        mhr = t.compute("fam:mhr", "MHR share of this part", "mhr * pct / 100", t.nodes[mhr]["unit"], money=True,
                        names={"mhr": mhr, "pct": "fam:pct"}) and "fam:mhr"
        lab = t.compute("fam:lab", "Labour rate share of this part", "lab * pct / 100", t.nodes[lab]["unit"], money=True,
                        names={"lab": lab, "pct": "fam:pct"}) and "fam:lab"
    rules = register_setup.insert_rules()
    capex_inr = tool["tool_capex_inr"] or tool["tool_cost_inr"]
    tool_cost_inr, tool_note = tool["tool_cost_inr"], f"One tool of tool cost version {tool['version']}"
    capex_note = f"Tool CAPEX of tool cost version {tool['version']}"
    if fam:
        sh = fam["share"]
        capex_inr = sh["capex_inr"] if sh["capex_inr"] is not None else sh["cost_inr"]
        tool_cost_inr = sh["cost_inr"]
        tool_note = capex_note = f"Share {sh['pct']:.2f} % of family tool {fam['code']} version {fam['version']}"
    fx_cur = 1.0 if cur == "INR" else rates.lookup("forex", cur, "", as_of)["value"]
    stage_c = tool_tr.get("stage_c") or {}
    if stage_c.get("tools_for_capacity"):
        tools_cap, cap_note = stage_c["tools_for_capacity"], f"Tools for capacity: {stage_c.get('note', 'Stage C')}"
    else:   # machined: one fixture set per machine; older versions without Stage C: the tools of the version
        tools_cap, cap_note = tool_tr.get("tools_count") or 1, stage_c.get("note") or f"Tools of tool cost version {tool['version']}"
    cycle_example, from_sim = False, False
    if tool_tr.get("cycle_node") and "cycle_s" not in typed:   # machined (stage 37): the traced machining time
        cycle = graft(t, tool_tr, "mc:") and "mc:" + tool_tr["cycle_node"]
    elif "cycle_s" in typed:
        cycle = (typed["cycle_s"], "s", you, False)
    else:
        calc, why, cycle_example = calculated_cycle(part_id, part_type, dies or None)
        if calc and fam and fam["same_shot"]:      # one shot makes every part: the longest cycle of the family
            for s_ in fam["trace"]["shares"]:
                if s_["part_id"] != part_id:
                    c2, w2, e2 = calculated_cycle(s_["part_id"], part_type, dies or None)
                    if c2 and c2 > calc:
                        calc, why, cycle_example = c2, f"longest cycle of family tool {fam['code']}: {s_['part_code']} · {w2}", e2
        if not calc:   # always the calculated cycle: the target of Parameters is not used for the part cost
            raise PieceError(f"Cycle time: it cannot be calculated ({why}). Type a cycle time on the part to cost it.")
        cycle = (round(calc, 3), "s", reg(why) | ({"is_example": True} if cycle_example else {}), False)
        from_sim = part_type != "sheet_metal"
    items = {
        "rm_cost": (rm["net_rm_cost"], cur, reg(f"RM cost version {rm['version']} (rev {rm['rev']})"), True),
        "cycle_s": cycle,
        "cavities": (typed.get("cavities", fam["share"]["cavities"] if fam else tool["cavities"]), "pcs",
                     you if "cavities" in typed else reg(f"Family tool {fam['code']} version {fam['version']}" if fam
                                                         else f"Tool cost version {tool['version']}"), False),
        "mhr": mhr, "labour_rate": lab,
        "secondary_ops_pct": (typed.get("secondary_ops_pct", params.get("secondary_ops_pct")), "%",
                              you if "secondary_ops_pct" in typed else {"type": "master", "sheet": "Parameters", "row": f"{part_type} / secondary_ops_pct"}, False),
        "insert_cost": (ins_cost, cur, reg(" + ".join(notes) or "no moulded-in inserts"), True),
        "inserts_per_part": (float(d["insert_count"]), "pcs", reg("Inserts linked to the part"), False),
        "tool_capex": (capex_inr / fx_cur, cur, reg(f"{capex_note}: INR {capex_inr:,.0f} at the {as_of} forex rate"), True),
        "tool_cost": (tool_cost_inr / fx_cur, cur, reg(f"{tool_note}: INR {tool_cost_inr:,.0f} at the {as_of} forex rate"), True),
        "tools_for_capacity": (tools_cap, "tools", reg(cap_note), False),
        "lifetime_volume": ((volume or 0) * (years or 0), "pcs", reg(f"{vnote} × {years} programme years"), False),
        "total_weight_kg": (weight_g / 1000, "kg", reg("Body + inserts weight from the 3D model"), False),
        "process_extra_cost": (graft(t, tool_tr, "mc:") and "mc:" + tool_tr["extra_node"]) if tool_tr.get("extra_node") else
                              (0.0, cur, reg("No heating / heat treatment / shot blasting line (forged parts only)"), True),
        "post_process_cost": _post(t, d, part_type, weight_g, country, as_of, cur),
    }
    items |= {k: (r["value"], r["unit"], {"type": "master", "sheet": "Insert moulding rules", "row": k,
                                          "is_example": r.get("is_example")}, False) for k, r in rules.items()}
    names, missing = {}, []
    inputs = [r for r in setup["formula_inputs"] if r["scope"] == SCOPE]
    if not inputs:
        raise PieceError("Master data has no Formula inputs for scope 'piece'.")
    for inp in inputs:
        var, label, nid = inp["variable"], inp["label"] or inp["variable"], f"in:{inp['variable']}"
        if inp["source"] == "piece":
            v = items.get(inp["item"])
            if v is None:
                raise PieceError(f"{label}: '{inp['item']}' is not a piece value.")
            if isinstance(v, str):
                nid = v
            else:
                if v[0] is None:
                    raise PieceError(f"{label}: no value (Master data → Parameters or the part).")
                t.add_input(nid, label, float(v[0]), v[1], v[2], money=v[3])
        elif inp["source"] == "parameter" and inp["item"] == "tool_life_shots" and d.get("tool_life_shots"):
            t.add_input(nid, label, float(d["tool_life_shots"]), inp["unit"], you)      # stage 50: typed on the part
        elif inp["source"] == "parameter" and inp["item"] == "tool_life_shots" and tool_tr.get("life_node"):
            graft(t, tool_tr, "mc:")                                                     # stage 71a: forging die life × resinks
            nid = "mc:" + tool_tr["life_node"]
        elif inp["source"] == "parameter":
            if not isinstance(params.get(inp["item"]), (int, float)):
                raise PieceError(f"{label}: Master data → Parameters has no number '{inp['item']}' for {part_type}.")
            t.add_input(nid, label, params[inp["item"]], inp["unit"], {"type": "master", "sheet": "Parameters", "row": f"{part_type} / {inp['item']}"})
        elif inp["source"] == "rate":
            try:
                rate = rates.lookup(inp["category"], inp["item"], country, as_of)
            except rates.RateMissing as exc:
                missing.append(str(exc))
                t.add_input(nid, label, 0, inp["unit"], {"type": "missing", "note": str(exc)}, money=bool(inp["is_money"]))
            else:
                t.add_rate(nid, label, rate, money=bool(inp["is_money"]))
                if inp["is_money"]:
                    nid = rate_engine._convert(t, nid, label, rate["currency"], cur, as_of)
        else:
            raise PieceError(f"Formula input '{var}' of scope piece has source '{inp['source']}', which it cannot use.")
        names[var] = nid
    try:
        result, components, order = rate_engine.evaluate_scope(t, setup, SCOPE, names, cur, as_of)
    except (rate_engine.EngineError, rates.RateMissing) as exc:
        raise PieceError(str(exc)) from None
    except ZeroDivisionError:
        raise PieceError("A piece-cost formula divides by zero: check cycle time, cavities and the programme volume.") from None
    out = t.to_dict(result)
    out |= {"part_type": part_type, "country": country, "currency": cur, "as_of": as_of, "value": t.value(result),
            "value_inr": t.value("result:inr"), "missing": missing, "machine": machine["machine_id"], "grade": grade,
            "presses": [x["machine_id"] for x in presses],
            "revision": {"id": rev_id, "rev": d["rev"]}, "rm_version": rm["version"], "tool_version": tool["version"],
            "steps": [{"name": r["name"], "node": f"calc:{r['name']}", "is_result": bool(r["is_result"])} for r in order],
            "inputs": [{"variable": k, "node": v} for k, v in names.items()]}
    out["post_processes"] = [dict(x, node="pp:" + x["node"]) for x in getattr(t, "post_lines", [])]
    out["core_out"] = _core_out(part_id, t, names, order, result) if from_sim else None
    if "trace" in tool:                          # country run: the tool worked out in that country (stage 48 line by line)
        out["_tool_trace"] = tool_tr
    out["tool_summary"] = {"value": tool_tr["value"], "value_inr": tool_tr["value_inr"], "capex_inr": tool_tr.get("capex_inr"),
                           "currency": tool_tr["currency"], "weight_kg": tool_tr["nodes"]["tool_weight"]["value"]
                           if "tool_weight" in tool_tr["nodes"] else 0.0}
    if fam:
        out["family"] = {"id": fam["family_id"], "code": fam["code"], "version": fam["version"], "pct": fam["share"]["pct"],
                         "mode": fam["mode"]}
    out["key"] = {"revision_id": rev_id, "rm": rm["version"], "tool": tool["version"], "inputs": typed,
                  **({"family": [fam["family_id"], fam["version"], round(fam["share"]["pct"], 6)]} if fam else {}),
                  "cycle_s": t.value(names["cycle_s"]) if "cycle_s" in names else None,
                  "overrides": (d.get("trace_overrides") or {}).get("piece") or {},
                  "rates": sorted(x["id"] for x in out["rates_used"]), "as_of": as_of, "master": master_hash(part_type),
                  **({"post": _post_hash(typed)} if typed.get("post_processes") else {}),
                  **({"basis": process_basis.key(basis)} if basis else {})}
    if basis:
        out["process_basis"] = {k: basis[k] for k in ("source", "provisional", "label", "run_id", "cycle_s", "clamp_t", "cycle_note",
                                                      "machine", "machine_chosen")}
    out["is_example"] = any(x.get("is_example") for x in out["rates_used"]) or cycle_example
    return out
