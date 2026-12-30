"""Sheet-metal dies, stage-wise (roadmap stage 23): which dies, their BOM with grade / make / price, and their cost.

    sheet-metal tools (stage 9)   operations in order, force of each, die type (progressive / multi-stage)
    strip layout (stage 10)       pitch, strip width, stations
        -> the dies the part needs:
             multi-stage   one die per operation (Die 1 Blanking, Die 2 Piercing, Die 3 Bending, ...)
             progressive   one die with every operation as a station
        -> each die is sized (Sizing rules, sheet_metal), gets the smallest die set that takes its die plate
           (Mould bases, sheet_metal) and the BOM elements of its operations (BOM elements → operations), with
           the steel grade suggested by Grade rules and the make of the element, then it is priced by the tool
           cost engine exactly like a mould: steel rates, processes with MHR and labour, try-out on the press
           that takes the die's force, overhead, profit, packing, transport, warranty.
        -> the die set total = Σ dies; CAPEX = Σ dies × tools over the programme.

Your changes per BOM line (grade, make, quantity, price each) come in `bom`, keyed "<die key>|<element>", and are
traced as your input. No number or rule is written here: the die plate size is die work area + 2 × die_wall_mm,
the die plate height max(die_plate_min_mm, die_plate_t_factor × thickness), everything else is a rule in master data.
"""

from __future__ import annotations

from . import mould_db, rate_engine, register_setup
from .rm_cost import _parameter_row
from .tool_cost import ToolCostError, ToolInput, _ref, _Run, examples
from .trace import Trace

SIZING = ("die_wall_mm", "die_plate_min_mm", "die_plate_t_factor")
FEATURES = {
    "t": ("Sheet thickness", "mm"), "blank_l": ("Blank length", "mm"), "blank_w": ("Blank width", "mm"),
    "blank_perimeter": ("Blank perimeter", "mm"), "hole_count": ("Pierced holes", "pcs"),
    "hole_perimeter": ("Total hole perimeter", "mm"), "bends": ("Bends", "pcs"), "bend_len": ("Total bend length", "mm"),
    "draw_depth": ("Draw depth", "mm"), "draw_dia": ("Equivalent draw punch diameter", "mm"),
    "ribs": ("Pressed ribs / beads / embosses", "pcs"), "rib_len": ("Total rib outline length", "mm"),
    "rib_area": ("Total rib area on the sheet", "mm²"), "rib_h": ("Highest rib above the sheet", "mm"),
    "form_count": ("Ribs, turned-up edges and collars", "pcs"), "form_len": ("Total outline length of ribs, turned-up edges and collars", "mm"),
    "form_area": ("Total area of ribs, turned-up edges and collars on the sheet", "mm²"),
    "cam_hole_count": ("Holes pierced by a cam after the draw", "pcs"),
    "cam_hole_perimeter": ("Total cam-pierced hole perimeter", "mm"),
    "pierce_drawn": ("Bottom holes pierced after the draw (1 = yes)", ""),
    "part_l": ("Part length", "mm"), "part_w": ("Part width", "mm"),
}
# Which sheet features each cutting operation cuts (perimeter) and how many punches it needs.
CUTS = {"blank": ("blank_perimeter", "1"), "pierce": ("hole_perimeter", "hole_count"), "trim": ("blank_perimeter", "1"),
        "cam_pierce": ("cam_hole_perimeter", "cam_hole_count")}


