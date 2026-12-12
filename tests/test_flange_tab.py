"""Stage 77c: progressive die for a part flanged on both strip sides (a panel flanged all round) - for every such part.

The flat web of a 4-side flanged panel reaches neither strip edge. Slivers along the web edges made it look full, so the
carrier went on the low-y edge, the carrier tab came out 0 mm wide (the notch ring split into 2 overlapping punches) and
the carrier-side flange was wiped down at a middle station while the carrier pilots sat on it (clash). Rule: the part
hangs on a tab at the free edge of its carrier-side flange; that flange is formed at the last station after the tab is
cut ('cut-off and form'): the cut-off punch leads the wiping punch, the wiper is relieved round it, no pilot there.
Synthetic part only."""
from backend.app import station_plan
from backend.app.unfold import unfold
from tests.test_rib_forming import T, _add, client, ribbed_panel


def test_plan_forms_carrier_flange_at_cutoff():
    fp = unfold(ribbed_panel(ribs=False), T, 0.33)
    sp = station_plan.progressive(fp, ["pierce", "bend"])
    assert sp["carrier_side"] == 0 and sp["flange_tab"]
    last = sp["stations"][-1]
    assert last["ops"] == ["cutoff", "bend"] and last["bends"] == sp["last_bends"] and len(sp["last_bends"]) == 1
    formed = [i for s in sp["stations"] for i in s.get("bends", [])]
    assert sorted(formed) == [0, 1, 2, 3]                  # every bend formed once


def test_flanged_panel_progressive_die(tmp_path):
    pid = _add(tmp_path, ribbed_panel(ribs=False), "FLG-P", "sheet_metal_progressive")
    des = client.get(f"/api/parts/{pid}/tool-design").json()["tools"][0]
    assert all(r["ok"] for r in des["review"]), des["review"]
    notes = "\n".join(des["notes"])
    assert "Cut-off and form bend" in notes and "stage 77c" in notes
    tab = next(n for n in des["notes"] if n.startswith("Carrier tab"))
    assert float(tab.split()[2]) >= 1.0                    # a real tab, not 0 mm
