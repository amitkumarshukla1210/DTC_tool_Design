"""Where the process numbers of a part come from (roadmap stage 78b, part B): cycle time, clamp / press force and machine.

    Simulation 2  the flow simulation run with the mould design's own gates (gate_from 'design') on the part's current revision
                  and the current tool design (same gates, gate size and tool design revision): plastic, die casting, EPS. Its
                  clamp force is used, and its cycle time plus the steps the flow simulation does not model, from Simulation 1
                  (insert loading, ladling, steaming: CYCLE_ADD). Foundry and blow moulds: their flow simulation gives no
                  production cycle or clamp force, so Simulation 1 stays (not provisional).
    Provisional   no such run: the numbers of Simulation 1 (the part alone) and the tool cost's try-out machine, as before
                  stage 78b, marked 'Provisional - run Simulation 2'.
    Machine       the production machine you chose on the part (stage 33) always wins, at its full force; else, with Simulation 2,
                  the next machine of Master data → Machines above its clamp force; else (provisional) the tool cost's try-out
                  machine. The strength check (FEA) loads the tool with the full force of that machine (owner's decision, 16 Dec
                  2026: "I will select machine 400 t, and FEA runs on 400 t"); provisional without a chosen machine: the tool
                  cost force as before.
The part cost uses this cycle time and this machine's hour rate; a change makes the stored part cost out of date and the next
calculation is stored as a new version with the reason (old → new).
"""

from __future__ import annotations

import hashlib
import json

from sqlalchemy import select

from . import projects_db as db

SIM2_TYPES = ("plastic", "die_casting", "eps")         # flow simulation with the mould design's gates, cycle and clamp force
# stage 80 R6: foundry and blow moulds get a Simulation 2 too (the check on their design: ingate + riser, blow mould with its
# fixes); their process numbers stay from Simulation 1 (their flow simulation gives no production cycle / clamp force)
CHECK_TYPES = SIM2_TYPES + ("foundry", "blow")
DESIGN_GATE_TYPES = CHECK_TYPES
CYCLE_ADD = {"plastic": ("insert_load_s",), "die_casting": ("ladle_s",), "eps": ("steam_s",)}   # Simulation 1 steps Sim 2 lacks
PROVISIONAL = "Provisional - run Simulation 2 (flow simulation with the mould design's gates) on the latest tool design"


def design_sig(part_id: int, part_type: str) -> str:
    """Fingerprint of what Simulation 2 depends on in the tool design: the designed gates and gate size (where the melt enters
    each cavity, and how). Blank for other part types.

    Stage 78c R3 root cause (flow check, sample plastic_large): the tool design revision number was part of it, so every FEA
    correction (support pillars, a thicker B plate, a bigger mould base - none of them touches a cavity or a gate) made
    Simulation 2 'out of date'; the process basis then fell back to Simulation 1 and the FEA load jumped from the machine's
    1300 t (Simulation 2) to the 3513 t of the tool-cost clamp formula, and 'Fix until pass' chased a load 2.7 x too high.
    A change of the gates (or of the part) still makes Simulation 2 out of date."""
    if part_type not in DESIGN_GATE_TYPES:
        return ""
    from . import register
    gd = register.design_gates(part_id)
    if not gd:
        return ""
    data = {"points": gd.get("points"), "thk": gd.get("thk_mm"), "width": gd.get("width_mm"), "per_cavity": gd.get("per_cavity")}
    if gd.get("fixes"):                    # stage 80: a mould fix (vent, overflow, cooler …) makes Simulation 2 out of date too
        data["fixes"] = gd["fixes"]
    return hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _sim2_run(part_id: int, part_type: str, rev: str, check: bool = False) -> dict | None:
    """The latest flow simulation run that counts as Simulation 2 for the current part and tool design, else None.
    check: as the Simulation 2 check (foundry and blow moulds too; no cycle / clamp force needed)."""
    if part_type not in (CHECK_TYPES if check else SIM2_TYPES):
        return None
    with db.engine().connect() as conn:
        rows = conn.execute(select(db.sim_runs.c.id, db.sim_runs.c.rev, db.sim_runs.c.summary, db.sim_runs.c.created_at)
                            .where(db.sim_runs.c.part_id == part_id, db.sim_runs.c.kind == "flow")
                            .order_by(db.sim_runs.c.id.desc())).mappings().all()
        material = conn.execute(select(db.parts.c.material).where(db.parts.c.id == part_id)).scalar()
    sig = None
    for r in rows:
        if r["rev"] != rev:
            continue
        s = r["summary"] or {}
        st = s.get("settings") or {}
        ran = (s.get("material") or {}).get("material")
        if ran and material and ran != material:          # 30 Dec 2026: made with another grade: out of date
            continue
        if part_type in DESIGN_GATE_TYPES:
            if st.get("gate_from") != "design":
                continue
            if sig is None:
                sig = design_sig(part_id, part_type)
            if not sig or st.get("design_sig") != sig:
                continue
        res = s.get("results") or {}
        if not check and (not res.get("cycle_s") or not res.get("clamp_t")):
            continue
        return {"id": r["id"], "results": res, "machine": s.get("machine") or {},
                "at": r["created_at"].isoformat() if r["created_at"] else None}
    return None