def plan(sheet: dict, layout: dict | None, clubbed: bool = True, told: list | None = None) -> list[dict]:
    """The dies of the part: stage dies (operations that can be made together share one die, die_club) or one progressive die.
    clubbed=False: one die per operation, as before the clubbing rule; told: gets what was clubbed and why."""
    ops = sheet["operations"]
    if not ops:
        raise ToolCostError("The part has no sheet operation: set the operations in order (Sheet-metal tools) first.")
    feat = sheet["features"]
    strip = (layout or {}).get("strip") or {}
    groups = strip.get("bend_groups") or []
    bend_rows = {b["i"]: b for b in strip.get("bend_rows") or []}

    def bends_of(codes, ids=None):
        """(bends, Σ bend-line length, longest flange, note) formed in a die: from the flat pattern's bend lines, else the
        sheet features (no flange length known)."""
        if "bend" not in codes:
            return 0, 0.0, 0.0, "no bending in this die"
        rows = [bend_rows[i] for i in (ids if ids is not None else bend_rows) if i in bend_rows]
        if rows:
            return (len(rows), sum(r["span_mm"] for r in rows), max(r["flange_mm"] for r in rows),
                    f"bend lines of the flat pattern{' (bends ' + ', '.join(str(i + 1) for i in ids) + ')' if ids is not None else ''}")
        return float(feat.get("bends") or 0), float(feat.get("bend_len") or 0), 0.0, "sheet features (no bend lines in the flat pattern)"
    if sheet["mode"] == "progressive":
        v = ((layout or {}).get("strip") or {}).get("best", {}).get("values") or {}
        stations = v.get("stations") or len(ops)
        pitch = v.get("pitch_mm") or feat["blank_l"]
        width = v.get("strip_width_mm") or feat["blank_w"]
        return [{"key": "progressive", "name": f"Progressive die ({stations:g} stations)", "ops": [o["code"] for o in ops],
                 "op_names": [o["name"] for o in ops], "force_t": sum(o["force_t"] for o in ops),
                 "work_l": pitch * stations, "work_w": width, "stations": stations, "pitch": pitch, "strip_w": width,
                 "progressive": 1, "bend_info": bends_of([o["code"] for o in ops]),
                 "work_note": f"strip: pitch {pitch:.1f} mm × {stations:g} stations, strip width {width:.1f} mm (stage 10)"}]
    # stage 75: the bending operation is made in one die per bend group (station_plan: parallel bends together, a bend on
    # another bend's flange first), so a part with bends both ways has two bending dies
    # tabs lanced out of a wall while the sheet is still flat are bent by the stroke that forms the ribs, lips and collars
    tabs = [g for g in groups if all((bend_rows.get(b) or {}).get("tab") for b in g)] if any(o["code"] == "form" for o in ops) else []
    n_all, late = sum(len(g) for g in groups), len(groups) > 1
    if tabs and len(tabs) < len(groups):
        groups = [g for g in groups if g not in tabs]
        tab = [b for g in tabs for b in g]
        bend_t = next((o["force_t"] for o in ops if o["code"] == "bend"), 0.0) * len(tab) / n_all
        ops = [o | {"name": f"{o['name']} + tabs (bend{'s' if len(tab) > 1 else ''} {', '.join(str(b + 1) for b in tab)})", "bends": tab,
                    "force_t": o["force_t"] + bend_t, "codes": ["form", "bend"]} if o["code"] == "form" else o for o in ops]
    rows = []
    for o in ops:
        if o["code"] == "bend" and late:
            n_b = n_all
            rows += [o | {"name": f"{o['name']} (bend{'s' if len(g) > 1 else ''} {', '.join(str(b + 1) for b in g)})",
                          "force_t": o["force_t"] * len(g) / n_b, "bends": g} for g in groups]
        else:
            rows.append(o)
    seen: dict = {}
    for k, o in enumerate(rows):
        seen[o["code"]] = seen.get(o["code"], 0) + 1
        rows[k] = o | {"key": o["code"] + (str(seen[o["code"]]) if seen[o["code"]] > 1 else "")}
    if clubbed:                       # a clubbed die gets the joined keys: what was stored for a single die never applies to it
        from . import die_club
        rows, why = die_club.club(rows, sheet, strip)
        if told is not None:
            told += why
    dies = []
    for i, o in enumerate(rows, start=1):
        key = o["key"]
        # blank and formed part compared long side with long side (they may lie either way round)
        bl, bw = sorted((feat["blank_l"], feat["blank_w"]), reverse=True)
        pl_, pw_ = sorted((feat.get("part_l") or 0, feat.get("part_w") or 0), reverse=True)
        work_l, work_w = max(bl, pl_), max(bw, pw_)
        if o["code"] == "pierce" and feat.get("pierce_drawn"):        # the trimmed part lies in this die, not the blank
            work_l, work_w = pl_, pw_
        dies.append({"key": key, "name": f"Die {i}: {o['name']}", "ops": o.get("codes") or [o["code"]],
                     "op_names": o.get("op_names") or [o["name"]], "clubbed": o.get("clubbed") or 1,
                     "force_t": o["force_t"], "work_l": work_l, "work_w": work_w, "stations": 1,
                     "pitch": feat["blank_l"], "strip_w": feat["blank_w"], "progressive": 0,
                     "bend_info": bends_of(o.get("codes") or [o["code"]], o.get("bends")),
                     **({"set_l": feat.get("cam_set_l") or 0, "set_w": feat.get("cam_set_w") or 0} if o["code"] == "cam_pierce" else {}),
                     "work_note": f"blank / part envelope {work_l:.1f} × {work_w:.1f} mm"}
                    | ({"bends": o["bends"]} if o.get("bends") is not None else {}))
    return dies


def plan_of(stored: list[dict], sheet: dict, layout: dict | None) -> list[dict]:
    """The plan a stored tool cost was made with: dies stored before the clubbing rule (one per operation) keep their own bends."""
    now = plan(sheet, layout)
    if [p["name"] for p in now] != [d["name"] for d in stored]:
        old = plan(sheet, layout, clubbed=False)
        if [p["name"] for p in old] == [d["name"] for d in stored]:
            return old
    return now


