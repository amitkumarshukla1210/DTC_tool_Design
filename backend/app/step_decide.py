"""Decision table of a step (owner, 2 Jan 2027, rule 2).

"4th Step - Decision: Go with risk, or OK, or Part 3D change, and my selection and apply." Design analysis, Simulation 1, Tool
design, Simulation 2 and FEA end with a table: one row per point the step found, a dropdown per row, a reason that may stay empty,
and Apply. The owner's answers (2 Jan 2027): every choice is picked in the row's dropdown; the reason is optional; a Watch step
(points to look at, no hard failure) is closed the same way, Design analysis included.

    OK or Go with risk on every row   the step is done: its state is "OK" (all OK) or "Risk" (one row or more with risk), it gets
                                      the done colour and tick, its files are ready and the next step may start (rule 1).
    a change on any row               the step is not done: Part 3D change (the app makes the corrected 3D, or a new 3D is
                                      uploaded), Mould design change (Simulation 2) or Tool design correction (Tool design, FEA),
                                      then the step runs again as its next revision, which needs its own decision.

A decision belongs to one revision of the step: a new revision (new 3D, new tool design, run again) needs a new one. Go with risk
still writes its risk acceptance (risk_acceptances) so the output pack lists it as before; the FEA keeps its decision per line
(fea_decisions), where OK and Go with risk both let the line pass (OK is written in the reason).
"""

from __future__ import annotations

from sqlalchemy import select

from . import projects_db as db

DECIDE = ("design_analysis", "sim1", "tool_design", "sim2", "fea")
OPEN_STATES = ("Watch", "Fail")                 # a step in one of these waits for its decision table
LABEL = {"ok": "OK", "risk": "Go with risk", "part3d": "Part 3D change", "mould": "Mould design change",
         "tool": "Tool design correction"}
CHOICES = {"design_analysis": ("ok", "risk", "part3d"), "sim1": ("ok", "risk", "part3d"), "tool_design": ("ok", "risk", "tool"),
           "sim2": ("ok", "risk", "mould", "part3d"), "fea": ("ok", "risk", "tool")}
CLOSING = ("ok", "risk")


class DecideError(ValueError):
    pass


def _key(text: str) -> str:
    import hashlib
    return hashlib.sha1(str(text).encode()).hexdigest()[:12]


def _pt(text, level, key=None, **more) -> dict:
    return {"key": key or _key(text), "text": str(text), "level": level} | more


def _latest_rev(part_id: int, step: str) -> dict | None:
    t = db.step_revisions
    with db.engine().connect() as conn:
        r = conn.execute(select(t).where(t.c.part_id == part_id, t.c.step == step).order_by(t.c.rev.desc()).limit(1)).mappings().first()
    return dict(r) if r else None


