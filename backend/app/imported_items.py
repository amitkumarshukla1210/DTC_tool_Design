"""Imported items in a tool or part made in India (roadmap R6 part 3).

A tool made in India can use imported tool steel, standard parts (e.g. a hot runner nozzle from Korea) or a mould base, and a
part made in India can use imported raw material (e.g. ADC12 from China). Such an item is priced at its LANDED price in India:

    ex-works price in the country it is bought from (that country's approved rate, or the catalogue price)
    + freight + insurance = CIF  + basic customs duty + SWS + anti-dumping duty + IGST (credit when claimable)
    + clearance + inland transport                                    (landed.import_cost, the same steps as a part import)

Which items are imported: Mould & die database → Imported items (kind, item, bought from, supplier, HS code). No row, or
"bought from" IN, = local, as before. One tool or part can change it: the tool BOM line (bought_from / supplier / hs_code)
or the part's RM inputs (rm_bought_from / rm_supplier / rm_hs_code); IN there = local for that tool or part.

Indian duties apply only to an item brought into India: when the tool or part is costed in another country, the item keeps
that country's local price (a note says so). Sea freight is used for these items.
"""

from __future__ import annotations

from . import costing_setup, landed, mould_db, rates

KINDS = ("raw_material", "tool_steel", "standard_part", "mould_base")
HOME = landed.HOME
MODE = "sea"


class ImportedItemError(ValueError):
    pass


def validate(clean: dict) -> None:
    codes = {c["code"] for c in costing_setup.tables()["countries"]}
    for i, r in enumerate(clean.get("import_sources", []), start=2):
        r["bought_from"] = str(r.get("bought_from") or "").strip().upper()
        if r["bought_from"] not in codes:
            raise mould_db.MouldDbError(f"Imported items row {i} ({r['item']}): bought from '{r['bought_from']}' is not a country "
                                        "of Master data → Countries.")
        if r["kind"] != "raw_material" and r.get("part_type"):
            raise mould_db.MouldDbError(f"Imported items row {i} ({r['item']}): the part type is only for raw material; leave it blank.")
        if not str(r.get("hs_code") or "").strip():
            raise mould_db.MouldDbError(f"Imported items row {i} ({r['item']}): the HS code must not be blank.")
        if r.get("weight_kg") is not None and r["weight_kg"] < 0:
            raise mould_db.MouldDbError(f"Imported items row {i} ({r['item']}): the weight must not be negative.")


def row(kind: str, item: str, part_type: str = "", rows: list | None = None) -> dict | None:
    """The Imported items row of an item (a raw material row with a part type is only for parts of that type).
    rows: the table when the caller has already read it."""
    rows = mould_db.tables().get("import_sources", []) if rows is None else rows
    r = next((r for r in rows if r["kind"] == kind and r["item"] == item), None)
    if r and r.get("part_type") and part_type and r["part_type"] != part_type:
        return None
    return r


def source(kind: str, item: str, part_type: str = "", override: dict | None = None, rows: list | None = None) -> dict:
    """Where an item comes from: {imported, bought_from, supplier, hs_code, weight_kg, why, row}.
    override: the tool's or part's own choice {bought_from, supplier, hs_code} (blank values = master data)."""
    ov = {k: str(v).strip() for k, v in (override or {}).items() if v not in (None, "")}
    r = row(kind, item, part_type, rows)
    frm = (ov.get("bought_from") or (r or {}).get("bought_from") or HOME).upper()
    out = {"imported": frm != HOME, "bought_from": frm, "supplier": ov.get("supplier") or (r or {}).get("supplier") or "",
           "hs_code": ov.get("hs_code") or (r or {}).get("hs_code") or "", "weight_kg": float((r or {}).get("weight_kg") or 0),
           "row": r, "is_example": bool((r or {}).get("is_example"))}
    if ov.get("bought_from"):
        out["why"] = "your choice for this " + ("part" if kind == "raw_material" else "tool")
    elif r:
        out["why"] = f"Mould & die database → Imported items ({kind} / {item})"
    else:
        out["why"] = "local (not in Imported items)"
    if out["imported"] and not out["hs_code"]:
        raise ImportedItemError(f"{item} is bought from {frm} but has no HS code: add it in Mould & die database → Imported items "
                           "or type it on the line.")
    return out