class _DieRun(_Run):
    def __init__(self, inp: ToolInput, sources: dict | None, die: dict, sheet: dict):
        super().__init__(inp, sources)
        self.die, self.sheet, self.feat = die, sheet, sheet["features"]
        self.op_codes = [r["code"] for r in self.db["sheet_operations"]]
        self.design_rules = {k: r for k, r in mould_db.design_rules("sheet_metal").items()
                             if isinstance(r.get("value"), (int, float)) and not isinstance(r.get("value"), bool)}

    # ---------- the die and its die set ----------

    def size(self) -> dict:
        rules = mould_db.sizing_rules("sheet_metal")
        missing = [k for k in SIZING if k not in rules]
        if missing:
            raise ValueError(f"Mould & die database → Sizing rules has no sheet_metal row for {', '.join(missing)}.")
        wall, hmin, hfac = (rules[k]["value"] for k in SIZING)
        die_l, die_w = self.die["work_l"] + 2 * wall, self.die["work_w"] + 2 * wall
        sets = sorted((b for b in self.db["mould_bases"] if b["part_type"] == "sheet_metal"),
                      key=lambda b: (b["length_mm"] * b["width_mm"], b["cost"]))
        if not sets:
            raise ValueError("Mould & die database → Mould bases has no sheet_metal die set yet.")
        for b in sets:
            for turned in (False, True):
                L, W = (die_w, die_l) if turned else (die_l, die_w)
                # cam piercing: the cam units stand beside the nest on the bottom shoe, so the set must be big enough for them
                sl_, sw_ = self.die.get("set_l") or 0, self.die.get("set_w") or 0
                sl_, sw_ = (sw_, sl_) if turned else (sl_, sw_)
                if b["max_insert_length_mm"] >= L and b["max_insert_width_mm"] >= W and b["length_mm"] >= sl_ and b["width_mm"] >= sw_:
                    return {"base": b, "base_turned": turned, "layout": {"rows": 1, "cols": 1, "empty": 0},
                            "rules": rules, "die": {"die_l": die_l, "die_w": die_w, "die_h": max(hmin, hfac * self.feat["t"])},
                            "warnings": [], "sizing_rules_are_examples": any(r["is_example"] for r in rules.values())}
        big = sets[-1]
        cams = f"with cams on {self.die['set_l']:.0f} × {self.die['set_w']:.0f} mm " if self.die.get("set_l") else ""
        raise ValueError(f"{self.die['name']}: no die set in Mould bases (sheet_metal) takes a die plate of "
                         f"{die_l:.0f} × {die_w:.0f} mm {cams}(largest usable area {big['max_insert_length_mm']:g} × "
                         f"{big['max_insert_width_mm']:g} mm). Add a bigger die set.")

    def base_label(self) -> str:
        b = self.sized["base"]
        return f"Die set {b['series']} {b['size_code']}"

    def line_key(self, element: str) -> str:
        return f"{self.die['key']}|{element}"

    def elements(self) -> list[dict]:
        ops = set(self.die["ops"])
        out = []
        for el in self.db["bom_elements"]:
            if el["part_type"] != "sheet_metal":
                continue
            wanted = {c.strip() for c in (el.get("operations") or "").split(",") if c.strip()}
            if not wanted or wanted & ops:
                out.append(el)
        return out

    # ---------- rule variables of a die ----------

    def var(self, name: str) -> str:
        nid = f"v:{name}"
        if nid in self.trace.nodes:
            return nid
        t, d = self.trace, self.die
        sheet_src = {"type": "register", "note": "Sheet-metal tools (stage 9) from the 3D model"}
        if name in FEATURES:
            label, unit = FEATURES[name]
            t.add_input(nid, label, float(self.feat.get(name) or 0), unit, self.sources.get(name) or sheet_src)
        elif name.startswith("op_") and name[3:] in self.op_codes:
            t.add_input(nid, f"{name[3:]} operations in this die", float(d["ops"].count(name[3:])), "",
                        {"type": "register", "note": f"{d['name']}: operations {', '.join(d['ops'])} (suggested die split)"})
        elif name in ("die_ops", "progressive", "stations", "pitch", "strip_w", "die_force_t"):
            label, unit, value = {"die_ops": ("Operations in this die", "", len(d["ops"])),
                                  "progressive": ("Progressive die (1 = yes)", "", d["progressive"]),
                                  "stations": ("Stations", "", d["stations"]),
                                  "pitch": ("Pitch (feed per stroke)", "mm", d["pitch"]),
                                  "strip_w": ("Strip / blank width", "mm", d["strip_w"]),
                                  "die_force_t": ("Force of this die (Σ its operations)", "t", d["force_t"])}[name]
            t.add_input(nid, label, float(value), unit, {"type": "register", "note": f"{d['name']}: {d['work_note']}"})
        elif name in ("die_bends", "die_bend_len", "flange_len"):
            n_, ln, fl, note = d.get("bend_info") or (0, 0.0, 0.0, "")
            label, unit, value = {"die_bends": ("Bends formed in this die", "pcs", n_),
                                  "die_bend_len": ("Bend-line length in this die", "mm", ln),
                                  "flange_len": ("Longest flange in this die", "mm", fl)}[name]
            t.add_input(nid, label, float(value), unit, {"type": "register", "note": f"{d['name']}: {note} (stage 75)"})
        elif name in ("par_count", "par_len_mm", "shoe_extra_mm"):
            sup = d.get("support") or {}
            value = {"par_count": len(sup.get("bands") or []), "par_len_mm": float(sup.get("length_mm") or 0),
                     "shoe_extra_mm": max(0.0, float(sup.get("shoe_mm") or 0) - float(sup.get("shoe_base_mm") or 0))}[name]
            label, unit = {"par_count": ("Parallels under the bottom shoe", "pcs"), "par_len_mm": ("Length of a parallel", "mm"),
                           "shoe_extra_mm": ("Bottom shoe made thicker by", "mm")}[name]
            note = (f"FEA correction of the tool design (Rev{int(sup.get('rev') or 0):02d}, stage 78a)" if sup
                    else "No FEA correction of this die (stage 78a)")
            t.add_input(nid, label, float(value), unit, {"type": "register", "note": f"{d['name']}: {note}"})
        elif name == "bc_return":
            con = d.get("concept")
            t.add_input(nid, "Blank returned on top (1 = yes)", 1.0 if con == "blank_return" else 0.0, "",
                        {"type": "register", "note": f"{d['name']}: " + ("large-blank concept (a) chosen (stage 80 R5)" if con == "blank_return"
                                                                         else "no large-blank concept (a) on this die (stage 80 R5)")})
        elif name in self.design_rules:
            r = self.design_rules[name]
            self.master(nid, r["description"] or name, r["value"], r["unit"], "Mould & die database → Design rules",
                        f"sheet_metal / {name}", r["is_example"],
                        ref=_ref("mould_db", "design_rules", {"part_type": "sheet_metal", "parameter": name}, "value"))
        elif name in ("work_l", "work_w"):
            t.add_input(nid, "Die work area length" if name == "work_l" else "Die work area width", float(d[name]), "mm",
                        {"type": "register", "note": f"{d['name']}: {d['work_note']}"})
        elif name in SIZING or name in self.sized["rules"]:
            r = self.sized["rules"][name]
            self.master(nid, r["description"] or name, r["value"], r["unit"], "Mould & die database → Sizing rules",
                        f"sheet_metal / {name}", r["is_example"],
                        ref=_ref("mould_db", "sizing_rules", {"part_type": "sheet_metal", "parameter": name}, "value"))
        elif name in ("die_l", "die_w"):
            work = "work_l" if name == "die_l" else "work_w"
            t.compute(nid, "Die plate length" if name == "die_l" else "Die plate width", f"{work} + 2 * die_wall_mm", "mm",
                      names={work: self.var(work), "die_wall_mm": self.var("die_wall_mm")})
        elif name == "die_h":
            t.compute(nid, "Die plate height", "max(die_plate_min_mm, die_plate_t_factor * t)", "mm",
                      names={k: self.var(k) for k in ("die_plate_min_mm", "die_plate_t_factor", "t")})
        elif name in ("cut_len", "punches"):
            names, terms = {}, []
            for code, (perim, count) in CUTS.items():
                if code not in self.op_codes:
                    continue
                names[f"op_{code}"] = self.var(f"op_{code}")
                k = perim if name == "cut_len" else count
                if k != "1":
                    names[k] = self.var(k)
                terms.append(f"op_{code} * {k}")
            text = " + ".join(terms) or "0"
            t.compute(nid, "Cutting length in this die" if name == "cut_len" else "Cutting punches in this die", text,
                      "mm" if name == "cut_len" else "pcs", names=names,
                      description="Blanking and trimming cut the blank outline, piercing cuts every hole.")
        else:
            return super().var(name)
        return nid

    def run(self) -> dict:
        out = super().run()
        return out | {"die_plate": self.sized["die"]}

    def trial(self) -> dict:
        t = self.trace
        row = _parameter_row("sheet_metal", "press_safety_factor")
        sf = self.master("trial:sf", "Press safety factor", (row or {}).get("value") or 1.0, "×", "Parameters",
                         "sheet_metal / press_safety_factor",
                         ref=_ref("master_data", "Parameters", {"part_type": "sheet_metal", "parameter": "press_safety_factor"}, "value"))
        t.compute("trial:force", "Press force needed for this die", "die_force_t * safety", "t",
                  names={"die_force_t": self.var("die_force_t"), "safety": sf})
        return self.trial_machine("trial:force", "press force")


