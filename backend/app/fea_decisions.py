"""Decision per line of the FEA table (owner, 25 Dec 2026).

"4 tools, 3 lines each: 12 lines, all failed. I decide: for 10 lines I go with risk, but 2 need correction; then I run the FEA again for
these two only." Every line over a limit (or that could not be checked) gets one of
    risk      go with risk, with a written reason (one reason may be used for many lines at once)
    correct   do correction: the correction of the tool design takes these lines only
A decision belongs to one FEA result (run). A line that is not calculated again keeps its result and so its decision; a new result needs
a new decision. Rows are only added (who, when); the newest one of a run counts.

The Tool BOM, the cost files and the output pack stay blocked until every failed line has passed or goes with risk (owner: "Every line
decided"). When all of them go with risk, the FEA step gets its risk acceptance (risk_acceptances) as it did for the whole step before.
"""

from __future__ import annotations

from sqlalchemy import select

from . import projects_db as db

CHOICES = ("correct", "risk", "")
MIN_REASON = 0                  # owner, 2 Jan 2027: the reason for Go with risk is optional


class DecisionError(ValueError):
    pass


def _latest(conn, part_id: int) -> dict:
    t = db.fea_decisions
    out = {}
    for r in conn.execute(select(t).where(t.c.part_id == part_id).order_by(t.c.id)).mappings():
        out[r["run_id"]] = {"decision": r["decision"], "reason": r["reason"] or "", "by": r["by"],
                            "at": r["at"].isoformat(timespec="seconds") if r["at"] else None}
    return out


def of(part_id: int) -> dict:
    """{run id: {decision, reason, by, at}}, the newest decision of each result."""
    with db.engine().connect() as conn:
        return _latest(conn, part_id)


def _bad(run: dict | None) -> bool:
    return bool(run) and bool(run.get("failed") or not run.get("ok"))


def lines(tools: list) -> list[dict]:
    """The lines whose last result is over a limit or could not be checked: {run_id, tool, name, out_of_date, decision, ...}."""
    return [{"run_id": p["run"]["id"], "tool_key": t["key"], "tool": t["name"], "item": p["item"], "name": p["name"],
             "design_rev": int(p["run"].get("checked_on", p["run"].get("design_rev")) or 0), "out_of_date": bool(p.get("out_of_date")),
             "can_correct": bool(p.get("can_correct"))} | {k: (p.get("decision") or {}).get(k) or "" for k in ("decision", "reason", "by", "at")}
            for t in tools for p in t["parts"] if _bad(p.get("run"))]


def undecided(tools: list) -> list[dict]:
    """Lines of the present design that wait for a decision."""
    return [x for x in lines(tools) if not x["out_of_date"] and not x["decision"]]


def blocking(tools: list) -> list[dict]:
    """Lines that keep the outputs blocked: failed at their last check, and not going with risk."""
    return [x for x in lines(tools) if x["decision"] != "risk"]


def _add(conn, part_id: int, rows: list[dict], decision: str, reason: str, who: str) -> None:
    conn.execute(db.fea_decisions.insert(), [dict(part_id=part_id, run_id=x["run_id"], tool_key=x["tool_key"], item=x["item"], name=x["name"],
                                                  design_rev=x["design_rev"], decision=decision, reason=reason[:1000], by=who, at=db.now())
                                             for x in rows])


def save(part_id: int, choices: list[dict], user: str) -> int:
    """choices: [{run_id, decision, reason}]. All of them are checked first: one that cannot be stored stores none."""
    from . import fea, register
    s = fea.summary(part_id)
    here = {x["run_id"]: x for x in lines(s["tools"]) if not x["out_of_date"]}
    todo: dict = {}
    for c in choices or []:
        try:
            x = here.get(int(c.get("run_id")))
        except (TypeError, ValueError):
            x = None
        decision, reason = str(c.get("decision") or ""), str(c.get("reason") or "").strip()
        if x is None:
            raise DecisionError("The table has changed since you opened it (the line passed, or was checked again). Open the FEA page again.")
        what = f"{x['tool']}: {x['name']}"
        if decision not in CHOICES:
            raise DecisionError(f"{what}: the decision is 'Do correction' or 'Go with risk'.")
        if decision == "risk" and len(reason) < MIN_REASON:
            raise DecisionError(f"{what}: write the reason for going with the risk (at least a few words).")
        if decision == "correct" and not x["can_correct"]:
            raise DecisionError(f"{what}: the software has no automatic correction for this line. Change the tool design yourself, or go with risk.")
        if (decision, reason if decision == "risk" else "") != (x["decision"], x["reason"]):
            todo.setdefault((decision, reason if decision == "risk" else ""), []).append(x)
    if todo:
        with db.engine().begin() as conn:
            for (decision, reason), rows in todo.items():
                _add(conn, part_id, rows, decision, reason, user)
                register._log(conn, "part", part_id, "fea_decision", {
                    "decision": {"risk": "Go with risk", "correct": "Do correction", "": "Decision taken back"}[decision], "reason": reason[:300],
                    "lines": [f"{x['tool']}: {x['name']}" for x in rows][:40]})
    return sum(len(v) for v in todo.values())


def _reason(rows: list[dict]) -> str:
    said = list(dict.fromkeys(x["reason"] for x in rows))
    return (said[0] if len(said) == 1 else "; ".join(f"{x['tool']} / {x['name']}: {x['reason']}" for x in rows))[:1000]


def sync_risk(conn, part_id: int, bad: list[dict], rev: dict) -> None:
    """The risk acceptance of the FEA step follows its lines. bad = lines() of the present design (all checked), rev = the step's latest
    revision. A risk accepted for the whole step before the lines had their own decision counts for every line it was accepted for."""
    t = db.risk_acceptances
    open_ = conn.execute(select(t).where((t.c.part_id == part_id) & (t.c.step == "fea") & t.c.closed_at.is_(None))
                         .order_by(t.c.id.desc())).mappings().first()
    if open_:
        src = conn.execute(select(db.step_revisions.c.source).where(db.step_revisions.c.id == open_["step_rev_id"])).scalar() or {}
        known = _latest(conn, part_id)
        old = [x for x in bad if x["run_id"] in (src.get("fea_runs") or []) and x["run_id"] not in known]
        if old:
            _add(conn, part_id, old, "risk", open_["reason"], open_["accepted_by"])
            for x in old:
                x |= {"decision": "risk", "reason": open_["reason"], "by": open_["accepted_by"], "at": str(open_["accepted_at"])}
    all_risk = bool(bad) and all(x["decision"] == "risk" for x in bad)
    if all_risk and open_ and open_["step_rev_id"] == rev["id"] and open_["reason"] == _reason(bad):
        return
    if open_:
        conn.execute(t.update().where(t.c.id == open_["id"]).values(
            closed_at=db.now(), closed_note="replaced: the decisions per line changed" if all_risk else "a failed line needs a decision or a correction"))
    if all_risk:
        last = max(bad, key=lambda x: str(x["at"]))
        conn.execute(t.insert().values(part_id=part_id, step="fea", step_rev_id=rev["id"], step_rev=rev["rev"], part_rev=rev["part_rev"],
                                       reason=_reason(bad), detail=rev["detail"], numbers=rev["numbers"], accepted_by=last["by"], accepted_at=db.now()))
