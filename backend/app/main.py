"""Design to Cost: web server for the Part Cost Estimator module (Stages A to C, rate library and MHR, part register).

Run from the repository root:
    uvicorn backend.app.main:app --reload
then open http://127.0.0.1:8100 in a browser.
"""

from __future__ import annotations

import os
import re
from datetime import datetime
import tempfile
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel
from typing import Optional

from .geometry import PART_TYPES, analyze, blank_estimate, load_step, sheet_thickness, tessellate
from . import bom_extract as bom_extract_mod
from . import (capacity, costing_setup, country_rates, file_store, gross_weight, master_data, mould, mould_db, rate_engine, rates,
               register, register_setup, rm_cost, tool_cost, example_values)
from . import apart, cost_later, family_tool, price_master, projects_db, step_revs

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
THEME_DIR = Path(__file__).resolve().parents[2] / "theme"
MAX_UPLOAD_MB = 100

APP_VERSION = (Path(__file__).resolve().parents[2] / "VERSION").read_text(encoding="utf-8").strip()  # release name, e.g. V1
app = FastAPI(title="Design to Cost — Part Cost Estimator", version=APP_VERSION)


@app.get("/api/part-types")
def part_types():
    return PART_TYPES


@app.post("/api/analyze")
async def analyze_part(
    file: UploadFile = File(...),
    part_type: str = Form(...),
    density: float = Form(..., description="Material density in g/cm³"),
):
    if not file.filename or not file.filename.lower().endswith((".step", ".stp")):
        raise HTTPException(400, "Please upload a .step or .stp file.")
    if part_type not in PART_TYPES:
        raise HTTPException(400, f"Part type must be one of: {', '.join(PART_TYPES)}.")
    if density <= 0:
        raise HTTPException(400, "Density must be greater than zero.")

    data = await file.read()
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"File is larger than {MAX_UPLOAD_MB} MB.")

    # The STEP reader needs a real file on disk.
    fd, tmp_path = tempfile.mkstemp(suffix=".step")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        try:
            shape = load_step(tmp_path)
        except Exception as exc:  # OCC raises a variety of exception types
            raise HTTPException(422, f"Could not read STEP file: {exc}") from exc
    finally:
        os.remove(tmp_path)

    vertices, triangles = tessellate(shape)
    metrics = analyze(shape, part_type, density, mesh=(vertices, triangles))

    # Most common wall: sheet thickness for sheet metal, wall for mouldings.
    wall = sheet_thickness(shape)
    sheet = None
    if part_type == "sheet_metal":
        from .geometry import developed_blank
        from .tool_design import flatten_ribs
        flat = flatten_ribs(shape, wall)[0] if wall else shape          # ribs and turned-up edges are formed: the same rule as on the part page
        db_ = developed_blank(flat, metrics.volume_mm3 if flat is shape else flat.Volume(), metrics.bbox_mm, wall)
        sheet = {"thickness_mm": wall, "blank_mm": {"length": db_["length"], "width": db_["width"]},
                 "blank_method": db_["method"], "blank_options": db_["options"]}

    # Part size across the parting plane, i.e. the two axes other than the pull.
    across = sorted((v for a, v in metrics.bbox_axes_mm.items() if a != metrics.pull_direction), reverse=True)
    process = {
        "wall_thickness_mm": wall,
        "footprint_mm": {"length": across[0], "width": across[1]},
        "cycle_time_s_estimate": capacity.plastic_cycle_estimate(wall) if part_type == "plastic" else None,
    }

    return {
        "file_name": file.filename,
        "part_type_label": PART_TYPES[part_type],
        "metrics": metrics.to_dict(),
        "sheet_metal": sheet,
        "process": process,
        # Flat arrays are what three.js BufferGeometry expects.
        "mesh": {
            "positions": [c for v in vertices for c in v],
            "indices": [i for t in triangles for i in t],
        },
    }


@app.get("/api/gross-weight/defaults")
def gross_weight_defaults():
    """Per part type: the master-data defaults of the inputs you can type over, and the list of those inputs."""
    return {pt: gross_weight.defaults(pt) for pt in PART_TYPES}


@app.get("/api/rm/meta")
def rm_meta():
    """Choices for the RM section of the Estimate page and the part panel (all from master data)."""
    return {"default_country": gross_weight.default_country(),
            "countries": [{"code": c["code"], "name": c["name"], "currency": c["currency"]}
                          for c in costing_setup.tables()["countries"]],
            "inputs": {pt: gross_weight.inputs(pt) for pt in PART_TYPES},
            "materials": [{k: m[k] for k in ("part_type", "material", "density_g_cm3")} for m in master_data.tables()["Materials"]],
            "month": rates.current_month()}


@app.post("/api/gross-weight")
def gross_weight_calc(inp: gross_weight.GrossWeightInput):
    try:
        return gross_weight.calculate(inp)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/capacity/defaults")
def capacity_defaults():
    return {"by_part_type": {pt: capacity.defaults(pt) for pt in PART_TYPES}, "terms": capacity.TERMS}


@app.post("/api/capacity")
def capacity_calc(inp: capacity.CapacityInput):
    try:
        return capacity.calculate(inp)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/master-data")
def master_data_get():
    return master_data.tables()


@app.put("/api/master-data")
def master_data_put(data: dict):
    master_data.write(data)
    register.master_data_edited()
    return master_data.tables()