def _embed(t: Trace, sub: dict, prefix: str) -> None:
    for nid, n in sub["nodes"].items():
        m = dict(n, id=prefix + nid)
        if "inputs" in m:
            m["inputs"] = [{"name": i["name"], "node": prefix + i["node"]} for i in m["inputs"]]
        t.nodes[prefix + nid] = m
    for r in sub["rates_used"]:
        t.rates_used[r["id"]] = r


def _sum(t: Trace, nid: str, label: str, nodes: list[str], unit: str, money: bool = True, description: str = "") -> str:
    if not nodes:
        t.add_input(nid, label, 0, unit, {"type": "base", "note": "Nothing in this group."}, money=money)
        return nid
    names = {f"d{k}": n for k, n in enumerate(nodes)}
    t.compute(nid, label, " + ".join(names), unit, money=money, names=names, description=description)
    return nid


def run(inp: ToolInput, sheet: dict, layout: dict | None, sources: dict | None = None) -> dict:
    """Every die of a sheet-metal part, each fully costed, and the die set total. `inp` holds the part values.
    club = what the clubbing rule joined, and the die set cost without it (die_club)."""
    told: list = []
    dies = plan(sheet, layout, told=told)
    out = _run_dies(inp, sheet, dies, sources)
    if sheet["mode"] != "progressive":
        out["club"] = {"rows": told, "dies": len(dies), "dies_before": len(dies), "value_inr": out["value_inr"]}
        apart = plan(sheet, layout, clubbed=False)
        if len(apart) > len(dies):
            # like with like: an FEA correction of a single die that the clubbed set has not (yet) is left out
            typed, now = sheet.get("typed") or {}, {d["key"] for d in dies}
            ds = typed.get("die_support") or {}
            bare = inp.model_copy(update={"inserts": {}})            # the die buttons belong to the clubbed set: compared without them
            same = ds | {k: {a: b for a, b in (ds.get(k) or {}).items() if a in now} for k in ("dies", "concepts") if ds.get(k)}
            try:
                before = _run_dies(bare, sheet | {"typed": typed | {"die_support": same}} if ds else sheet, apart, sources)["value_inr"]
                value = _run_dies(bare, sheet, dies, sources)["value_inr"] if inp.inserts else out["value_inr"]
                out["club"] |= {"dies_before": len(apart), "before_inr": before, "value_inr": value, "saving_inr": before - value}
            except (ToolCostError, ValueError):                       # only the comparison is missing
                out["club"] |= {"dies_before": len(apart)}
    return out


