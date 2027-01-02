"""2 Jan 2027 (Rear Cover, PP CaCO3 30 %, 2.5 mm wall): Simulation 2 listed two runs side by side, the flow simulation with a
cycle of 37.2 s (the part cost used it) and the 'Simulation & analysis video' with 23.6 s.

Root causes
    1. The flow simulation took the cooling time as the 95 % value over the faces of its mesh, each face counted once. The
       mesh keeps the many small CAD triangles of fillets, rib roots and bosses, so those few thick spots set the cycle:
       26.8 s of cooling (a 3.8 mm section) instead of about 12 s for the 2.5 mm wall. Now by area, as Simulation 1 does.
    2. The hold (pack) time was added on top of the cooling time, but the hold pressure is on during the first seconds of
       the cooling (the cooling formula counts from the end of filling): counted twice. Now the longer of the two.
    3. The 'Simulation & analysis video' is made from Simulation 1 (the part alone, quick formulas), not from the flow
       solver; its cycle and clamp force showed in the Simulation 2 run list as if it were a second Simulation 2 result.
       Now it is listed as 'Simulation 1 video', without its own cycle / clamp force there (they are kept as sim1_results).
"""

import math

import cadquery as cq
import numpy as np
from fastapi.testclient import TestClient

from backend.app import flow_sim, process_params, sim_jobs
from backend.app.main import app
from tests.test_flow_sim import solve
from tests.test_rm_cost import add_part, project

client = TestClient(app)


def _plate_cooling(wall: float, material: str) -> float:
    w, mat = process_params.window(material), flow_sim.material(material)
    return wall ** 2 / (math.pi ** 2 * mat["diffusivity_mm2_s"]) * math.log(
        4 / math.pi * (w["melt_c"] - w["mould_c"]) / (w["eject_c"] - w["mould_c"]))


def test_area_quantile_counts_each_mm2_once():
    # 90 small faces of a thick spot (0.1 mm² each) and 10 big faces of the wall (100 mm² each)
    x = np.r_[np.full(90, 27.0), np.full(10, 12.0)]
    area = np.r_[np.full(90, 0.1), np.full(10, 100.0)]
    assert float(np.quantile(x, 0.95)) == 27.0                     # face count: the thick spot wins (the old way)
    assert flow_sim.area_quantile(x, area, 0.95) == 12.0           # by area: 9 mm² of 1,009 mm² is under 1 %
    assert flow_sim.area_quantile(x, np.ones(100), 0.95) == 27.0   # even faces: same as the plain quantile


def _cover_with_bosses(wall=2.5):
    """A 2.5 mm PP cover 240 × 160 × 30 mm with 4 small solid bosses (Ø6 × 6 mm, top edge filleted): thick spots made of
    many small CAD triangles, under 1 % of the surface - like the screw bosses and rib roots of a rear cover. Counted face
    by face they made the 95 % cooling time about 52 s; by area it is the 2.5 mm wall's, about 12 s."""
    body = cq.Workplane("XY").box(240, 160, 30).faces(">Z").shell(-wall)
    for x in (-60, 60):
        for y in (-40, 40):
            boss = cq.Workplane("XY").circle(3).extrude(6).translate((x, y, -15 + wall)).edges(">Z").fillet(1)
            body = body.union(boss)
    return body.val()


def test_plastic_cycle_is_set_by_the_wall_not_by_small_thick_spots():
    r = solve(_cover_with_bosses(), "plastic", "PP CaCO3 30 % (mineral filled)", wall=2.5)
    res = r["results"]
    wall_cool = _plate_cooling(2.5, "PP CaCO3 30 % (mineral filled)")
    assert math.isclose(res["cooling_s"], wall_cool, rel_tol=0.15), (res["cooling_s"], wall_cool)
    # cycle = fill + the longer of hold and cooling + open / eject (the hold runs inside the cooling time)
    assert res["cycle_s"] == res["fill_time_s"] + max(res["hold_s"], res["cooling_s"]) + res["open_eject_s"]
    assert res["cooling_s"] > res["hold_s"]
    assert res["cycle_s"] < res["fill_time_s"] + res["hold_s"] + res["cooling_s"] + res["open_eject_s"] - 1
    assert r["areas_cm2"]["hot_spot"] > 0                          # the bosses are still found: sink / void risk


def test_plain_plate_cycle_physics():
    plate = cq.Workplane("XY").box(200, 100, 2.5).val()
    res = solve(plate, "plastic", "PP (polypropylene)", gate_point=[-99, 0, 0], wall=2.5)["results"]
    assert math.isclose(res["cooling_s"], _plate_cooling(2.5, "PP (polypropylene)"), rel_tol=0.05)
    assert math.isclose(res["cycle_s"], res["fill_time_s"] + res["cooling_s"] + res["open_eject_s"], rel_tol=1e-9)
    assert 12 < res["cycle_s"] < 25                                # a 2.5 mm PP part: about 15-20 s, not 37 s


def test_simulation_1_video_is_not_listed_as_a_second_simulation_2_result():
    pid = add_part(project("ONECYC"))
    j = sim_jobs.wait(client.post(f"/api/parts/{pid}/simulation/video-job").json()["id"])
    assert j["status"] == "done", j
    j = sim_jobs.wait(client.post(f"/api/parts/{pid}/flow-simulation", json={"video": False}).json()["id"], 1200)
    assert j["status"] == "done", j
    runs = client.get(f"/api/parts/{pid}/sim-runs").json()
    flow = next(r for r in runs if r["kind"] == "flow")
    vid = next(r for r in runs if r["kind"] == "analysis_video")
    assert flow["step"] == "sim2" and flow["results"]["cycle_s"] > 0 and flow["results"]["clamp_t"] > 0
    assert vid["step"] == "sim1" and vid["results"] == {}            # no second cycle / clamp force in the Simulation 2 list
    assert vid["sim1_results"]["cycle_s"] > 0 and vid["title"] == "Simulation 1 video (the part alone)"
    sim1 = client.get(f"/api/parts/{pid}/simulation").json()["results"]
    assert math.isclose(vid["sim1_results"]["cycle_s"], sim1["cycle_s"], rel_tol=1e-9)   # kept, and said to be Simulation 1's


def test_run_list_page_shows_one_cycle_per_simulation_2_run():
    from pathlib import Path
    js = (Path(__file__).parents[1] / "frontend" / "parts.js").read_text(encoding="utf-8")
    assert 'analysis_video: "Simulation 1 video (the part alone)"' in js
    assert 'runs.find((r) => r.kind === "flow")' in js                # latest card: the flow run, not the Simulation 1 video
    assert 'r.step === "sim1"' in js and "see flow run" in js
