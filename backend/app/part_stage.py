"""Status of a part in the parts list (owner, 27 Dec 2026: "write the status as per part group and stage", e.g. plastic: Simulation 1 - Rev02).

The process flow of the part page is walked from the top. The status is the last stage that is done without a gap before it:
    a stage the part's type does not have is skipped (a plastic part has no strip layout)
    a stage made on an earlier part revision, or on an earlier revision of the stage it is made from (a check of the tool design
        before the last one), counts as not done; so does an output pack made before a stage was made again
    a check that is Fail without a Go with risk is where the part stands: the flow is blocked there
Tool cost and BOM are worked out at the import already, so "the last one made" would show every new part as nearly finished.
Read from the stored step revisions only (one query per table for the whole page of the list): nothing is worked out here."""
from __future__ import annotations

from sqlalchemy import func, select

from . import projects_db as db, register_setup
from .step_revs import CHECKS, FEA_TYPES, SIM2_TYPES, stored_stale

# the names and the order of the part page (frontend/part-page.js SUB, FLOW and STEP; tests/test_part_stage.py compares them)
FLOW = (("input", "Input data", ""), ("analysis", "Design analysis", "design_analysis"), ("sim", "Simulation 1", "sim1"),
        ("strip", "Strip layout", "strip_layout"), ("stages", "Stage drawings", "stage_drawings"), ("design", "Tool design", "tool_design"),
        ("sim2", "Simulation 2", "sim2"), ("fea", "FEA analysis", "fea"), ("bom", "Tool BOM", "tool_bom"), ("tool", "Tool / mould cost", "tool_cost"),
        ("gross", "Gross weight", "gross_weight"), ("costing", "Part costing", "part_cost"), ("pack", "Output pack", "output"))
GROUP = {"plastic": "Plastic", "die_casting": "Die casting", "foundry": "Foundry", "sheet_metal": "Sheet metal", "eps": "EPS", "blow": "Blow moulding",
         "machined": "Machined", "fin": "Fin press", "forging": "Forging", "assembly": "Assembly", "": "Bought-out"}


def has(pt: str, step: str) -> bool:
    """Does this type of part have the stage? The same conditions as the N/A answers of step_revs."""
    if step == "design_analysis":
        return pt != "assembly"
    if step in ("strip_layout", "stage_drawings"):
        return pt == "sheet_metal"
    if step == "sim1":
        return pt not in ("machined", "assembly", "fin", "")
    if step in ("tool_design", "tool_bom", "tool_cost"):
        return pt not in ("", "fin", "assembly")
    if step == "sim2":
        return pt in SIM2_TYPES
    if step == "fea":
        return pt in FEA_TYPES
    return True


def _last(conn, table, ids, *cols, where=None) -> list:
    """The newest row (highest cols[0]) per part, for a table with one number per part."""
    n = cols[0]
    q = select(table.c.part_id, func.max(n).label("n")).where(table.c.part_id.in_(ids)).group_by(table.c.part_id)
    top = (q if where is None else q.where(where)).subquery()
    return conn.execute(select(table.c.part_id, *cols).join(top, (top.c.part_id == table.c.part_id) & (top.c.n == n))).all()


def reached(rows: list[dict]) -> dict[int, dict]:
    """{part id: {group, key, stage, rev, result, text}} for rows of the parts list (id, process, is_assembly, rev)."""
    ids = [r["id"] for r in rows]
    if not ids:
        return {}
    done: dict = {i: {} for i in ids}
    s, k = db.step_revisions, db.risk_acceptances
    with db.engine().connect() as conn:
        top = select(s.c.part_id, s.c.step, func.max(s.c.rev).label("n")).where(s.c.part_id.in_(ids)).group_by(s.c.part_id, s.c.step).subquery()
        for pid, step, rev, part_rev, result, made, detail in conn.execute(select(s.c.part_id, s.c.step, s.c.rev, s.c.part_rev, s.c.result, s.c.made_from, s.c.detail).join(
                top, (top.c.part_id == s.c.part_id) & (top.c.step == s.c.step) & (top.c.n == s.c.rev))):
            done[pid][step] = (rev, part_rev, result, {"made_from": made, "detail": detail})
        for pid, version, rev in _last(conn, db.piece_costs, ids, db.piece_costs.c.version, db.piece_costs.c.rev):
            done[pid]["part_cost"] = (version - 1, rev, "")
        packs = {pid: (n, made or {}) for pid, n, made in _last(conn, db.output_packs, ids, db.output_packs.c.rev_no, db.output_packs.c.steps, where=db.output_packs.c.status == "done")}
        risks = {tuple(x) for x in conn.execute(select(k.c.part_id, k.c.step).where(k.c.part_id.in_(ids), k.c.closed_at.is_(None)))}
    types = {code: p.get("part_type") or "" for code, p in register_setup.processes().items()}
    out = {}
    for r in rows:
        pt, mine = "assembly" if r["is_assembly"] else types.get(r["process"] or "", ""), done[r["id"]]
        now = {k: v[0] for k, v in mine.items() if k not in ("part_cost", "output")}
        pack = packs.get(r["id"])
        if pack and any((pack[1].get(k) or {}).get("rev", n) < n for k, n in now.items()):
            pack = None                                # a stage was made again after this pack
        at = ("input", "Input data", str(r["rev"] or "").removeprefix("Rev").lstrip(". ") or "00", "")
        for key, name, step in FLOW[1:]:
            if not has(pt, step):
                continue
            x = (pack and (pack[0], r["rev"], "")) if step == "output" else mine.get(step)
            if x is None or (x[1] or "") != (r["rev"] or "") or (len(x) > 3 and stored_stale(step, x[3], now)):
                if step == "gross_weight":              # a result beside the flow: it never holds the part back
                    continue
                break
            at = (key, name, f"{x[0]:02d}", "Risk accepted" if x[2] == "Fail" and (r["id"], step) in risks else x[2])
            if step in CHECKS and at[3] == "Fail":
                break
        out[r["id"]] = {"group": GROUP.get(pt, pt), "key": at[0], "stage": at[1], "rev": at[2], "result": at[3], "text": f"{at[1]} - Rev{at[2]}"}
    return out


def stages() -> list[dict]:
    return [{"code": k, "name": n} for k, n, _ in FLOW]