def _run_dies(inp: ToolInput, sheet: dict, dies: list[dict], sources: dict | None = None) -> dict:
    # stage 78a: the FEA correction stored on the part (parallels under the bottom shoe, a thicker shoe) of each die
    support = (((sheet.get("typed") or {}).get("die_support") or {}).get("dies") or {})
    concepts = (((sheet.get("typed") or {}).get("die_support") or {}).get("concepts") or {})
    for die in dies:
        die["support"] = support.get(die["key"]) or None
        die["concept"] = concepts.get(die["key"])            # stage 80 R5: large-blank concept of this die
    results = []
    for die in dies:
        pre = f"{die['key']}:"
        die_inp = inp.model_copy(update={"overrides": {k[len(pre):]: v for k, v in (inp.overrides or {}).items() if k.startswith(pre)},
                                           "inserts": {"vars": v} if (v := ((inp.inserts or {}).get("dies") or {}).get(die["key"])) else {}})
        try:
            results.append(_DieRun(die_inp, sources, die, sheet).run())
        except ToolCostError as exc:
            msg = str(exc)
            raise ToolCostError(msg if msg.startswith(f"{die['name']}:") else f"{die['name']}: {msg}") from None
    cur, as_of = results[0]["currency"], results[0]["as_of"]
    t = Trace(cur)
    lines, out_dies, missing = [], [], []
    for k, (die, r) in enumerate(zip(dies, results), start=1):
        p = f"{die['key']}:"
        _embed(t, r, p)
        t.nodes[p + r["root"]]["label"] = f"{die['name']} · tool cost"
        if r.get("capex_node"):
            t.nodes[p + r["capex_node"]]["label"] = f"{die['name']} · tool CAPEX"
        for line in r["lines"]:
            lines.append(line | {"die": die["name"], "die_key": die["key"],
                                 "nodes": {a: (p + b if b else b) for a, b in line["nodes"].items()}})
        missing += [f"{die['name']}: {m}" for m in r["missing"]]
        out_dies.append({"key": die["key"], "name": die["name"], "ops": die["ops"], "op_names": die["op_names"],
                         "node": p + r["root"], "capex_node": p + r["capex_node"] if r.get("capex_node") else None,
                         "value": r["value"], "value_inr": r["value_inr"], "capex": r["capex"], "capex_inr": r["capex_inr"],
                         "force_t": r["trial"]["force_t"], "press": r["trial"]["machine"], "force_node": p + r["trial"]["force_node"],
                         "machine_node": p + "trial:machine", "base": r["base"], "die_plate": r["die_plate"],
                         "weight_node": p + "tool_weight", "work_note": die["work_note"], "support": die.get("support"), "bends": die.get("bends"),
                         "groups": [g | {"node": p + g["node"]} for g in r["groups"]]})
    total = _sum(t, "calc:tool_cost", "Die set: tool cost of all dies", [d["node"] for d in out_dies], cur,
                 description="Σ tool cost of every die (each: steel + standard parts + processes + design + try-out, "
                             "overhead, profit, packing, transport, warranty)")
    capex = None
    if all(d["capex_node"] for d in out_dies):
        capex = _sum(t, "calc:tool_capex", "Tool CAPEX: all dies × tools over the programme",
                     [d["capex_node"] for d in out_dies], cur)
    fx = rate_engine.fx_to_inr(t, cur, as_of)
    t.compute("result:inr", "Die set tool cost in INR", "value * fx", "INR", money=True, names={"value": total, "fx": fx})
    capex_inr = None
    if capex:
        capex_inr = t.compute("capex:inr", "Tool CAPEX in INR", "value * fx", "INR", money=True, names={"value": capex, "fx": fx})
    groups = []
    for g in mould_db.COST_GROUPS:
        nodes = [x["node"] for d in out_dies for x in d["groups"] if x["group"] == g]
        if nodes:
            label = next(x["label"] for d in out_dies for x in d["groups"] if x["group"] == g)
            groups.append({"group": g, "label": label, "node": _sum(t, f"group:{g}", f"{label} (all dies)", nodes, cur)})
    totals = {}
    for key, label in (("material_cost", "Tool steel"), ("bought_out_cost", "Die sets & standard parts"),
                       ("process_cost", "Processes (design excluded)"), ("design_cost", "Design")):
        sub = {"material_cost": "sum:material", "bought_out_cost": "sum:bought_out", "process_cost": "sum:process",
               "design_cost": "sum:design"}[key]
        totals[key] = _sum(t, f"sum:{key}", f"{label} (all dies)", [f"{d['key']}:{sub}" for d in dies], cur)
    totals["tool_weight_kg"] = _sum(t, "tool_weight", "Weight of all dies", [d["weight_node"] for d in out_dies], "kg", money=False)
    out = t.to_dict(total)
    first = results[0]
    out |= {
        "part_type": "sheet_metal", "mode": sheet["mode"], "country": first["country"], "currency": cur, "as_of": as_of,
        "material": inp.material, "value": t.value(total), "value_inr": t.value("result:inr"),
        "capex": t.value(capex) if capex else None, "capex_inr": capex_inr, "capex_node": capex,
        "tools_count": inp.tools_count, "cavities": inp.cavities, "dies": out_dies, "lines": lines, "groups": groups,
        "totals": totals, "base": first["base"] | {"series": f"{len(dies)} die set(s)", "size_code": first["base"]["size_code"]},
        "trial": {"force_node": out_dies[0]["force_node"], "force_t": out_dies[0]["force_t"], "process": first["trial"]["process"],
                  "machine": out_dies[0]["press"], "machine_node": out_dies[0]["machine_node"]},
        "steps": [{"name": "tool_cost", "node": total, "is_result": True}]
                 + ([{"name": "tool_capex", "node": capex, "is_result": False}] if capex else []),
        "missing": missing, "priced": not missing, "warnings": [w for r in results for w in r["warnings"]],
        "layout": {"rows": 1, "cols": 1, "empty": 0}, "base_turned": False,
        "sizing_rules_are_examples": any(r["sizing_rules_are_examples"] for r in results),
    }
    out["example"] = examples(out, lines)
    return out