def points(part_id: int, step: str) -> list[dict]:
    """The points of the step's present result: [{key, text, level (Fail | Watch)}], from the same sources as its state."""
    from . import step_revs
    if step == "design_analysis":
        from . import design_analysis
        got = design_analysis.kept(part_id) or {}
        out = []
        for s in got.get("sections") or []:
            for r in s.get("rows") or []:
                if r.get("status") in ("bad", "warn"):
                    val = f"{r.get('value')} {r.get('unit') or ''}".strip() if r.get("value") not in (None, "") else ""
                    text = f"{s.get('title')}: {r.get('name')}" + (f" = {val}" if val else "") + (f" ({r.get('note')})" if r.get("note") else "")
                    out.append(_pt(text, "Not OK" if r["status"] == "bad" else "Watch", _key(f"{s.get('title')}|{r.get('name')}")))
        return out
    if step == "sim1":
        from . import register
        if step_revs.part_type(part_id) == "sheet_metal":
            c = register.crack_check_result(part_id)
            return [_pt(f"{r.get('label')}: {r.get('message') or ''}".strip(": "), "Fail" if r.get("status") == "red" else "Watch",
                        _key(r.get("label")))
                    for r in c.get("rows") or [] if r.get("status") in ("red", "amber")]
        if step_revs.part_type(part_id) == "forging":
            last = _latest_rev(part_id, step) or {}
            return [_pt(last.get("detail") or "fill check", "Fail")] if last.get("result") == "Fail" else []
        got = register.simulation_kept(part_id)
        corr = (got[2].get("corrections") if got else None) or []
        return [_pt(c, "Fail" if c.startswith(step_revs.SIM1_HARD) else "Watch") for c in corr]
    if step == "tool_design":
        from . import design_check, register
        s = register.tool_design_summary(part_id)
        return [_pt(f"{t.get('name')}: {str(n)[len(design_check.PREFIX):]}", "Watch")
                for t in s["tools"] for n in (t.get("notes") or []) if str(n).startswith(design_check.PREFIX)]
    if step == "sim2":
        last = _latest_rev(part_id, step) or {}
        run_id = (last.get("source") or {}).get("sim_run") or (last.get("numbers") or {}).get("run_id")
        if not run_id:
            return []
        with db.engine().connect() as conn:
            summ = conn.execute(select(db.sim_runs.c.summary).where(db.sim_runs.c.id == run_id)).scalar() or {}
        hard = step_revs.SIM2_HARD + step_revs.SIM2_DEFECTS
        return [_pt(c, "Fail" if c.startswith(hard) or any(x in c for x in step_revs.SIM2_HARD_IN) else "Watch")
                for c in summ.get("corrections") or []]
    if step == "fea":
        from . import fea, fea_decisions
        rows = [x for x in fea_decisions.lines(fea.summary(part_id)["tools"]) if not x["out_of_date"]]
        return [_pt(f"{x['tool']} / {x['name']}", "Fail", f"run{x['run_id']}", run_id=x["run_id"], can_correct=x["can_correct"])
                for x in rows]
    raise DecideError(f"{step}: no decision table for this step.")


def _decisions(part_id: int) -> dict:
    """{step: newest decision row}"""
    t = db.step_decisions
    out = {}
    with db.engine().connect() as conn:
        for r in conn.execute(select(t).where(t.c.part_id == part_id).order_by(t.c.id)).mappings():
            d = dict(r)
            if d.get("at") is not None and hasattr(d["at"], "isoformat"):
                d["at"] = d["at"].isoformat(timespec="seconds")
            out[d["step"]] = d
    return out


def current(part_id: int, latest: dict) -> dict:
    """{step: decision} of the steps whose newest decision belongs to their latest revision (latest = {step: revision row})."""
    out = {}
    for k, d in _decisions(part_id).items():
        last = latest.get(k)
        if last and d.get("step_rev_id") == last.get("id"):
            out[k] = {"closed": bool(d["closed"]), "risk": any(r.get("choice") == "risk" for r in d.get("rows") or []),
                      "change": sorted({r.get("choice") for r in d.get("rows") or []} - set(CLOSING)), "rows": d.get("rows") or [],
                      "by": d.get("by") or "", "at": d.get("at"), "rev": d.get("step_rev")}
    return out


def table(part_id: int, step: str) -> dict:
    """What box 4 (Decision) shows: the points, the choices, the decision already taken for this revision."""
    from . import step_revs
    if step not in DECIDE:
        raise DecideError(f"{step}: no decision table for this step.")
    st = step_revs.status(part_id)
    s = next((x for x in st["steps"] if x["step"] == step), None)
    if s is None:
        raise DecideError(f"{step}: not a step of this part.")
    last = s["latest"] or {}
    pts = points(part_id, step) if s["state"] not in ("Not run", "N/A") else []
    return {"step": step, "label": s["label"], "state": s["state"], "rev": last.get("rev"), "points": pts,
            "choices": [{"value": c, "label": LABEL[c]} for c in CHOICES[step]], "decision": s.get("decision"),
            "open": s["state"] in OPEN_STATES}