def _chosen(part_id: int) -> dict | None:
    """The production machine chosen on the part (stage 33) with a tonnage, else None."""
    from . import machine_spec
    try:
        spec = (machine_spec.get(part_id) or {}).get("spec") or {}
    except Exception:  # noqa: BLE001 - no machine family for this process
        return None
    return spec if spec.get("tonnage_t") else None


def _catalog_machine(part_type: str, tonnage: float, machine_id: str | None = None) -> dict | None:
    """A machine of Master data → Machines for the hour rate: the one named, else the smallest at or above the tonnage."""
    from . import costing_setup, master_data
    process = master_data.parameters(part_type).get("trial_machine_process")
    ms = costing_setup.tables()["machines"]
    if machine_id:
        m = next((m for m in ms if m["machine_id"] == machine_id), None)
        if m:
            return m
    fits = sorted((m for m in ms if m["process"] == process and (m["tonnage_t"] or 0) >= tonnage - 1e-9),
                  key=lambda m: m["tonnage_t"])
    return fits[0] if fits else None


def basis(part_id: int, part_type: str, rev: str, sim1: dict | None = None) -> dict:
    """{source: 'sim2' | 'sim1', provisional, label, run_id, cycle_s, clamp_t, cycle_note, machine: {machine_id, name, tonnage_t,
    why} | None, machine_chosen}. cycle_s / clamp_t are None without Simulation 2 (the caller keeps its Simulation 1 numbers).
    sim1: Simulation 1 results (to add the steps Simulation 2 does not model); read when not given."""
    run = _sim2_run(part_id, part_type, rev)
    chosen = _chosen(part_id)
    out = {"source": "sim2" if run else "sim1", "provisional": run is None and part_type in SIM2_TYPES,
           "run_id": run["id"] if run else None, "cycle_s": None, "clamp_t": None, "cycle_note": "", "machine": None,
           "machine_chosen": bool(chosen)}
    if run:
        if sim1 is None:
            from . import register
            sim1 = register._simulate(part_id)[2]["results"]
        add = {k: float(sim1.get(k) or 0) for k in CYCLE_ADD.get(part_type, ())}
        out["cycle_s"] = float(run["results"]["cycle_s"]) + sum(add.values())
        out["clamp_t"] = float(run["results"]["clamp_t"])
        out["cycle_note"] = (f"Simulation 2 cycle {float(run['results']['cycle_s']):.1f} s"
                             + "".join(f" + {k} {v:.1f} s (Simulation 1)" for k, v in add.items() if v))
        out["label"] = f"Simulation 2 (flow simulation run #{run['id']} with the mould design's gates)"
    else:
        out["label"] = PROVISIONAL if out["provisional"] else "Simulation 1 (the part alone)"
    if chosen:
        m = _catalog_machine(part_type, float(chosen["tonnage_t"]), chosen.get("machine_id"))
        out["machine"] = {"machine_id": (m or {}).get("machine_id"), "name": (m or {}).get("name") or "",
                          "tonnage_t": float(chosen["tonnage_t"]),
                          "why": f"production machine you chose ({float(chosen['tonnage_t']):g} t)"
                                 + ("" if m and m["machine_id"] == chosen.get("machine_id") else
                                    f"; hour rate of {m['machine_id']} ({float(m['tonnage_t'] or 0):g} t)" if m else
                                    "; no machine of that size in Master data → Machines for the hour rate")}
    elif run:
        m = _catalog_machine(part_type, out["clamp_t"])
        out["machine"] = ({"machine_id": m["machine_id"], "name": m["name"], "tonnage_t": float(m["tonnage_t"] or 0),
                           "why": f"next machine above the Simulation 2 clamp force {out['clamp_t']:.1f} t"} if m else
                          {"machine_id": None, "name": "", "tonnage_t": 0.0,
                           "why": f"no machine of Master data → Machines takes the Simulation 2 clamp force {out['clamp_t']:.1f} t"})
    return out


def key(b: dict) -> dict:
    """The part of the basis a stored cost depends on."""
    m = b.get("machine") or {}
    return {"source": b["source"], "run": b.get("run_id"), "machine": m.get("machine_id"), "machine_t": m.get("tonnage_t")}


def change_text(old: dict | None, new: dict | None) -> str:
    """'Simulation 2 run #12 (was Simulation 1); machine IMM-350 (was IMM-250)' - why a stored cost changed, or ''."""
    if not new or (old or {}) == new:
        return ""
    old = old or {}
    name = lambda k: f"Simulation 2 run #{k['run']}" if k.get("source") == "sim2" else "Simulation 1 (provisional)"
    parts = []
    if (old.get("source"), old.get("run")) != (new.get("source"), new.get("run")):
        parts.append(f"cycle time from {name(new)}" + (f" (was {name(old)})" if old else ""))
    if (old.get("machine"), old.get("machine_t")) != (new.get("machine"), new.get("machine_t")) and new.get("machine"):
        parts.append(f"machine {new['machine']} {new.get('machine_t') or 0:g} t"
                     + (f" (was {old['machine']} {old.get('machine_t') or 0:g} t)" if old.get("machine") else " (was the try-out machine)"))
    return "; ".join(parts)