# ---------- master data (stage 75: the bending die is a wipe die with a pressure pad, costed as it is designed) ----------

_EX = "EXAMPLE die BOM rule - replace with your die-shop practice"
_PER_BEND = "die_bend_len / max(die_bends, 1)"            # bend-line length of one bend
WIPE_BOM_NEW = [
    {"element": "Die plate (forming)", "category": "made", "quantity_rule": "1", "material_code": "Mould base steel (4140 / 1.7225)",
     "weight_rule": "die_l * die_w * die_h * density / 1e6", "operations": "bend",
     "notes": _EX + " Stage 75: holds the forming die steels; flange relief cut through it."},
    {"element": "Forming die steel", "category": "made", "quantity_rule": "die_bends", "material_code": "D2 (1.2379)",
     "weight_rule": f"{_PER_BEND} * forming_steel_w_mm * die_h * density / 1e6", "operations": "bend",
     "notes": _EX + " Stage 75: one per bend, bend edge with the part's inside radius (Design rules → forming_steel_w_mm)."},
    {"element": "Pressure pad (wipe)", "category": "made", "quantity_rule": "die_bends", "material_code": "C45 / S50C",
     "weight_rule": f"{_PER_BEND} * pad_w_mm * (stripper_h_mm + pad_h_min_mm) * density / 1e6", "operations": "bend",
     "notes": _EX + " Stage 75: clamps the web on the die steel before the flange is wiped (Design rules → pad_w_mm, pad_h_min_mm)."},
]
# shipped rows that change with the wipe die (only while they still hold the shipped text; your edits stay)
WIPE_BOM_CHANGE = {
    "Bending punch": ({"quantity_rule": "op_bend", "weight_rule": "blank_w * 50 * (60 + 2 * t) * density / 1e6"},
                      {"quantity_rule": "die_bends",
                       "weight_rule": f"{_PER_BEND} * wiper_w_mm * (punch_len_mm + flange_len) * density / 1e6",
                       "notes": _EX + " Stage 75: wiping punch, one per bend, long enough to wipe the flange down."}),
    "Bending die (V-block)": ({"quantity_rule": "op_bend"},
                              {"quantity_rule": "0",
                               "notes": _EX + " Stage 75: not used - bending dies are wipe dies (Forming die steel). "
                                              "Give a quantity to cost a V-block instead."}),
    "Pressure pad": ({"quantity_rule": "op_bend + op_draw", "operations": "bend,draw"},
                     {"quantity_rule": "op_draw", "operations": "draw",
                      "notes": _EX + " Stage 75: draw dies; bending dies use Pressure pad (wipe)."}),
    "Stripper plate": ({"operations": "blank,pierce,trim"}, {"operations": "blank,pierce,trim,bend"}),
}


