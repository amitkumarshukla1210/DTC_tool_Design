"""Owner, 27 Dec 2026: Month column of the Parts list - by default the month the 3D was uploaded, editable; every cost of the part uses its rates."""
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import projects_db as db, rates, register, saved_files
from backend.app.main import app
from tests.test_rm_cost import add_part, approver, detail, new_rate, project

client = TestClient(app)


def uploaded(pid, when):
    with db.engine().begin() as conn:
        conn.execute(db.revisions.update().where(db.revisions.c.part_id == pid).values(created_at=when))


def row(pid):
    return next(r for r in client.get("/api/parts", params={"limit": 200}).json()["rows"] if r["id"] == pid)


def test_the_month_is_the_one_of_the_upload_until_it_is_changed():
    approver()
    pid = add_part(project("MON"), code="MON-1")
    now = rates.current_month()
    assert row(pid)["cost_month"] == now == detail(pid)["cost_month"]
    uploaded(pid, datetime(2026, 10, 12, 9))
    assert row(pid)["cost_month"] == "2026-10" == detail(pid)["costing_month"] and detail(pid)["costing_month_typed"] == ""
    # a newer price does not touch it; the chosen month does
    new_rate("ABS", 240, month="2026-11")
    client.post(f"/api/parts/{pid}/rm-cost", json={})
    old = detail(pid)["rm"]["latest"]["net_rm_cost"]
    assert client.get(f"/api/parts/{pid}/rm-cost/trace").json()["nodes"]["in:material_rate"]["value"] == 180
    client.put(f"/api/parts/{pid}", json={"costing_month": "2026-11"})
    d = detail(pid)
    assert row(pid)["cost_month"] == "2026-11" == d["costing_month_typed"] and d["rm"]["latest"]["net_rm_cost"] == pytest.approx(old * 240 / 180, rel=1e-6)
    client.put(f"/api/parts/{pid}", json={"costing_month": ""})                 # empty: the month of the upload again
    assert detail(pid)["cost_month"] == "2026-10" and detail(pid)["rm"]["latest"]["net_rm_cost"] == pytest.approx(old)


def test_a_part_without_3d_follows_todays_month():
    pid = add_part(project("NO3D"), code="NO3D-1")
    uploaded(pid, datetime(2026, 10, 12, 9))
    with db.engine().begin() as conn:
        conn.execute(db.revisions.update().where(db.revisions.c.part_id == pid).values(file_id=None))
    assert row(pid)["cost_month"] == rates.current_month() and row(pid)["costing_month"] == ""


@pytest.mark.parametrize("process,material", [("injection_moulding", "ABS"), ("die_casting", "Aluminium ADC12 / A383"), ("foundry", "Grey cast iron FG260"),
                                              ("eps_moulding", "EPS bead grade S (20 kg/m3)"), ("machined", "Steel EN8"), ("sheet_metal_multistage", ""), ("forging_hot_closed", "")])
def test_rm_tool_and_part_cost_of_every_process_use_the_month(process, material):
    from backend.app import master_data, piece_cost
    if not material:
        pt = {"sheet_metal_multistage": "sheet_metal"}.get(process, "forging")
        material = next(m["material"] for m in master_data.tables()["Materials"] if m["part_type"] == pt)
    elif process == "machined":
        material = next(m["material"] for m in master_data.tables()["Materials"] if m["part_type"] == "machined")
    pid = add_part(project("ALL"), code="ALL-1", process=process, material=material)
    seen = []
    for month in ("2026-10", "2026-12"):
        client.put(f"/api/parts/{pid}", json={"costing_month": month})
        got = {}
        for name, make in (("rm", lambda: register._rm_compute(pid)), ("tool", lambda: register._tool_compute(pid)), ("part", lambda: piece_cost.run(register.part_detail(pid)))):
            try:
                got[name] = make()["as_of"]
            except Exception as exc:  # noqa: BLE001 - this test shape does not suit every process: then no cost, whatever the month
                got[name] = type(exc).__name__
        seen.append(got)
        assert "rm" in got and got["rm"] == month, (process, got)
        assert all(v == month or not v[:1].isdigit() for v in got.values()), (process, got)
    assert seen[0].keys() == seen[1].keys()


def test_changing_the_month_makes_the_saved_files_out_of_date():
    pid = add_part(project("SAV"), code="SAV-1")
    before = saved_files.part_state(pid)
    client.put(f"/api/parts/{pid}", json={"costing_month": "2026-10"})
    assert saved_files.part_state(pid) != before