def decide(part_id: int, step: str, rows: list[dict], user: dict | None) -> dict:
    """Apply: rows = [{key, choice, reason}] for every point of the step's latest revision. Stored as one row; closes the step when
    every point is OK or Go with risk. Returns {closed, change, next, status}."""
    from . import register, step_revs
    if step not in DECIDE:
        raise DecideError(f"{step}: no decision table for this step.")
    who = (user or {}).get("name") or (user or {}).get("username") or register.user()
    st = step_revs.refresh(part_id, only=(step,))
    s = next(x for x in st["steps"] if x["step"] == step)
    if s["state"] not in OPEN_STATES:
        raise DecideError(f"{s['label']} is {s['state']}: there is nothing to decide now.")
    last_pub = s["latest"]
    last = _latest_rev(part_id, step)
    if not last or not last_pub or last["id"] != last_pub["id"]:
        raise DecideError(f"{s['label']} has changed since the page was opened. Open the page again.")
    pts = points(part_id, step)
    if not pts:
        raise DecideError(f"{s['label']} has no point to decide: open the page again.")
    given = {str(r.get("key")): r for r in rows or []}
    stored, missing = [], []
    for p in pts:
        r = given.get(p["key"])
        choice = str((r or {}).get("choice") or "")
        if choice not in CHOICES[step]:
            missing.append(p["text"][:80])
            continue
        stored.append(p | {"choice": choice, "reason": str((r or {}).get("reason") or "").strip()[:1000]})
    if missing:
        raise DecideError("Pick a choice in the dropdown of every row first: " + "; ".join(missing[:3]) + (" …" if len(missing) > 3 else ""))
    extra = set(given) - {p["key"] for p in pts}
    if extra:
        raise DecideError(f"{s['label']} has changed since the page was opened (the points are not the same). Open the page again.")
    change = sorted({x["choice"] for x in stored} - set(CLOSING))
    closed = not change
    if step == "fea":
        from . import fea_decisions
        fea_decisions.save(part_id, [{"run_id": x["run_id"], "decision": "correct" if x["choice"] == "tool" else "risk",
                                      "reason": ("OK" + (f": {x['reason']}" if x["reason"] else "")) if x["choice"] == "ok" else x["reason"]}
                                     for x in stored if x["choice"] != "tool" or x.get("can_correct")], who)
    with db.engine().begin() as conn:
        conn.execute(db.step_decisions.insert().values(part_id=part_id, step=step, step_rev_id=last["id"], step_rev=last["rev"],
                                                       rows=stored, closed=closed, by=who, at=db.now()))
        if closed and step != "fea" and any(x["choice"] == "risk" for x in stored):
            risky = [x for x in stored if x["choice"] == "risk"]
            said = [x["reason"] for x in risky if x["reason"]]
            conn.execute(db.risk_acceptances.insert().values(
                part_id=part_id, step=step, step_rev_id=last["id"], step_rev=last["rev"], part_rev=last["part_rev"],
                reason=("; ".join(dict.fromkeys(said)) or "no reason given")[:1000],
                detail="Go with risk on: " + "; ".join(x["text"] for x in risky)[:900], numbers=last["numbers"], accepted_by=who,
                accepted_at=db.now()))
        register._log(conn, "part", part_id, "step_decision", {
            "step": step, "rev": last["rev"], "closed": closed,
            "rows": [f"{LABEL[x['choice']]}: {x['text'][:120]}" + (f" ({x['reason'][:120]})" if x["reason"] else "") for x in stored][:40]})
    step_revs._GATE_MEMO.pop(part_id, None)
    nxt = None
    if "part3d" in change:
        nxt = "part3d"
    elif "mould" in change:
        nxt = "mould"
    elif "tool" in change:
        nxt = "tool"
    out = step_revs.refresh(part_id)
    if closed:                                   # rule 1: the next step starts now that this one is done
        from . import step_runner
        step_runner.start(part_id, f"your decision on {s['label']}")
    return {"closed": closed, "change": change, "next": nxt, "status": out}