def seed_wipe_bom() -> dict:
    """Add the wipe-die BOM rows and update the shipped bending rows that nobody changed. Idempotent."""
    d = mould_db.tables()
    rows = d["bom_elements"]
    have = {(r["part_type"], r["element"]) for r in rows}
    added = 0
    for n in WIPE_BOM_NEW:
        if ("sheet_metal", n["element"]) in have:
            continue
        rows.append({"part_type": "sheet_metal", "unit_cost_rule": "0", "process_code": "", "hours_rule": "0", "amount_rule": "0",
                     "make": "", "std_part": "", "price_each_inr": 0, "is_example": True} | n)
        added += 1
    changed = 0
    for r in rows:
        if r["part_type"] != "sheet_metal" or r["element"] not in WIPE_BOM_CHANGE:
            continue
        old, new = WIPE_BOM_CHANGE[r["element"]]
        if all(str(r.get(k) or "").replace(" ", "") == v.replace(" ", "") for k, v in old.items()) \
                and str(r.get("notes") or "") == _EX:
            r.update(new)
            changed += 1
    if added or changed:
        mould_db.write(d)
    return {"added": added, "changed": changed}


# ---------- stage 77b: pressed ribs / beads / embosses are formed in their own forming operation ----------
# A rib is stretch-formed by a punch into a die insert, the sheet clamped by a pad; it is not bent. Before, its walls were
# unfolded as bends and a ribbed panel got one bending die per rib wall. The rows below are added once (EXAMPLE values);
# your own rows are never changed.
_RIB = " Stage 77b: pressed ribs / beads / embosses, turned-up edges and collars (one per feature, sized from its area on the sheet and its height)."
RIB_OPERATION = {"seq": 3.5, "code": "form", "name": "Rib / bead forming", "condition": "ribs > 0",
                 "force_t": "rib_len * t * tensile_mpa / 9806.65", "is_example": True,
                 "notes": "EXAMPLE rule - replace with your die-shop practice. Stage 77b: stretch forming of every pressed rib / "
                          "bead / emboss along its outline (rib_len)."}
RIB_BOM_NEW = [
    {"element": "Die plate (rib forming)", "category": "made", "quantity_rule": "1", "material_code": "Mould base steel (4140 / 1.7225)",
     "weight_rule": "die_l * die_w * die_h * density / 1e6", "operations": "form", "notes": _EX + _RIB},
    {"element": "Rib forming punch", "category": "made", "quantity_rule": "op_form * form_count", "material_code": "D2 (1.2379)",
     "weight_rule": "form_area / max(form_count, 1) * (punch_len_mm + rib_h) * density / 1e6", "operations": "form",
     "notes": _EX + _RIB},
    {"element": "Rib forming die insert", "category": "made", "quantity_rule": "op_form * form_count", "material_code": "D2 (1.2379)",
     "weight_rule": "(form_area + form_len * forming_steel_w_mm) / max(form_count, 1) * die_h * density / 1e6", "operations": "form",
     "notes": _EX + _RIB + " The insert is the rib cavity plus forming_steel_w_mm of steel round it (Design rules)."},
    {"element": "Pressure pad (rib forming)", "category": "made", "quantity_rule": "op_form", "material_code": "C45 / S50C",
     "weight_rule": "die_l * die_w * stripper_h_mm * density / 1e6", "operations": "form",
     "notes": _EX + _RIB + " Clamps the sheet round the ribs while they are formed."},
]


DIE_POST = {"element": "Piercing post (drawn part)", "category": "made", "quantity_rule": "op_pierce * pierce_drawn", "material_code": "D2 (1.2379)",
            "weight_rule": "part_l * part_w * draw_depth * density / 1e6", "operations": "pierce",
            "notes": _EX + " Holes of a drawn bottom pierced after the draw: the part stands on a die post of its inside shape (0 when pierced flat)."}


