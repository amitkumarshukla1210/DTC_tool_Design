"""Flow check finding: the Tool / Mould pack of a foundry pattern failed on 'FEA of the tool parts'.

Root cause: the FEA job started for every mould type, but a foundry pattern's tool cost has no clamp / press force (the
pattern is rammed with sand), so the job failed inside with 'no clamp / press force'. Now the strength check answers
'not applicable' with the reason before a job starts, and the output pack marks that output n/a, so the pack is done."""
import shutil

import pytest
from fastapi.testclient import TestClient

from backend.app import fea, output_pack
from backend.app.main import app
from tests.test_rm_cost import add_part, project

client = TestClient(app)


@pytest.mark.skipif(not (shutil.which("ccx") and fea.available()["available"]), reason="FEA programs needed")
def test_foundry_pattern_fea_is_not_applicable_and_the_pack_finishes(monkeypatch):
    pid = add_part(project("FD"), material="Grey cast iron FG260", process="foundry", code="FD-1")
    client.post(f"/api/parts/{pid}/tool-cost", json={})
    r = client.post(f"/api/parts/{pid}/fea")
    assert r.status_code == 400 and "not applicable" in r.json()["detail"]
    cat = {k: [x for x in v if x["kind"] != "job" or x.get("path") == "fea"] for k, v in output_pack.CATALOGUE.items()}
    monkeypatch.setattr(output_pack, "CATALOGUE", cat)                      # the FEA job only (the others have own tests)
    p = client.post(f"/api/parts/{pid}/output-packs", json={"force": True}).json()
    p = output_pack.wait(pid, p["id"], 1500)
    it = next(x for x in p["items"] if x.get("path") == "fea" and x["kind"] == "job")
    assert p["status"] == "done" and it["status"] == "n/a" and "not applicable" in it["reason"]