@app.get("/api/master-data/download")
def master_data_download():
    return Response(
        master_data.path().read_bytes(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="master_data.xlsx"'},
    )


@app.post("/api/master-data/upload")
async def master_data_upload(file: UploadFile = File(...)):
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(400, "Please upload an Excel .xlsx file.")
    notes = master_data.replace_from_upload(await file.read())
    register.master_data_edited()
    return master_data.tables() | ({"_notes": notes} if notes else {})


@app.get("/api/master-codes/{dataset}")
def master_codes(dataset: str, country: str = "IN", month: str = ""):
    """Unique code of every row of a master-data set, and the live Price master price of priced rows (stage 53)."""
    from . import item_codes
    try:
        return item_codes.for_dataset(dataset, country, month or None)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None


@app.get("/api/mould-db/schema")
def mould_db_schema():
    return mould_db.schema()


@app.get("/api/mould-db")
def mould_db_get():
    return mould_db.tables()


@app.put("/api/mould-db")
def mould_db_put(data: dict):
    mould_db.write(data)
    register.master_data_edited()
    return mould_db.tables()


@app.get("/api/mould-db/download")
def mould_db_download():
    return Response(
        mould_db.to_excel(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="mould_db.xlsx"'},
    )


@app.post("/api/mould-db/upload")
async def mould_db_upload(file: UploadFile = File(...)):
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(400, "Please upload an Excel .xlsx file.")
    mould_db.from_excel(await file.read())
    register.master_data_edited()
    return mould_db.tables()


@app.post("/api/mould/estimate")
def mould_estimate(inp: mould.MouldInput):
    """Mould size only (layout, inserts, base). The priced BOM is POST /api/tool-cost."""
    try:
        return mould.size(inp)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/examples")
def examples_checklist(as_of: Optional[str] = None):
    """Every value still marked EXAMPLE: library rates by category and country, master-data rows by table."""
    return example_values.checklist(as_of)


@app.get("/api/examples/export.xlsx")
def examples_excel(as_of: Optional[str] = None):
    return _xlsx(example_values.to_excel(as_of), "replace_example_values.xlsx")


class ReplaceRateIn(BaseModel):
    rate_id: int
    value: Optional[float] = None   # None = keep the value, just confirm it is real
    source: str = ""
    comment: str = ""


@app.post("/api/examples/rate")
def examples_replace_rate(inp: ReplaceRateIn):
    return example_values.replace_rate(inp.rate_id, inp.value, inp.source, inp.comment)


class ReplaceRowIn(BaseModel):
    set: str
    table: str
    key: dict
    value: Optional[float] = None   # None = keep the row, just clear its Example flag


@app.post("/api/examples/row")
def examples_replace_row(inp: ReplaceRowIn):
    return example_values.replace_row(inp.set, inp.table, inp.key, inp.value)


@app.get("/api/tool-cost/meta")
def tool_cost_meta():
    return {"default_country": tool_cost.default_country(), "part_types": list(tool_cost.PART_TYPES),
            "later": tool_cost.LATER, "month": rates.current_month(),
            "countries": [{"code": c["code"], "name": c["name"], "currency": c["currency"]}
                          for c in costing_setup.tables()["countries"]]}


@app.post("/api/tool-cost")
def tool_cost_calc(inp: tool_cost.ToolInput):
    """Traced tool cost of a mould / die (Estimate page): BOM, processes with MHR + labour, trial, overhead, profit, ..."""
    return tool_cost.run(inp)


@app.post("/api/tool-cost/export.xlsx")
def tool_cost_excel(inp: tool_cost.ToolInput):
    return _xlsx(register.tool_cost_excel(tool_cost.run(inp)), "tool_cost.xlsx")


@app.post("/api/tool-cost/export.pdf")
def tool_cost_pdf(inp: tool_cost.ToolInput):
    from .pdf_report import tool_cost_pdf as pdf
    return Response(pdf(tool_cost.run(inp)), media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="tool_cost.pdf"'})


# ---------- costing setup: countries, machines, labour grades, formulas ----------

@app.get("/api/costing-setup/schema")
def costing_setup_schema():
    return costing_setup.schema()


@app.get("/api/costing-setup")
def costing_setup_get():
    return costing_setup.tables()


@app.put("/api/costing-setup")
def costing_setup_put(data: dict):
    costing_setup.write(data)
    register.master_data_edited()
    return costing_setup.tables()


@app.get("/api/costing-setup/download")
def costing_setup_download():
    return _xlsx(costing_setup.to_excel(), "costing_setup.xlsx")


@app.post("/api/costing-setup/upload")
async def costing_setup_upload(file: UploadFile = File(...)):
    _require_xlsx(file)
    costing_setup.from_excel(await file.read())
    register.master_data_edited()
    return costing_setup.tables()


# ---------- rate library ----------

class RateIn(BaseModel):
    category: str
    item: str
    country: str = ""
    value: float
    unit: str = ""
    currency: str = ""
    month: Optional[str] = None
    source: str = ""
    source_url: str = ""
    fetched_date: str = ""
    comment: str = ""
    is_example: bool = False
    valid_to: str = ""                          # R6: last month the rate applies (anti-dumping duty end); blank = no end
    approve: bool = False


class StatusIn(BaseModel):
    ids: list[int]
    status: str
    comment: str = ""


@app.get("/api/rates")
def rates_current(as_of: Optional[str] = None, country: Optional[str] = None, category: Optional[str] = None):
    return {"as_of": as_of or rates.current_month(), "rows": rates.current(as_of, country, category)}


@app.get("/api/rates/grid")
def rates_grid(as_of: Optional[str] = None):
    """Material and process rates as an item × country grid (roadmap stage 3)."""
    return country_rates.grid(as_of)


class ProposeIn(BaseModel):
    month: Optional[str] = None


@app.post("/api/rates/propose-from-index")
def rates_propose(inp: ProposeIn):
    """Drafts for countries that have no rate yet: base-country value × country index ÷ forex."""
    country_rates.sync_base(inp.month)
    return country_rates.propose(inp.month)


@app.get("/api/rates/history")
def rates_history(category: str, item: str, country: str = ""):
    return rates.history(category, item, country)


@app.post("/api/rates")
def rates_create(inp: RateIn):
    data = inp.model_dump()
    approve = data.pop("approve")
    return rates.create(data, approve=approve)


@app.put("/api/rates/{rate_id}")
def rates_update(rate_id: int, inp: RateIn):
    data = inp.model_dump()
    approve = data.pop("approve")
    return rates.update(rate_id, data, approve=approve)


@app.post("/api/rates/status")
def rates_status(inp: StatusIn):
    return rates.set_status(inp.ids, inp.status, inp.comment)


@app.get("/api/rates/updates")
def rates_updates():
    """Log of the monthly rate update runs (roadmap stage 12)."""
    from . import rate_update
    return {"runs": rate_update.runs()}


@app.post("/api/rates/fetch-now")
def rates_fetch_now():
    """Fetch the free official sources now; everything arrives as Drafts on the Rate review page."""
    from . import rate_update
    return rate_update.run_update(user=register.user())


@app.get("/api/rates/review")
def rates_review():
    return rates.review()


@app.get("/api/settings")
def settings_get():
    return rates.settings()


@app.put("/api/settings")
def settings_put(data: dict):
    return rates.save_settings(data)


@app.get("/api/rates/download")
def rates_download():
    return _xlsx(rates.to_excel(), "rate_library.xlsx")


@app.post("/api/rates/upload")
async def rates_upload(file: UploadFile = File(...)):
    _require_xlsx(file)
    created = rates.import_excel(await file.read())
    return {"drafts_created": len(created)}


# ---------- price master (roadmap stage 29) ----------

class PriceIn(BaseModel):
    group: str
    item: str
    country: str
    month: str
    value: float
    approve: bool = False           # a draft for Rates → Rate review unless an approver ticks Save & approve
    comment: str = ""


@app.get("/api/price-master/meta")
def price_master_meta():
    return {"groups": {k: v["title"] for k, v in price_master.GROUPS.items()}, "month": rates.current_month(),
            "base": country_rates.base_country()["code"], "may_approve": auth.may("approve_rates"),
            "countries": [{"code": c["code"], "name": c["name"], "currency": c["currency"]}
                          for c in costing_setup.tables()["countries"]]}


@app.get("/api/price-master/grid")
def price_master_grid(group: str, country: str, end: Optional[str] = None, months: int = price_master.MONTHS):
    return price_master.grid(group, country, end, max(1, min(months, 120)))


@app.post("/api/price-master/price")
def price_master_price(inp: PriceIn):
    return price_master.set_price(inp.group, inp.item, inp.country, inp.month, inp.value, inp.approve, inp.comment)


@app.get("/api/price-master/export.xlsx")
def price_master_export(group: str, country: str, end: Optional[str] = None, months: int = price_master.MONTHS):
    return _xlsx(price_master.to_excel(group, country, end, max(1, min(months, 120))),
                 f"price_master_{group}_{country.upper()}.xlsx")


@app.post("/api/price-master/upload")
async def price_master_upload(group: str = Form(...), country: str = Form(...), approve: bool = Form(False),
                              file: UploadFile = File(...)):
    _require_xlsx(file)
    return price_master.import_excel(group, country, await file.read(), approve)


# ---------- machine hour rates and labour rates ----------

@app.get("/api/mhr")
def mhr_overview(country: str = "IN", as_of: Optional[str] = None):
    return rate_engine.overview(country.upper(), as_of)


@app.get("/api/mhr/{machine_id}")
def mhr_one(machine_id: str, country: str = "IN", as_of: Optional[str] = None):
    return rate_engine.mhr(machine_id, country.upper(), as_of)


@app.get("/api/labour-rate/{grade}")
def labour_one(grade: str, country: str = "IN", as_of: Optional[str] = None):
    return rate_engine.labour_rate(grade, country.upper(), as_of)


# ---------- part register: setup ----------

@app.get("/api/register-setup/schema")
def register_setup_schema():
    return register_setup.schema()


# ---------- drawing settings: logo, company, signatures (roadmap stage 27) ----------

DRAWING_KEYS = ("drawing_company", "drawing_projection", "drawing_drawn_by", "drawing_checked_by", "drawing_approved_by",
                "drawing_notes")


@app.get("/api/register-setup/drawing")
def drawing_settings_get():
    s = register_setup.settings()
    rows = {r["key"]: r for r in register_setup.tables()["register_settings"]}
    return {"settings": {k: s.get(k, "") for k in DRAWING_KEYS}, "labels": {k: (rows.get(k) or {}).get("description", k) for k in DRAWING_KEYS},
            "logo": s.get("drawing_logo") or "default"}


@app.put("/api/register-setup/drawing")
def drawing_settings_put(data: dict):
    t = register_setup.tables()
    have = {r["key"]: r for r in t["register_settings"]}
    for k in DRAWING_KEYS:
        if k in data:
            v = str(data[k]).strip() or "-"
            if k in have:
                have[k]["value"] = v
            else:
                t["register_settings"].append({"key": k, "value": v, "description": f"Drawings: {k}"})
    try:
        register_setup.write(t)
    except register_setup.RegisterSetupError as exc:
        raise HTTPException(400, str(exc)) from None
    return drawing_settings_get()


@app.post("/api/register-setup/drawing/logo")
async def drawing_logo_upload(file: UploadFile = File(...)):
    from . import drawing_style
    try:
        drawing_style.save_logo(await file.read())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return drawing_settings_get()


@app.delete("/api/register-setup/drawing/logo")
def drawing_logo_reset():
    from . import drawing_style
    drawing_style.reset_logo()
    return drawing_settings_get()


@app.get("/api/drawing-logo.png")
def drawing_logo():
    from . import drawing_style
    return Response(drawing_style.logo_path().read_bytes(), media_type="image/png", headers={"Cache-Control": "no-store"})


@app.get("/api/register-setup")
def register_setup_get():
    return register_setup.tables()


@app.put("/api/register-setup")
def register_setup_put(data: dict):
    register_setup.write(data)
    register.master_data_edited()
    return register_setup.tables()


@app.get("/api/register-setup/download")
def register_setup_download():
    return _xlsx(register_setup.to_excel(), "part_register_setup.xlsx")


@app.post("/api/register-setup/upload")
async def register_setup_upload(file: UploadFile = File(...)):
    _require_xlsx(file)
    register_setup.from_excel(await file.read())
    register.master_data_edited()
    return register_setup.tables()


def _material_tree() -> list[dict]:
    from . import item_codes
    rows = master_data.tables()["Materials"]
    codes = item_codes.codes({"Materials": rows})["Materials"]          # one material = one code
    tree: dict[str, list] = {}
    seen = set()
    for m, code in zip(rows, codes):
        if m["material"] in seen:
            continue
        seen.add(m["material"])
        tree.setdefault(m["material_type"] or m["material"], []).append({"material": m["material"], "code": code,
                                                                          "part_type": m["part_type"]})
    return [{"main": k, "subs": v} for k, v in sorted(tree.items(), key=lambda kv: kv[0].lower())]


@app.get("/api/register-meta")
def register_meta():
    """Choices for the register pages, all from master data."""
    from . import part_stage
    return {
        "processes": list(register_setup.processes().values()),
        "statuses": register_setup.statuses(),
        "stages": part_stage.stages(),                  # Status of the parts list: how far the part is in the process flow
        "sourcing": list(register_setup.sourcing().values()),
        "materials": [m["material"] for m in master_data.tables()["Materials"]],
        # main material (Materials → material type) → sub materials (grades), with their codes (stage 53)
        "material_tree": _material_tree(),
        "insert_materials": list(register_setup.insert_materials().values()),
        "insert_shapes": list(register_setup.insert_shapes().values()),
        "insert_default_sourcing": register_setup.settings()["insert_default_sourcing"],
        "part_code_pattern": register_setup.settings()["part_code_pattern"],
    }


class SuggestIn(BaseModel):
    metrics: Optional[dict] = None
    material: str = ""
    insert_count: float = 0


@app.post("/api/suggest-process")
def suggest_process(inp: SuggestIn):
    """Process suggestion with its reason: material first, then geometry rules, then inserts."""
    return register.suggest_process(inp.metrics, inp.material, inp.insert_count)


# ---------- part register: projects & variants ----------

@app.get("/api/projects")
def projects_list():
    return register.list_projects()


@app.post("/api/projects")
def projects_create(data: dict):
    return register.create_project(data)


@app.get("/api/projects/{project_id}")
def projects_get(project_id: int):
    return register.get_project(project_id)


@app.put("/api/projects/{project_id}")
def projects_update(project_id: int, data: dict):
    return register.update_project(project_id, data)


@app.delete("/api/projects/{project_id}")
def projects_delete(project_id: int, confirm: str = ""):
    """Delete a project and its parts; `confirm` must be the project code. A backup ZIP is made first."""
    return register.delete_project(project_id, confirm)


@app.get("/api/projects/{project_id}/access")
def project_access_get(project_id: int):
    """R6-4a: is the project limited, who is picked (View / Edit), may I change it."""
    from . import project_access
    try:
        return project_access.get(project_id)
    except project_access.AccessError as exc:
        raise HTTPException(404, str(exc)) from None


@app.put("/api/projects/{project_id}/access")
def project_access_put(project_id: int, data: dict):
    """R6-4a: {limited, members: [{user_id, level: view|edit}]}; only the admin or the project's owner."""
    from . import project_access
    try:
        return project_access.save(project_id, data)
    except project_access.AccessError as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/api/projects/{project_id}/variants")
def variants_create(project_id: int, data: dict):
    return register.create_variant(project_id, data)


@app.put("/api/variants/{variant_id}")
def variants_update(variant_id: int, data: dict):
    return register.update_variant(variant_id, data)


@app.get("/api/variants/{variant_id}/bom")
def variants_bom(variant_id: int):
    return register.variant_bom(variant_id)


@app.get("/api/projects/{project_id}/dashboard")
def projects_dashboard(project_id: int):
    return register.dashboard(project_id)


@app.get("/api/projects/{project_id}/dashboard.pdf")
def projects_dashboard_pdf(project_id: int):
    code = register.get_project(project_id)["code"]
    return Response(register.export_dashboard_pdf(project_id), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{code}_project_summary.pdf"'})


@app.get("/api/projects/{project_id}/leader")
def projects_leader(project_id: int):
    """Project leader view: BOM cost vs target, CAPEX, CAPEX plan, open corrections (roadmap stage 13)."""
    from . import leader
    return leader.view(project_id)


@app.get("/api/projects/{project_id}/leader.xlsx")
def projects_leader_xlsx(project_id: int):
    from . import leader
    return _xlsx(leader.to_excel(project_id), f"{register.get_project(project_id)['code']}_project_leader.xlsx")


@app.get("/api/projects/{project_id}/leader.pdf")
def projects_leader_pdf(project_id: int):
    from . import leader
    return Response(leader.to_pdf(project_id), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{register.get_project(project_id)["code"]}_project_leader.pdf"'})


@app.post("/api/projects/{project_id}/piece-cost/recalculate")
def projects_piece_recalculate(project_id: int):
    from . import leader
    return leader.recalculate_pieces(project_id)


@app.get("/api/projects/{project_id}/cost-changes")
def projects_cost_changes(project_id: int, since: Optional[str] = None):
    """Cost change report: every part's cost now vs the cost valid on `since` (YYYY-MM-DD), line by line (roadmap stage 55)."""
    from . import cost_changes
    try:
        return cost_changes.report(project_id, since)
    except cost_changes.ChangeError as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/projects/{project_id}/cost-changes.xlsx")
def projects_cost_changes_xlsx(project_id: int, since: Optional[str] = None):
    """The cost change report as Excel: Summary, Parts, Cost lines (stage 56)."""
    from . import cost_changes
    try:
        return _xlsx(cost_changes.to_excel(project_id, since), f"{register.get_project(project_id)['code']}_cost_changes.xlsx")
    except cost_changes.ChangeError as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/projects/{project_id}/cost-changes.pdf")
def projects_cost_changes_pdf(project_id: int, since: Optional[str] = None):
    """The cost change report as PDF for management (stage 56)."""
    from . import cost_changes
    try:
        content = cost_changes.to_pdf(project_id, since)
    except cost_changes.ChangeError as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(content, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{register.get_project(project_id)["code"]}_cost_changes.pdf"'})


@app.post("/api/projects/{project_id}/capex/build")
def projects_capex_build(project_id: int):
    from . import leader
    return leader.build_plan(project_id)


@app.post("/api/projects/{project_id}/capex")
def projects_capex_add(project_id: int, data: dict):
    from . import leader
    return leader.add_item(project_id, data)


@app.put("/api/capex/{item_id}")
def capex_update(item_id: int, data: dict):
    from . import leader
    return leader.update_item(item_id, data)


@app.delete("/api/capex/{item_id}")
def capex_delete(item_id: int):
    from . import leader
    return leader.delete_item(item_id)


# ---------- harness and PCB BOM extraction (roadmap stage 14) ----------

def _bom(fn, *a):
    from . import bom_extract
    try:
        return fn(*a)
    except bom_extract.ExtractError as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/bom-extracts")
def bom_extracts(project_id: Optional[int] = None):
    from . import bom_extract
    return scope.filter_rows(bom_extract.list_all(project_id))


@app.post("/api/bom-extracts")
async def bom_extract_create(file: UploadFile = File(...), cpl: Optional[UploadFile] = File(None), name: str = Form(""),
                             project_id: Optional[int] = Form(None), layers: str = Form(""), width_mm: str = Form(""),
                             height_mm: str = Form(""), thickness_mm: str = Form("")):
    from . import bom_extract
    if project_id:
        scope.check_project_edit(project_id)                  # R6-4a
    typed = {k: bom_extract._num(v) for k, v in (("layers", layers), ("width_mm", width_mm), ("height_mm", height_mm), ("thickness_mm", thickness_mm)) if v}
    cpl_part = (await cpl.read(), cpl.filename) if cpl and cpl.filename else None
    content = await file.read()
    return _bom(bom_extract.create, content, file.filename or "upload", name, project_id, typed, cpl_part)


@app.get("/api/bom-extract-tools")
def bom_extract_tools():
    """Which optional external tools are installed (Tesseract for scans, a DWG converter) and how to install the rest."""
    from . import external
    return external.tools_status()


@app.get("/api/bom-extracts/{eid}")
def bom_extract_get(eid: int):
    from . import bom_extract
    return _bom(bom_extract.get, eid)


@app.post("/api/bom-extracts/{eid}/lines")
def bom_extract_line_add(eid: int, data: dict):
    from . import bom_extract
    return _bom(bom_extract.save_line, eid, None, data)


@app.put("/api/bom-extracts/{eid}/lines/{line_id}")
def bom_extract_line_edit(eid: int, line_id: int, data: dict):
    from . import bom_extract
    return _bom(bom_extract.save_line, eid, line_id, data)


@app.delete("/api/bom-extracts/{eid}/lines/{line_id}")
def bom_extract_line_delete(eid: int, line_id: int):
    from . import bom_extract
    return _bom(bom_extract.delete_line, eid, line_id)


@app.post("/api/bom-extracts/{eid}/status")
def bom_extract_status(eid: int, data: dict):
    from . import bom_extract
    return _bom(bom_extract.set_status, eid, data.get("status", ""))


@app.delete("/api/bom-extracts/{eid}")
def bom_extract_delete(eid: int):
    from . import bom_extract
    return _bom(bom_extract.delete, eid)


@app.get("/api/bom-extracts/{eid}/export.xlsx")
def bom_extract_xlsx(eid: int):
    from . import bom_extract
    return _xlsx(_bom(bom_extract.to_excel, eid), f"bom_extract_{eid}.xlsx")


def _electro(eid: int, country: Optional[str], month: Optional[str]) -> dict:
    from . import electro_cost
    try:
        return electro_cost.run(eid, country, month)
    except (electro_cost.ElectroError, bom_extract_mod.ExtractError, rates.RateError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/bom-extracts/{eid}/cost")
def bom_extract_cost(eid: int, country: Optional[str] = None, month: Optional[str] = None):
    """Cost per harness / per board from a BOM extract (roadmap stage 15)."""
    return _electro(eid, country, month)


@app.get("/api/bom-extracts/{eid}/cost.xlsx")
def bom_extract_cost_xlsx(eid: int, country: Optional[str] = None, month: Optional[str] = None):
    from . import electro_cost
    return _xlsx(electro_cost.to_excel(_electro(eid, country, month)), f"electro_cost_{eid}.xlsx")


@app.get("/api/bom-extracts/{eid}/cost.pdf")
def bom_extract_cost_pdf(eid: int, country: Optional[str] = None, month: Optional[str] = None):
    from . import electro_cost
    return Response(electro_cost.to_pdf(_electro(eid, country, month)), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="electro_cost_{eid}.pdf"'})


@app.get("/bom-extract")
def bom_extract_page():
    return FileResponse(FRONTEND_DIR / "bom.html")


# ---------- heat-exchanger fin dies (roadmap stage 57) ----------

def _fin(fn, *a):
    from . import fin_die
    try:
        return fn(*a)
    except (fin_die.FinDieError, rates.RateError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/fin-dies")
def fin_dies_list(project_id: Optional[int] = None):
    from . import fin_die
    return scope.filter_rows(fin_die.list_all(project_id))


@app.get("/api/fin-dies/options")
def fin_dies_options():
    from . import fin_die
    return _fin(fin_die.options)


@app.post("/api/fin-dies/calculate")
def fin_dies_calculate(data: dict):
    """Live fin die and fin part cost of a spec (nothing saved)."""
    from . import fin_die
    return _fin(fin_die.run, data.get("spec") or data)


@app.post("/api/fin-dies")
def fin_die_create(data: dict):
    from . import fin_die
    if data.get("project_id"):
        scope.check_project_edit(int(data["project_id"]))     # R6-4a
    return _fin(fin_die.save, data, None, auth.username() or "")


@app.get("/api/fin-dies/{fid}")
def fin_die_get(fid: int):
    from . import fin_die
    return _fin(fin_die.get, fid)


@app.put("/api/fin-dies/{fid}")
def fin_die_update(fid: int, data: dict):
    from . import fin_die
    return _fin(fin_die.save, data, fid)


@app.delete("/api/fin-dies/{fid}")
def fin_die_delete(fid: int):
    from . import fin_die
    _fin(fin_die.delete, fid)
    return {"deleted": fid}


@app.get("/api/fin-dies/{fid}/cost")
def fin_die_cost(fid: int):
    from . import fin_die
    return _fin(fin_die.calculate, fid)


def _fin_file(fid: int, kind: str):
    from . import fin_die
    rec = _fin(fin_die.get, fid)
    res = _fin(fin_die.run, rec["spec"])
    safe = "".join(ch if (ch.isascii() and ch.isalnum()) or ch in "-_" else "_" for ch in rec["name"]).strip("_")[:60] or f"fin_die_{fid}"
    if kind == "xlsx":
        return _xlsx(fin_die.to_excel(res, rec["name"]), f"{safe}_fin_cost.xlsx")
    return Response(fin_die.to_pdf(res, rec["name"]), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{safe}_fin_cost.pdf"'})


@app.get("/api/fin-dies/{fid}/export.xlsx")
def fin_die_xlsx(fid: int):
    return _fin_file(fid, "xlsx")


@app.get("/api/fin-dies/{fid}/export.pdf")
def fin_die_pdf(fid: int):
    return _fin_file(fid, "pdf")


# ---------- fin die design from the part file (roadmap stage 58) ----------

@app.post("/api/fin-dies/read-part")
async def fin_die_read_part(file: UploadFile = File(...), spec: str = Form("")):
    """Read the fin from a STEP / DXF / PDF part file; returns what was read, the spec filled from it and the die size proposal."""
    import json as _json
    from . import fin_design
    content = await file.read()
    try:
        read = fin_design.read_part(content, file.filename or "part")
    except fin_design.ReadError as exc:
        raise HTTPException(400, str(exc)) from None
    with projects_db.engine().begin() as conn:
        row = file_store.put(content, file.filename or "part", "fin_part", conn)
    base = _json.loads(spec) if spec else None
    filled = fin_design.to_spec(read, base)
    proposal = _fin(fin_design.propose, filled)
    filled |= {"die_rows": proposal["die_rows"], "progressions": proposal["progressions"], "foil_width_mm": proposal["foil_width_mm"]}
    return {"file": {"file_id": row["id"], "name": file.filename}, "read": read, "spec": filled, "proposal": proposal}


@app.post("/api/fin-dies/propose")
def fin_die_propose(data: dict):
    from . import fin_design
    return _fin(fin_design.propose, data.get("spec") or data)


_FIN_DESIGNS: dict = {}


def _fin_design(fid: int):
    import json as _json
    from . import fin_die, fin_die_draw
    rec = _fin(fin_die.get, fid)
    key = (fid, rec["name"], _json.dumps(rec["spec"], sort_keys=True, default=str))
    if key not in _FIN_DESIGNS:
        if len(_FIN_DESIGNS) > 8:
            _FIN_DESIGNS.pop(next(iter(_FIN_DESIGNS)))
        _FIN_DESIGNS[key] = _fin(fin_die_draw.build, rec["spec"], fid, rec["name"])
    return _FIN_DESIGNS[key]


@app.get("/api/fin-dies/{fid}/design")
def fin_die_design(fid: int):
    from . import fin_die_draw
    return fin_die_draw.summary(_fin_design(fid))


FIN_FILES = {  # kind: (function, media type, file name end)
    "strip.pdf": ("strip_pdf", "application/pdf", "strip_layout.pdf"), "strip.dxf": ("strip_dxf", "application/dxf", "strip_layout.dxf"),
    "fin.pdf": ("fin_pdf", "application/pdf", "fin_drawing.pdf"), "fin.dxf": ("fin_dxf", "application/dxf", "fin.dxf"),
    "fin.step": ("fin_step", "application/step", "fin.step"), "drawings.pdf": ("drawings_pdf", "application/pdf", "drawings.pdf"),
    "drawings-dxf.zip": ("dxf_zip", "application/zip", "drawings_dxf.zip"), "die.step": ("step_bytes", "application/step", "die.step"),
    "die.stl": ("stl_bytes", "model/stl", "die.stl"), "viewer.html": ("viewer_html", "text/html", "3D_viewer.html"),
    "bom.xlsx": ("bom_xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "BOM.xlsx"),
    "po-pack.pdf": ("po_pack_pdf", "application/pdf", "PO_pack.pdf"), "all.zip": ("all_zip", "application/zip", "fin_die_design.zip"),
}


@app.get("/api/fin-dies/{fid}/design/{kind}")
def fin_die_design_file(fid: int, kind: str):
    from . import fin_design, fin_die_draw
    if kind not in FIN_FILES:
        raise HTTPException(404, f"No design file '{kind}'.")
    fn, media, end = FIN_FILES[kind]
    des = _fin_design(fid)
    makers = {"strip_pdf": lambda d: fin_die_draw.drawings_pdf(d, "strip"), "fin_pdf": lambda d: fin_die_draw.drawings_pdf(d, "fin"),
              "fin_dxf": lambda d: fin_design.fin_dxf(d["spec"]), "fin_step": lambda d: fin_design.fin_step(d["spec"])}
    if kind in ("po-pack.pdf", "all.zip"):                   # stage 59: with the latest FEA of this fin spec
        from . import fin_fea
        fea = fin_fea.latest(fid)
        makers["po_pack_pdf"] = lambda d: fin_die_draw.po_pack_pdf(d, fea)
        makers["all_zip"] = lambda d: fin_die_draw.all_zip(d, fea, fin_fea.pictures(fid))
    body = (makers.get(fn) or getattr(fin_die_draw, fn))(des)
    if isinstance(body, str):
        body = body.encode()
    safe = fin_die_draw._safe(des["name"]) or des["prefix"]
    disp = "inline" if kind == "viewer.html" else "attachment"
    return Response(body, media_type=media, headers={"Content-Disposition": f'{disp}; filename="{safe}_{end}"'})


# ---------- FEA of the fin die (roadmap stage 59) ----------

def _fin_fea(fn, *a):
    from . import fin_fea
    try:
        return fn(*a)
    except (fin_fea.FinFeaError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/fin-dies/{fid}/fea")
def fin_die_fea(fid: int):
    """Latest FEA of the fin die's current spec, and the punch buckling check (always shown, by formula)."""
    from . import fin_fea
    out = _fin_fea(fin_fea.latest, fid)
    try:
        out["punches_now"] = fin_fea.punch_checks(_fin_design(fid))
    except fin_fea.FinFeaError as exc:
        out["punches_now"], out["punch_error"] = [], str(exc)
    return out


@app.post("/api/fin-dies/{fid}/fea")
def fin_die_fea_run(fid: int):
    """Start the fin die FEA (Gmsh + CalculiX) in the background; GET .../fea-jobs/{job_id} for the progress."""
    from . import fea, fin_die, fin_fea, sim_jobs
    _fin(fin_die.get, fid)
    av = fea.available()
    if not av["available"]:
        raise HTTPException(400, av["message"])

    def work(progress):
        return fin_fea.run(fid, progress)["runs"][-1]
    return sim_jobs.start(-fid, "fin_fea", work, auth.username() or "")


@app.get("/api/fin-dies/{fid}/fea-jobs/{job_id}")
def fin_die_fea_job(fid: int, job_id: str):
    from . import sim_jobs
    job = sim_jobs.get(job_id, -fid)
    if not job:
        raise HTTPException(404, "No such FEA job.")
    return job


@app.get("/api/fin-dies/{fid}/fea/{run_id}.png")
def fin_die_fea_png(fid: int, run_id: int):
    from . import fin_fea
    return Response(_fin_fea(fin_fea.picture, fid, run_id), media_type="image/png")


# ---------- fin parts in the part register (roadmap stage 60) ----------

def _finp(fn, *a):
    from . import fin_design, fin_die, fin_fea, fin_part
    try:
        return fn(*a)
    except (fin_part.FinPartError, fin_die.FinDieError, fin_design.ReadError, fin_fea.FinFeaError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/fin")
def part_fin(part_id: int):
    """Fin part: the confirmed fin spec (read from the STEP, proposal, typed), or why there is none."""
    from . import fin_part
    return _finp(fin_part.summary, part_id)


@app.put("/api/parts/{part_id}/fin")
def part_fin_save(part_id: int, data: dict):
    from . import fin_part
    out = _finp(fin_part.save_inputs, part_id, data)
    _FIN_PART_DESIGNS.clear()
    return out


@app.post("/api/parts/{part_id}/fin/drawing")
async def part_fin_drawing(part_id: int, file: UploadFile = File(...)):
    """A fin DXF / PDF drawing when there is no STEP: what is read is kept on the part for you to confirm."""
    from . import fin_part
    content = await file.read()
    _FIN_PART_DESIGNS.clear()
    return _finp(fin_part.read_drawing, part_id, content, file.filename or "fin")


_FIN_PART_DESIGNS: dict = {}


def _fin_part_design(part_id: int):
    import json as _json
    from . import fin_part
    f = _finp(fin_part.spec_for, part_id)
    key = (part_id, f["part"]["part_code"], f["part"]["name"], _json.dumps(f["spec"], sort_keys=True, default=str),
           _json.dumps(fin_part.edits(f["part"]), sort_keys=True, default=str))     # the part's own tool BOM changes
    if key not in _FIN_PART_DESIGNS:
        if len(_FIN_PART_DESIGNS) > 8:
            _FIN_PART_DESIGNS.pop(next(iter(_FIN_PART_DESIGNS)))
        _FIN_PART_DESIGNS[key] = _finp(fin_part.design, part_id)
    return _FIN_PART_DESIGNS[key]


@app.get("/api/parts/{part_id}/fin-design")
def part_fin_design(part_id: int):
    from . import fin_die_draw
    return fin_die_draw.summary(_fin_part_design(part_id))


@app.get("/api/parts/{part_id}/fin-design/{kind}")
def part_fin_design_file(part_id: int, kind: str):
    """The fin die design files of a fin part (saved with revisions like every part file, stage 47)."""
    from . import fin_design, fin_die_draw, fin_fea
    if kind not in FIN_FILES:
        raise HTTPException(404, f"No design file '{kind}'.")
    fn, media, end = FIN_FILES[kind]
    des = _fin_part_design(part_id)
    makers = {"strip_pdf": lambda d: fin_die_draw.drawings_pdf(d, "strip"), "fin_pdf": lambda d: fin_die_draw.drawings_pdf(d, "fin"),
              "fin_dxf": lambda d: fin_design.fin_dxf(d["spec"]), "fin_step": lambda d: fin_design.fin_step(d["spec"])}
    if kind in ("po-pack.pdf", "all.zip"):
        fea = fin_fea.latest_part(part_id, des["spec"])
        makers["po_pack_pdf"] = lambda d: fin_die_draw.po_pack_pdf(d, fea)
        makers["all_zip"] = lambda d: fin_die_draw.all_zip(d, fea, fin_fea.pictures_part(part_id, d["spec"]))
    body = _finp(makers.get(fn) or getattr(fin_die_draw, fn), des)
    if isinstance(body, str):
        body = body.encode()
    safe = fin_die_draw._safe(des["prefix"])
    disp = "inline" if kind == "viewer.html" else "attachment"
    return Response(body, media_type=media, headers={"Content-Disposition": f'{disp}; filename="{safe}_{end}"'})


@app.get("/api/parts/{part_id}/fin-fea")
def part_fin_fea(part_id: int):
    from . import fin_fea
    des = _fin_part_design(part_id)
    out = _finp(fin_fea.latest_part, part_id, des["spec"])
    try:
        out["punches_now"] = fin_fea.punch_checks(des)
    except fin_fea.FinFeaError as exc:
        out["punches_now"], out["punch_error"] = [], str(exc)
    return out


@app.post("/api/parts/{part_id}/fin-fea")
def part_fin_fea_run(part_id: int):
    from . import fea, fin_fea, sim_jobs
    _fin_part_design(part_id)
    av = fea.available()
    if not av["available"]:
        raise HTTPException(400, av["message"])
    return sim_jobs.start(part_id, "fin_fea", lambda progress: fin_fea.run_part(part_id, progress)["runs"][-1], register.user())


@app.get("/api/parts/{part_id}/fin-fea/{run_id}.png")
def part_fin_fea_png(part_id: int, run_id: int):
    from . import fin_fea
    return Response(_finp(fin_fea.picture_part, part_id, run_id), media_type="image/png")


# ---------- fin simulation (roadmap stage 61) ----------

@app.get("/api/parts/{part_id}/fin-sim")
def part_fin_sim(part_id: int):
    """Collar forming and press checks now, and the saved fin simulation runs (PDF report + strip video)."""
    from . import fin_sim
    try:
        return fin_sim.live(part_id)
    except fin_sim.FinSimError as exc:
        raise HTTPException(400, str(exc)) from None
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/api/parts/{part_id}/fin-sim")
def part_fin_sim_run(part_id: int):
    """Run the fin simulation in the background (checks, collar forming FEA, strip pictures and video, report); saved as a run."""
    from . import fin_sim, sim_jobs
    _fin_part_design(part_id)
    return sim_jobs.start(part_id, "fin_sim", lambda progress: fin_sim.run_part(part_id, progress), register.user())


@app.get("/fin-dies")
def fin_dies_page():
    """Stage 60: fin dies are fin parts in Parts now (the saved ones were moved to the project 'Fin dies (moved ...)')."""
    return RedirectResponse("/parts")


# ---------- part register: parts ----------

def _filters(q, project_id, process, status, sourcing, rev, file_missing, target_min, target_max,
             rm_min=None, rm_max=None, rm_missing=None, tool_min=None, tool_max=None, tool_missing=None):
    flag = lambda v: None if v in (None, "") else v.lower() in ("1", "true", "yes")
    return dict(q=q, project_id=project_id, process=process, status=status, sourcing=sourcing, rev=rev,
                file_missing=flag(file_missing), target_min=target_min, target_max=target_max,
                rm_min=rm_min, rm_max=rm_max, rm_missing=flag(rm_missing), tool_min=tool_min, tool_max=tool_max,
                tool_missing=flag(tool_missing))


@app.get("/api/parts")
def parts_search(q: str = "", project_id: Optional[int] = None, process: str = "", status: str = "", sourcing: str = "",
                 rev: str = "", file_missing: Optional[str] = None, target_min: Optional[float] = None,
                 target_max: Optional[float] = None, rm_min: Optional[float] = None, rm_max: Optional[float] = None,
                 rm_missing: Optional[str] = None, tool_min: Optional[float] = None, tool_max: Optional[float] = None,
                 tool_missing: Optional[str] = None, sort: str = "part_code", limit: int = 50, offset: int = 0, stage: str = ""):
    out = register.search(**_filters(q, project_id, process, status, sourcing, rev, file_missing, target_min, target_max,
                                     rm_min, rm_max, rm_missing, tool_min, tool_max, tool_missing),
                          sort=sort, limit=limit, offset=offset, stage=stage)
    todo = set(cost_later.to_do())
    for r in out["rows"]:
        r["costing"] = r["id"] in todo
    return out


@app.get("/api/parts/export.xlsx")
def parts_export(q: str = "", project_id: Optional[int] = None, process: str = "", status: str = "", sourcing: str = "",
                 rev: str = "", file_missing: Optional[str] = None, target_min: Optional[float] = None,
                 target_max: Optional[float] = None, rm_min: Optional[float] = None, rm_max: Optional[float] = None,
                 rm_missing: Optional[str] = None, tool_min: Optional[float] = None, tool_max: Optional[float] = None,
                 tool_missing: Optional[str] = None, stage: str = ""):
    return _xlsx(register.export_parts_excel(**_filters(q, project_id, process, status, sourcing, rev, file_missing,
                                                         target_min, target_max, rm_min, rm_max, rm_missing,
                                                         tool_min, tool_max, tool_missing), stage=stage),
                 "part_register.xlsx")


@app.get("/api/parts/{part_id}")
def parts_get(part_id: int, brief: bool = False):
    """brief: what is stored (name, picture, revision) without working out any cost, so a page can show the part at once."""
    if brief:
        return register.part_detail(part_id, with_rm=False)
    cost_later.ready(part_id)                    # just imported: its costs are being worked out, not twice
    return register.part_detail(part_id)


@app.get("/api/costs-to-do")
def costs_to_do():
    """Imported parts whose costs are still being worked out."""
    return {"ids": cost_later.to_do()}


@app.post("/api/parts/delete-many")
def parts_delete_many(data: dict):
    """Several parts at once: only an admin, who types their own password instead of each part code. No backup is made (owner's rule)."""
    auth.confirm_admin(str(data.get("password") or ""))
    return register.delete_parts(data.get("part_ids") or [])


@app.delete("/api/parts/{part_id}")
def parts_delete(part_id: int, confirm: str = ""):
    """Delete a part from the register; `confirm` must be the part code. A backup ZIP is made first, but not when an
    admin deletes (owner's rule, 27 Dec 2026)."""
    return register.delete_part(part_id, confirm, backup=not (auth.server_mode() and auth.has_role("admin")))


@app.post("/api/parts/{part_id}/remove-from-bom")
def parts_remove_from_bom(part_id: int):
    return register.remove_from_bom(part_id)


@app.put("/api/parts/{part_id}")
def parts_update(part_id: int, data: dict):
    return register.update_part(part_id, data)


@app.post("/api/parts/{part_id}/inserts")
def parts_link_insert(part_id: int, data: dict):
    return register.link_insert(part_id, data)


@app.delete("/api/parts/{part_id}/inserts/{link_id}")
def parts_unlink_insert(part_id: int, link_id: int):
    return register.unlink_insert(part_id, link_id)


@app.get("/api/parts/{part_id}/trace")
def parts_trace(part_id: int, revision_id: Optional[int] = None):
    return register.revision_trace(part_id, revision_id)


@app.get("/api/parts/{part_id}/rm-cost")
def parts_rm_versions(part_id: int):
    return register.rm_versions(part_id)


@app.post("/api/parts/{part_id}/rm-cost")
def parts_rm_calculate(part_id: int, data: dict):
    """Calculate (or recalculate with the latest approved rates). With `rm_inputs`, `country` or `costing_month`
    they are saved on the part first (this is what "Save to part" on the Estimate page sends)."""
    reason = str(data.get("reason") or "recalculated by you").strip()
    if any(k in data for k in ("rm_inputs", "country", "costing_month")):
        res = register.set_rm_inputs(part_id, data.get("rm_inputs"), data.get("country"), data.get("costing_month"), reason)
        return res
    return register.compute_rm(part_id, reason) | {"part": register.part_detail(part_id)}


@app.get("/api/parts/{part_id}/rm-cost/trace")
def parts_rm_trace(part_id: int, version: Optional[int] = None):
    return register.rm_trace(part_id, version)


@app.get("/api/parts/{part_id}/rm-cost/export.xlsx")
def parts_rm_excel(part_id: int, version: Optional[int] = None):
    return _xlsx(register.export_rm_excel(part_id, version), f"rm_cost_part_{part_id}.xlsx")


@app.get("/api/parts/{part_id}/rm-cost/export.pdf")
def parts_rm_pdf(part_id: int, version: Optional[int] = None):
    return Response(register.export_rm_pdf(part_id, version), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="rm_cost_part_{part_id}.pdf"'})


@app.post("/api/projects/{project_id}/rm-cost/recalculate")
def projects_rm_recalculate(project_id: int):
    return register.recalculate_project(project_id)


@app.get("/api/parts/{part_id}/concept")
def parts_concept(part_id: int):
    """Mould / die concept v1: opening direction, undercuts -> slides / lifters, proposals (roadmap stage 5)."""
    try:
        return register.mould_concept(part_id)
    except register.ToolNotApplicable as exc:
        raise HTTPException(400, str(exc)) from None


class StatusChangeIn(BaseModel):
    status: str
    comment: str = ""


@app.get("/api/parts/{part_id}/design-loop")
def parts_design_loop(part_id: int):
    return register.design_loop(part_id)


@app.post("/api/parts/{part_id}/status")
def parts_status(part_id: int, inp: StatusChangeIn):
    register.set_status(part_id, inp.status, inp.comment)
    return register.design_loop(part_id)


@app.post("/api/parts/{part_id}/tool-design/release")
def parts_tool_design_release(part_id: int, data: dict):
    """Release the tool design {release: true}, or open a released one again {release: false, reason}."""
    from . import drawing_data
    register.part_detail(part_id, with_rm=False)
    reason = str(data.get("reason") or "")
    register.release_tool_design(part_id, reason) if data.get("release", True) else register.reopen_tool_design(part_id, reason)
    return drawing_data.release(part_id)


@app.get("/api/parts/{part_id}/piece-cost")
def parts_piece_cost(part_id: int):
    """Part cost: latest stored version, versions, outdated flag and the live (traced) result (roadmap stage 8)."""
    return register.piece_summary(part_id)


@app.get("/api/parts/{part_id}/post-processes")
def part_post_processes(part_id: int):
    """Stage 71c: the post processes offered for the part's type (Mould & die database → Post processes) and the chosen ones."""
    from . import post_process
    d = register.part_detail(part_id, with_rm=False)
    pt = register_setup.processes().get(d.get("process") or "", {}).get("part_type", "")
    return {"part_type": pt, "offered": post_process.offered(pt), "chosen": post_process.chosen(d)}


@app.put("/api/parts/{part_id}/post-processes")
def part_post_processes_set(part_id: int, data: dict):
    """Choose the post processes of a part and store a new part cost version (the other typed part-cost inputs are kept)."""
    d = register.part_detail(part_id, with_rm=False)
    inputs = dict(d.get("piece_inputs") or {}) | {"post_processes": data.get("post_processes") or []}
    try:
        return register.set_piece_inputs(part_id, inputs, "post processes changed")
    except register.RegisterError as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/api/parts/{part_id}/piece-cost")
def parts_piece_compute(part_id: int, data: dict):
    """Store a new part cost version. With `piece_inputs` they are saved on the part first."""
    reason = data.get("reason") or "calculated"
    if "piece_inputs" in data:
        return register.set_piece_inputs(part_id, data["piece_inputs"], reason)
    return register.compute_piece(part_id, reason)


@app.get("/api/parts/{part_id}/piece-cost/trace")
def parts_piece_trace(part_id: int, version: Optional[int] = None):
    return register.piece_trace(part_id, version)


@app.get("/api/parts/{part_id}/piece-cost/export.xlsx")
def parts_piece_xlsx(part_id: int, version: Optional[int] = None):
    _gated(part_id)
    return _xlsx(register.piece_excel(part_id, version), f"part_cost_{part_id}.xlsx")


@app.get("/api/parts/{part_id}/piece-cost/export.pdf")
def parts_piece_pdf(part_id: int, version: Optional[int] = None):
    _gated(part_id)
    return Response(register.piece_pdf(part_id, version), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="part_cost_{part_id}.pdf"'})



@app.get("/api/parts/{part_id}/part-costing.pdf")
def parts_part_costing_pdf(part_id: int, version: Optional[int] = None):
    """Should-cost report in the user's format (stage 71c)."""
    return Response(register.part_costing_pdf(part_id, version), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="part_costing_{part_id}.pdf"'})

# ---------- assemblies: joints, line, examples (roadmap stage 72a) ----------

@app.get("/api/parts/{part_id}/joints")
def part_joints(part_id: int):
    """Joint list of an assembly (saved, else found in the 3D with the Joint rules), the processes to choose from, fixture cost."""
    try:
        return register.assembly_joints(part_id)
    except register.RegisterError as exc:
        raise HTTPException(400, str(exc)) from None


@app.put("/api/parts/{part_id}/joints")
def part_joints_set(part_id: int, data: dict):
    """Save the joint list (empty list = back to the joints from the 3D) and the fixture cost; stores a new assembly cost."""
    try:
        return register.set_assembly_joints(part_id, data)
    except register.RegisterError as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/joints/template.xlsx")
def part_joints_template(part_id: int):
    try:
        return _xlsx(register.assembly_joints_template(part_id), f"joints_{part_id}.xlsx")
    except register.RegisterError as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/api/parts/{part_id}/joints/excel")
async def part_joints_excel(part_id: int, file: UploadFile = File(...)):
    try:
        return register.assembly_joints_excel(part_id, await file.read(), file.filename or "joints.xlsx")
    except register.RegisterError as exc:
        raise HTTPException(400, str(exc)) from None


# ---------- part page: Tool BOM, History, Output (roadmap stage 73) ----------

def _page(fn):
    from . import part_pages
    try:
        return fn()
    except (part_pages.PageError, register.RegisterError) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/design-analysis")
def part_design_analysis(part_id: int, wait: int = 1, again: int = 0):
    """Design analysis (stage 77): features of the 3D model (holes, ribs, bends, flanges, corners, draw depth, undercuts,
    draft, radii …) and the rules, formulas and values the tool / mould design uses for this part. Kept until the part's data,
    the master data or the software changes (stage 77n); wait=0 (the tab): not kept yet = worked out in its own process, the
    answer is then {"working": ...} or {"failed": reason} until it is ready."""
    from . import design_analysis
    try:
        return design_analysis.run(part_id) if wait else design_analysis.now(part_id, again=bool(again))
    except (register.RegisterError, register.ToolNotApplicable, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/design-analysis.pdf")
def part_design_analysis_pdf(part_id: int):
    from . import design_analysis
    try:
        data, name = design_analysis.pdf(part_id)
    except (register.RegisterError, register.ToolNotApplicable, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _gated(part_id: int) -> dict:
    """Stage 78b (owner's decision): the Tool BOM, tool / part cost files and the output pack are blocked while a check
    (Simulation 1, Simulation 2, FEA) is Fail on its latest revision without Go with risk; raises step_revs.Blocked (409)."""
    from . import step_revs
    register.part_detail(part_id, with_rm=False)
    return step_revs.require(part_id)


@app.get("/api/parts/{part_id}/tool-bom")
def part_tool_bom(part_id: int):
    """Tool parts of the 3D tool design and the tool cost BOM (assemblies: the fixture BOM of each station)."""
    from . import part_pages
    g = _gated(part_id)
    return _page(lambda: part_pages.tool_bom(part_id)) | {"gate": g}


@app.get("/api/parts/{part_id}/tool-bom.{kind}")
def part_tool_bom_file(part_id: int, kind: str):
    from . import part_pages
    if kind not in ("xlsx", "pdf"):
        raise HTTPException(404, "xlsx or pdf")
    _gated(part_id)
    data, name = _page(lambda: (part_pages.tool_bom_xlsx if kind == "xlsx" else part_pages.tool_bom_pdf)(part_id))
    media = "application/pdf" if kind == "pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/parts/{part_id}/timeline")
def part_timeline(part_id: int):
    """Everything that happened to the part, newest first: revisions, cost versions (old → new INR), changes, output packs."""
    from . import part_pages
    return _page(lambda: part_pages.timeline(part_id))


@app.get("/api/parts/{part_id}/timeline.xlsx")
def part_timeline_xlsx(part_id: int):
    from . import part_pages
    return _xlsx(*_page(lambda: part_pages.timeline_xlsx(part_id)))


@app.get("/api/parts/{part_id}/timeline/compare")
def part_timeline_compare(part_id: int, kind: str, a: int, b: int):
    """Two stored cost versions (rm_cost, tool_cost, part_cost) line by line, and the rates that changed."""
    from . import part_pages
    return _page(lambda: part_pages.compare(part_id, kind, a, b))


@app.get("/api/parts/{part_id}/outputs")
def part_outputs(part_id: int):
    """Every output of the part's process, grouped, with its live link and its state in the latest output pack."""
    from . import part_pages
    return _page(lambda: part_pages.outputs(part_id))


# ---------- weld / assembly fixtures (roadmap stage 72b) ----------

@app.get("/api/parts/{part_id}/fixtures")
def part_fixtures(part_id: int):
    """Station fixtures of the latest assembly cost version: design (plate, pads, locators, clamps), BOM and cost."""
    from . import fixture
    try:
        return fixture.view(part_id)
    except fixture.FixtureError as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/fixtures/bom.xlsx")
def part_fixtures_bom(part_id: int):
    return _fixture_out(part_id, None, "bom")


@app.get("/api/parts/{part_id}/fixtures/pack.zip")
def part_fixtures_zip(part_id: int):
    """Every station fixture (STEP, drawing PDF / DXF) and the fixture BOM in one ZIP."""
    return _fixture_out(part_id, None, "zip")


@app.get("/api/parts/{part_id}/fixtures/{no}/{kind}")
def part_fixture_file(part_id: int, no: int, kind: str):
    """One station fixture as 3D (step), drawing (pdf) or drawing (dxf)."""
    return _fixture_out(part_id, no, kind)


def _fixture_out(part_id: int, no, kind: str):
    from . import fixture
    try:
        content, name, media = fixture.output(part_id, no, kind)
    except fixture.FixtureError as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/assembly-examples")
def assembly_examples(data: dict):
    """Build the complete assembly examples (DC motor, 3-seater couch): import the 3D, cost every part, store the landed cost."""
    from . import assembly_demo
    which = data.get("which") or list(assembly_demo.EXAMPLES)
    which = [which] if isinstance(which, str) else which
    bad = [w for w in which if w not in assembly_demo.EXAMPLES]
    if bad:
        raise HTTPException(400, f"Unknown example '{bad[0]}' (choose {', '.join(assembly_demo.EXAMPLES)}).")
    try:
        return {w: assembly_demo.build(w) for w in which}
    except register.RegisterError as exc:
        raise HTTPException(400, str(exc)) from None


# ---------- drawings and PO pack (roadmap stage 26) ----------

def _drawing_response(fn, filename: str):
    try:
        data = fn()
    except (register.RegisterError, ValueError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None
    kind = filename.rsplit(".", 1)[-1]
    return Response(data, media_type={"pdf": "application/pdf", "dxf": "application/dxf", "zip": "application/zip"}[kind],
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/api/parts/{part_id}/drawing.{kind}")
def parts_drawing(part_id: int, kind: str):
    """Part drawing: three views of the 3D model, overall dimensions, title block (PDF A3 or DXF)."""
    if kind not in ("pdf", "dxf"):
        raise HTTPException(404, "pdf or dxf")
    code = register.part_detail(part_id, with_rm=False)["part_code"]
    return _drawing_response(lambda: register.part_drawing(part_id, kind), f"{code}_part_drawing.{kind}")


@app.get("/api/parts/{part_id}/tool-drawing.{kind}")
def parts_tool_drawing(part_id: int, kind: str, die: Optional[str] = None):
    """Concept drawing of the mould, or of one die stage (?die=key): plan, plate stack, main BOM, title block."""
    if kind not in ("pdf", "dxf"):
        raise HTTPException(404, "pdf or dxf")
    code = register.part_detail(part_id, with_rm=False)["part_code"]
    return _drawing_response(lambda: register.tool_drawing(part_id, kind, die), f"{code}_tool_drawing{'_' + die if die else ''}.{kind}")


@app.get("/api/parts/{part_id}/po-pack.zip")
def parts_po_pack(part_id: int):
    """Everything for a quotation / PO: part STEP and drawing, tool drawings and cost sheets per stage, blank / strip, costs."""
    from . import drawings
    data, name = drawings.po_pack(part_id)
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/parts/{part_id}/forming-simulation.{kind}")
def parts_forming_simulation(part_id: int, kind: str):
    """Sheet-metal forming simulation report: pdf, or video (MP4, GIF when no ffmpeg) of the stages."""
    if kind not in ("pdf", "video"):
        raise HTTPException(404, "Forming simulation: forming-simulation.pdf or forming-simulation.video.")
    try:
        data, media, name = register.forming_report(part_id, kind)
    except (register.RegisterError, ValueError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/parts/{part_id}/crack-check")
def parts_crack_check(part_id: int):
    """Crack checks per feature (stage 76): bend, draw wall, box corner, flange, hole edge - strain against the material
    limit, red / amber / green, with the rule and inputs of every row."""
    try:
        return register.crack_check_result(part_id)
    except (register.RegisterError, ValueError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/correction")
def parts_correction_preview(part_id: int, radius: Optional[float] = None, hole: Optional[float] = None, draft: Optional[float] = None):
    """What the software can correct in the 3D model after the simulation (bend radius, small holes; draft of moulded parts)."""
    try:
        return register.correction_preview(part_id, radius, hole, draft)
    except (register.RegisterError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/correction.{kind}")
def parts_correction_file(part_id: int, kind: str, radius: Optional[float] = None, hole: Optional[float] = None,
                          draft: Optional[float] = None):
    """The corrected 3D model (step) or a before | after picture (png)."""
    if kind not in ("step", "png"):
        raise HTTPException(404, "step or png")
    try:
        data, media, name = register.correction_file(part_id, kind, radius, hole, draft)
    except (register.RegisterError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(data, media_type=media, headers={"Content-Disposition": f'{"inline" if kind == "png" else "attachment"}; filename="{name}"'})


@app.post("/api/parts/{part_id}/correction")
def parts_correction_release(part_id: int, data: dict):
    """Release the corrected model as a new revision: {radius_mm?, hole_mm?, rev?, change_note?}."""
    try:
        return register.correction_release(part_id, data.get("radius_mm"), data.get("hole_mm"), data.get("rev") or "",
                                           data.get("change_note") or "", data.get("draft_deg"))
    except (register.RegisterError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None


# ---------- part 3D corrections from Simulation 1 (roadmap stage 79) ----------

def _fix_ids(ids: Optional[str]):
    """'a,b' -> ['a', 'b']; missing -> None (every item the software can make); '' -> [] (nothing ticked)."""
    return None if ids is None else [x for x in ids.split(",") if x]


@app.get("/api/parts/{part_id}/part-fix")
def parts_part_fix(part_id: int, ids: Optional[str] = None):
    """Fix part 3D: every problem found, the draft with the ticked items, the list for CAD and the cost impact."""
    try:
        return register.part_fix_plan(part_id, _fix_ids(ids))
    except (register.RegisterError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/part-fix/history")
def parts_part_fix_history(part_id: int):
    return register.part_fix_history(part_id)


@app.get("/api/parts/{part_id}/part-fix/cad")
def parts_part_fix_cad(part_id: int):
    try:
        return register.part_fix_cad(part_id)
    except (register.RegisterError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/part-fix/cad.{kind}")
def parts_part_fix_cad_file(part_id: int, kind: str):
    try:
        data, media, name = register.part_fix_cad_file(part_id, kind)
    except (register.RegisterError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/parts/{part_id}/part-fix.{kind}")
def parts_part_fix_file(part_id: int, kind: str, ids: Optional[str] = None):
    try:
        data, media, name = register.part_fix_file(part_id, kind, _fix_ids(ids))
    except (register.RegisterError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(data, media_type=media, headers={"Content-Disposition": f'{"inline" if kind == "png" else "attachment"}; filename="{name}"'})


@app.post("/api/parts/{part_id}/part-fix")
def parts_part_fix_approve(part_id: int, data: dict):
    """Approve the draft: {ids?: [..] (missing = every item), rev?, change_note?} -> a new part revision."""
    ids = data.get("ids")
    try:
        return register.part_fix_approve(part_id, None if ids is None else [str(x) for x in ids], data.get("rev") or "",
                                         data.get("change_note") or "")
    except (register.RegisterError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None


# ---------- mould fixes from Simulation 2 (roadmap stage 80) ----------

@app.get("/api/parts/{part_id}/mould-fix")
def parts_mould_fix(part_id: int, ids: Optional[str] = None):
    """Fix mould design: the draft of fixes for the defects of the latest Simulation 2, with the tool cost impact."""
    from . import mould_fix
    register.part_detail(part_id, with_rm=False)
    try:
        return mould_fix.plan(part_id, _fix_ids(ids))
    except (mould_fix.FixError, register.RegisterError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/api/parts/{part_id}/mould-fix/fea-check")
def parts_mould_fix_fea_check(part_id: int, data: Optional[dict] = None):
    """Stage 80 R5 decision 8: the FEA of the core insert with the ticked squeeze pin bores, as a background job; the draft
    shows it, and a failing squeeze pin is offered as a jet cooler instead. {ids?: [..] (missing = every fix)}"""
    from . import mould_fix
    data = data or {}
    ids = data.get("ids")
    register.part_detail(part_id, with_rm=False)
    try:
        return mould_fix.start_fea_check(part_id, None if ids is None else [str(x) for x in ids])
    except (mould_fix.FixError, register.RegisterError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/mould-fix/history")
def parts_mould_fix_history(part_id: int):
    from . import mould_fix
    return mould_fix.history(part_id)


@app.post("/api/parts/{part_id}/mould-fix")
def parts_mould_fix_approve(part_id: int, data: Optional[dict] = None):
    """Approve the draft: {ids?: [..] (missing = every fix), note?} -> tool design Rev n+1; Simulation 2 runs again."""
    from . import mould_fix
    data = data or {}
    ids = data.get("ids")
    register.part_detail(part_id, with_rm=False)
    try:
        return mould_fix.approve(part_id, None if ids is None else [str(x) for x in ids], str(data.get("note") or ""))
    except (mould_fix.FixError, register.RegisterError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None


# ---------- detailed tool design: 3D, drawings, release pack (roadmap stage 27) ----------

def _design_error(fn):
    try:
        return fn()
    except (register.RegisterError, ValueError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/saved-files")
def parts_saved_files(part_id: int):
    """Every file made for the part (stage 47): revisions newest first, 'current' = made from the data as it is now."""
    from . import saved_files
    return saved_files.listing(part_id)


@app.get("/api/parts/{part_id}/saved-files/{rid}")
def parts_saved_file(part_id: int, rid: int):
    """One saved revision, as it was made."""
    from . import saved_files
    hit = saved_files.revision(part_id, rid)
    if not hit:
        raise HTTPException(404, "This saved file does not exist (or its bytes are missing from the storage folder).")
    row, data = hit
    stem, dot, ext = row["filename"].rpartition(".")
    name = f"{stem}_rev{row['rev_no']}.{ext}" if dot else f"{row['filename']}_rev{row['rev_no']}"
    return Response(data, media_type=row["media_type"] or None, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/parts/{part_id}/tool-design")
def parts_tool_design(part_id: int, wait: int = 1, fresh: int = 0, again: int = 0):
    """Each tool (die stage or mould) designed in 3D: its parts with material, hardness, standard part.
    wait=0 (the Tool design tab, stage 77m): a design not kept yet is made in its own process; the answer is then
    {"working": ...} or {"failed": reason} until it is ready. fresh=1 makes it again with the current software and master data."""
    if not wait:
        return _design_error(lambda: register.tool_design_now(part_id, fresh=bool(fresh), again=bool(again)))
    if fresh:
        register.mark_fresh(part_id)
    return _design_error(lambda: register.tool_design_summary(part_id))


@app.get("/api/parts/{part_id}/tool-design/kept")
def parts_tool_design_kept(part_id: int):
    """22 Dec 2026: is a tool design kept for the part's current data (None = no)? Nothing is made; the part page shows a
    kept design at once when its Tool design tab opens, and asks the cavities / machine only for a part without one."""
    register.part_detail(part_id, with_rm=False)
    return {"part_id": part_id, "kept": register.tool_design_kept(part_id), "state": register.tool_design_state(part_id)}


@app.get("/api/parts/{part_id}/tool-design.{kind}")
def parts_tool_design_file(part_id: int, kind: str, die: Optional[str] = None):
    """zip = release pack (3D STEP of the assembly and every part, PDF and DXF drawings, BOM) of all tools or one (?die=key);
    step = assembly of one tool; pdf = its drawing set; png = its iso picture."""
    if kind not in ("zip", "step", "pdf", "png", "stl", "html"):
        raise HTTPException(404, "zip, step, pdf, png, stl or html")
    data, media, name = _design_error(lambda: register.tool_design_file(part_id, kind, die))
    disp = "inline" if kind in ("png", "html") else "attachment"
    return Response(data, media_type=media, headers={"Content-Disposition": f'{disp}; filename="{name}"'})


@app.get("/api/parts/{part_id}/shot.step")
def parts_shot_step(part_id: int):
    """Stage 78b: the shot in 3D - the part of every cavity with the feed system of the tool design (sprue, runner, gates,
    biscuit, overflows, risers)."""
    from . import shot
    data, name = _design_error(lambda: shot.step(part_id))
    return Response(data, media_type="model/step", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/parts/{part_id}/shot")
def parts_shot(part_id: int):
    """Stage 78b: the measured shot of the current revision (volumes, feed pieces), or {"shot": null} before the tool design."""
    from . import shot
    d = _design_error(lambda: register.part_detail(part_id, with_rm=False))
    row = shot.latest(part_id, d["current_revision_id"]) if d.get("current_revision_id") else None
    if row and row.get("created_at"):
        row["created_at"] = row["created_at"].isoformat()
    return {"part_id": part_id, "shot": row}


# ---------- forged parts: forging drawing, sequence drawing, fill check (roadmap stage 71b) ----------

def _forging(fn):
    from . import tool_design
    try:
        return fn()
    except (tool_design.DesignError, register.RegisterError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/forging/{what}.pdf")
def parts_forging_pdf(part_id: int, what: str):
    """drawing = forging drawing (views, flash, parting line, weights); sequence = billet → … → trimmed forging; fill = fill check report."""
    from . import forging_draw, forging_sim
    build = {"drawing": forging_draw.forging_pdf, "sequence": forging_draw.sequence_pdf, "fill": forging_sim.pdf}.get(what)
    if not build:
        raise HTTPException(404, "drawing, sequence or fill")
    data, name = _forging(lambda: build(part_id))
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/parts/{part_id}/forging/fill")
def parts_forging_fill(part_id: int):
    """Fast fill check: per slice along the forging, the metal the preform brings against what the die needs; under-fill and lap risks."""
    from . import forging_sim
    return _forging(lambda: forging_sim.public(forging_sim.run(part_id)))


@app.get("/api/parts/{part_id}/forging/fill.{kind}")
def parts_forging_fill_file(part_id: int, kind: str):
    """png = the forging coloured by fill; video = billet → bust → blocker → finisher and the fill map turning (MP4, GIF without ffmpeg)."""
    from . import forging_sim
    if kind == "png":
        return Response(_forging(lambda: forging_sim.picture(part_id)), media_type="image/png")
    if kind == "video":
        data, media, name = _forging(lambda: forging_sim.video(part_id))
        return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})
    raise HTTPException(404, "png or video")


@app.get("/api/parts/{part_id}/tool-design/prepare")
def parts_tool_design_prepare(part_id: int, die: Optional[str] = None):
    """Make the drawing set and the release pack in the background, so the download is ready when clicked (GET: it changes
    no data, so a viewer gets it too)."""
    return _design_error(lambda: register.prepare_downloads(part_id, die))


# ---------- toolmaker review of the tool design (roadmap stage 43) ----------

@app.get("/api/parts/{part_id}/tool-review")
def parts_tool_review(part_id: int):
    """The review checklist per tool: automatic checks, the toolmaker's sign-offs, and what still blocks freezing the design."""
    from . import tool_review
    return _design_error(lambda: tool_review.review(part_id))


@app.post("/api/parts/{part_id}/tool-review")
def parts_tool_review_sign(part_id: int, data: dict):
    """Sign one checklist point of one tool: status ok / issue / na / waived (issue and waived need a comment). Kept as history."""
    from . import tool_review
    return _design_error(lambda: tool_review.sign(part_id, str(data.get("tool") or ""), str(data.get("item") or ""),
                                                  str(data.get("status") or ""), data.get("comment") or ""))


# ---------- supplier production data of the tool parts (roadmap stage 45) ----------

@app.get("/api/parts/{part_id}/production-data")
def parts_production_data(part_id: int):
    """Per made tool part: stock size, steel weight, operations and its share of the tool cost (INR); standard parts; tool level."""
    from . import production_data
    return _design_error(lambda: production_data.part(part_id))


@app.get("/api/parts/{part_id}/production-data.xlsx")
def parts_production_data_xlsx(part_id: int):
    from . import production_data
    data, name = _design_error(lambda: production_data.xlsx(part_id))
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------- structural check (FEA) of the load-carrying tool parts (roadmap stage 45) ----------

def _fea(fn):
    from . import fea
    try:
        return fn(fea)
    except fea.FeaError as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/fea")
def parts_fea(part_id: int):
    """Programs found (Gmsh, CalculiX), the parts to check per tool, their latest FEA on the current revision."""
    return _design_error(lambda: _fea(lambda m: m.summary(part_id)))


@app.post("/api/parts/{part_id}/fea")
def parts_fea_run(part_id: int, data: Optional[dict] = None):
    """Start the FEA of the load-carrying parts still to be checked (all of them when none is open, or with {all: true}) (Gmsh +
    CalculiX) as a background job with progress (GET .../sim-jobs/{id}); each part's run is stored with its picture."""
    everything = bool((data or {}).get("all"))
    from . import fea, sim_jobs
    register.part_detail(part_id, with_rm=False)
    av = fea.available()
    if not av["available"]:
        raise HTTPException(400, av["message"])
    try:                    # flow check: a foundry pattern's tool cost has no machine force - say so before a job fails
        tr = register.tool_trace(part_id)
    except (register.RegisterError, register.ToolNotApplicable, ValueError):
        tr = None
    if tr is not None and not tr.get("dies") and not float((tr.get("trial") or {}).get("force_t") or 0):
        raise HTTPException(400, "Strength check not applicable: the tool cost has no clamp / press force for this tool "
                                 "(e.g. a foundry pattern is rammed with sand, not loaded by a press).")

    def work(progress):
        return apart.call("fea", "run_last_id", part_id, *([True] if everything else []), progress=progress)
    return sim_jobs.start(part_id, "fea", work, register.user())


@app.get("/api/parts/{part_id}/fea/fix")
def parts_fea_fix(part_id: int, chosen: bool = False):
    """Stage 78a: what the correction of the tool design would change for every bottom shoe over a limit in the latest check
    of the current tool design (parallels, shoe thickness, before / after, why). Nothing is changed."""
    return _design_error(lambda: _support_module(part_id).propose(part_id, _fea_chosen(part_id) if chosen else None))


def _fea_chosen(part_id: int) -> set:
    """The FEA lines marked 'Do correction'."""
    from . import fea_decisions
    ids = {k for k, x in fea_decisions.of(part_id).items() if x["decision"] == "correct"}
    if not ids:
        raise fea_decisions.DecisionError("No line is marked 'Do correction'.")
    return ids


@app.post("/api/parts/{part_id}/fea/decisions")
def parts_fea_decisions(part_id: int, data: dict):
    """The decision of each failed FEA line {lines: [{run_id, decision: correct | risk | "", reason}]}; returns the FEA table."""
    from . import fea_decisions, step_runner
    register.part_detail(part_id, with_rm=False)

    def work():
        n = fea_decisions.save(part_id, list(data.get("lines") or []), register.user())
        st = step_revs.refresh(part_id)
        if n and not st["gate"]["blocked"]:
            step_runner.start(part_id, "every failed FEA line is decided")          # the steps after the FEA go on
        return _fea(lambda m: m.summary(part_id)) | {"saved": n}
    return _design_error(work)


@app.post("/api/parts/{part_id}/fea/fix")
def parts_fea_fix_apply(part_id: int, data: dict):
    """Stage 78a: store the correction as the next tool design revision (Rev n+1) and work the tool and part cost out again;
    the strength check is then run again on the new design. data = {dies: [die keys] (empty = all proposed), note}."""
    m = _support_module(part_id)
    note, chosen = str(data.get("note") or ""), bool(data.get("chosen"))
    only = (lambda: _fea_chosen(part_id) if chosen else None)            # chosen: only the lines marked 'Do correction'
    if m.__name__.endswith("mould_support"):
        return _design_error(lambda: m.apply(part_id, note, only()))
    return _design_error(lambda: m.apply(part_id, list(data.get("dies") or []), note, only()))


@app.get("/api/parts/{part_id}/fea/fix-until-pass")
def parts_fea_fix_until_pass(part_id: int):
    """Stage 78c R3: the approval screen of FEA Fix until pass: FEA state, the first correction (before / after, why), the tool
    cost now, the default cost ceiling and the last run of it. Nothing is changed."""
    from . import fix_until_pass
    return _design_error(lambda: fix_until_pass.proposal(part_id))


@app.post("/api/parts/{part_id}/fea/fix-until-pass")
def parts_fea_fix_until_pass_start(part_id: int, data: dict):
    """Stage 78c R3: one approval (any logged-in user; ceiling_pct, note), then fix → FEA → fix ... in the background until Pass,
    no fix left, the cost ceiling or fix_max_steps. Returns the job (poll /api/sim-jobs or GET this path)."""
    from . import fix_until_pass
    gate = data.get("ceiling_pct")
    return _design_error(lambda: fix_until_pass.start(part_id, None if gate in (None, "") else float(gate),
                                                      str(data.get("note") or "")))


@app.get("/api/parts/{part_id}/fea/blank-concepts")
def parts_blank_concepts(part_id: int):
    """Stage 80 R5: a bottom shoe the FEA correction cannot fix (large blank): the three concepts side by side, each with its FEA
    result and cost impact (nothing changed)."""
    from . import blank_concepts
    return _design_error(lambda: blank_concepts.plan(part_id))


@app.post("/api/parts/{part_id}/fea/blank-concepts/preview")
def parts_blank_concepts_preview(part_id: int):
    """Stage 80 R5: the real FEA of concept (a) (the blank's opening closed) as a background job; nothing stored on the part."""
    from . import blank_concepts
    return _design_error(lambda: blank_concepts.start_preview(part_id))


@app.post("/api/parts/{part_id}/fea/blank-concepts")
def parts_blank_concepts_approve(part_id: int, data: dict):
    """Stage 80 R5: approve one concept for one die {die, concept, note} = tool design Rev n+1 (any logged-in user)."""
    from . import blank_concepts
    return _design_error(lambda: blank_concepts.approve(part_id, str(data.get("die") or ""), str(data.get("concept") or ""),
                                                        str(data.get("note") or "")))


def _support_module(part_id: int):
    """Stage 78a: bottom shoe of a sheet-metal die; stage 78c: B plate of a plastic / die-casting mould."""
    from . import die_support, mould_support, output_pack
    return mould_support if output_pack.part_type(part_id) in mould_support.TYPES else die_support


@app.get("/api/parts/{part_id}/fea/{run_id}.png")
def parts_fea_png(part_id: int, run_id: int):
    return Response(_fea(lambda m: m.picture(part_id, run_id)), media_type="image/png")


# ---------- design skills: learned from drawing-data corrections (roadmap stage 44) ----------

@app.get("/api/design-skills")
def design_skills_list(part_type: Optional[str] = None):
    """Every learned drawing-data value: parts that show it, whether it is a skill, switched on, applied to new designs."""
    from . import design_skills
    return {"skills": design_skills.skills(part_type)}


@app.post("/api/design-skills/status")
def design_skills_status(data: dict):
    """Switch a learned value on or off (kept as history)."""
    from . import design_skills
    try:
        return design_skills.set_active(str(data.get("part_type") or ""), str(data.get("component") or ""), str(data.get("field") or ""),
                                        str(data.get("value") or ""), bool(data.get("active")))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/tool-design/parts/{item}.{kind}")
def parts_tool_part_file(part_id: int, item: str, kind: str, die: Optional[str] = None):
    """One tool part (stage 45): step, stl or png (iso picture)."""
    if kind not in ("step", "stl", "png"):
        raise HTTPException(404, "step, stl or png")
    data, media, name = _design_error(lambda: register.tool_part_file(part_id, item, kind, die))
    disp = "inline" if kind == "png" else "attachment"
    return Response(data, media_type=media, headers={"Content-Disposition": f'{disp}; filename="{name}"'})


# ---------- process parameters for the best part quality (roadmap stage 34) ----------

@app.get("/api/parts/{part_id}/process-parameters")
def parts_process_parameters(part_id: int):
    """Machine settings for the first trial with their range, from the simulation and the material window, and quality warnings."""
    from . import process_params
    return _design_error(lambda: process_params.compute(part_id))


@app.get("/api/parts/{part_id}/process-parameters.{kind}")
def parts_process_parameters_file(part_id: int, kind: str):
    from . import process_params
    if kind not in ("xlsx", "pdf"):
        raise HTTPException(404, "xlsx or pdf")
    content, name = _design_error(lambda: (process_params.xlsx if kind == "xlsx" else process_params.pdf)(part_id))
    media = "application/pdf" if kind == "pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------- the production machine of the tool (roadmap stage 33) ----------

@app.get("/api/parts/{part_id}/machine")
def parts_machine(part_id: int):
    from . import machine_spec
    return _design_error(lambda: machine_spec.get(part_id))


@app.put("/api/parts/{part_id}/machine")
def parts_machine_save(part_id: int, data: dict):
    """data: {spec: {tonnage_t, tie_bar_h_mm, …, machine_id?} | null, skipped: bool}."""
    from . import machine_spec
    return _design_error(lambda: machine_spec.save(part_id, data.get("spec"), bool(data.get("skipped"))))


# ---------- cavities asked before the mould design (roadmap stage 46) ----------

@app.get("/api/parts/{part_id}/cavities")
def parts_cavities(part_id: int):
    from . import cavity_spec
    return _design_error(lambda: cavity_spec.get(part_id))


@app.put("/api/parts/{part_id}/cavities")
def parts_cavities_save(part_id: int, data: dict):
    """data: {cavities: 1-256 | null (= the recommended number of Stage C)}."""
    from . import cavity_spec
    return _design_error(lambda: cavity_spec.save(part_id, data.get("cavities")))


@app.put("/api/parts/{part_id}/mould-systems")
def parts_mould_systems_save(part_id: int, data: dict):
    """Type over Mould systems values (stage 46). data: {values: {name: number | null (= back to the formula)}}; returns the tool design."""
    from . import mould_systems
    return _design_error(lambda: (mould_systems.save_typed(part_id, data.get("values") or {}), register.tool_design_summary(part_id))[1])


@app.get("/api/parts/{part_id}/machine-check")
def parts_machine_check(part_id: int):
    """Each tool against the typed machine (tool needs / machine has / ok), or the recommended machine."""
    from . import machine_spec
    return _design_error(lambda: machine_spec.evaluate(part_id))


# ---------- technical data, release and revision history of the tool drawings (roadmap stage 31) ----------

@app.get("/api/parts/{part_id}/drawing-data")
def parts_drawing_data(part_id: int):
    from . import drawing_data
    return _design_error(lambda: drawing_data.part_data(part_id))


@app.put("/api/parts/{part_id}/drawing-data")
def parts_drawing_data_save(part_id: int, data: dict):
    """data: {items: [{tool, item, fields: {heat_treatment, surface_treatment, tolerance_class, finish_ra}, notes: [...]}]}."""
    from . import drawing_data
    return _design_error(lambda: drawing_data.part_save(part_id, list(data.get("items") or [])))


@app.get("/api/parts/{part_id}/drawing-data.xlsx")
def parts_drawing_data_xlsx(part_id: int):
    from . import drawing_data
    content, name = _design_error(lambda: drawing_data.part_xlsx(part_id))
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/parts/{part_id}/drawing-data/upload")
async def parts_drawing_data_upload(part_id: int, file: UploadFile = File(...)):
    from . import drawing_data
    content = await file.read()
    return _design_error(lambda: drawing_data.part_upload(part_id, content))


@app.get("/api/parts/{part_id}/sheet-tools")
def parts_sheet_tools(part_id: int):
    """Sheet-metal tools I: operation sequence, die type, forces, tonnage, press, formability (roadmap stage 9)."""
    try:
        return register.sheet_tools_result(part_id)
    except register.ToolNotApplicable as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/sheet-compare")
def parts_sheet_compare(part_id: int):
    """Progressive die vs stage dies: part cost, tool CAPEX, die life, amortisation and break-even (roadmap stage 41)."""
    from . import sheet_compare
    try:
        return sheet_compare.run(part_id)
    except (sheet_compare.CompareError, register.RegisterError) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/sheet-layout")
def parts_sheet_layout(part_id: int):
    """Flat pattern and progressive strip layout (roadmap stage 10)."""
    try:
        return register.sheet_layout_result(part_id)
    except register.ToolNotApplicable as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/sheet-layout/{kind}")
def parts_sheet_layout_file(part_id: int, kind: str):
    """kind: blank.dxf, strip.dxf, strip.stl (3D strip, stage 74) or tool-pack.pdf."""
    if kind not in ("blank.dxf", "strip.dxf", "strip.stl", "tool-pack.pdf"):
        raise HTTPException(404, "Unknown file.")
    try:
        content, media = register.sheet_layout_file(part_id, kind)
    except register.ToolNotApplicable as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{kind.split(".")[0]}_part_{part_id}.{kind.split(".")[1]}"'})


@app.get("/api/parts/{part_id}/stage-drawings")
def parts_stage_drawings(part_id: int):
    """Every stage (stage dies) or station (progressive) of a press part: what goes in, what comes out, weights, scrap, sizes to check."""
    from . import apart, stage_parts
    try:
        return stage_parts.kept(part_id) or apart.call("stage_parts", "made", part_id)
    except (stage_parts.StageError, register.RegisterError) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/stage-drawings/{name}")
def parts_stage_drawings_file(part_id: int, name: str):
    """1.pdf (drawing + inspection sheet), 1.dxf, 1.step, 1.input.step, 1.png …; strip.pdf / strip.dxf (progressive); all.pdf, all.zip."""
    from . import stage_drawings, stage_parts
    m = re.fullmatch(r"(\d{1,3})\.((?:input\.)?step|dxf|pdf|png)", name)
    if not m and name not in ("strip.pdf", "strip.dxf", "all.pdf", "all.zip"):
        raise HTTPException(404, "Unknown file.")
    try:
        content, fname = stage_drawings.file(part_id, int(m[1]) if m else None, m[2] if m else name)
    except (stage_parts.StageError, register.RegisterError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None
    media = {"pdf": "application/pdf", "png": "image/png", "zip": "application/zip", "dxf": "application/dxf", "step": "application/step"}[name.split(".")[-1]]
    return Response(content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# ---------- 3D / 2D viewer (stage 74): any STEP / STL / DXF output in a new window ----------

@app.get("/viewer")
def viewer_page():
    return FileResponse(FRONTEND_DIR / "viewer.html")


@app.post("/api/viewer/step-to-stl")
async def viewer_step_to_stl(request: Request):
    from . import viewer
    data = await request.body()
    if not data:
        raise HTTPException(400, "No STEP file sent.")
    try:
        out = await run_in_threadpool(viewer.step_stl, data)
    except viewer.ViewError as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(out, media_type="model/stl")


@app.post("/api/viewer/dxf-to-svg")
async def viewer_dxf_to_svg(request: Request):
    from . import viewer
    data = await request.body()
    if not data:
        raise HTTPException(400, "No DXF file sent.")
    try:
        out = await run_in_threadpool(viewer.dxf_svg, data)
    except viewer.ViewError as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(out, media_type="image/svg+xml")


_COMPARISON_KEPT: dict = {}     # stage 66b: the Excel and the PDF right after each other calculate all countries once


def _comparison(part_id: int, countries: Optional[str], mode: str, use_fta: bool) -> dict:
    import copy
    import time as _time
    from . import landed, saved_files
    if mode not in ("sea", "air"):
        raise HTTPException(400, "mode must be sea or air.")
    try:
        # R6: a newly approved rate (e.g. an anti-dumping duty), the HS codes / imported items or the part's suppliers change it too
        from . import suppliers as _sup
        sup = tuple((r["name"], r.get("supplier_country")) for r in _sup.part_suppliers(part_id)["suppliers"])
        mdb = mould_db.tables()
        key = (part_id, countries or "", mode, bool(use_fta), saved_files.state_hash(saved_files.part_state(part_id)),
               rates.stamp(), sup, repr(mdb.get("hs_codes")), repr(mdb.get("import_sources")))
        hit = _COMPARISON_KEPT.get(key)
        if hit and _time.time() - hit[0] < 120:          # same data of the part, asked again within 2 min
            return copy.deepcopy(hit[1])
        res = landed.compare(part_id, [c for c in (countries or "").split(",") if c.strip()] or None, mode, use_fta)
        for k in [k for k, v in _COMPARISON_KEPT.items() if _time.time() - v[0] >= 120] + list(_COMPARISON_KEPT)[:-15]:
            _COMPARISON_KEPT.pop(k, None)
        _COMPARISON_KEPT[key] = (_time.time(), copy.deepcopy(res))
        return res
    except (ValueError, register.RegisterError) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/country-comparison")
def parts_country_comparison(part_id: int, countries: Optional[str] = None, mode: str = "sea", use_fta: bool = True):
    """Part and tool made in each country, ex-works and landed in India with duties (roadmap stage 11)."""
    return _comparison(part_id, countries, mode, use_fta)


@app.get("/api/parts/{part_id}/country-comparison/export.xlsx")
def parts_country_comparison_xlsx(part_id: int, countries: Optional[str] = None, mode: str = "sea", use_fta: bool = True):
    from . import landed
    return _xlsx(landed.to_excel(_comparison(part_id, countries, mode, use_fta)), f"country_comparison_{part_id}.xlsx")


@app.get("/api/parts/{part_id}/country-comparison/export.pdf")
def parts_country_comparison_pdf(part_id: int, countries: Optional[str] = None, mode: str = "sea", use_fta: bool = True):
    from . import landed
    res = _comparison(part_id, countries, mode, use_fta)
    return Response(landed.to_pdf(res, register.part_detail(part_id, with_rm=False)), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="country_comparison_{part_id}.pdf"'})


def _versus(part_id: int, mode: str, use_fta: bool) -> dict:
    from . import landed
    try:
        return landed.versus(part_id, mode, use_fta)
    except (ValueError, register.RegisterError) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/vs-country")
def parts_vs_country(part_id: int, mode: str = "sea", use_fta: bool = True):
    """Every line of the tool and part cost next to the same line in the comparison country (Register settings
    compare_country, CN unless changed), in its currency and INR, and both landed at the factory (roadmap stage 48)."""
    return _versus(part_id, mode, use_fta)


@app.get("/api/parts/{part_id}/vs-country/export.{kind}")
def parts_vs_country_export(part_id: int, kind: str, mode: str = "sea", use_fta: bool = True):
    from . import landed
    if kind not in ("xlsx", "pdf"):
        raise HTTPException(404, "xlsx or pdf")
    v = _versus(part_id, mode, use_fta)
    name = landed.versus_filename(v, kind)
    if kind == "xlsx":
        return _xlsx(landed.versus_excel(v, {}), name)
    return Response(landed.versus_pdf(v, {}, register.part_detail(part_id, with_rm=False)), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/parts/{part_id}/simulation")
def parts_simulation(part_id: int):
    """Simulation & analysis v1: maps, cycle time, clamp force, machine, corrections required (roadmap stage 6)."""
    try:
        return register.simulation_result(part_id)
    except register.ToolNotApplicable as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/simulation/video")
def parts_simulation_video(part_id: int):
    """Video (MP4, GIF without ffmpeg) of the wall-thickness, draft and risk maps turning, with the result."""
    try:
        data, media, name = register.simulation_video(part_id)
    except (register.RegisterError, register.ToolNotApplicable, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/parts/{part_id}/simulation/report.pdf")
def parts_simulation_pdf(part_id: int):
    try:
        content = register.simulation_pdf(part_id)
    except register.ToolNotApplicable as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(content, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="simulation_part_{part_id}.pdf"'})


# ---------- flow simulation, background jobs and saved simulation runs (roadmap stage 39) ----------

@app.post("/api/parts/{part_id}/flow-simulation")
def parts_flow_simulation(part_id: int, data: Optional[dict] = None):
    """Start a flow simulation in the background. data: {gates: 1-8, gate_point: [x, y, z] mm or null, video: true,
    gate_from: "design" (default: the gates and gate size of the mould design, stage 46) | "auto" (found by the solver)}.
    Returns the job; GET …/sim-jobs/{id} gives its progress, and the saved run when done."""
    from . import sim_jobs
    data = data or {}
    try:
        gates = int(data.get("gates") or 1)
        gp = data.get("gate_point")
        gp = [float(x) for x in gp] if gp else None
    except (TypeError, ValueError):
        raise HTTPException(400, "Gates must be a whole number and the gate point three numbers (x, y, z in mm).") from None
    if not 1 <= gates <= 8 or (gp is not None and len(gp) != 3):
        raise HTTPException(400, "Gates: 1 to 8. Gate point: x, y, z in mm.")
    register.part_detail(part_id, with_rm=False)
    gate_from = "auto" if data.get("gate_from") == "auto" else "design"      # stage 46: the gates of the mould design by default
    return sim_jobs.start(part_id, "flow", lambda progress: apart.call(
        "register", "flow_run_apart", part_id, gates, gp, bool(data.get("video", True)), gate_from, progress=progress), register.user())


# ---------- cooling design of an injection mould (cooling_design.py) ----------

def _cooling(fn):
    from . import cooling_design
    try:
        return fn(cooling_design)
    except (cooling_design.CoolingError, register.RegisterError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/cooling")
def parts_cooling(part_id: int):
    """The kept cooling design, whether it is current and whether the cost uses it."""
    return _cooling(lambda c: c.state(part_id))


@app.post("/api/parts/{part_id}/cooling")
def parts_cooling_run(part_id: int, data: Optional[dict] = None):
    """Work out the cooling design in the background (progress and Stop: …/sim-jobs/{id}). Changes no cost."""
    from . import sim_jobs
    inputs = _cooling(lambda c: (c._plastic(part_id), c.clean((data or {}).get("inputs")))[1])
    return sim_jobs.start(part_id, "cooling", lambda progress: apart.call("cooling_design", "run", part_id, inputs, progress=progress), register.user())


@app.post("/api/parts/{part_id}/cooling/{action}")
def parts_cooling_action(part_id: int, action: str):
    """use = "Use this cooling design"; undo = take it out of the cost; on / off = show or switch off the add-on."""
    if action not in ("use", "undo", "on", "off"):
        raise HTTPException(404, "Unknown action.")
    return _cooling(lambda c: c.use(part_id) if action == "use" else c.undo(part_id) if action == "undo" else c.show(part_id, action == "on"))


@app.get("/api/parts/{part_id}/cooling/view.html")
def parts_cooling_view(part_id: int):
    return Response(_cooling(lambda c: c.view_html(part_id)), media_type="text/html")


@app.get("/api/parts/{part_id}/cooling/lines.{kind}")
def parts_cooling_file(part_id: int, kind: str):
    media = {"step": "application/step", "pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    if kind not in media:
        raise HTTPException(404, "STEP, PDF or Excel.")
    data, name = _cooling(lambda c: getattr(c, kind)(part_id))
    return Response(data, media_type=media[kind], headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------- separate pins, slots and ribs of a mould (separate_inserts.py) ----------

def _inserts(fn):
    from . import separate_inserts
    try:
        return fn(separate_inserts)
    except (separate_inserts.InsertError, register.RegisterError, register.ToolNotApplicable) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/separate-inserts")
def parts_inserts(part_id: int):
    """What can be separate, what stays solid and why, the cost and the repair cost. Changes nothing."""
    return _inserts(lambda s: s.state(part_id))


@app.post("/api/parts/{part_id}/separate-inserts/{action}")
def parts_inserts_action(part_id: int, action: str):
    """use = "Use separate inserts" (mould cost and tool design); undo = back to solid steel."""
    if action not in ("use", "undo"):
        raise HTTPException(404, "Unknown action.")
    return _inserts(lambda s: s.use(part_id, action == "use"))


@app.get("/api/parts/{part_id}/separate-inserts/view.html")
def parts_inserts_view(part_id: int):
    return Response(_inserts(lambda s: s.view_html(part_id)), media_type="text/html")


# ---------- shrinkage of a part, and the moulded part against the part (shrinkage.py, mould_compare.py) ----------

@app.get("/api/parts/{part_id}/shrinkage")
def parts_shrinkage(part_id: int):
    """The shrinkage the tool of this part is made with, where it comes from, and the message when the material has no value."""
    from . import register_setup, shrinkage
    d = register.part_detail(part_id, with_rm=False)
    pt = (register_setup.processes().get(d["process"]) or {}).get("part_type") or ""
    u = shrinkage.used(pt, d)
    return {"applies": u is not None, "used": u, "blank": shrinkage.used(pt, d | {"shrinkage_pct": None})}


@app.get("/api/parts/{part_id}/mould-compare")
def parts_mould_compare(part_id: int):
    from . import mould_compare
    return mould_compare.state(part_id)


@app.post("/api/parts/{part_id}/mould-compare")
def parts_mould_compare_run(part_id: int):
    """Compare part and moulded part, in the background (progress and Cancel: …/sim-jobs/{id}). Changes nothing."""
    from . import mould_compare, sim_jobs
    if not mould_compare.state(part_id)["applies"]:
        raise HTTPException(400, "This check is for injection moulds, die-casting dies, EPS moulds and foundry patterns with a 3D file.")
    return sim_jobs.start(part_id, "mould_compare", lambda progress: apart.call("mould_compare", "run", part_id, None, progress=progress), register.user())


@app.post("/api/parts/{part_id}/simulation/video-job")
def parts_simulation_video_job(part_id: int):
    """Make the Simulation & analysis video in the background (with progress) and save it as a run."""
    from . import sim_jobs
    register.part_detail(part_id, with_rm=False)
    return sim_jobs.start(part_id, "analysis_video", lambda progress: apart.call("register", "simulation_video_run", part_id, progress=progress), register.user())


@app.get("/api/parts/{part_id}/sim-jobs/{job_id}")
def parts_sim_job(part_id: int, job_id: str):
    from . import sim_jobs
    j = sim_jobs.get(job_id, part_id)
    if not j:
        raise HTTPException(404, "This simulation job is not known (the server was restarted?). Saved runs are listed below.")
    return j


@app.post("/api/parts/{part_id}/sim-jobs/{job_id}/stop")
def parts_sim_job_stop(part_id: int, job_id: str):
    """Stop a waiting or running calculation; the lines already finished are kept."""
    from . import sim_jobs
    j = sim_jobs.stop(job_id, part_id, register.user())
    if not j:
        raise HTTPException(404, "This calculation is not known any more (the software was started again?).")
    return j


@app.get("/api/parts/{part_id}/sim-runs")
def parts_sim_runs(part_id: int):
    return register.sim_runs(part_id)


@app.get("/api/parts/{part_id}/sim-runs/{run_id}")
def parts_sim_run(part_id: int, run_id: int):
    try:
        r = register.sim_run(part_id, run_id)
    except register.RegisterError as exc:
        raise HTTPException(404, str(exc)) from None
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}


@app.get("/api/parts/{part_id}/sim-runs/{run_id}/{what}")
def parts_sim_run_file(part_id: int, run_id: int, what: str):
    """what: pdf or video (MP4 / GIF)."""
    if what not in ("pdf", "video"):
        raise HTTPException(404, "Download a saved run as …/pdf or …/video.")
    try:
        data, media, name = register.sim_run_file(part_id, run_id, what)
    except register.RegisterError as exc:
        raise HTTPException(404, str(exc)) from None
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/parts/{part_id}/sim-runs/external")
async def parts_sim_run_external(part_id: int, file: UploadFile = File(...), program: str = Form(""), note: str = Form("")):
    """Attach the report of another simulation program (PDF, or MP4) to the part."""
    try:
        rid = register.attach_simulation_report(part_id, await file.read(), file.filename or "", program, note)
    except register.RegisterError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"id": rid}


@app.delete("/api/parts/{part_id}/sim-runs/{run_id}")
def parts_sim_run_delete(part_id: int, run_id: int):
    try:
        register.delete_sim_run(part_id, run_id)
    except register.RegisterError as exc:
        raise HTTPException(404, str(exc)) from None
    return {"ok": True}


@app.get("/api/parts/{part_id}/tool-cost")
def parts_tool_versions(part_id: int):
    return register.tool_versions(part_id)


@app.post("/api/parts/{part_id}/tool-cost")
def parts_tool_calculate(part_id: int, data: dict):
    """Calculate (or recalculate with the latest approved rates). With `tool_inputs` or `tool_country` they are saved
    on the part first (the part panel's Tool features and the Estimate page's "Save to part")."""
    reason = str(data.get("reason") or "recalculated by you").strip()
    if any(k in data for k in ("tool_inputs", "tool_country")):
        return register.set_tool_inputs(part_id, data.get("tool_inputs"), data.get("tool_country"), reason)
    return register.compute_tool(part_id, reason) | {"part": register.part_detail(part_id)}


@app.get("/api/parts/{part_id}/tool-cost/trace")
def parts_tool_trace(part_id: int, version: Optional[int] = None):
    return register.tool_trace(part_id, version)


@app.get("/api/parts/{part_id}/tool-cost/export.xlsx")
def parts_tool_excel(part_id: int, version: Optional[int] = None, die: Optional[str] = None):
    """Tool cost workbook; sheet-metal dies get a sheet per die (stage-wise); `die` = one die only."""
    _gated(part_id)
    try:
        data = register.export_tool_excel(part_id, version, die)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None
    return _xlsx(data, f"tool_cost_part_{part_id}{'_' + die if die else ''}.xlsx")


@app.get("/api/parts/{part_id}/tool-cost/export.pdf")
def parts_tool_pdf(part_id: int, version: Optional[int] = None, die: Optional[str] = None):
    """Tool cost sheet; sheet-metal dies: summary + one page per die (stage-wise); `die` = one die only."""
    _gated(part_id)
    try:
        data = register.export_tool_pdf(part_id, version, die)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="tool_cost_part_{part_id}{"_" + die if die else ""}.pdf"'})


# ---------- family tools (stage 68): one mould / die for 2-4 parts ----------

@app.get("/api/families")
def families_list():
    from . import families
    return families.list_families()


@app.get("/api/families/candidates")
def families_candidates(part_type: str = "", q: str = ""):
    from . import families
    return families.candidates(part_type, q)


@app.post("/api/families")
def families_create(data: dict):
    from . import families
    return families.save(data)


@app.get("/api/families/{fid}")
def families_get(fid: int):
    from . import families
    return families.get(fid)


@app.put("/api/families/{fid}")
def families_update(fid: int, data: dict):
    from . import families
    return families.save(data, fid)


@app.delete("/api/families/{fid}")
def families_delete(fid: int):
    from . import families
    return families.delete(fid)


@app.get("/api/families/{fid}/status")
def families_status(fid: int):
    from . import families
    return families.status(fid)


@app.post("/api/families/{fid}/calculate")
def families_calculate(fid: int, data: Optional[dict] = None):
    from . import families
    return families.compute(fid, str((data or {}).get("reason") or "calculated by you").strip()) | {"family": families.get(fid)}


@app.get("/api/families/{fid}/trace")
def families_trace(fid: int, version: Optional[int] = None):
    from . import families
    return families.trace(fid, version)


@app.put("/api/families/{fid}/parts/{part_id}/use")
def families_use(fid: int, part_id: int, data: dict):
    from . import families
    return families.set_use(fid, part_id, bool(data.get("use_family", True)))


@app.get("/api/parts/{part_id}/family")
def parts_family(part_id: int):
    from . import families
    return families.for_part(part_id) or {}


@app.get("/api/families/{fid}/export.xlsx")
def families_excel(fid: int, version: Optional[int] = None):
    from . import families
    return _xlsx(families.excel(fid, version), f"family_tool_{fid}.xlsx")


@app.get("/api/families/{fid}/export.pdf")
def families_pdf(fid: int, version: Optional[int] = None):
    from . import families
    return Response(families.pdf(fid, version), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="family_tool_{fid}.pdf"'})


@app.get("/api/families/{fid}/layout.pdf")
def families_layout(fid: int, version: Optional[int] = None):
    from . import families
    return Response(families.layout_pdf(fid, version), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="family_tool_{fid}_layout.pdf"'})


@app.get("/api/families/{fid}/pack.zip")
def families_pack(fid: int, version: Optional[int] = None):
    from . import families
    return Response(families.pack(fid, version), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="family_tool_{fid}_pack.zip"'})


@app.post("/api/projects/{project_id}/tool-cost/recalculate")
def projects_tool_recalculate(project_id: int):
    return register.recalculate_project_tools(project_id)


@app.post("/api/parts/{part_id}/revisions")
async def parts_new_revision(part_id: int, file: UploadFile = File(...), rev: str = Form(""), change_note: str = Form("")):
    if not (file.filename or "").lower().endswith((".step", ".stp")):
        raise HTTPException(400, "Please upload a .step or .stp file.")
    return register.new_revision_from_upload(part_id, await file.read(), file.filename, rev, change_note)


@app.get("/api/files/{file_id}")
def files_get(file_id: int):
    from sqlalchemy import select
    with projects_db.engine().connect() as conn:
        row = conn.execute(select(projects_db.files).where(projects_db.files.c.id == file_id)).mappings().first()
    if not row:
        raise HTTPException(404, "File not found.")
    path = file_store.path_of(dict(row))
    if not path.exists():
        raise HTTPException(404, f"The file is registered but missing from the storage folder ({row['stored_path']}).")
    inline = row["kind"] == "thumbnail"
    return FileResponse(path, filename=None if inline else row["original_name"],
                        media_type="image/png" if inline else "application/octet-stream")


# ---------- part register: import ----------

class CommitIn(BaseModel):
    project_id: int
    variant_id: Optional[int] = None
    rev: str = ""
    change_note: str = ""
    items: dict = {}


@app.post("/api/import/step")
async def import_step(file: UploadFile = File(...)):
    if not (file.filename or "").lower().endswith((".step", ".stp")):
        raise HTTPException(400, "Please upload a .step or .stp file.")
    data = await file.read()
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"File is larger than {MAX_UPLOAD_MB} MB.")
    return register.import_preview(data, file.filename)


@app.get("/api/import/{token}/thumb/{key}")
def import_thumb(token: str, key: str):
    return FileResponse(register.import_thumbnail(token, key), media_type="image/png")


@app.post("/api/import/{token}/commit")
def import_commit(token: str, inp: CommitIn):
    return register.import_commit(token, inp.project_id, inp.variant_id, inp.items, inp.rev, inp.change_note)


@app.get("/api/import/template.xlsx")
def import_template():
    return _xlsx(register.excel_template(), "part_register_template.xlsx")


@app.post("/api/import/excel")
async def import_excel(project_id: int = Form(...), excel: UploadFile = File(...),
                       files: list[UploadFile] = File(default=[])):
    _require_xlsx(excel)
    uploads = [(f.filename or "", await f.read()) for f in files if f.filename]
    return register.bulk_upload(project_id, await excel.read(), uploads)


def _xlsx(content: bytes, name: str) -> Response:
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _require_xlsx(file: UploadFile) -> None:
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(400, "Please upload an Excel .xlsx file.")


# ---------- Image to 3D.Step (31 Dec 2026): photos + sizes -> STEP, 2D CAD, 2D PDF, weight check; OK -> Parts ----------

def _i3d(fn, *a):
    from . import image_to_3d
    try:
        return fn(*a)
    except image_to_3d.Image3DError as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/image-to-3d")
def image3d_page():
    return FileResponse(FRONTEND_DIR / "image-to-3d.html")


@app.get("/api/image3d/meta")
def image3d_meta():
    from . import image_to_3d as i3
    return {"materials": i3.materials(), "processes": list(register_setup.processes().values()),
            "projects": register.list_projects(), "shapes": i3.SHAPES, "bodies": i3.BODIES, "min_photos": i3.MIN_PHOTOS,
            "max_photos": i3.MAX_PHOTOS, "weight_tol_pct": i3.setting("image3d_weight_tol_pct"), "tol_class": f"ISO 2768-{i3.TOL_CLASS}",
            "recent": i3.recent()}


@app.post("/api/image3d")
async def image3d_create(photos: list[UploadFile] = File(...), length: str = Form(""), height: str = Form(""),
                         thickness: str = Form(""), weight: str = Form(""), material: str = Form(""), shape: str = Form("auto"),
                         body: str = Form("auto"), name: str = Form("")):
    from . import image_to_3d as i3
    contents = []
    for f in photos:
        if not (f.filename or "").lower().endswith(i3.PHOTO_TYPES):
            raise HTTPException(400, f"'{f.filename}' is not a photo. Please use JPG or PNG files.")
        data = await f.read()
        if len(data) > 25 * 1024 * 1024:
            raise HTTPException(413, f"'{f.filename}' is larger than 25 MB.")
        contents.append(data)
    form = {"length": length, "height": height, "thickness": thickness, "weight": weight, "material": material, "shape": shape,
            "body": body, "name": name}
    return await run_in_threadpool(_i3d, i3.create, contents, form)


@app.get("/api/image3d/{jid}")
def image3d_get(jid: str):
    from . import image_to_3d as i3
    return _i3d(i3.load, jid)


@app.get("/api/image3d/{jid}/photo/{i}.png")
def image3d_photo(jid: str, i: int, mask: int = 0):
    from . import image_to_3d as i3
    return FileResponse(_i3d(i3.photo_path, jid, i, bool(mask)), media_type="image/png")


@app.get("/api/image3d/{jid}/rev/{n}/{kind}")
def image3d_file(jid: str, n: int, kind: str):
    from . import image_to_3d as i3
    path, name = _i3d(i3.file_path, jid, n, kind)
    if kind == "png":
        return FileResponse(path, media_type="image/png")
    types = {"pdf": "application/pdf", "step": "application/octet-stream", "dxf": "application/dxf"}
    return FileResponse(path, media_type=types[kind], filename=name,
                        content_disposition_type="inline" if kind == "pdf" else "attachment")


class Image3DJudge(BaseModel):
    ok: bool


@app.get("/api/image3d/{jid}/rev/{n}/size/{key}/{kind}.png")
def image3d_size_picture(jid: str, n: int, key: str, kind: str):
    """One row of the size comparison: his photo with that size marked, or the 3D with the same size marked."""
    from . import image_to_3d as i3
    return FileResponse(_i3d(i3.dim_picture, jid, n, key, kind), media_type="image/png")


@app.post("/api/image3d/{jid}/judge")
def image3d_judge(jid: str, inp: Image3DJudge):
    from . import image_to_3d as i3
    return _i3d(i3.judge, jid, inp.ok)


class Image3DRev(BaseModel):
    values: dict = {}
    note: str = ""


@app.post("/api/image3d/{jid}/revision")
async def image3d_revision(jid: str, inp: Image3DRev):
    from . import image_to_3d as i3
    return await run_in_threadpool(_i3d, i3.new_revision, jid, inp.values, inp.note)


@app.post("/api/image3d/{jid}/outline")
async def image3d_outline(jid: str, data: dict):
    """Check and correct the outline (2 Jan 2027): photo roles, the side / top photo, his clicked points."""
    from . import image_to_3d as i3
    return await run_in_threadpool(_i3d, i3.correct_outline, jid, data)


@app.post("/api/image3d/{jid}/to-parts")
def image3d_to_parts(jid: str, data: dict):
    from . import image_to_3d as i3
    return _i3d(i3.to_parts, jid, data)


@app.exception_handler(family_tool.FamilyError)
@app.exception_handler(price_master.PriceError)
@app.exception_handler(rm_cost.RMError)
@app.exception_handler(tool_cost.ToolCostError)
@app.exception_handler(example_values.ExampleError)
@app.exception_handler(master_data.MasterDataError)
@app.exception_handler(mould_db.MouldDbError)
@app.exception_handler(costing_setup.SetupError)
@app.exception_handler(rates.RateError)
@app.exception_handler(rate_engine.EngineError)
@app.exception_handler(register.RegisterError)
@app.exception_handler(register_setup.RegisterSetupError)
def master_data_error(request, exc):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.get("/")
def home(request: Request):
    """Stage 77o: the start page is the Dashboard (Amit: "after login, my dash board page should open"). The app opens
    http://127.0.0.1:8100/ and the log in came back to "/", which was the Estimate page. Old links to "/?part=..."
    still open the Estimate page."""
    from fastapi.responses import RedirectResponse
    q = request.url.query
    return RedirectResponse("/estimate" + (f"?{q}" if q else "") if q else "/dashboard", status_code=303)


@app.get("/estimate")
def index():
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/master-data/prices")
def prices_page():
    return FileResponse(FRONTEND_DIR / "prices.html")


@app.get("/master-data/examples")
def examples_page():
    return FileResponse(FRONTEND_DIR / "examples.html")


@app.get("/master-data")
def master_data_page():
    return FileResponse(FRONTEND_DIR / "master-data.html")


@app.get("/rates")
def rates_page():
    return FileResponse(FRONTEND_DIR / "rates.html")


@app.get("/dashboard")
def dashboard_page():
    return FileResponse(FRONTEND_DIR / "dashboard.html")


@app.get("/parts")
def parts_page():
    return FileResponse(FRONTEND_DIR / "parts.html")


@app.get("/part")
def part_page():
    """Stage 71c: one part in its own browser tab, with its blocks in tabs (Input … Output pack)."""
    return FileResponse(FRONTEND_DIR / "part.html")


@app.get("/output-packs")
def output_packs_page():
    return FileResponse(FRONTEND_DIR / "output-packs.html")


@app.get("/family-tools")
def family_tools_page():
    return FileResponse(FRONTEND_DIR / "family-tools.html")


# ---------------------------------------------------------------- output packs (stage 66) ----------

def _pack(fn):
    from . import output_pack
    try:
        return fn(output_pack)
    except (output_pack.PackError, register.RegisterError) as exc:
        raise HTTPException(404, str(exc)) from None


# ---------- optional remote GPU engine (Admin → GPU Settings); with the mode Off nothing changes ----------

def _gpu(fn):
    from . import gpu_engine
    try:
        return fn(gpu_engine)
    except gpu_engine.GpuError as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/admin/gpu")
def admin_gpu_settings():
    auth.require("admin")
    return _gpu(lambda g: g.settings())


@app.put("/api/admin/gpu")
def admin_gpu_save(data: dict):
    auth.require("admin")
    return _gpu(lambda g: g.save(data))


@app.post("/api/admin/gpu/service-account")
async def admin_gpu_service_account(file: UploadFile = File(...)):
    auth.require("admin")
    text = (await file.read()).decode("utf-8", errors="replace")
    return _gpu(lambda g: g.save_service_account(text))


@app.post("/api/admin/gpu/{action}")
def admin_gpu_action(action: str):
    auth.require("admin")
    acts = {"test": "test_connection", "start": "start", "stop": "stop"}
    if action not in acts:
        raise HTTPException(404, "Unknown action.")
    return _gpu(lambda g: getattr(g, acts[action])())


@app.get("/api/gpu/status")
def gpu_status():
    return _gpu(lambda g: g.status())


@app.post("/api/gpu/heartbeat")
def gpu_heartbeat():
    return _gpu(lambda g: g.heartbeat())


@app.post("/api/parts/{part_id}/run-job")
def part_run_job(part_id: int):
    """The Run button with the GPU engine on: the GPU engine when Ready, else this laptop; the ZIP is saved as the next version
    in the Results folder. Progress on GET .../sim-jobs/{id}."""
    from . import gpu_engine, sim_jobs
    register.part_detail(part_id, with_rm=False)
    user = auth.current() or {"username": register.user()}
    return sim_jobs.start(part_id, "run", lambda progress: gpu_engine.run_job(part_id, progress, user), register.user())


@app.get("/api/parts/{part_id}/results")
def part_results(part_id: int):
    from . import gpu_engine
    code = register.part_detail(part_id, with_rm=False).get("part_code") or f"part{part_id}"
    return {"folder": str(gpu_engine.results_folder(code)), "versions": gpu_engine.versions(code)}


@app.get("/api/parts/{part_id}/results/{name}")
def part_result_file(part_id: int, name: str):
    from . import gpu_engine
    code = register.part_detail(part_id, with_rm=False).get("part_code") or f"part{part_id}"
    p = gpu_engine.results_folder(code) / Path(name).name
    if p.suffix != ".zip" or not p.exists():
        raise HTTPException(404, "No such result.")
    return FileResponse(p, media_type="application/zip", filename=p.name)


@app.get("/api/output-packs")
def output_packs_list(project_id: Optional[int] = None, part_type: str = ""):
    """Output packs page: every part of your tool groups with its newest pack and all revisions."""
    return _pack(lambda m: m.listing(project_id, part_type))


@app.get("/api/parts/{part_id}/output-packs")
def part_output_packs(part_id: int):
    return _pack(lambda m: m.overview(part_id))


@app.post("/api/parts/{part_id}/output-packs")
def part_output_pack_start(part_id: int, data: Optional[dict] = None):
    """Make the next revision of the output pack in the background (one ZIP of every output; progress on GET)."""
    return _pack(lambda m: m.start(part_id, auth.current() or {"username": register.user()}, force=bool((data or {}).get("force"))))


@app.post("/api/parts/{part_id}/output-packs/{pack_id}/stop")
def part_output_pack_stop(part_id: int, pack_id: int):
    return _pack(lambda m: m.stop(part_id, pack_id))


@app.post("/api/parts/{part_id}/output-packs/{pack_id}/next")
def part_output_pack_next(part_id: int, pack_id: int):
    """Stage 77j: a waiting pack runs next (right after the one being made now)."""
    return _pack(lambda m: m.make_next(part_id, pack_id))


@app.put("/api/parts/{part_id}/output-packs/auto")
def part_output_pack_auto(part_id: int, data: dict):
    return _pack(lambda m: m.set_auto(part_id, bool(data.get("enabled"))))


@app.get("/api/parts/{part_id}/output-packs/{pack_id}/pack.zip")
def part_output_pack_zip(part_id: int, pack_id: int):
    data, name = _pack(lambda m: m.zip_file(part_id, pack_id))
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/parts/{part_id}/output-packs/{pack_id}/items/{n}")
def part_output_pack_item(part_id: int, pack_id: int, n: int, k: int = 0):
    import mimetypes
    data, name = _pack(lambda m: m.item_file(part_id, pack_id, n, k))
    media = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/import")
def import_page():
    return FileResponse(FRONTEND_DIR / "import.html")


@app.get("/help")
def help_page():
    return FileResponse(FRONTEND_DIR / "help.html")


# ---------- server mode: logins and roles (roadmap stage 17) ----------

from starlette.middleware.base import BaseHTTPMiddleware  # noqa: E402
from . import auth, scope  # noqa: E402


def _log_settings_change(request, response) -> None:
    """Master data and rate changes go to the activity log too (their own tables keep only the values)."""
    path = request.url.path
    if request.method in ("GET", "HEAD", "OPTIONS") or response.status_code >= 400:
        return
    entity = "master_data" if path.startswith(auth.MASTER_PATHS) else "rates" if path.startswith(auth.RATE_PATHS) else ""
    if not entity:
        return
    try:
        with projects_db.engine().begin() as conn:
            auth.log(conn, entity, 0, "saved", {"table": path.removeprefix("/api/"), "method": request.method})
    except Exception:  # the log must never break the save itself
        pass


class AuthMiddleware(BaseHTTPMiddleware):
    """Every page and API call needs a login (DTC_MODE=local: none). The first start, with no user yet, goes to /setup.
    Permissions (Admin → Users, roles & permissions) decide who may change what."""

    async def dispatch(self, request, call_next):
        path = request.url.path
        if not auth.server_mode() or not auth.needs_login(path):
            response = await call_next(request)
            if not auth.server_mode():
                _log_settings_change(request, response)
            return response
        from fastapi.responses import RedirectResponse
        if not auth.has_users():
            if path.startswith("/api/"):
                return JSONResponse({"detail": "No user yet: create the first admin on /setup.", "setup": True}, status_code=401)
            return RedirectResponse("/setup", status_code=303)
        user = auth.user_of(request.cookies.get(auth.COOKIE))
        if user is None:
            if path.startswith("/api/"):
                return JSONResponse({"detail": "Please log in."}, status_code=401)
            return RedirectResponse("/login", status_code=303)
        why = auth.allowed(user, request.method, path)
        if why:
            if path.startswith(auth.SECRET_PAGES):
                return RedirectResponse("/dashboard", status_code=303)
            return JSONResponse({"detail": why}, status_code=403)
        token = auth.set_current(user)
        why = scope.guard(path) or scope.write_guard(request.method, path)   # tool groups (stage 30), project access (R6-4a)
        if why:
            auth.reset(token)
            return JSONResponse({"detail": why}, status_code=403)
        session = auth.set_session(request.cookies.get(auth.COOKIE))
        try:
            response = await call_next(request)
            _log_settings_change(request, response)
            return response
        finally:
            auth.reset_session(session)
            auth.reset(token)



@app.exception_handler(auth.AuthError)
def auth_error_handler(_, exc: auth.AuthError):
    return JSONResponse({"detail": str(exc)}, status_code=exc.status)


@app.exception_handler(step_revs.Blocked)
async def _blocked(request, exc):
    """Stage 78b: a failed check blocks the Tool BOM, cost files and output pack until Fix or Go with risk."""
    return JSONResponse({"detail": str(exc), "blocked": exc.gate}, status_code=409)


@app.get("/api/parts/{part_id}/steps")
def part_steps(part_id: int):
    """Stage 78b, the Revisions tab: every step of the part's flow with its state now (Pass / Watch / Fail / Risk / Out of date
    / Not run / N/A), its latest revision and all earlier ones, the set revisions (output packs), the gate, the auto re-run."""
    register.part_detail(part_id, with_rm=False)
    return step_revs.status(part_id)


def _step_view(part_id: int, make):
    from . import step_view
    register.part_detail(part_id, with_rm=False)
    try:
        return make(step_view)
    except step_view.ViewError as exc:
        raise HTTPException(404, str(exc)) from None


@app.get("/api/parts/{part_id}/step-files")
def part_step_downloads(part_id: int):
    """Owner, 2 Jan 2027: every file of each ticked step (video, PDF, STEP / CAD, Excel), for the step list on the part page."""
    from . import output_pack
    register.part_detail(part_id, with_rm=False)
    return output_pack.step_downloads(part_id)


@app.get("/api/parts/{part_id}/steps/{step}/latest")
def part_step_latest(part_id: int, step: str):
    """The newest stored revision of a step, from the database only (at once, also while the present state is worked out)."""
    return _step_view(part_id, lambda v: v.latest(part_id, step))


@app.get("/api/parts/{part_id}/steps/{step}/decision")
def part_step_decision(part_id: int, step: str):
    """Box 4 of a step (owner, 2 Jan 2027, rule 2): the points found, the dropdown choices and the decision of this revision."""
    from . import step_decide
    register.part_detail(part_id, with_rm=False)
    try:
        return step_decide.table(part_id, step)
    except step_decide.DecideError as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/api/parts/{part_id}/steps/{step}/decision")
def part_step_decide(part_id: int, step: str, data: dict):
    """Apply the decision table: {rows: [{key, choice, reason}]} for every point. OK or Go with risk on all = the step is done."""
    from . import fea_decisions, step_decide
    register.part_detail(part_id, with_rm=False)
    try:
        return step_decide.decide(part_id, step, list((data or {}).get("rows") or []), auth.current() or {"username": register.user()})
    except (step_decide.DecideError, fea_decisions.DecisionError, step_revs.StepError) as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/steps/{step}/compare")
def part_step_compare(part_id: int, step: str, a: int, b: int):
    """Two revisions of a step side by side: the numbers, and the lines that differ."""
    return _step_view(part_id, lambda v: v.compare(part_id, step, a, b))


@app.get("/api/parts/{part_id}/steps/{step}/{rev}/files")
def part_step_old_files(part_id: int, step: str, rev: int):
    """The files kept from the time this revision was the current one (saved files, output packs)."""
    return _step_view(part_id, lambda v: v.old_files(part_id, step, rev))


@app.get("/api/parts/{part_id}/steps/{step}/{rev}")
def part_step_view(part_id: int, step: str, rev: int):
    """One revision of a step as it was, read only (an Obsolete one is viewed and downloaded, never edited)."""
    from . import step_view
    register.part_detail(part_id, with_rm=False)
    try:
        return step_view.view(part_id, step, rev)
    except step_view.ViewError as exc:
        raise HTTPException(404, str(exc)) from None


@app.get("/api/parts/{part_id}/steps/{step}/{rev}/report.pdf")
def part_step_report(part_id: int, step: str, rev: int):
    from . import step_view
    register.part_detail(part_id, with_rm=False)
    try:
        data, name = step_view.report(part_id, step, rev)
    except step_view.ViewError as exc:
        raise HTTPException(404, str(exc)) from None
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/parts/{part_id}/steps/tool_design/{rev}/file/{kind}")
def part_step_design_file(part_id: int, rev: int, kind: str, die: Optional[str] = None):
    """3D viewer (html), STEP, STL, drawing set (pdf) or picture (png) of an earlier tool design; OBSOLETE in its name and pages."""
    from . import step_view
    register.part_detail(part_id, with_rm=False)
    try:
        data, media, name = step_view.file(part_id, rev, kind, die)
    except step_view.ViewError as exc:
        raise HTTPException(404, str(exc)) from None
    disp = "inline" if kind in ("png", "html") else "attachment"
    return Response(data, media_type=media, headers={"Content-Disposition": f'{disp}; filename="{name}"'})


@app.get("/api/parts/{part_id}/steps/stage_drawings/{rev}/file/{name}")
def part_step_stage_file(part_id: int, rev: int, name: str):
    """all.pdf, all.zip or the picture of a stage (1.png) of an earlier revision of the stage drawings; OBSOLETE in its name and pages."""
    from . import step_view
    register.part_detail(part_id, with_rm=False)
    try:
        data, media, fname = step_view.stage_file(part_id, rev, name)
    except step_view.ViewError as exc:
        raise HTTPException(404, str(exc)) from None
    return Response(data, media_type=media, headers={"Content-Disposition": f'{"inline" if media == "image/png" else "attachment"}; filename="{fname}"'})


@app.get("/api/parts/{part_id}/revisions.pdf")
def part_revisions_pdf(part_id: int):
    """The Revisions tab as a PDF: steps, revisions, risks (red), set revisions."""
    from . import step_report
    register.part_detail(part_id, with_rm=False)
    data, name = step_report.pdf(part_id)
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/parts/{part_id}/steps/run")
def part_steps_run(part_id: int):
    """Run the out-of-date steps now, in the background (also when automatic runs are switched off)."""
    from . import step_runner
    register.part_detail(part_id, with_rm=False)
    return step_runner.start(part_id, "asked for on the Revisions tab", force=True)


@app.get("/api/parts/{part_id}/next-rev/sim2")
def part_next_rev(part_id: int):
    """Next Rev. of Simulation 2: where the gate is and how it can be changed."""
    from . import next_rev
    return _design_error(lambda: next_rev.state(part_id))


@app.post("/api/parts/{part_id}/next-rev/{step}")
def part_next_rev_save(part_id: int, step: str, data: dict):
    """sim2: {dx, dy, gates} = the next tool design revision (its simulation is started by the page); sim1: {material}."""
    from . import next_rev
    if step not in ("sim1", "sim2"):
        raise HTTPException(404, "Next Rev. is for Simulation 1 and Simulation 2.")
    try:
        return _design_error(lambda: (next_rev.save_material if step == "sim1" else next_rev.save_gate)(part_id, data or {}))
    except next_rev.NextRevError as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/parts/{part_id}/gate")
def part_gate(part_id: int):
    """Which failed checks keep the Tool BOM, cost files and output pack blocked now."""
    register.part_detail(part_id, with_rm=False)
    return step_revs.gate(part_id)


@app.post("/api/parts/{part_id}/steps/{step}/risk")
def part_step_risk(part_id: int, step: str, data: dict):
    """Go with risk on a failed check: a written reason, by any logged-in user; kept for ever."""
    register.part_detail(part_id, with_rm=False)
    try:
        return step_revs.go_with_risk(part_id, step, str((data or {}).get("reason") or ""), auth.current() or {"username": register.user()})
    except step_revs.StepError as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/api/parts/{part_id}/steps/{step}/fix")
def part_step_fix(part_id: int, step: str, data: Optional[dict] = None):
    """Fix a failed check: no output; the part goes back into the loop (the answer says where the fix is made)."""
    register.part_detail(part_id, with_rm=False)
    try:
        return step_revs.fix(part_id, step, str((data or {}).get("note") or ""), auth.current() or {"username": register.user()})
    except step_revs.StepError as exc:
        raise HTTPException(400, str(exc)) from None


@app.on_event("startup")
async def _more_request_threads():
    # stage 77m: one slow page (a big list, a file) must not keep the quick ones waiting
    try:
        import anyio.to_thread
        limiter = anyio.to_thread.current_default_thread_limiter()
        limiter.total_tokens = max(limiter.total_tokens, 100)
    except Exception:  # noqa: BLE001 - never stops the app
        pass


@app.on_event("startup")
def _server_startup():
    if auth.server_mode():
        projects_db.engine()
        auth.bootstrap_admin()       # optional: first admin from DTC_ADMIN_PASSWORD; otherwise /setup asks for it
    try:                                                         # GPU settings of an older version → DTC_Data/config, once
        from . import gpu_engine
        gpu_engine.load()
    except Exception:  # noqa: BLE001 - never stops the app
        pass
    try:                                                         # stage 60: fin dies of the old Fin dies page → fin parts
        from . import fin_part
        fin_part.move_saved_fin_dies()
    except Exception:  # noqa: BLE001 - never stops the app; the page /fin-dies redirects to Parts either way
        pass
    if os.environ.get("DTC_AUTO_RATES", "").strip() == "1":     # Windows kit: monthly rate update once per new month
        from . import auto_rates
        auto_rates.start_in_background()
    try:                                                         # stage 78b: out-of-date steps run again by themselves
        from . import step_runner
        step_runner.ensure_watcher()
    except Exception:  # noqa: BLE001 - never stops the app
        pass
    try:
        cost_later.resume()                                      # imported parts whose costs were not ready when the app was closed
    except Exception:  # noqa: BLE001 - never stops the app
        pass
    if os.environ.get("DTC_OUTPUT_PACKS", "1").strip() != "0":  # stage 66: packs cut short by a restart run again
        try:
            from . import output_pack
            output_pack.resume()
        except Exception:  # noqa: BLE001 - never stops the app
            pass


class LoginIn(BaseModel):
    username: str
    password: str


@app.post("/api/auth/login")
def auth_login(inp: LoginIn):
    token, user = auth.login(inp.username, inp.password)
    res = JSONResponse({"user": user})
    res.set_cookie(auth.COOKIE, token, httponly=True, samesite="lax", max_age=auth.SESSION_HOURS * 3600,
                   secure=os.environ.get("DTC_COOKIE_SECURE", "").lower() in ("1", "true", "yes"))
    return res


@app.post("/api/auth/logout")
def auth_logout(request: Request):
    auth.logout(request.cookies.get(auth.COOKIE))
    res = JSONResponse({"ok": True})
    res.delete_cookie(auth.COOKIE)
    return res


@app.get("/api/auth/me")
def auth_me():
    u = auth.current()
    return {"mode": "server" if auth.server_mode() else "local", "user": u, "version": APP_VERSION,
            "permissions": auth.effective_permissions(u)}


@app.post("/api/auth/password")
def auth_password(data: dict):
    auth.change_password(auth.current(), data.get("old", ""), data.get("new", ""))
    return {"ok": True}


@app.get("/api/server/health")
def server_health():
    """Mode, database kind and storage check, for a load balancer or a quick look. No data is shown."""
    url = projects_db.database_url()
    storage = register_setup.storage_root()
    try:
        storage.mkdir(parents=True, exist_ok=True)
        probe = storage / ".write-test"
        probe.write_text("ok")
        probe.unlink()
        writable = True
    except OSError:
        writable = False
    return {"mode": "server" if auth.server_mode() else "local", "database": url.split(":", 1)[0].split("+")[0], "storage_writable": writable}


@app.get("/api/users")
def users_list():
    """Admin only (auth.ADMIN_PREFIXES): every login ID with its password (None = not known, set before 21 Dec 2026)."""
    return auth.list_users(with_passwords=True)


@app.post("/api/users")
def users_create(data: dict):
    return auth.create_user(data.get("username", ""), data.get("password", ""), data.get("role", "engineer"), data.get("name", ""),
                            data.get("groups") or [])


@app.put("/api/users/{uid}")
def users_update(uid: int, data: dict):
    return auth.update_user(uid, data, auth.current())


@app.delete("/api/users/{uid}")
def users_delete(uid: int):
    return auth.delete_user(uid, auth.current())


@app.post("/api/auth/setup")
def auth_setup(data: dict):
    """First start: create the first admin and log in."""
    auth.setup_first_admin(data.get("username", ""), data.get("password", ""), data.get("name", ""))
    return auth_login(LoginIn(username=data.get("username", ""), password=data.get("password", "")))


@app.get("/login")
def login_page():
    from fastapi.responses import RedirectResponse
    if auth.server_mode() and not auth.has_users():
        return RedirectResponse("/setup", status_code=303)
    return FileResponse(FRONTEND_DIR / "login.html")


@app.get("/setup")
def setup_page():
    from fastapi.responses import RedirectResponse
    if auth.has_users():
        return RedirectResponse("/login", status_code=303)
    return FileResponse(FRONTEND_DIR / "setup.html")


@app.get("/users")
def users_page():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/admin", status_code=303)


# ---------- admin page (roadmap stage 22) ----------

@app.get("/admin")
def admin_page():
    return FileResponse(FRONTEND_DIR / "admin.html")


@app.get("/api/admin/permissions")
def admin_permissions():
    auth.require("admin")
    me = auth.current()
    return {"roles": list(auth.ROLES), "groups": [{"key": g, "label": scope.LABELS[g]} for g in scope.GROUPS], "permissions": auth.permissions(), "me": me,
            "mine": auth.effective_permissions(me)}


@app.put("/api/admin/permissions")
def admin_permissions_save(data: dict):
    auth.require("admin")
    return {"permissions": auth.save_permissions(data.get("permissions", []), auth.current())}


@app.get("/api/admin/users/{uid}/permissions")
def admin_user_permissions(uid: int):
    auth.require("admin")
    user = auth.get_user(uid)
    overrides = auth.user_overrides(uid)
    return {"user_id": uid, "overrides": overrides, "effective": auth.effective_permissions(user)}


@app.put("/api/admin/users/{uid}/permissions")
def admin_user_permissions_save(uid: int, data: dict):
    auth.require("admin")
    rows = data.get("overrides", [])
    if not isinstance(rows, list):
        raise HTTPException(400, "Overrides must be a list.")
    return {"user_id": uid, "overrides": auth.save_user_overrides(uid, rows, auth.current())}


def _activity_filters(entity, user, q, date_from, date_to):
    for d in (date_from, date_to):
        if d:
            try:
                datetime.strptime(d, "%Y-%m-%d")
            except ValueError:
                raise HTTPException(400, f"Date '{d}' must look like 2026-10-25.") from None
    return dict(entity=entity, user=user, q=q, date_from=date_from, date_to=date_to)


@app.get("/api/admin/activity")
def admin_activity(entity: str = "", user: str = "", q: str = "", date_from: str = "", date_to: str = "",
                   limit: int = 200, offset: int = 0):
    from . import admin
    return admin.activity(**_activity_filters(entity, user, q, date_from, date_to), limit=min(limit, 2000), offset=offset)


@app.get("/api/admin/activity.xlsx")
def admin_activity_xlsx(entity: str = "", user: str = "", q: str = "", date_from: str = "", date_to: str = ""):
    from . import admin
    return _xlsx(admin.activity_excel(**_activity_filters(entity, user, q, date_from, date_to)), "activity_log.xlsx")


@app.get("/api/admin/backups")
def admin_backups():
    from . import admin
    return admin.backups()


@app.post("/api/admin/backups")
def admin_backup_now():
    from . import admin
    return admin.make_backup()


@app.post("/api/admin/update")
def admin_update(background_tasks: BackgroundTasks):
    from . import admin, server_control
    if not auth.server_mode():
        raise HTTPException(403, "App updates require a logged-in server-mode user.")
    try:
        result = admin.start_windows_update()
    except admin.AdminError as exc:
        raise HTTPException(503, str(exc)) from exc
    background_tasks.add_task(server_control.request_shutdown)
    return result


@app.get("/api/admin/backups/{name}")
def admin_backup_download(name: str):
    from . import admin
    try:
        return FileResponse(admin.backup_file(name), media_type="application/zip", filename=name)
    except admin.AdminError as exc:
        raise HTTPException(404, str(exc)) from None


@app.get("/api/admin/auto-rates")
def admin_auto_rates():
    """Monthly automatic country rate update (stage 52): last run and the log."""
    auth.require("admin")
    from . import auto_rates, rate_update
    return auto_rates.status() | {"runs": [r for r in rate_update.runs(60) if r["source"] == "Auto monthly update"][:12]}


@app.post("/api/admin/auto-rates/run")
def admin_auto_rates_run():
    auth.require("admin")
    from . import auto_rates
    if auto_rates.status()["running"]:
        raise HTTPException(409, "An update is already running.")
    import threading
    who = register.user()
    threading.Thread(target=auto_rates.run, kwargs={"user": who}, name="auto-rates", daemon=True).start()
    return {"started": True}


@app.get("/api/admin/about")
def admin_about():
    from . import admin
    return admin.about()


# ---------- AI assistant (roadmap stage 36) ----------

from . import bot  # noqa: E402


@app.exception_handler(bot.BotError)
def bot_error_handler(_, exc: bot.BotError):
    return JSONResponse({"detail": str(exc)}, status_code=exc.status)


@app.get("/api/admin/bot")
def admin_bot_settings():
    auth.require("admin")
    return bot.settings()


@app.put("/api/admin/bot")
def admin_bot_save(data: dict):
    auth.require("admin")
    return bot.save_settings(data)


@app.post("/api/admin/bot/test")
async def admin_bot_test():
    auth.require("admin")
    return await bot.check_key()


@app.get("/api/bot/status")
def bot_status():
    return bot.status()


class BotTurn(BaseModel):
    role: str
    text: str = ""


class BotQuestion(BaseModel):
    question: str
    history: list[BotTurn] = []
    page: str = ""


@app.post("/api/bot/chat")
async def bot_chat(inp: BotQuestion, request: Request):
    return await bot.chat(app, inp.question, [t.model_dump() for t in inp.history], inp.page[:300],
                          request.cookies.get(auth.COOKIE, ""))


# ---------- suppliers (roadmap stage 22) ----------

@app.get("/suppliers")
def suppliers_page():
    """The Suppliers page was removed (stage 50); its data stays in the database (API below)."""
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/parts", status_code=303)


@app.get("/api/suppliers")
def suppliers_list(q: str = "", status: str = "", country: str = "", commodity: str = ""):
    from . import suppliers
    return {"suppliers": suppliers.search(q, status, country, commodity), "statuses": suppliers.settings()["statuses"]}


@app.get("/api/suppliers/export.xlsx")
def suppliers_export():
    from . import suppliers
    return _xlsx(suppliers.to_excel(), "suppliers.xlsx")


@app.post("/api/suppliers")
def suppliers_create(data: dict):
    from . import suppliers
    return suppliers.create(data)


@app.get("/api/suppliers/{sid}")
def suppliers_get(sid: int):
    from . import suppliers
    return suppliers.get(sid)


@app.put("/api/suppliers/{sid}")
def suppliers_update(sid: int, data: dict):
    from . import suppliers
    return suppliers.update(sid, data)


@app.delete("/api/suppliers/{sid}")
def suppliers_delete(sid: int):
    from . import suppliers
    return suppliers.delete(sid)


# ---------- tool BOM: grades, standard parts, your changes (roadmap stage 23) ----------

# ---------- editing from the traceability panel (roadmap stage 24) ----------

@app.put("/api/parts/{part_id}/trace-override")
def parts_trace_override(part_id: int, data: dict):
    """This part only: {scope: rm | tool | piece, node, value | formula, note}; {reset: true} removes your change."""
    from . import trace_edit
    if data.get("reset"):
        return trace_edit.reset_override(part_id, data.get("scope", ""), data.get("node", ""))
    return trace_edit.set_override(part_id, data.get("scope", ""), data.get("node", ""), data.get("value"),
                                   data.get("formula"), data.get("note", ""))


@app.post("/api/trace/save-default")
def trace_save_default(data: dict):
    """For the future: {ref | rate, value | formula, note} corrects the master-data row or adds a rate version."""
    from . import trace_edit
    return trace_edit.save_default(data.get("ref"), data.get("rate"), data.get("value"), data.get("formula"), data.get("note", ""))


@app.post("/api/master-rows/{store}/{table}")
def master_row_add(store: str, table: str, data: dict):
    from . import trace_edit
    return trace_edit.add_row(store, table, data.get("row") or {})


@app.get("/api/tool-bom/choices")
def tool_bom_choices():
    return register.bom_choices()


@app.put("/api/parts/{part_id}/tool-bom")
def parts_tool_bom(part_id: int, data: dict):
    """One BOM line: {key, line: {grade, make, qty, price_each, std_part}, as_default}. An empty line = back to suggested."""
    key = str(data.get("key") or "").strip()
    if not key:
        raise HTTPException(400, "Which BOM line? (key)")
    if data.get("as_default"):
        auth.require_perm("edit_master_data")
    return register.save_bom_line(part_id, key, data.get("line") or {}, bool(data.get("as_default")))


@app.put("/api/parts/{part_id}/tool-bom/grade")
def parts_tool_bom_grade(part_id: int, data: dict):
    """{keys: [BOM line keys], grade}: one steel grade for these lines (other changes of the lines stay)."""
    return register.set_bom_grade(part_id, data.get("keys") or [], str(data.get("grade") or "").strip())


@app.get("/api/tool-bom/grade-prices")
def tool_bom_grade_prices(country: str = "IN", as_of: Optional[str] = None):
    return register.grade_prices(country.upper(), as_of)


@app.post("/api/tool-materials")
def tool_material_add(data: dict):
    return register.add_tool_material(data)


@app.post("/api/standard-parts")
def standard_part_add(data: dict):
    return register.add_standard_part(data)


@app.get("/api/parts/{part_id}/suppliers")
def part_suppliers_get(part_id: int):
    from . import suppliers
    return suppliers.part_suppliers(part_id)


@app.post("/api/parts/{part_id}/suppliers")
def part_suppliers_add(part_id: int, data: dict):
    from . import suppliers
    return suppliers.link(part_id, data)


@app.put("/api/parts/{part_id}/suppliers/{link_id}")
def part_suppliers_edit(part_id: int, link_id: int, data: dict):
    from . import suppliers
    return suppliers.update_link(part_id, link_id, data)


@app.delete("/api/parts/{part_id}/suppliers/{link_id}")
def part_suppliers_remove(part_id: int, link_id: int):
    from . import suppliers
    return suppliers.unlink(part_id, link_id)


_STEP_PATH = re.compile(r"^/api/parts/(\d+)/(design-analysis|sheet-layout|stage-drawings|crack-check|simulation|tool-design|rm-cost|tool-cost|"
                        r"fea/fix|correction|forging/fill|cavities|machine|piece-cost)$")


@app.middleware("http")
async def record_step_revisions(request: Request, call_next):
    """Stage 78b: a step's result is recorded as a step revision the moment it is made (kept for ever), not only when the
    Revisions tab is opened - e.g. tool design Rev00 → Rev01 → Rev02 of two FEA corrections are all kept."""
    from starlette.concurrency import run_in_threadpool
    response = await call_next(request)
    m = _STEP_PATH.match(request.url.path)
    if m and 200 <= response.status_code < 300 and request.method in ("GET", "POST", "PUT"):
        await run_in_threadpool(step_revs.record_quiet, int(m.group(1)))
    return response


@app.middleware("http")
async def brand_downloads(request: Request, call_next):
    """Logo and company name on every Excel and PDF (and ZIP of them) the software hands out (stage 35; branding.py)."""
    from . import branding
    response = await call_next(request)
    kind = branding.MEDIA.get((response.headers.get("content-type") or "").split(";")[0].strip())
    path = request.url.path
    if not kind or not path.startswith("/api/") or response.status_code != 200:
        return response
    body = b"".join([chunk async for chunk in response.body_iterator])
    body = branding.stamp(body, "x." + kind, upload=any(path.endswith(x) for x in branding.UPLOAD))   # stage 67
    headers = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
    return Response(body, status_code=200, headers=headers, media_type=response.headers.get("content-type"))


@app.middleware("http")
async def saved_part_files(request: Request, call_next):
    """Every file made for a part is saved with a revision and handed out again while its data has not changed, also after
    a restart (stage 47; saved_files.py). Outside the branding, so the saved file carries the logo; inside the login and
    tool-group checks (AuthMiddleware is added last, so it runs first)."""
    from starlette.concurrency import run_in_threadpool
    from . import register, saved_files
    m = saved_files.PART_PATH.match(request.url.path)
    if request.method != "GET" or not m or not saved_files.is_saved_path(m.group(2)):
        return await call_next(request)
    pid, key = int(m.group(1)), saved_files.file_key(m.group(2), request.url.query)
    fresh = "fresh=1" in (request.url.query or "").split("&")          # "Make again" (stage 74c)
    hit = None if fresh else await run_in_threadpool(saved_files.find, pid, key)
    if hit:
        row, data = hit
        return Response(data, media_type=row["media_type"] or None, headers={
            "Content-Disposition": f'{row["disposition"]}; filename="{row["filename"]}"',
            "X-DTC-Saved": f'rev {row["rev_no"]} of {row["created_at"]:%Y-%m-%d %H:%M}'})
    response = await call_next(request)
    media = response.headers.get("content-type") or ""
    if response.status_code != 200 or media.startswith("application/json"):
        return response
    body = b"".join([chunk async for chunk in response.body_iterator])
    cd = response.headers.get("content-disposition") or ""
    fm = re.search(r'filename="?([^";]+)"?', cd)
    name = fm.group(1) if fm else m.group(2).rsplit("/", 1)[-1]
    disp = "inline" if cd.startswith("inline") or not cd else "attachment"
    user = register.user()
    row = await run_in_threadpool(saved_files.save, pid, key, body, media, name, disp, user)
    headers = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
    if row:
        headers["X-DTC-Saved"] = f'rev {row["rev_no"]} (new)'
    return Response(body, status_code=200, headers=headers, media_type=media or None)


@app.middleware("http")
async def always_the_new_page(request: Request, call_next):
    """The browser asks for every page, script and style again (an unchanged one costs only a short "not changed" answer).
    Without this rule it kept the scripts of the version before an update: buttons that were removed still showed."""
    response = await call_next(request)
    path = request.url.path
    if path.startswith(("/static/", "/theme/")) or (response.headers.get("content-type") or "").startswith("text/html"):
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


# the login and the tool-group checks run before everything else (the last middleware added runs first)
app.add_middleware(AuthMiddleware)

app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
app.mount("/theme", StaticFiles(directory=THEME_DIR), name="theme")