def landed_node(t, nid: str, label: str, exw_inr_node: str, src: dict, weight_kg: float, as_of: str, unit: str) -> str:
    """Trace node: the landed price in India (INR) of one unit of an imported item whose ex-works price (INR) is a node.
    Every rate used is put in the trace; the node lists each step of the landed cost."""
    used: dict = {}
    exw = t.value(exw_inr_node)
    land = landed.import_cost(exw, weight_kg, src["bought_from"], src["hs_code"], as_of, MODE, True, used, src["supplier"])
    inputs = {"exw": exw_inr_node}
    for r in sorted(used.values(), key=lambda r: r["id"]):
        rid = f"{nid}:rate:{r['id']}"
        t.add_rate(rid, f"{r['category']} · {r['item']}" + (f" · {r['country']}" if r["country"] else ""), r)
        inputs[f"r{r['id']}"] = rid
    f = lambda k: f"{land[k]:,.2f}"
    steps = [f"ex-works {f('exw')}", f"freight {f('freight')}", f"insurance {f('insurance')}", f"= CIF {f('cif')}",
             f"BCD {land['bcd_pct']:g} % {f('bcd')}", f"SWS {f('sws')}",
             f"anti-dumping duty {f('add')}" + (f" ({land['add_basis']})" if land["add_basis"] else ""),
             f"IGST {land['igst_pct']:g} % {f('igst')}" + (f" (credit taken {f('igst_credit')})" if land["igst_credit"] else ""),
             f"clearance {f('clearance')}", f"inland transport {f('inland')}"]
    desc = (f"Imported from {src['bought_from']} ({src['why']}), HS {src['hs_code']}"
            + (f", supplier {src['supplier']}" if src["supplier"] else "") + f", {MODE} freight, {weight_kg:g} kg: "
            + "; ".join(steps) + f" → landed {f('landed')} INR." + (f" {land['add_note']}" if land["add_note"] else ""))
    t.add_derived(nid, label, land["landed"], unit, "landed.import_cost (R6 part 3)", inputs, description=desc)
    t.nodes[nid]["money"] = True
    t.nodes[nid]["import"] = {"bought_from": src["bought_from"], "hs_code": src["hs_code"], "supplier": src["supplier"],
                              "why": src["why"], "landed": land}
    return nid


def origin_rate_inr(t, nid: str, label: str, category: str, item: str, origin: str, as_of: str) -> str:
    """Trace node: the approved rate of the item in the country it is bought from, in INR (approved forex)."""
    from . import rate_engine
    r = rates.lookup(category, item, origin, as_of)
    t.add_rate(nid, f"{label} in {origin}", r, money=True)
    return rate_engine._convert(t, nid, f"{label} in {origin}", r["currency"] or "INR", "INR", as_of)


# ---------- EXAMPLE rates (seeded once into the shipped database) ----------

SEED_SOURCE = "EXAMPLE placeholder - check the customs tariff and the latest anti-dumping notification (DGTR / CBIC)"
# HS codes an imported item may use, with basic customs duty % from every origin and IGST % (stage 11 rows of the same shape)
SEED_DUTY = {"7228": ("Bars of other alloy steel (tool steel)", 7.5), "7601": ("Unwrought aluminium (alloy ingot, ADC12)", 7.5),
             "3903": ("Polymers of styrene in primary forms (ABS, HIPS)", 7.5), "7607": ("Aluminium foil", 10.0),
             # owner's decision 21 Dec 2026: foreign standard parts are imported (EXAMPLE codes and duty)
             "8480": ("Mould parts: guide pillars, ejector pins (8480.71)", 7.5),
             "8477": ("Parts of plastic moulding machines: hot runner nozzles (8477.90)", 7.5),
             "8207": ("Interchangeable press tools: punches (8207.30)", 7.5),
             "7320": ("Springs of steel: die springs (7320.20)", 10.0)}
