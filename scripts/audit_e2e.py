"""End-to-end audit of the whole tool, as a user would go: upload the 3D file, register the part, RM cost, tool cost,
simulation, tool design and drawings, machine, process parameters, part cost, country comparison, PO pack, project
dashboard and leader view, exports, logins. Every tool group at low and high volume, plus large parts.

    python scripts/audit_e2e.py                 # report to docs/audit_e2e_report.md
    python scripts/audit_e2e.py --only plastic  # cases whose name contains 'plastic'

Runs on temporary copies of the master data and an empty project database (your data is never touched).
A finding is: a server error, a file that does not open (PDF, Excel, DXF, STEP, ZIP), a cost that is zero / negative / NaN,
an answer slower than SLOW seconds, or "not applicable" (400) where the feature should apply.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import shutil
import sys
import tempfile
import time
import traceback
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SAMPLES = ROOT / "samples"
SLOW = 60.0

# name, file, material, process, annual volume (None = default), expected part type
CASES = [
    ("plastic_low", "plastic_cover.step", "ABS", "injection_moulding", 20000, "plastic"),
    ("plastic_high", "plastic_cover.step", "PP (polypropylene)", "injection_moulding", 3000000, "plastic"),
    ("plastic_large", "large_plastic_tub.step", "PP (polypropylene)", "injection_moulding", 50000, "plastic"),
    ("insert_moulding", "insert_moulded_housing.step", "PA66 GF30", "insert_moulding", 100000, "plastic"),
    ("diecast_low", "plastic_cover.step", "Aluminium ADC12 / A383", "die_casting", 10000, "die_casting"),
    ("diecast_high", "plastic_cover.step", "Aluminium A380", "die_casting", 1000000, "die_casting"),
    ("foundry", "plastic_cover.step", "Grey cast iron FG260", "foundry", 20000, "foundry"),
    ("sheet_multistage", "example_bracket_revA.step", "Galvanised steel GI", "sheet_metal_multistage", 20000, "sheet_metal"),
    ("sheet_progressive_high", "sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_progressive", 2000000, "sheet_metal"),
    ("sheet_drawn_large", "large_sheet_tray.step", "CRCA D513 EDD (deep drawing)", "sheet_metal_multistage", 50000, "sheet_metal"),
    ("sheet_channel_large", "large_sheet_channel.step", "Mild steel CRCA / HR", "sheet_metal_multistage", 30000, "sheet_metal"),
    ("eps", "plastic_cover.step", "EPS bead grade S (20 kg/m3)", "eps_moulding", 100000, "eps"),
    ("blow", "pet_bottle.step", "PET bottle grade (IV 0.80)", "stretch_blow_moulding", 5000000, "blow"),
    ("machined_shaft", "machined_shaft.step", "Carbon steel EN8 (C45) bar", "machined", 20000, "machined"),
    ("machined_block", "machined_block.step", "Aluminium 6061-T6 bar", "machined", 5000, "machined"),
    ("forging_hot_flange", "forged_flange.step", "C45 (EN8) forging steel", "forging_hot_closed", 50000, "forging"),
    ("forging_cold_shaft", "machined_shaft.step", "SAE 1010 cold heading wire", "forging_cold", 500000, "forging"),
]
TOOL_TYPES = ("plastic", "die_casting", "foundry", "sheet_metal", "eps", "blow")      # moulds and dies (detailed tool design)
MOULD_TYPES = ("plastic", "die_casting", "eps", "blow", "foundry")


def _env(tmp: Path) -> None:
    from backend.app import costing_db, master_data
    shutil.copy(master_data.DEFAULT_PATH, tmp / "master_data.xlsx")
    shutil.copy(costing_db.DEFAULT_PATH, tmp / "costing_db.sqlite")
    os.environ.update({"MASTER_DATA_PATH": str(tmp / "master_data.xlsx"), "COSTING_DB_PATH": str(tmp / "costing_db.sqlite"),
                       "DATABASE_URL": f"sqlite:///{tmp / 'projects.sqlite'}", "DTC_STORAGE_FOLDER": str(tmp / "storage"),
                       "DTC_BACKUP_FOLDER": str(tmp / "backups"), "DTC_MODE": "local"})


def _bad_numbers(obj, path="") -> list[str]:
    out = []
    if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
        out.append(path or "value")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out += _bad_numbers(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj[:200]):
            out += _bad_numbers(v, f"{path}[{i}]")
    return out


def _check_file(kind: str, content: bytes) -> str | None:
    """None if the file opens, else what is wrong."""
    try:
        if kind == "pdf":
            from pypdf import PdfReader
            if not content.startswith(b"%PDF") or not PdfReader(io.BytesIO(content)).pages:
                return "PDF does not open"
        elif kind == "xlsx":
            from openpyxl import load_workbook
            load_workbook(io.BytesIO(content))
        elif kind == "dxf":
            import ezdxf
            ezdxf.read(io.StringIO(content.decode("utf-8", "replace")))
        elif kind == "step":
            if not content.startswith(b"ISO-10303-21"):
                return "STEP header missing"
        elif kind == "zip":
            z = zipfile.ZipFile(io.BytesIO(content))
            bad = z.testzip()
            if bad:
                return f"ZIP member {bad} is corrupt"
            for n in z.namelist():
                ext = n.rsplit(".", 1)[-1].lower()
                if ext in ("pdf", "xlsx", "dxf", "step"):
                    why = _check_file(ext, z.read(n))
                    if why:
                        return f"{n}: {why}"
        elif kind == "png":
            if not content.startswith(b"\x89PNG"):
                return "PNG header missing"
        elif kind in ("mp4", "gif"):
            if len(content) < 1000:
                return "video too small"
    except Exception as exc:                                    # noqa: BLE001
        return f"{kind} does not open: {exc}"
    return None


class Audit:
    def __init__(self, client):
        self.c = client
        self.rows: list[dict] = []          # every call
        self.findings: list[dict] = []

    def call(self, case: str, method: str, url: str, expect: str = "ok", file_kind: str | None = None, **kw):
        """expect: ok (must be 200), any (200 or a 400 with a message), na (400 expected)."""
        t0 = time.time()
        try:
            r = getattr(self.c, method)(url, **kw)
            dt = time.time() - t0
            status, body = r.status_code, r
        except Exception:                                       # noqa: BLE001  (server error raised by the test client)
            dt = time.time() - t0
            self._find(case, url, "server error (exception)", traceback.format_exc().strip().splitlines()[-1])
            self.rows.append({"case": case, "url": url, "status": "EXC", "s": round(dt, 1)})
            return None
        self.rows.append({"case": case, "url": url, "status": status, "s": round(dt, 1)})
        if dt > SLOW:
            self._find(case, url, "slow", f"{dt:.0f} s")
        if status >= 500:
            self._find(case, url, f"HTTP {status}", r.text[:300])
            return None
        if status != 200:
            msg = ""
            try:
                msg = r.json().get("detail", "")
            except Exception:                                   # noqa: BLE001
                msg = r.text[:200]
            if expect == "ok":
                self._find(case, url, f"HTTP {status} where it should work", str(msg)[:300])
            elif not msg:
                self._find(case, url, f"HTTP {status} without a message", "")
            return None
        if expect == "na":
            self._find(case, url, "works where 'not applicable' was expected", "")
        if file_kind:
            why = _check_file(file_kind, body.content)
            if why:
                self._find(case, url, "broken file", why)
        elif "json" in (r.headers.get("content-type") or ""):
            data = r.json()
            bad = _bad_numbers(data)
            if bad:
                self._find(case, url, "NaN / infinite number", ", ".join(bad[:5]))
            return data
        return body

    def _find(self, case, url, what, detail):
        self.findings.append({"case": case, "url": url, "what": what, "detail": detail})


def _positive(audit, case, label, value):
    if value is None or not isinstance(value, (int, float)) or value <= 0 or math.isnan(value):
        audit._find(case, label, "cost missing / not positive", repr(value))


def run_case(a: Audit, name, file, material, process, volume, ptype) -> dict:
    c = a.c
    proj = c.post("/api/projects", json={"code": name.upper().replace("_", "-")[:18], "name": f"Audit {name}"}).json()
    with open(SAMPLES / file, "rb") as fh:
        m = a.call(name, "post", "/api/import/step", files={"file": (file, fh)})
    if not m:
        return {"case": name, "ok": False}
    code = f"{name.upper().replace('_', '-')[:14]}-1"
    # an assembly in the file (e.g. the insert-moulded housing): cost the moulded body the import suggests for this process
    key = next((k for k, v in m["defs"].items() if not v["is_assembly"] and (v.get("suggestion") or {}).get("process") == process), m["root"])
    r = a.call(name, "post", f"/api/import/{m['token']}/commit",
               json={"project_id": proj["id"], "items": {key: {"material": material, "process": process, "part_code": code}}})
    if not r:
        return {"case": name, "ok": False}
    found = [x for x in c.get("/api/parts", params={"q": code, "limit": 50}).json()["rows"] if x["part_code"] == code]
    pid = found[0]["id"] if found else r["part_ids"][0]      # the import also registers the assemblies above the part
    if volume:
        a.call(name, "put", f"/api/parts/{pid}", json={"annual_volume": volume})
    tool = ptype in TOOL_TYPES
    mould = ptype in MOULD_TYPES
    sheet = ptype == "sheet_metal"
    P = f"/api/parts/{pid}"
    out = {"case": name, "part_id": pid, "ok": True}
    d = a.call(name, "get", P)
    a.call(name, "get", f"{P}/trace")
    rx = "ok" if ptype else "any"              # bought-out / assembly: no RM of their own
    a.call(name, "post", f"{P}/rm-cost", json={}, expect=rx)
    a.call(name, "get", f"{P}/rm-cost/trace", expect=rx)
    a.call(name, "get", f"{P}/rm-cost/export.xlsx", expect=rx, file_kind="xlsx")
    a.call(name, "get", f"{P}/rm-cost/export.pdf", expect=rx, file_kind="pdf")
    a.call(name, "get", f"{P}/concept", expect="ok" if mould else "any")
    a.call(name, "get", f"{P}/design-loop")
    costed_tool = tool or ptype in ("machined", "forging")   # machining & fixture (stage 37) / forging & die (stage 71a) stored as the tool cost
    tc = a.call(name, "post", f"{P}/tool-cost", json={}, expect="ok" if costed_tool else "any")
    a.call(name, "get", f"{P}/tool-cost/trace", expect="ok" if costed_tool else "any")
    a.call(name, "get", f"{P}/tool-cost/export.xlsx", expect="ok" if costed_tool else "any", file_kind="xlsx")
    a.call(name, "get", f"{P}/tool-cost/export.pdf", expect="ok" if costed_tool else "any", file_kind="pdf")
    sim = a.call(name, "get", f"{P}/simulation", expect="ok" if mould else "any")
    if mould:
        a.call(name, "get", f"{P}/simulation/report.pdf", file_kind="pdf")
    if sheet:
        a.call(name, "get", f"{P}/sheet-tools")
        a.call(name, "get", f"{P}/sheet-layout")
        for k, fk in (("blank.dxf", "dxf"), ("strip.dxf", "dxf"), ("tool-pack.pdf", "pdf")):
            a.call(name, "get", f"{P}/sheet-layout/{k}", file_kind=fk)
        a.call(name, "get", f"{P}/forming-simulation.pdf", file_kind="pdf")
        cmp = a.call(name, "get", f"{P}/sheet-compare")          # stage 41: progressive die vs stage dies
        if cmp:
            for mode, err in cmp["errors"].items():      # a die type may not fit (e.g. no die set for a large progressive die)
                if not err or err.count(":") > 1 and err.split(":")[0] == err.split(":")[1].strip():
                    a._find(name, "sheet-compare", f"{mode} not costed without a clear message", err)
            if not cmp["modes"]:
                a._find(name, "sheet-compare", "neither die type costed", repr(cmp["errors"]))
            for mode, x in cmp["modes"].items():
                nm = x["named"]
                if abs(x["value"] - (nm["ex_works"] + nm["amortisation"])) > 1e-6 * max(1, x["value"]):
                    a._find(name, "sheet-compare", f"{mode}: part cost is not ex-works + amortisation", "")
                if nm["tools_needed"] < nm["lines_needed"] or nm["parts_per_tool"] > nm["tool_life"] + 1e-9:
                    a._find(name, "sheet-compare", f"{mode}: die sets / parts per die set inconsistent", repr(nm))
            for b in cmp["break_even"]:
                if not cmp["sweep"][0]["annual_volume"] <= b["annual_volume"] <= cmp["sweep"][-1]["annual_volume"]:
                    a._find(name, "sheet-compare", "break-even outside the volume range", repr(b))
    else:
        a.call(name, "get", f"{P}/sheet-tools", expect="any")
        a.call(name, "get", f"{P}/sheet-compare", expect="any")
    a.call(name, "get", f"{P}/correction", expect="any")
    pc = a.call(name, "post", f"{P}/piece-cost", json={}, expect="ok" if ptype else "any")
    stored = a.call(name, "get", P) or {}
    out["rm_inr"], out["tool_inr"], out["piece_inr"] = stored.get("rm_cost_inr"), stored.get("tool_capex_inr"), stored.get("piece_cost_inr")
    if ptype:
        _positive(a, name, "RM cost", out["rm_inr"])
        _positive(a, name, "part cost", out["piece_inr"])
        if out["rm_inr"] and out["piece_inr"] and out["piece_inr"] < out["rm_inr"]:
            a._find(name, "part cost", "part cost below its RM cost", f"{out['piece_inr']:.2f} < {out['rm_inr']:.2f}")
    if tool:
        _positive(a, name, "tool cost", out["tool_inr"])
    ptr = a.call(name, "get", f"{P}/piece-cost/trace", expect="ok" if ptype else "any")
    if ptype and ptr and "calc:parts_per_tool" in (ptr.get("nodes") or {}):      # stage 41: amortisation by tool / mould life
        nd = ptr["nodes"]
        ppt = nd["calc:parts_per_tool"]["value"]
        if ppt <= 0 or ppt > nd["in:lifetime_volume"]["value"] + 1e-6:
            a._find(name, "piece-cost", "parts per tool not within the programme", repr(ppt))
        elif abs(nd["calc:amortisation"]["value"] - nd["in:tool_cost"]["value"] / ppt) > 1e-6 * max(1, nd["calc:amortisation"]["value"]):
            a._find(name, "piece-cost", "amortisation is not tool cost ÷ parts per tool", "")
    a.call(name, "get", f"{P}/piece-cost/export.xlsx", expect="ok" if ptype else "any", file_kind="xlsx")
    a.call(name, "get", f"{P}/piece-cost/export.pdf", expect="ok" if ptype else "any", file_kind="pdf")
    a.call(name, "get", f"{P}/part-costing.pdf", expect="ok" if ptype else "any", file_kind="pdf")      # stage 71c should-cost report
    if ptype and ptr and ptr.get("steps"):                                                            # stage 71c: report = trace
        from backend.app import part_costing_pdf as _pcp
        if _pcp.evaluate(ptr) is None or abs(_pcp.evaluate(ptr) - ptr["value"]) > 1e-6 * max(1, abs(ptr["value"])):
            a._find(name, "part-costing.pdf", "what-if re-run of the part cost formulas does not give the stored cost", "")
        if abs(sum(e["value"] for e in _pcp.breakdown(ptr)) - ptr["value"]) > 0.01:
            a._find(name, "part-costing.pdf", "cost breakdown does not add up to the part cost", "")
        pp = a.call(name, "get", f"{P}/post-processes") or {}
        offered = [x["code"] for x in pp.get("offered", [])]
        if not offered:
            a._find(name, "post-processes", "no post process offered for this part type", pp.get("part_type", ""))
        else:
            a.call(name, "put", f"{P}/post-processes", json={"post_processes": [{"code": offered[0]}]})
            t2 = a.call(name, "get", f"{P}/piece-cost/trace") or {}
            lines = t2.get("post_processes") or []
            if not lines or not t2.get("value", 0) > ptr["value"]:
                a._find(name, "post-processes", "a chosen post process did not add a traced cost", offered[0])
            a.call(name, "put", f"{P}/post-processes", json={"post_processes": []})
            t3 = a.call(name, "get", f"{P}/piece-cost/trace") or {}
            if abs(t3.get("value", 0) - ptr["value"]) > 1e-6 * max(1, ptr["value"]):
                a._find(name, "post-processes", "removing the post processes does not give the cost back", "")
    a.call(name, "get", f"{P}/drawing.pdf", file_kind="pdf")
    a.call(name, "get", f"{P}/drawing.dxf", file_kind="dxf")
    if tool:
        a.call(name, "get", f"{P}/tool-drawing.pdf", file_kind="pdf")
        a.call(name, "get", f"{P}/tool-drawing.dxf", file_kind="dxf")
        a.call(name, "get", f"{P}/po-pack.zip", file_kind="zip")
        # detailed tool design, stage 27 + 30-34
        a.call(name, "get", f"{P}/machine")
        a.call(name, "put", f"{P}/machine", json={"spec": None, "skipped": True})
        td = a.call(name, "get", f"{P}/tool-design")
        if td:
            out["tools"] = len(td["tools"])
            for t in td["tools"][:2]:
                q = {"die": t["key"]} if (len(td["tools"]) > 1 or t["key"] != "mould") else {}
                a.call(name, "get", f"{P}/tool-design.pdf", params=q, file_kind="pdf")
                a.call(name, "get", f"{P}/tool-design.step", params=q, file_kind="step")
                a.call(name, "get", f"{P}/tool-design.png", params=q, file_kind="png")
            a.call(name, "get", f"{P}/tool-design.zip", file_kind="zip")
        mc = a.call(name, "get", f"{P}/machine-check")
        if mc and td and mc["recommended"]["values"].get("tonnage_t") is not None:
            if mc["recommended"]["values"]["tonnage_t"] < max(t["force_t"] for t in mc["tools"]):
                a._find(name, "machine-check", "recommended tonnage below the tool force", "")
        dd = a.call(name, "get", f"{P}/drawing-data")
        if dd:
            a.call(name, "get", f"{P}/drawing-data.xlsx", file_kind="xlsx")
            item = next((i for t in dd["tools"] for i in t["items"]), None)
            if item:
                if not item["dimensions"]:
                    a._find(name, "drawing-data", "made part without dimension tolerances", item["name"])
                a.call(name, "put", f"{P}/drawing-data", json={"items": [{"tool": dd["tools"][0]["key"], "item": item["item"],
                       "fields": {"surface_treatment": "audit"}, "notes": ["audit note"]}]})
        a.call(name, "get", f"{P}/process-parameters")
        a.call(name, "get", f"{P}/process-parameters.xlsx", file_kind="xlsx")
        a.call(name, "get", f"{P}/process-parameters.pdf", file_kind="pdf")
    elif ptype == "forging":             # stage 71b: forging die design, drawings, sequence and fill check
        td = a.call(name, "get", f"{P}/tool-design")
        if td:
            out["tools"] = len(td["tools"])
            ttr = a.call(name, "get", f"{P}/tool-cost/trace") or {}
            nm = ttr.get("named") or {}
            for t in td["tools"]:
                q = {"die": t["key"]}
                a.call(name, "get", f"{P}/tool-design.pdf", params=q, file_kind="pdf")
                a.call(name, "get", f"{P}/tool-design.step", params=q, file_kind="step")
                top = next((c for c in t["components"] if c["name"] in ("Finisher top die", "Flat top die")), None)
                if top and nm and top["size"][:2] != [nm["die_l_mm"], nm["die_w_mm"]]:
                    a._find(name, "tool-design", "die block size differs from the die cost", f"{top['size']} vs {nm['die_l_mm']} × {nm['die_w_mm']}")
            a.call(name, "get", f"{P}/tool-design.zip", file_kind="zip")
        for k in ("drawing", "sequence", "fill"):
            a.call(name, "get", f"{P}/forging/{k}.pdf", file_kind="pdf")
        fill = a.call(name, "get", f"{P}/forging/fill")
        if fill and not 0 < fill["fill_pct"] <= 100:
            a._find(name, "forging fill", "fill % outside 0-100", repr(fill["fill_pct"]))
        a.call(name, "get", f"{P}/production-data")
        a.call(name, "get", f"{P}/fea")
    else:
        a.call(name, "get", f"{P}/tool-design", expect="any")
        a.call(name, "get", f"{P}/machine", expect="any")
        a.call(name, "get", f"{P}/process-parameters", expect="any")
    a.call(name, "get", f"{P}/country-comparison", expect="ok" if ptype else "any")
    a.call(name, "get", f"{P}/country-comparison/export.xlsx", expect="ok" if ptype else "any", file_kind="xlsx")
    a.call(name, "get", f"{P}/country-comparison/export.pdf", expect="ok" if ptype else "any", file_kind="pdf")
    # stages 42-56: mould systems, cavities, FEA, production data, saved files, simulation runs, toolmaker review, vs country
    a.call(name, "get", f"{P}/cavities", expect="ok" if mould else "any")
    a.call(name, "get", f"{P}/fea", expect="any")
    a.call(name, "get", f"{P}/production-data", expect="any")
    a.call(name, "get", f"{P}/production-data.xlsx", expect="any", file_kind="xlsx")
    a.call(name, "get", f"{P}/tool-review", expect="ok" if tool else "any")
    a.call(name, "get", f"{P}/tool-design/prepare", expect="any")
    a.call(name, "get", f"{P}/correction.png", expect="any", file_kind="png")
    vs = a.call(name, "get", f"{P}/vs-country", expect="ok" if ptype else "any")
    if vs:
        a.call(name, "get", f"{P}/vs-country/export.xlsx", expect="any", file_kind="xlsx")
        a.call(name, "get", f"{P}/vs-country/export.pdf", expect="any", file_kind="pdf")
    runs = a.call(name, "get", f"{P}/sim-runs") or []
    for run in runs[:1]:
        a.call(name, "get", f"{P}/sim-runs/{run['id']}")
    sf = a.call(name, "get", f"{P}/saved-files")
    for f in (sf if isinstance(sf, list) else (sf or {}).get("files", []))[:2]:
        if isinstance(f, dict) and f.get("id"):
            a.call(name, "get", f"{P}/saved-files/{f['id']}", expect="any")
    a.call(name, "get", f"{P}/suppliers")
    # project level
    J = f"/api/projects/{proj['id']}"
    a.call(name, "post", f"{J}/rm-cost/recalculate", json={})
    a.call(name, "post", f"{J}/tool-cost/recalculate", json={})
    a.call(name, "post", f"{J}/piece-cost/recalculate", json={})
    cc = a.call(name, "get", f"{J}/cost-changes")                      # stage 55-56: cost change report
    if cc:
        t = cc["totals"]
        if t["parts"] != len(cc["rows"]) or t["parts"] != t["changed"] + t["new"] + t["unchanged"] + t["no_cost"]:
            a._find(name, "cost-changes", "totals do not add up", repr(t))
        for r in cc["rows"]:
            if r["lines"] and r["delta_inr"] is not None and abs(sum(x["delta_inr"] for x in r["lines"]) - r["delta_inr"]) > 1e-6 * max(1, abs(r["now"]["cost_inr"])):
                a._find(name, "cost-changes", "cost lines do not add up to the change", r["part_code"])
        a.call(name, "get", f"{J}/cost-changes.xlsx", file_kind="xlsx")
        a.call(name, "get", f"{J}/cost-changes.pdf", file_kind="pdf")
    # stage 73: part page tabs - Tool BOM (= the stored tool cost), History, Output
    tb = a.call(name, "get", f"{P}/tool-bom")
    if tb and tb.get("tool_total") is not None:
        tt = a.c.get(f"{P}/tool-cost/trace").json()
        if abs(tb["tool_total"] - tt["value"]) > 1e-6 * max(1, tt["value"]) or any(not x["source"] for x in tb["cost"]):
            a._find(name, "tool-bom", "Tool BOM is not the stored tool cost", f"{tb['tool_total']} vs {tt['value']}")
    if tb and (tb["cost"] or tb["design"]):
        a.call(name, "get", f"{P}/tool-bom.xlsx", file_kind="xlsx")
        a.call(name, "get", f"{P}/tool-bom.pdf", file_kind="pdf")
    tl = a.call(name, "get", f"{P}/timeline")
    if tl:
        a.call(name, "get", f"{P}/timeline.xlsx", file_kind="xlsx")
        for k, vs in tl["versions"].items():
            if len(vs) > 1:
                a.call(name, "get", f"{P}/timeline/compare", params={"kind": k, "a": vs[-2], "b": vs[-1]})
    a.call(name, "get", f"{P}/outputs")
    a.call(name, "post", f"{J}/capex/build", json={})
    dash = a.call(name, "get", f"{J}/dashboard")
    a.call(name, "get", f"{J}/dashboard.pdf", file_kind="pdf")
    lead = a.call(name, "get", f"{J}/leader")
    a.call(name, "get", f"{J}/leader.xlsx", file_kind="xlsx")
    a.call(name, "get", f"{J}/leader.pdf", file_kind="pdf")
    if tool and out.get("tool_inr") and lead:
        out["leader"] = {k: lead.get(k) for k in ("tool_capex_inr", "capex_total_inr") if k in lead}
    return out


FIN_CASES = [  # stage 57-62: fin packs (name, fin spec of the generated fin STEP, fin foil, packs per year, typed fin inputs)
    ("fin_louver", {}, "Al fin foil 8011-H24 hydrophilic coated", 100000, {"pattern": "louver", "pack_length_mm": 700}),
    ("fin_one_row_high", {"fin_rows": 1, "fin_holes": 35, "fpi": 18}, "Al fin foil 8011-H26 plain", 1000000, {"pattern": "louver", "die_rows": 66}),
    ("fin_7mm_plain", {"tube_od_mm": 7, "hole_d_mm": 7.3, "row_pitch_mm": 18.19, "hole_pitch_mm": 21, "fin_rows": 2, "fin_holes": 16, "fpi": 16},
     "Al fin foil 1100-H24 plain", 20000, {"press": "auto"}),
]


def run_fin_case(a: Audit, name, spec, material, volume, typed) -> dict:
    """A fin part end to end, as a user would go: upload the fin STEP, register it with the fin process, RM / tool / part cost, fin
    inputs, the fin die design files, FEA, fin simulation (with video), country views and the project dashboard."""
    from backend.app import fin_design, sim_jobs
    c = a.c
    proj = c.post("/api/projects", json={"code": name.upper().replace("_", "-")[:18], "name": f"Audit {name}"}).json()
    m = a.call(name, "post", "/api/import/step", files={"file": (f"{name}.step", fin_design.fin_step(spec))})
    if not m:
        return {"case": name, "ok": False}
    code = f"{name.upper().replace('_', '-')[:14]}-1"
    r = a.call(name, "post", f"/api/import/{m['token']}/commit",
               json={"project_id": proj["id"], "items": {m["root"]: {"material": material, "process": "fin_press", "part_code": code}}})
    if not r:
        return {"case": name, "ok": False}
    pid = r["part_ids"][0]
    P = f"/api/parts/{pid}"
    a.call(name, "put", P, json={"annual_volume": volume, "programme_life_years": 5})
    a.call(name, "get", f"{P}/fin")
    a.call(name, "put", f"{P}/fin", json=typed)
    a.call(name, "post", f"{P}/rm-cost", json={})
    a.call(name, "post", f"{P}/tool-cost", json={})
    a.call(name, "post", f"{P}/piece-cost", json={})
    for t in ("rm-cost/trace", "tool-cost/trace", "piece-cost/trace", "tool-cost/export.xlsx", "tool-cost/export.pdf"):
        kind = t.rsplit(".", 1)[-1] if "." in t else None
        a.call(name, "get", f"{P}/{t}", file_kind=kind)
    d = a.call(name, "get", P) or {}
    for k in ("rm_cost_inr", "tool_cost_inr", "piece_cost_inr"):
        _positive(a, name, k, d.get(k))
    des = a.call(name, "get", f"{P}/fin-design") or {}
    from backend.app.main import FIN_FILES
    for kind, (_fn, _media, end) in FIN_FILES.items():
        ext = end.rsplit(".", 1)[-1]
        a.call(name, "get", f"{P}/fin-design/{kind}", file_kind=ext if ext in ("pdf", "xlsx", "dxf", "step", "zip") else None)
    job = a.call(name, "post", f"{P}/fin-fea")
    if job:
        j = sim_jobs.wait(job["id"], 1200)
        if not j or j["status"] != "done":
            a._find(name, f"{P}/fin-fea", "FEA job did not finish", str((j or {}).get("error"))[:300])
    fea = a.call(name, "get", f"{P}/fin-fea") or {}
    for r_ in fea.get("runs", []):
        if r_["kind"] == "plate":
            a.call(name, "get", f"{P}/fin-fea/{r_['id']}.png", file_kind="png")
    job = a.call(name, "post", f"{P}/fin-sim")
    if job:
        j = sim_jobs.wait(job["id"], 900)
        if not j or j["status"] != "done":
            a._find(name, f"{P}/fin-sim", "fin simulation did not finish", str((j or {}).get("error"))[:300])
    sim = a.call(name, "get", f"{P}/fin-sim") or {}
    for r_ in sim.get("runs", [])[:1]:
        a.call(name, "get", f"{P}/sim-runs/{r_['id']}/pdf", file_kind="pdf")
        a.call(name, "get", f"{P}/sim-runs/{r_['id']}/video", file_kind="mp4")
    a.call(name, "get", f"{P}/vs-country")
    a.call(name, "get", f"{P}/country-comparison")
    a.call(name, "get", f"/api/projects/{proj['id']}/dashboard")
    a.call(name, "get", f"/api/projects/{proj['id']}/dashboard.pdf", file_kind="pdf")
    return {"case": name, "part_id": pid, "ok": True, "rm_inr": d.get("rm_cost_inr"), "tool_inr": d.get("tool_cost_inr"),
            "piece_inr": d.get("piece_cost_inr"), "stations": len(des.get("stations", [])), "fea_ok": fea.get("ok"),
            "sim_ok": sim.get("ok")}


def logins(a: Audit) -> None:
    """Roles and tool groups with logins on (stages 22 and 30)."""
    from fastapi.testclient import TestClient
    from backend.app.main import app
    os.environ["DTC_MODE"] = "server"
    os.environ["DTC_ADMIN_PASSWORD"] = "correct horse battery"
    try:
        with TestClient(app) as s:
            aud = Audit(s)
            ok = s.post("/api/auth/login", json={"username": "admin", "password": "correct horse battery"}).status_code == 200
            if not ok:
                a._find("logins", "/api/auth/login", "admin cannot log in", "")
                return
            for u, role, groups in (("eng", "engineer", ["sheet_metal"]), ("boss", "head", []), ("viewer1", "viewer", [])):
                aud.call("logins", "post", "/api/users", json={"username": u, "password": "correct horse battery", "role": role, "groups": groups})
            parts = s.get("/api/parts", params={"limit": 500}).json()["rows"]
            plastic = next((p for p in parts if p["process"] == "injection_moulding"), None)
            sheetp = next((p for p in parts if p["process"].startswith("sheet_metal")), None)
            s.post("/api/auth/logout")
            s.post("/api/auth/login", json={"username": "eng", "password": "correct horse battery"})
            seen = {p["process"] for p in s.get("/api/parts", params={"limit": 500}).json()["rows"]}
            if seen - {"sheet_metal_multistage", "sheet_metal_progressive", "bought_out", "assembly", ""}:
                a._find("logins", "/api/parts", "engineer sees parts outside the tool group", ", ".join(sorted(seen)))
            if plastic and s.get(f"/api/parts/{plastic['id']}").status_code != 403:
                a._find("logins", f"/api/parts/{plastic['id']}", "engineer opens another group's part", "")
            if sheetp and s.get(f"/api/parts/{sheetp['id']}/tool-cost").status_code not in (200,):
                a._find("logins", f"/api/parts/{sheetp['id']}/tool-cost", "engineer cannot open own group's part", "")
            if s.get("/api/users").status_code != 403:
                a._find("logins", "/api/users", "engineer can manage users", "")
            s.post("/api/auth/logout")
            s.post("/api/auth/login", json={"username": "viewer1", "password": "correct horse battery"})
            if s.post("/api/projects", json={"code": "VW", "name": "x"}).status_code != 403:
                a._find("logins", "/api/projects", "viewer can create a project", "")
            s.post("/api/auth/logout")
            s.post("/api/auth/login", json={"username": "boss", "password": "correct horse battery"})
            if plastic and s.get(f"/api/parts/{plastic['id']}").status_code != 200:
                a._find("logins", f"/api/parts/{plastic['id']}", "head of department cannot open a part", "")
            a.rows += aud.rows
            a.findings += aud.findings
    finally:
        os.environ["DTC_MODE"] = "local"


def global_checks(a: Audit) -> None:
    for url, kind in (("/api/parts/export.xlsx", "xlsx"), ("/api/examples/export.xlsx", "xlsx"), ("/api/admin/activity.xlsx", "xlsx"),
                      ("/api/suppliers/export.xlsx", "xlsx"), ("/api/master-data/download", "xlsx"), ("/api/mould-db/download", "xlsx"),
                      ("/api/costing-setup/download", "xlsx"), ("/api/rates/download", "xlsx"), ("/api/register-setup/download", "xlsx"),
                      ("/api/import/template.xlsx", "xlsx")):
        a.call("global", "get", url, file_kind=kind)
    for g in [x["key"] if isinstance(x, dict) else x for x in (a.c.get("/api/price-master/meta").json().get("groups") or [])]:
        a.call("global", "get", "/api/price-master/grid", params={"group": g, "country": "IN"})
        a.call("global", "get", "/api/price-master/export.xlsx", params={"group": g, "country": "IN"}, file_kind="xlsx")
    for url in ("/api/examples", "/api/rates/grid", "/api/mhr", "/api/admin/about", "/api/admin/backups",
                "/api/register-meta", "/api/tool-bom/choices", "/api/mould-db", "/api/master-data"):
        a.call("global", "get", url)
    b = a.call("global", "post", "/api/admin/backups", json={})
    # round trip of the master data: download and upload again unchanged must work
    for down, up in (("/api/mould-db/download", "/api/mould-db/upload"), ("/api/master-data/download", "/api/master-data/upload")):
        content = a.c.get(down).content
        a.call("global", "post", up, files={"file": ("x.xlsx", content)})


def robustness(a: Audit) -> None:
    """Wrong input must give a clear message (4xx), never a server error."""
    c = a.c
    a.call("robustness", "post", "/api/import/step", expect="any", files={"file": ("junk.step", b"this is not a step file")})
    a.call("robustness", "post", "/api/import/step", expect="any", files={"file": ("empty.step", b"")})
    a.call("robustness", "post", "/api/import/excel", expect="any", files={"file": ("junk.xlsx", b"not excel")})
    proj = c.post("/api/projects", json={"code": "ROB", "name": "Robustness"}).json()
    a.call("robustness", "post", "/api/projects", expect="any", json={"code": "ROB", "name": "duplicate code"})
    a.call("robustness", "post", "/api/projects", expect="any", json={"code": "", "name": ""})
    with open(SAMPLES / "plastic_cover.step", "rb") as fh:
        m = c.post("/api/import/step", files={"file": ("p.step", fh)}).json()
    pid = c.post(f"/api/import/{m['token']}/commit", json={"project_id": proj["id"], "items": {m["root"]: {"material": "ABS", "process": "injection_moulding",
                                                                                                         "part_code": "ROB-1"}}}).json()["part_ids"][0]
    for bad in ({"annual_volume": -5}, {"annual_volume": "abc"}, {"process": "no_such_process"}, {"country": "ZZ"}):
        a.call("robustness", "put", f"/api/parts/{pid}", expect="na", json=bad)
    # a material without density (free text is allowed): every cost must explain it, none may crash
    a.call("robustness", "put", f"/api/parts/{pid}", json={"material": "NO SUCH MATERIAL"})
    for u in ("rm-cost", "tool-cost", "piece-cost"):
        a.call("robustness", "post", f"/api/parts/{pid}/{u}", json={}, expect="any")
    a.call("robustness", "put", f"/api/parts/{pid}", json={"material": "ABS", "annual_volume": 1000000000})     # huge volume: must still cost
    for u in ("rm-cost", "tool-cost", "piece-cost"):
        a.call("robustness", "post", f"/api/parts/{pid}/{u}", json={})
    big = c.get(f"/api/parts/{pid}").json()
    _positive(a, "robustness", "part cost at 1e9 / year", big.get("piece_cost_inr"))
    for u in ("", "/rm-cost", "/tool-cost", "/simulation", "/tool-design", "/drawing-data", "/machine-check", "/process-parameters", "/drawing.pdf",
              "/cavities", "/fea", "/production-data", "/tool-review", "/vs-country", "/saved-files", "/sim-runs", "/sheet-compare"):
        a.call("robustness", "get", f"/api/parts/999999{u}", expect="any")
    a.call("robustness", "delete", f"/api/parts/{pid}", expect="any")
    for u in ("", "/tool-cost", "/drawing-data"):
        a.call("robustness", "get", f"/api/parts/{pid}{u}", expect="any")
    a.call("robustness", "get", "/api/projects/999999/dashboard", expect="any")
    for u in ("/cost-changes", "/cost-changes.xlsx", "/cost-changes.pdf"):
        a.call("robustness", "get", f"/api/projects/999999{u}", expect="any")
    a.call("robustness", "get", f"/api/projects/{proj['id']}/cost-changes", expect="any", params={"since": "not-a-date"})
    a.call("robustness", "get", "/api/files/999999", expect="any")
    for u in ("", "/status", "/trace", "/export.pdf", "/layout.pdf", "/export.xlsx", "/pack.zip"):      # stage 68
        a.call("robustness", "get", f"/api/families/999999{u}", expect="any")
    a.call("robustness", "post", "/api/families", expect="any", json={"code": "", "members": []})
    a.call("robustness", "post", "/api/families", expect="any", json={"code": "F", "members": [{"part_id": 999999}, {"part_id": 999998}]})


FAMILY_CASES = [  # stage 68: family tools (name, mode, members: (file, material, process, cavities))
    ("family_plastic", "same_shot", [("plastic_cover.step", "ABS", "injection_moulding", 2), ("large_plastic_tub.step", "PP (polypropylene)", "injection_moulding", 1)]),
    ("family_eps", "same_shot", [("plastic_cover.step", "EPS bead grade S (20 kg/m3)", "eps_moulding", 1)] * 3),
    ("family_diecast", "same_shot", [("plastic_cover.step", "Aluminium ADC12 / A383", "die_casting", 2)] * 2),
    ("family_sheet_stroke", "same_shot", [("sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_multistage", None),
                                          ("example_bracket_revA.step", "Galvanised steel GI", "sheet_metal_multistage", None)]),
    ("family_sheet_swap", "swap_inserts", [("sheet_metal_bracket.step", "Mild steel CRCA / HR", "sheet_metal_progressive", None),
                                           ("example_bracket_revA.step", "Mild steel CRCA / HR", "sheet_metal_progressive", None)]),
]


def run_family_case(a: Audit, name, mode, members) -> dict:
    """A family tool end to end: the parts, their own tool cost, the family (live, stored), each part's share in its part cost,
    the switch to the own tool and back, and every family output."""
    c = a.c
    proj = c.post("/api/projects", json={"code": name.upper().replace("_", "-")[:18], "name": f"Audit {name}"}).json()
    ids = []
    for k, (file, material, process, cav) in enumerate(members, start=1):
        with open(SAMPLES / file, "rb") as fh:
            m = a.call(name, "post", "/api/import/step", files={"file": (file, fh)})
        r = a.call(name, "post", f"/api/import/{m['token']}/commit", json={"project_id": proj["id"], "items": {m["root"]: {
            "material": material, "process": process, "part_code": f"{name.upper()}-{k}"}}})
        pid = r["part_ids"][0]
        ids.append(pid)
        for u in ("rm-cost", "tool-cost"):
            a.call(name, "post", f"/api/parts/{pid}/{u}", json={})
    body = {"code": f"FAM-{name.upper()}"[:40], "name": name, "mode": mode,
            "members": [{"part_id": pid, "cavities": mem[3]} for pid, mem in zip(ids, members)]}
    fam = a.call(name, "post", "/api/families", json=body)
    if not fam:
        return {"case": name}
    fid = fam["id"]
    st = a.call(name, "get", f"/api/families/{fid}/status")
    if st and st["problem"]:
        a._find(name, "family status", "family tool not priced", st["problem"][:300])
    a.call(name, "post", f"/api/families/{fid}/calculate", json={})
    tr = a.call(name, "get", f"/api/families/{fid}/trace") or {}
    _positive(a, name, "family tool cost", tr.get("value_inr"))
    shares = tr.get("shares") or []
    if shares and abs(sum(s["pct"] for s in shares) - 100) > 1e-6:
        a._find(name, "family shares", "share % do not add up to 100", repr([s["pct"] for s in shares]))
    if tr.get("capex_inr") and abs(sum(s["capex_inr"] or 0 for s in shares) - tr["capex_inr"]) > 0.01:
        a._find(name, "family shares", "CAPEX shares do not add up to the family CAPEX", "")
    dangling = [n for x in (tr.get("nodes") or {}).values() for n in (i["node"] for i in x.get("inputs", [])) if n not in tr["nodes"]]
    if dangling:
        a._find(name, "family trace", "a step uses a value that is not in the trace", ", ".join(dangling[:5]))
    piece = {}
    for pid in ids:
        part = a.call(name, "get", f"/api/parts/{pid}") or {}
        sh = next((s for s in shares if s["part_id"] == pid), None)
        if sh and sh["capex_inr"] is not None and abs((part.get("tool_capex_inr") or 0) - sh["capex_inr"]) > 0.01:
            a._find(name, f"/api/parts/{pid}", "register CAPEX is not the family share", "")
        a.call(name, "post", f"/api/parts/{pid}/piece-cost", json={})
        pc = a.call(name, "get", f"/api/parts/{pid}/piece-cost") or {}
        live = pc.get("live") or {}
        if (live.get("family") or {}).get("code") != body["code"]:
            a._find(name, f"/api/parts/{pid}/piece-cost", "part cost does not use the family tool", pc.get("problem", "")[:200])
        piece[pid] = live.get("value")
        _positive(a, name, f"part cost {pid}", live.get("value"))
    a.call(name, "put", f"/api/families/{fid}/parts/{ids[0]}/use", json={"use_family": False})
    own = (a.call(name, "get", f"/api/parts/{ids[0]}/piece-cost") or {}).get("live") or {}
    if own.get("family"):
        a._find(name, "family switch", "own tool chosen but the part cost still uses the family", "")
    a.call(name, "put", f"/api/families/{fid}/parts/{ids[0]}/use", json={"use_family": True})
    for url, kind in (("export.pdf", "pdf"), ("layout.pdf", "pdf"), ("export.xlsx", "xlsx"), ("pack.zip", "zip")):
        a.call(name, "get", f"/api/families/{fid}/{url}", file_kind=kind)
    a.call(name, "get", "/api/families")
    a.call(name, "post", "/api/families", expect="na", json=body | {"code": body["code"] + "-X"})     # parts already in a family
    return {"case": name, "tools": len(tr.get("dies") or []) or 1, "tool_inr": tr.get("capex_inr"),
            "piece_inr": piece.get(ids[0]), "rm_inr": None}


ASSEMBLY_CASES = [("assembly_motor", "motor"), ("assembly_couch", "couch")]


def run_assembly_case(a: Audit, name, which) -> dict:
    """Stage 72a: a complete assembly built from 3D (sub-assemblies, made and bought parts), costed to the landed cost."""
    res = a.call(name, "post", "/api/assembly-examples", json={"which": which})
    if not res:
        return {"case": name, "ok": False}
    m = res[which]
    for p in m["problems"]:
        a._find(name, "/api/assembly-examples", "child part not costed", p)
    root = m["root_part_id"]
    P = f"/api/parts/{root}"
    tr = a.call(name, "get", f"{P}/piece-cost/trace") or {}
    n, asm = tr.get("nodes", {}), tr.get("assembly") or {}
    v = lambda k: n[k]["value"] if k in n else 0.0  # noqa: E731
    checks = [("value-add is joining + consumables + fixture", v("calc:value_add"),
               v("joining_cost") + v("consumables_cost") + v("calc:fixture_amortisation")),
              ("roll-up is children + value-add", v("calc:rollup_cost"), v("children_cost") + v("calc:value_add")),
              ("landed is ex-works + logistics", tr.get("value", 0), v("calc:ex_works") + v("calc:logistics")),
              ("children cost is Σ cost × qty", v("children_cost"), sum(c["cost"] * c["quantity"] for c in asm.get("children", []))),
              ("line cost is Σ station cost", v("joining_cost"), sum(s["cost"] for s in asm.get("stations", [])))]
    for what, got, want in checks:
        if abs(got - want) > 1e-6 * max(1, abs(want)):
            a._find(name, f"{P}/piece-cost/trace", what, f"{got:.6f} vs {want:.6f}")
    _positive(a, name, "landed cost", tr.get("value_inr"))
    if asm and asm["cycle_s"] > asm["takt_s"] + 1e-9:
        a._find(name, "line", "line cycle above the takt", f"{asm['cycle_s']:.1f} > {asm['takt_s']:.1f}")
    for r in m["rows"]:
        if r["cost_inr"] is None or r["cost_inr"] <= 0:
            a._find(name, "rows", "part without a cost", r["name"])
        if r["is_assembly"]:
            sub = f"/api/parts/{r['part_id']}"
            a.call(name, "get", f"{sub}/joints")
            a.call(name, "get", f"{sub}/joints/template.xlsx", file_kind="xlsx")
            a.call(name, "get", f"{sub}/part-costing.pdf", file_kind="pdf")
            a.call(name, "get", f"{sub}/piece-cost/export.xlsx", file_kind="xlsx")
            a.call(name, "get", f"{sub}/piece-cost/export.pdf", file_kind="pdf")
            # stage 72b: station fixtures - Σ stations, each fixture = one set × copies, files open
            st = a.call(name, "get", f"{sub}/piece-cost/trace") or {}
            sa, sn = st.get("assembly") or {}, st.get("nodes", {})
            fx = sa.get("fixtures") or []
            for f in fx:
                if abs(f["total"] - f["each"] * f["copies"]) > 1e-6 * max(1, f["total"]):
                    a._find(name, f"{sub} fixture S{f['no']}", "fixture total is not one set × copies", f"{f['total']} vs {f['each']} × {f['copies']}")
                _positive(a, name, f"fixture S{f['no']}", f["each"])
                for k in ("step", "pdf", "dxf"):
                    a.call(name, "get", f"{sub}/fixtures/{f['no']}/{k}", file_kind=k)
            if fx and not sa.get("fixture_typed"):
                got = sn.get("fixtures_cost", {}).get("value", 0.0)
                if abs(got - sum(f["total"] for f in fx)) > 1e-6 * max(1, got):
                    a._find(name, f"{sub}/piece-cost/trace", "fixture cost is not Σ station fixtures", f"{got}")
                a.call(name, "get", f"{sub}/fixtures/pack.zip", file_kind="zip")
                a.call(name, "get", f"{sub}/fixtures/bom.xlsx", file_kind="xlsx")
    a.call(name, "put", f"{P}/joints", expect="any", json={"joints": [{"process": "no_such"}]})
    a.call(name, "get", f"{P}/fixtures/99/pdf", expect="any")
    proj = (a.call(name, "get", P) or {}).get("project_id")
    if proj:                                       # stage 72b: fixture lines in the CAPEX plan
        a.call(name, "post", f"/api/projects/{proj}/capex/build")
        lead = a.call(name, "get", f"/api/projects/{proj}/leader") or {}
        lines = [i for i in (lead.get("plan") or {}).get("items", []) if i["kind"] == "fixture"]
        if not lines:
            a._find(name, f"/api/projects/{proj}/leader", "no fixture line in the CAPEX plan", "")
    return {"case": name, "part_id": root, "ok": True, "piece_inr": tr.get("value_inr")}


def report(a: Audit, results: list[dict], out: Path, seconds: float) -> None:
    lines = ["# End-to-end audit report", "", f"Run on the current code, {time.strftime('%Y-%m-%d %H:%M')}, {len(a.rows)} calls in {seconds / 60:.1f} min.", ""]
    lines += ["| Case | Part type | Tools | RM INR | Tool CAPEX INR | Part cost INR | Findings |", "|---|---|---|---|---|---|---|"]
    types = {c[0]: c[5] for c in CASES} | {c[0]: "family" for c in FAMILY_CASES}
    for r in results:
        case = (r["case"], 0, 0, 0, 0, types.get(r["case"], ""))
        f = [x for x in a.findings if x["case"] == r["case"]]
        fmt = lambda v: f"{v:,.2f}" if isinstance(v, (int, float)) else "-"
        lines.append(f"| {r['case']} | {case[5] or '-'} | {r.get('tools', '-')} | {fmt(r.get('rm_inr'))} | {fmt(r.get('tool_inr'))} | {fmt(r.get('piece_inr'))} | {len(f) or 'none'} |")
    lines += ["", f"## Findings ({len(a.findings)})", ""]
    if not a.findings:
        lines.append("None.")
    for x in a.findings:
        lines.append(f"- **{x['case']}** `{x['url']}`: {x['what']}" + (f" - {x['detail']}" if x["detail"] else ""))
    slow = sorted((r for r in a.rows if isinstance(r["s"], float) and r["s"] > 10), key=lambda r: -r["s"])[:15]
    lines += ["", "## Slowest calls", ""] + [f"- {r['s']:.0f} s {r['case']} `{r['url']}`" for r in slow]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "docs" / "audit_e2e_report.md"))
    ap.add_argument("--only", default="")
    ap.add_argument("--json", default="")
    ap.add_argument("--robust", action="store_true", help="only the robustness checks")
    args = ap.parse_args(argv)
    tmp = Path(tempfile.mkdtemp(prefix="dtc_audit_"))
    _env(tmp)
    from fastapi.testclient import TestClient
    from backend.app.main import app
    a = Audit(TestClient(app))
    t0 = time.time()
    results = []
    for case in ([] if args.robust else CASES):
        if args.only and args.only not in case[0]:
            continue
        print(f"== {case[0]}", flush=True)
        try:
            results.append(run_case(a, *case))
        except Exception:                                       # noqa: BLE001
            a._find(case[0], "(script)", "audit step crashed", traceback.format_exc().strip().splitlines()[-1])
            results.append({"case": case[0]})
        for x in a.findings:
            if x["case"] == case[0]:
                print(f"   FINDING {x['url']}: {x['what']} {x['detail'][:200]}", flush=True)
    for case in ([] if args.robust else FIN_CASES):
        if args.only and args.only not in case[0]:
            continue
        print(f"== {case[0]}", flush=True)
        try:
            results.append(run_fin_case(a, *case))
        except Exception:                                       # noqa: BLE001
            a._find(case[0], "(script)", "audit step crashed", traceback.format_exc().strip().splitlines()[-1])
            results.append({"case": case[0]})
        for x in a.findings:
            if x["case"] == case[0]:
                print(f"   FINDING {x['url']}: {x['what']} {x['detail'][:200]}", flush=True)
    for case in ([] if args.robust else FAMILY_CASES):
        if args.only and args.only not in case[0]:
            continue
        print(f"== {case[0]}", flush=True)
        try:
            results.append(run_family_case(a, *case))
        except Exception:                                       # noqa: BLE001
            a._find(case[0], "(script)", "audit step crashed", traceback.format_exc().strip().splitlines()[-1])
            results.append({"case": case[0]})
        for x in a.findings:
            if x["case"] == case[0]:
                print(f"   FINDING {x['url']}: {x['what']} {x['detail'][:200]}", flush=True)
    for case in ([] if args.robust else ASSEMBLY_CASES):
        if args.only and args.only not in case[0]:
            continue
        print(f"== {case[0]}", flush=True)
        try:
            results.append(run_assembly_case(a, *case))
        except Exception:                                       # noqa: BLE001
            a._find(case[0], "(script)", "audit step crashed", traceback.format_exc().strip().splitlines()[-1])
            results.append({"case": case[0]})
        for x in a.findings:
            if x["case"] == case[0]:
                print(f"   FINDING {x['url']}: {x['what']} {x['detail'][:200]}", flush=True)
    if args.robust:
        robustness(a)
    elif not args.only:
        print("== global", flush=True)
        global_checks(a)
        print("== robustness", flush=True)
        robustness(a)
        print("== logins", flush=True)
        logins(a)
    report(a, results, Path(args.out), time.time() - t0)
    if args.json:
        Path(args.json).write_text(json.dumps({"rows": a.rows, "findings": a.findings, "results": results}, indent=1, default=str))
    print(f"{len(a.findings)} finding(s); report: {args.out}")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
