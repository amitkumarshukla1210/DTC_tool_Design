"""Flow check: every step of the tool design flow chart, in order, for every sample part, ending with the Tool / Mould pack.

    python scripts/flow_check.py --out results.json            # all cases
    python scripts/flow_check.py --only sheet --out r.json     # cases whose name contains 'sheet'
    python scripts/flow_check.py --no-pack --out r.json        # skip the output pack (quick)

Flow (one line per step, as on the flow chart):
    1 Design analysis   2 Strip layout   3 Gross weight   4 Simulation 1 (part)   5 Tool design
    6 Simulation 2 (mould / die)   7 Process parameters   8 FEA (with the Fix loop)   9 Tool BOM   10 Tool cost
    11 Output (Tool / Mould pack)

Every line gets a verdict: Pass, Watch (works, with a warning to read), Fail (blocks the flow), N/A (not for this
part type) or Not built (a planned stage). A failed FEA is corrected the way a user would do it on the FEA page
(Correct the tool design -> Rev n+1, run again) until it passes or no correction is offered.

Runs on temporary copies of the master data and an empty project database (your data is never touched). The results
are written as JSON to --out (keep reports out of the repository).
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import audit_e2e as A          # noqa: E402  (same sample cases and file checks as the audit)

STEPS = ["Design analysis", "Strip layout", "Gross weight", "Simulation 1 (part)", "Fix part 3D (stage 79)", "Tool design", "Simulation 2 (mould / die)", "Fix mould design (stage 80)",
         "Process parameters", "FEA", "Tool BOM", "Tool cost", "Output (Tool / Mould pack)", "Revisions (step records)"]
FLOW_CASES = ["plastic_low", "plastic_large", "insert_moulding", "diecast_low", "foundry", "eps", "blow",
              "sheet_multistage", "sheet_progressive_high", "sheet_drawn_large", "sheet_channel_large", "forging_hot_flange"]
FEA_TYPES = ("plastic", "die_casting", "sheet_metal", "forging", "eps")     # tool types the FEA checks (EPS: steam chest mould)


class Flow:
    def __init__(self, client):
        self.c = client

    def get(self, url, **kw):
        r = self.c.get(url, **kw)
        return r.status_code, (r.json() if "json" in (r.headers.get("content-type") or "") else r)

    def post(self, url, body=None):
        r = self.c.post(url, json=body or {})
        return r.status_code, (r.json() if "json" in (r.headers.get("content-type") or "") else r)


def _v(verdict, detail="", **numbers):
    return {"verdict": verdict, "detail": detail, **({"numbers": numbers} if numbers else {})}


def _detail(body) -> str:
    return str(body.get("detail") if isinstance(body, dict) else getattr(body, "text", body))[:300]


EXTRA: dict[str, tuple] = {}         # --parts: your own parts (name -> file path, material, process, volume)


def register(f: Flow, name: str) -> tuple[int, str]:
    if name in EXTRA:
        file, mat, proc, vol = EXTRA[name]
    else:
        _, file, mat, proc, vol, _pt = next(x for x in A.CASES if x[0] == name)
    code = name.upper().replace("_", "-")[:14] + "-1"
    _, proj = f.post("/api/projects", {"code": name.upper().replace("_", "-")[:18], "name": f"Flow {name}"})
    path = Path(file) if Path(file).is_absolute() else A.SAMPLES / file
    with open(path, "rb") as fh:
        m = f.c.post("/api/import/step", files={"file": (path.name, fh)}).json()
    key = next((k for k, v in m["defs"].items() if not v["is_assembly"] and (v.get("suggestion") or {}).get("process") == proc), m["root"])
    # R6: the inserts the import found in the body are confirmed, as on the import page (their places go with them)
    ins = sorted({d["insert"] for d in m.get("inserts") or [] if d["body"] == key})
    f.post(f"/api/import/{m['token']}/commit", {"project_id": proj["id"], "items": {key: {"material": mat, "process": proc, "part_code": code}
                                                                                    | ({"inserts": ins} if ins else {})}})
    pid = next(x["id"] for x in f.c.get("/api/parts", params={"q": code, "limit": 50}).json()["rows"] if x["part_code"] == code)
    if vol:
        f.c.put(f"/api/parts/{pid}", json={"annual_volume": vol})
    # a confirmed insert is a bought-out part: the user gives its price per piece, or the part cost stops (EXAMPLE price here)
    for link in f.c.get(f"/api/parts/{pid}").json().get("inserts") or []:
        if link["insert"].get("unit_price") is None:
            f.c.put(f"/api/parts/{link['insert']['id']}", json={"unit_price": 4.5, "price_currency": "INR",
                                                                 "price_source": "EXAMPLE (flow check)", "price_month": "2026-12"})
    from backend.app import output_pack as op
    return pid, ("sheet_metal" if proc.startswith("sheet_metal") else op.part_type(pid))


def design_analysis(f, P, pt):
    st, d = f.get(f"{P}/design-analysis")
    if st != 200:
        return _v("Fail", _detail(d))
    rows = [r for s in d["sections"] for r in (s.get("rows") or [])]
    bad = [r["name"] for r in rows if r.get("status") == "bad"]
    warn = [r["name"] for r in rows if r.get("status") == "warn"]
    st2, pdf = f.get(f"{P}/design-analysis.pdf")
    if st2 != 200 or A._check_file("pdf", pdf.content):
        return _v("Fail", "design analysis PDF does not open")
    if bad:
        return _v("Watch", "not OK: " + ", ".join(bad) + "  (Simulation 1 decides; fix = part 3D, stage 79)", rows=len(rows))
    return _v("Watch" if warn else "Pass", ("watch: " + ", ".join(warn)) if warn else f"{len(rows)} checks OK", rows=len(rows))


def strip_layout(f, P, pt):
    if pt != "sheet_metal":
        return _v("N/A", "strip layout is for sheet metal")
    st, d = f.get(f"{P}/sheet-layout")
    if st != 200:
        return _v("Fail", _detail(d))
    probs = (d.get("strip") or {}).get("problems") or []
    for k, kind in (("strip.dxf", "dxf"), ("blank.dxf", "dxf"), ("tool-pack.pdf", "pdf")):
        s2, b = f.get(f"{P}/sheet-layout/{k}")
        if s2 != 200 or A._check_file(kind, b.content):
            return _v("Fail", f"{k} does not open")
    fp = d["flat_pattern"]
    num = dict(blank_l=fp["length_mm"], blank_w=fp["width_mm"])
    return _v("Watch", "; ".join(probs), **num) if probs else _v("Pass", f"blank {fp['length_mm']:.1f} × {fp['width_mm']:.1f} mm", **num)


def gross_weight(f, P, pt, store=True):
    if store:
        st, d = f.post(f"{P}/rm-cost")
        if st != 200:
            return _v("Fail", _detail(d))
    part = f.get(P)[1]
    rm = part.get("rm_cost_inr")
    if not rm or rm <= 0:
        return _v("Fail", f"RM cost {rm!r}")
    st, tr = f.get(f"{P}/rm-cost/trace")
    nd = (tr.get("nodes") or {}) if st == 200 else {}
    gross = next((n["value"] for k, n in nd.items() if "gross" in k and isinstance(n.get("value"), (int, float))), None)
    return _v("Pass", f"RM ₹{rm:,.2f}" + (f", gross {gross:g}" if gross else ""), rm_inr=rm, gross=gross)


def simulation_1(f, P, pt):
    if pt == "sheet_metal":
        fixes = []
        for attempt in range(3):
            st, d = f.get(f"{P}/crack-check")
            if st != 200:
                return _v("Fail", _detail(d))
            c = d.get("counts") or {}
            if not c.get("red"):
                break
            # Fix part 3D, as on the Simulation page: the correction the software offers becomes the next part revision
            st, cor = f.get(f"{P}/correction")
            if st != 200 or not cor.get("changes"):
                # stage 79 (R4): the Fix part 3D draft also corrects what the crack check finds (e.g. a sharp bend)
                st, plan = f.get(f"{P}/part-fix")
                if st != 200 or not plan.get("changed"):
                    return _v("Fail", f"crack check: {c.get('red')} red, no 3D correction offered (stage 79)", **c)
                st, ap = f.post(f"{P}/part-fix", {})
                if st != 200:
                    return _v("Fail", "Fix part 3D approval: " + _detail(ap), **c)
                a = ap["approval"]
                fixes.append(f"Rev {a['from_rev']} → {a['to_rev']}: " + ", ".join(f"{x['what']} {x['now']} → {x['needed']}" for x in a["done"]))
                continue
            dflt = cor.get("defaults") or {}
            what = {ch.get("what", "") for ch in cor["changes"]}           # release only what the page offers to change
            body = {"change_note": cor.get("change_note") or "flow check"}
            if any("radius" in w for w in what):
                body["radius_mm"] = dflt.get("radius_mm")
            if any("hole" in w for w in what):
                body["hole_mm"] = dflt.get("hole_mm")
            st, rel = f.post(f"{P}/correction", body)
            if st != 200:
                return _v("Fail", "3D correction could not be released: " + _detail(rel), **c)
            fixes.append(f"Rev {cor['rev']} → {cor['next_rev']}: {cor.get('change_note')}")
        s2, pdf = f.get(f"{P}/forming-simulation.pdf")
        if s2 != 200 or A._check_file("pdf", pdf.content):
            return _v("Fail", "forming simulation PDF does not open")
        if c.get("red"):
            return _v("Fail", f"crack check still {c.get('red')} red after: " + "; ".join(fixes), **c)
        txt = f"crack check: {c}" + (f" after Fix part 3D ({'; '.join(fixes)})" if fixes else "")
        return _v("Watch" if c.get("amber") else "Pass", txt, **c)
    if pt == "forging":
        st, d = f.get(f"{P}/forging/fill")
        if st != 200:
            return _v("Fail", _detail(d))
        fill = d.get("fill_pct")
        return _v("Pass" if fill and fill >= 99 else "Watch", f"fill {fill}%", fill_pct=fill)
    st, d = f.get(f"{P}/simulation")
    if st != 200:
        return _v("Fail", _detail(d))
    s2, pdf = f.get(f"{P}/simulation/report.pdf")
    if s2 != 200 or A._check_file("pdf", pdf.content):
        return _v("Fail", "simulation report PDF does not open")
    corr = d.get("corrections") or []
    return _v("Watch" if corr else "Pass", "; ".join(corr)[:300] if corr else "no correction needed",
              corrections=len(corr))


def fix_part_3d(f, P, pt):
    """Stage 79 (R4): Fix part 3D as on the Simulation page - every correction the software can make, approved once (a new part
    revision); what the rules do not change is the list for CAD (Watch)."""
    if pt not in A.MOULD_TYPES and pt not in ("sheet_metal", "forging"):
        return _v("N/A", "part 3D corrections are for moulded / cast, sheet-metal and forged parts")
    st, d = f.get(f"{P}/part-fix")
    if st != 200:
        return _v("Fail", _detail(d))
    for k, kind in (("cad.pdf", "pdf"), ("cad.xlsx", "xlsx")):
        s2, b = f.get(f"{P}/part-fix/{k}")
        if s2 != 200 or A._check_file(kind, b.content):
            return _v("Fail", f"list for CAD {k} does not open")
    made = ""
    if d.get("changed"):
        st, ap = f.post(f"{P}/part-fix", {})
        if st != 200:
            return _v("Fail", "approval: " + _detail(ap))
        a = ap["approval"]
        made = f"rev {a['from_rev']} → {a['to_rev']}: " + ", ".join(x["what"] for x in a["done"])
    cad = d.get("cad") or []
    num = dict(fixed=len(d.get("done") or []), cad=len(cad), volume_change_pct=(d.get("cost") or {}).get("volume_change_pct"))
    txt = (made or "nothing to correct") + (f"; list for CAD: {len(cad)} ({', '.join(c['what'] for c in cad[:4])})" if cad else "")
    return _v("Watch" if cad else "Pass", txt, **num)


def tool_design(f, P, pt):
    st, d = f.get(f"{P}/tool-design")
    if st != 200:
        return _v("Fail", _detail(d))
    n = len(d["tools"])
    s2, z = f.get(f"{P}/tool-design.zip")
    if s2 != 200 or A._check_file("zip", z.content):
        return _v("Fail", "tool design ZIP does not open")
    fails = [f"{t['name']}: {c.get('check') or c.get('name')}" for t in d["tools"] for c in (t.get("checks") or [])
             if c.get("passed") is False or c.get("ok") is False]
    st, mc = f.get(f"{P}/machine-check")
    rec = ((mc.get("recommended") or {}).get("nearest") or {}) if st == 200 else {}
    note = f"{n} tool(s), {sum(len(t.get('components') or []) for t in d['tools'])} parts"
    if rec:
        note += f"; machine {rec.get('name') or rec.get('machine_id') or ''}"
    return _v("Fail", "; ".join(fails)) if fails else _v("Pass", note, tools=n)


def simulation_2(f, P, pt):
    if pt not in A.MOULD_TYPES:
        return _v("N/A", "mould simulation is for moulds and dies that are filled")
    if pt in ("plastic", "die_casting", "eps"):          # stage 78b: EPS fills from the fill guns of its mould design
        st, j = f.post(f"{P}/flow-simulation", {"gate_from": "design", "video": False})
        if st != 200:
            return _v("Fail", _detail(j))
        from backend.app import sim_jobs
        j = sim_jobs.wait(j["id"], 1200) or {}
        if j.get("status") != "done":
            return _v("Fail", f"flow simulation {j.get('status')}: {j.get('error', '')}"[:300])
        st, s = f.get(f"{P}/shot")                                      # stage 78b: the shot 3D of the tool design
        sh = (s or {}).get("shot") if st == 200 else None
        s2, b = f.get(f"{P}/shot.step")
        if not sh or s2 != 200 or not b.content.startswith(b"ISO-10303-21"):
            return _v("Fail", "no shot 3D (parts + feed system) for the tool design")
        before = gross_weight(f, P, pt, store=False).get("numbers") or {}   # stage 78b: the gross weight is the output of the
        after = gross_weight(f, P, pt).get("numbers") or {}                 # shot 3D: the RM cost stored again (as the page's button)
        s3, steps = f.get(f"{P}/steps")                  # stage 78b: the same verdict as the gate (a hard limit = Fail)
        rec = {s["step"]: s for s in (steps or {}).get("steps") or []}.get("sim2") if s3 == 200 else None
        if rec and rec.get("state") == "Fail":
            return _v("Fail", "Fail (hard limit or defect, stage 80): " + ((rec.get("latest") or {}).get("detail") or "")[:300],
                      shot_cm3=round(sh["shot_cm3"], 3))
        return _v("Watch", f"flow simulation on the mould gates runs; shot 3D {sh['shot_cm3']:.1f} cm³ = {sh['cavities']} × "
                           f"{sh['part_cm3']:.1f} + feed {sh['feed_cm3']:.2f} cm³; gross weight {before.get('gross') or 0:g} g "
                           f"(formula) → {after.get('gross') or 0:g} g (shot 3D), RM ₹{before.get('rm_inr') or 0:,.2f} → "
                           f"₹{after.get('rm_inr') or 0:,.2f}",
                  shot_cm3=round(sh["shot_cm3"], 3), feed_cm3=round(sh["feed_cm3"], 3), gross_formula=before.get("gross"),
                  gross_shot=after.get("gross"), rm_formula=before.get("rm_inr"), rm_shot=after.get("rm_inr"))
    # R6 (owner 20 Dec 2026): foundry (poured through the designed ingate, fed by the designed riser) and blow moulds
    st, j = f.post(f"{P}/flow-simulation", {"gate_from": "design", "video": False})
    if st != 200:
        return _v("Fail", _detail(j))
    from backend.app import sim_jobs
    j = sim_jobs.wait(j["id"], 1200) or {}
    if j.get("status") != "done":
        return _v("Fail", f"flow simulation {j.get('status')}: {j.get('error', '')}"[:300])
    state, det = _sim2_state(f, P)
    if state == "Fail":
        return _v("Fail", "Fail (defect on the mould design, R6): " + det[:300])
    return _v("Watch" if state == "Watch" else "Pass", f"Simulation 2 on the {'pattern' if pt == 'foundry' else 'blow mould'} design: "
              f"{state}; {det[:250]}")


def _sim2_state(f, P):
    s3, steps = f.get(f"{P}/steps")
    rec = {s["step"]: s for s in (steps or {}).get("steps") or []}.get("sim2") if s3 == 200 else None
    return (rec or {}).get("state"), ((rec or {}).get("latest") or {}).get("detail") or ""


def fix_mould(f, P, pt):
    """Stage 80 (R5): Fix mould design as on the Simulation page - when Simulation 2 fails, the draft of mould fixes is approved
    once (tool design Rev n+1) and Simulation 2 runs again on it (as the background re-run does in the app). A defect still
    there is shown (owner's decision: stop and show)."""
    if pt not in ("plastic", "die_casting", "eps", "foundry", "blow"):       # R6: foundry and blow moulds too
        return _v("N/A", "mould fixes are for plastic, die-casting, EPS, foundry and blow moulds")
    state, _ = _sim2_state(f, P)
    if state != "Fail":
        return _v("Pass", f"Simulation 2 {state or 'not run'}: nothing to fix")
    st, d = f.get(f"{P}/mould-fix")
    if st != 200:
        return _v("Fail", "Fix mould design: " + _detail(d))
    if not d.get("items"):
        why = "; ".join(f"{x['what']}: {x['why']}" for x in d.get("not_mould") or [])[:300]
        return _v("Fail", "no mould fix offered" + (f" - not fixed by the mould: {why}" if why else ""), offered=0)
    fea_txt = ""
    if (d.get("fea_check") or {}).get("needed"):          # R5 decision 8: squeeze pins get the core insert FEA in the draft
        st, fj = f.post(f"{P}/mould-fix/fea-check", {})
        if st != 200:
            return _v("Fail", "FEA of the squeeze pins: " + _detail(fj))
        from backend.app import sim_jobs
        fj = sim_jobs.wait(fj["job"]["id"], 1800) or {}
        if fj.get("status") != "done":
            return _v("Fail", f"FEA of the squeeze pins {fj.get('status')}: {fj.get('error', '')}"[:300])
        st, d = f.get(f"{P}/mould-fix")
        if st != 200:
            return _v("Fail", "Fix mould design after its FEA: " + _detail(d))
        fea_txt = (d.get("fea_check") or {}).get("text") or ""
    st, ap = f.post(f"{P}/mould-fix", {})
    if st != 200:
        return _v("Fail", "approval: " + _detail(ap))
    a = ap["approval"]
    st, j = f.post(f"{P}/flow-simulation", {"gate_from": "design", "video": False})
    if st != 200:
        return _v("Fail", "Simulation 2 again: " + _detail(j))
    from backend.app import sim_jobs
    j = sim_jobs.wait(j["id"], 1200) or {}
    if j.get("status") != "done":
        return _v("Fail", f"Simulation 2 again {j.get('status')}: {j.get('error', '')}"[:300])
    st, run = f.get(f"{P}/sim-runs/{j.get('result') or j.get('run_id')}") if (j.get("result") or j.get("run_id")) else (0, {})
    cleared = ((run or {}).get("summary") or run or {}).get("fix_cleared") if st == 200 else None
    after, det = _sim2_state(f, P)
    gross_weight(f, P, pt)                                # the RM cost on the new shot 3D, as the page does after Simulation 2
    cost = (d.get("cost") or {})
    made = (f"Rev{a['from_design_rev']:02d} → Rev{a['design_rev']:02d}: " + ", ".join(f"{x['fix']} ({x['label']})" for x in a["fixes"][:6])
            + (f"; tool cost {cost['tool_change_pct']:+.1f}%" if cost.get("tool_change_pct") is not None else ""))
    if fea_txt:
        made += f"; draft {fea_txt}"
    num = dict(fixes=len(a["fixes"]), design_rev=a["design_rev"], tool_change_pct=cost.get("tool_change_pct"), cleared=cleared,
               sim2_after=after, fea_check=d.get("fea_check"))
    if after == "Fail":
        return _v("Fail", f"{made}; Simulation 2 after the fix still Fail (shown, not fixed again): {det[:220]}", **num)
    return _v("Pass", f"{made}; Simulation 2 after the fix: {after}", **num)


def process_parameters(f, P, pt):
    st, d = f.get(f"{P}/process-parameters")
    if st == 400 and pt not in A.TOOL_TYPES:
        return _v("N/A", _detail(d))
    if st != 200:
        return _v("Fail", _detail(d))
    for k in ("xlsx", "pdf"):
        s2, b = f.get(f"{P}/process-parameters.{k}")
        if s2 != 200 or A._check_file(k, b.content):
            return _v("Fail", f"process parameters {k} does not open")
    risks = d.get("risks") or []
    bs = d.get("basis") or {}
    m = bs.get("machine") or {}
    basis = (("PROVISIONAL (Simulation 1) " if bs.get("provisional") else f"from {bs['label']} " if bs.get("label") else "")
             + (f"machine {m.get('machine_id') or ''} {m.get('tonnage_t') or 0:g} t; " if m else ""))
    return _v("Watch" if risks or bs.get("provisional") else "Pass",
              (basis + ("; ".join(risks) if risks else f"{len(d['parameters'])} parameters"))[:400],
              parameters=len(d["parameters"]), basis=bs.get("source"), machine=m.get("machine_id"))


def fea(f, P, pt, pid):
    """Stage 78c R3: FEA; when a part is over a limit, 'Fix until pass' with ONE approval at the default cost ceiling
    (fix_cost_ceiling_pct, Design rules), as the owner does on the FEA page; then the FEA result on the last revision."""
    if pt not in FEA_TYPES:
        return _v("N/A", "no FEA for this tool type")
    from backend.app import sim_jobs
    st, j = f.post(f"{P}/fea")
    if st == 400 and "not applicable" in _detail(j):
        return _v("N/A", _detail(j)[:200])
    if st != 200:
        return _v("Fail", _detail(j))
    j = sim_jobs.wait(j["id"], 1800) or {}
    if j.get("status") != "done":
        return _v("Fail", f"FEA job {j.get('status')}: {j.get('error', '')}"[:300])

    def state():
        st_, s_ = f.get(f"{P}/fea")
        runs_ = [(t["name"], p["name"], p["run"]) for t in s_["tools"] for p in t["parts"] if p.get("run") and not p.get("out_of_date")]
        return s_, runs_, [(tn, pn, r) for tn, pn, r in runs_ if r.get("failed") or not r.get("ok")]
    s, runs, bad = state()
    if not bad:
        return _v("Pass", f"{len(runs)} parts within the limits on tool design Rev{s['design_rev']:02d}")
    if not s.get("fix_offered"):
        return _v("Fail", "over the limit, no correction offered: " + ", ".join(f"{tn} / {pn} ({_why(r)})" for tn, pn, r in bad))
    st, go = f.post(f"{P}/fea/fix-until-pass", {"note": "flow check: Fix until pass at the default ceiling"})
    if st != 200:
        return _v("Fail", "Fix until pass could not start: " + _detail(go))
    j = sim_jobs.wait(go["job"]["id"], 7000) or {}
    st, fup = f.get(f"{P}/fea/fix-until-pass")
    last = (fup or {}).get("last") or {}
    steps = [{"design_rev": x["design_rev"], "lever": x["lever"], "fea": x.get("fea"), "cost_change_pct": x.get("cost_change_pct")}
             for x in last.get("steps") or []]
    s, runs, bad = state()
    cost = (f"; tool cost {steps[-1]['cost_change_pct']:+.1f}% (ceiling {last['approval']['ceiling_pct']:g}%)"
            if steps and steps[-1].get("cost_change_pct") is not None else "")
    concepts = None
    if last.get("result") == "No fix left" and bad and pt == "sheet_metal":
        concepts = _blank_concepts(f, P, state)
        if concepts.get("approved"):
            s, runs, bad = state()
            if not bad:
                return _v("Pass", f"{len(runs)} parts within the limits on tool design Rev{s['design_rev']:02d} after Fix until pass "
                                  f"and the large-blank concept {concepts['approved']}{cost}", revisions=steps, concepts=concepts)
    if last.get("result") == "Pass" and not bad:
        return _v("Pass", f"{len(runs)} parts within the limits on tool design Rev{s['design_rev']:02d} after Fix until pass "
                          f"({len(steps)} step(s): {', '.join(x['lever'] for x in steps)}){cost}", revisions=steps)
    over = "; over the limit: " + ", ".join(f"{tn} / {pn} ({_why(r)})" for tn, pn, r in bad) if bad else ""
    con = f"; large-blank concepts: {concepts['text']}" if concepts else ""
    return _v("Fail", f"Fix until pass: {last.get('result') or j.get('status')}: {(last.get('message') or j.get('error') or '')[:300]}{cost}"
                      f"{over}{con}", revisions=steps, concepts=concepts, loads=[{"part": pn, "force_t": round(float(r.get("force_n") or 0) / 9806.65, 1),
                                                         "outline_t": round(float(r.get("outline_force_n") or 0) / 9806.65, 1),
                                                         "face_t": round(float(r.get("face_force_n") or 0) / 9806.65, 1),
                                                         "bend_mm": r.get("max_deflection_mm"), "stress_mpa": r.get("max_von_mises_mpa"),
                                                         "ok": r.get("ok")} for _, pn, r in runs])


def _blank_concepts(f, P, state) -> dict:
    """Stage 80 R5: no shoe fix left - the three large-blank concepts side by side (the FEA preview of (a) runs first). The
    flow check stands in for the user and approves the cheapest concept whose FEA result passes, then runs the FEA again
    (and Fix until pass once more when a correction is offered)."""
    from backend.app import sim_jobs
    st, pv = f.post(f"{P}/fea/blank-concepts/preview")
    if st == 200:
        sim_jobs.wait(pv["job"]["id"], 3600)
    st, plan = f.get(f"{P}/fea/blank-concepts")
    if st != 200:
        return {"text": "could not be worked out: " + _detail(plan), "approved": None}
    rows, pick = [], None
    for die in plan["dies"]:
        for c in die["concepts"]:
            ch = (c.get("cost") or {}).get("tool_change_inr")
            rows.append({"die": die["key"], "kind": c["kind"], "offered": c.get("offered"), "fea_state": c.get("fea_state"),
                         "fea": (c.get("fea") or {}).get("text") if c.get("offered") else c.get("why"), "tool_change_inr": ch,
                         "shear": c.get("shear")})
            if c.get("offered") and c.get("fea_state") == "Pass" and ch is not None and (pick is None or ch < pick[2]):
                pick = (die["key"], c["kind"], ch)
    text = "; ".join(f"{r['kind']} {r['fea_state'] or 'not offered'}" + (f" ({r['tool_change_inr']:+,.0f} INR tool)" if r["tool_change_inr"] is not None else "")
                     for r in rows)
    out = {"text": text, "rows": rows, "approved": None}
    if not pick:
        return out | {"text": text + "; none passes: Go with risk"}
    st, a = f.post(f"{P}/fea/blank-concepts", {"die": pick[0], "concept": pick[1], "note": "flow check: cheapest concept that passes"})
    if st != 200:
        return out | {"text": text + "; approval refused: " + _detail(a)}
    out["approved"] = f"{pick[1]} (die {pick[0]}, tool design Rev{a['design_rev']:02d}, picked by the flow check)"
    st, j = f.post(f"{P}/fea")
    if st == 200:
        sim_jobs.wait(j["id"], 3600)
    s_, _runs, bad = state()
    if bad and s_.get("fix_offered"):
        st, go = f.post(f"{P}/fea/fix-until-pass", {"note": "flow check: Fix until pass after the large-blank concept"})
        if st == 200:
            sim_jobs.wait(go["job"]["id"], 7000)
    return out


def _why(r: dict) -> str:
    """Why one FEA run is not OK: the error, or the bend / stress against its limit."""
    if r.get("failed"):
        return "run failed: " + str(r.get("error") or "")[:120]
    out = []
    if not r.get("ok_deflection", True):
        out.append(f"bend {r.get('max_deflection_mm')} > {r.get('limit_deflection_mm')} mm")
    if not r.get("ok_stress", True):
        out.append(f"stress {r.get('max_von_mises_mpa')} > {r.get('limit_stress_mpa')} MPa")
    return "; ".join(out) or "not OK"



def _go_with_risk(f, P, blocked: dict) -> list[str]:
    """Stage 78b: a failed check blocks the Tool BOM, cost and output (409). The flow check then does what a user may do to
    go on - Go with risk, with a reason - so the outputs are still checked; the blocking is reported."""
    done = []
    for b in blocked.get("blocked") or []:
        st, r = f.post(f"{P}/steps/{b['step']}/risk", {"reason": "flow check: go with risk to check the outputs"})
        done.append(f"{b['label']} Rev{b['rev']:02d} Fail → Go with risk" + ("" if st == 200 else f" refused: {_detail(r)}"))
    return done


def tool_bom(f, P, pt):
    st, d = f.get(f"{P}/tool-bom")
    risk = []
    if st == 409:                                   # stage 78b: blocked by a failed check
        risk = _go_with_risk(f, P, d.get("blocked") or {})
        st, d = f.get(f"{P}/tool-bom")
        if st == 200:
            d["_risk"] = risk
    if st != 200:
        return _v("Fail", _detail(d))
    st, tr = f.get(f"{P}/tool-cost/trace")
    if d.get("tool_total") is None or st != 200:
        return _v("Fail", "no tool cost behind the Tool BOM")
    if abs(d["tool_total"] - tr["value"]) > 1e-6 * max(1, tr["value"]):
        return _v("Fail", f"Tool BOM {d['tool_total']:.2f} ≠ tool cost {tr['value']:.2f}")
    extra = [x["name"] for x in d["cost"] if "Parallel" in str(x.get("name")) or "extra thickness" in str(x.get("name"))]
    warn = (d.get("gate") or {}).get("warnings") or []
    txt = (f"{len(d['design'])} design parts, {len(d['cost'])} cost lines" + (f"; FEA correction lines: {', '.join(extra)}" if extra else "")
           + (f"; BLOCKED first: {'; '.join(risk)}" if risk else "") + (f"; warnings: {' | '.join(warn)}" if warn else ""))
    return _v("Watch" if risk or warn else "Pass", txt[:600], lines=len(d["cost"]), blocked=len(risk), warnings=len(warn))


def revisions(f, P, pt):
    """Stage 78b: the Revisions tab - every step's state and revision, the risks and the set revisions."""
    st, d = f.get(f"{P}/steps")
    if st != 200:
        return _v("Fail", _detail(d))
    s2, pdf = f.get(f"{P}/revisions.pdf")
    if s2 != 200 or A._check_file("pdf", pdf.content):
        return _v("Fail", "revisions PDF does not open")
    rows = "; ".join(f"{x['label'].split(' (')[0]} {x['state']}" + (f" R{x['latest']['rev']:02d}" if x.get("latest") else "")
                     for x in d["steps"])
    sets = [x["rev"] for x in d["sets"]]
    open_r = [r for r in d["risks"] if not r.get("closed_at")]
    return _v("Watch" if open_r else "Pass", (rows + f"; sets {', '.join(sets) or 'none'}" + (f"; open risks {len(open_r)}" if open_r else ""))[:700],
              sets=len(sets), risks=len(d["risks"]), open_risks=len(open_r))


def tool_cost(f, P, pt):
    part = f.get(P)[1]
    t = part.get("tool_capex_inr")
    if not t or t <= 0:
        return _v("Fail", f"tool cost {t!r}")
    for k in ("xlsx", "pdf"):
        s2, b = f.get(f"{P}/tool-cost/export.{k}")
        if s2 != 200 or A._check_file(k, b.content):
            return _v("Fail", f"tool cost {k} does not open")
    s3, pc = f.get(f"{P}/piece-cost")
    pc = pc if s3 == 200 else {}
    if s3 == 200 and not pc.get("latest") and (pc.get("live") or {}).get("value_inr"):
        f.post(f"{P}/piece-cost", {"reason": "flow check"})          # the page's Store part cost button
        s3, pc = f.get(f"{P}/piece-cost")
        pc = pc if s3 == 200 else {}
    piece = (pc.get("latest") or {}).get("piece_cost_inr")
    if not piece or piece <= 0:
        return _v("Fail", f"tool ₹{t:,.0f}, but no part cost: {pc.get('problem') or 'not stored'}", tool_inr=t)
    return _v("Pass", f"tool ₹{t:,.0f}, part ₹{piece:,.2f}", tool_inr=t, piece_inr=piece)


def output_pack(f, P, pt, pid):
    from backend.app import output_pack as op
    st, p = f.post(f"{P}/output-packs", {"force": True})
    if st != 200:
        return _v("Fail", _detail(p))
    p = op.wait(pid, p["id"], 5400)
    items = p.get("items") or []
    bad = [f"{x['label']}: {x.get('reason') or x.get('status')}" for x in items if x.get("status") not in ("done", "n/a")]
    na = [x["label"] for x in items if x.get("status") == "n/a"]
    if p.get("status") != "done" or bad:
        return _v("Fail", f"pack {p.get('status')}: " + "; ".join(bad)[:600], items=len(items))
    s2, z = f.get(f"{P}/output-packs/{p['id']}/pack.zip")
    if s2 != 200 or A._check_file("zip", z.content):
        return _v("Fail", "pack ZIP does not open")
    return _v("Pass", f"{p.get('zip_name')}: {len(items) - len(na)} items OK" + (f", {len(na)} not applicable" if na else ""),
              items=len(items), size_kb=round(len(z.content) / 1024))


def run_case(f: Flow, name: str, pack: bool) -> dict:
    t0 = time.time()
    pid, pt = register(f, name)
    P = f"/api/parts/{pid}"
    steps = [("Design analysis", lambda: design_analysis(f, P, pt)), ("Strip layout", lambda: strip_layout(f, P, pt)),
             ("Gross weight", lambda: gross_weight(f, P, pt)), ("Simulation 1 (part)", lambda: simulation_1(f, P, pt)),
             ("Fix part 3D (stage 79)", lambda: fix_part_3d(f, P, pt)), ("Tool design", lambda: tool_design(f, P, pt)), ("Simulation 2 (mould / die)", lambda: simulation_2(f, P, pt)),
             ("Fix mould design (stage 80)", lambda: fix_mould(f, P, pt)),
             ("Process parameters", lambda: process_parameters(f, P, pt)), ("FEA", lambda: fea(f, P, pt, pid)),
             ("Tool BOM", lambda: tool_bom(f, P, pt)), ("Tool cost", lambda: tool_cost(f, P, pt)),
             ("Output (Tool / Mould pack)", (lambda: output_pack(f, P, pt, pid)) if pack else (lambda: _v("N/A", "skipped (--no-pack)"))),
             ("Revisions (step records)", lambda: revisions(f, P, pt))]
    out = {"case": name, "part_type": pt, "part_id": pid, "steps": []}
    for label, fn in steps:
        s0 = time.time()
        try:
            v = fn()
        except Exception:                                   # noqa: BLE001
            v = _v("Fail", "error: " + traceback.format_exc().strip().splitlines()[-1][:300])
        v |= {"step": label, "s": round(time.time() - s0, 1)}
        out["steps"].append(v)
        print(f"  {name:24s} {label:28s} {v['verdict']:9s} {v['detail'][:110]}", flush=True)
    out["ok"] = not any(s["verdict"] == "Fail" for s in out["steps"])
    out["s"] = round(time.time() - t0, 1)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-pack", action="store_true")
    ap.add_argument("--parts", default="", help="JSON list of your own parts: name, file (absolute path), material, process, "
                    "annual_volume; with --parts only these run (keep the files and the results out of the repository)")
    args = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="dtc_flow_"))
    A._env(tmp)
    from fastapi.testclient import TestClient
    from backend.app.main import app
    f = Flow(TestClient(app))
    res = []
    names = FLOW_CASES
    if args.parts:
        for x in json.loads(Path(args.parts).read_text()):
            EXTRA[x["name"]] = (x["file"], x["material"], x["process"], x.get("annual_volume"))
        names = list(EXTRA)
    for name in names:
        if args.only and args.only not in name:
            continue
        print(f"== {name}", flush=True)
        try:
            res.append(run_case(f, name, not args.no_pack))
        except Exception:                                   # noqa: BLE001
            res.append({"case": name, "ok": False, "error": traceback.format_exc()[-800:], "steps": []})
        Path(args.out).write_text(json.dumps(res, indent=1, default=str))
    ok = sum(r["ok"] for r in res)
    print(f"FLOW CHECK: {ok}/{len(res)} cases without a Fail")
    return 0 if ok == len(res) else 1


if __name__ == "__main__":
    sys.exit(main())