# Foreign standard parts bought from abroad (EXAMPLE HS code and weight each): (code, HS, kg, what the weight is)
SEED_STANDARD = [
    ("HAS-GP-25", "8480", 0.58, "steel Ø25 × 150"),
    ("DME-EP-6", "8480", 0.04, "steel Ø6 × 150 with head"),
    ("YUDO-HN-1", "8477", 1.5, "nozzle with heater, typical"),
    ("PUN-PP-6", "8207", 0.04, "steel Ø6 × 60 with head"),
    ("DAN-SPR-25", "7320", 0.12, "spring Ø25 × 64"),
]
# (HS, origin, supplier, value, unit, currency, valid from, valid to, comment): an amount per kg, a % of CIF, a supplier's own rate
SEED_ADD = [
    ("7607", "CN", "", 0.73, "USD/kg", "USD", "2026-10", "2031-09", "EXAMPLE: amount per kg for all Chinese suppliers"),
    ("3903", "CN", "", 12.0, "% of CIF", "INR", "2026-10", "2031-09", "EXAMPLE: % of the assessable value, all other suppliers"),
    ("3903", "CN", "Example Supplier Co.", 4.0, "% of CIF", "INR", "2026-10", "2031-09",
     "EXAMPLE: this supplier's own lower rate"),
    ("7228", "CN", "", 15.0, "% of CIF", "INR", "2021-10", "2026-09", "EXAMPLE: an anti-dumping duty that has ended"),
]


def seed() -> dict:
    """EXAMPLE duty rows for the HS codes of imported items and EXAMPLE anti-dumping duties, where none exist yet."""
    from contextlib import closing
    from . import country_rates
    base = HOME
    others = [c["code"] for c in costing_setup.tables()["countries"] if c["code"] != base]
    wanted = []
    for hs, (what, bcd) in SEED_DUTY.items():
        wanted += [dict(category="duty", item=f"bcd_pct:{hs}", country=c, value=bcd, unit="%", currency="INR", month="2026-10",
                        comment=f"{what}") for c in others]
        wanted.append(dict(category="duty", item=f"igst_pct:{hs}", country=base, value=18, unit="%", currency="INR",
                           month="2026-10", comment=what))
    for hs, origin, sup, v, unit, cur, frm, to, note in SEED_ADD:
        wanted.append(dict(category=landed.ADD_CATEGORY, item=landed.add_item(hs, sup), country=origin, value=v, unit=unit,
                           currency=cur, month=frm, valid_to=to, comment=note))
    made = 0
    for w in wanted:
        with closing(rates._connect()) as con:
            if country_rates._exists(con, w["category"], w["item"], w["country"]):
                continue
        rates.create(w | {"source": SEED_SOURCE, "is_example": True}, approve=True, origin="seed", approver="Example seed",
                     system=True)
        made += 1
    return {"rates": made}


def seed_standard_parts() -> dict:
    """Mark the foreign standard parts as imported (Master data → Imported items), where no row exists yet.
    Country and supplier come from the standard part's own row (make, country)."""
    d = mould_db.tables()
    d.setdefault("import_sources", [])
    have = {(r["kind"], r["item"]) for r in d["import_sources"]}
    parts = {r["code"]: r for r in d.get("standard_parts", [])}
    made = 0
    for code, hs, kg, what in SEED_STANDARD:
        sp = parts.get(code)
        if not sp or ("standard_part", code) in have or sp["country"] == HOME:
            continue
        d["import_sources"].append({"kind": "standard_part", "part_type": "", "item": code, "bought_from": sp["country"],
                                    "supplier": sp["make"], "hs_code": hs, "weight_kg": kg, "is_example": True,
                                    "notes": f"EXAMPLE HS code and weight ({what}) - replace with your customs data"})
        made += 1
    if made:
        mould_db.write(d)
    return {"import_sources": made}