# the parts that take the workpiece out of the die and hold the die in the machine (die operation audit, 25 Dec 2026)
DIE_OPERATION_BOM = [DIE_POST,
    {"element": "Knock-out pad (drawn part)", "category": "made", "quantity_rule": "op_draw + op_trim * min(1, draw_depth)", "material_code": "C45 / S50C",
     "weight_rule": "part_l * part_w * 25 * density / 1e6", "operations": "draw,trim", "notes": _EX + " Spring pad in the upper die: pushes the part out of the die ring / trim steel."},
    {"element": "Stripper ring (trimming, drawn part)", "category": "made", "quantity_rule": "op_trim * min(1, draw_depth)", "material_code": "C45 / S50C",
     "weight_rule": "2 * (part_l + part_w) * 30 * 25 * density / 1e6", "operations": "trim", "notes": _EX + " On cushion pins: lifts the trimmed rim off the post."},
    {"element": "Spring lifter pins", "category": "bought_out", "quantity_rule": "4", "unit_cost_rule": "250", "material_code": "", "weight_rule": "0",
     "operations": "bend,cam_pierce", "notes": _EX + " Lift the part / the strip out of the lower die when the press opens."},
    {"element": "Strip lifter rails (progressive, drawn part)", "category": "made", "quantity_rule": "2 * progressive * op_draw", "material_code": "C45 / S50C",
     "weight_rule": "die_l * 20 * 40 * density / 1e6", "operations": "draw", "notes": _EX + " Carry the strip over the punches and posts from station to station."},
    {"element": "Clamp blocks (under the bottom shoe)", "category": "made", "quantity_rule": "4 * min(1, par_count)", "material_code": "C45 / S50C",
     "weight_rule": "100 * 60 * shoe_support_parallel_h_mm * density / 1e6", "operations": "", "notes": _EX + " Clamp ledge of a die that stands on parallels (T-bolt or hydraulic clamp)."}]


def seed_die_post() -> dict:
    """Add the die parts of the operation audit that are missing in the die BOM (existing rows are never changed)."""
    d = mould_db.tables()
    have = {(r["part_type"], r["element"]) for r in d["bom_elements"]}
    new = [{"part_type": "sheet_metal", "unit_cost_rule": "0", "process_code": "", "hours_rule": "0", "amount_rule": "0",
            "make": "", "std_part": "", "price_each_inr": 0, "is_example": True} | r for r in DIE_OPERATION_BOM if ("sheet_metal", r["element"]) not in have]
    if new:
        d["bom_elements"] += new
        mould_db.write(d)
    return {"added": len(new)}


# 27 Dec 2026 (owner: "Correct BOM rule"): the 3D design makes a punch and an insert for every collar too; the BOM counted the ribs only
RIB_COUNT_OLD = {
    "Rib forming punch": {"quantity_rule": "op_form * ribs", "weight_rule": "rib_area / max(ribs, 1) * (punch_len_mm + rib_h) * density / 1e6"},
    "Rib forming die insert": {"quantity_rule": "op_form * ribs", "weight_rule": "(rib_area + rib_len * forming_steel_w_mm) / max(ribs, 1) * die_h * density / 1e6"},
}


def seed_form_count() -> dict:
    """The two forming steel rows count ribs, turned-up edges and collars; a row that you changed yourself stays as it is (idempotent)."""
    d, changed = mould_db.tables(), 0
    new = {n["element"]: n for n in RIB_BOM_NEW}
    for r in d["bom_elements"]:
        old = RIB_COUNT_OLD.get(r["element"]) if r["part_type"] == "sheet_metal" else None
        if old and all(r[k] == v for k, v in old.items()):
            r |= {k: new[r["element"]][k] for k in ("quantity_rule", "weight_rule", "notes")}
            changed += 1
    if changed:
        mould_db.write(d)
    return {"changed": changed}


def seed_rib_forming() -> dict:
    """Add the rib-forming operation and its die BOM rows when missing (idempotent; existing rows are never changed)."""
    d = mould_db.tables()
    added = 0
    if not any(r["code"] == RIB_OPERATION["code"] for r in d["sheet_operations"]):
        d["sheet_operations"].append(dict(RIB_OPERATION))
        added += 1
    have = {(r["part_type"], r["element"]) for r in d["bom_elements"]}
    for n in RIB_BOM_NEW:
        if ("sheet_metal", n["element"]) in have:
            continue
        d["bom_elements"].append({"part_type": "sheet_metal", "unit_cost_rule": "0", "process_code": "", "hours_rule": "0",
                                  "amount_rule": "0", "make": "", "std_part": "", "price_each_inr": 0, "is_example": True} | n)
        added += 1
    if added:
        mould_db.write(d)
    return {"added": added}
