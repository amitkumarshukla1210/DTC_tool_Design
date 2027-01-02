"""Owner, 2 Jan 2027: on a part's Files tab every output can be downloaded on its own, not only the whole ZIP.

Each card's buttons are drawn by the real page code (frontend/part-extra.js, run in Node with a tiny stand-in for the page) from the
real /outputs answer of a plastic part with a finished output pack, and every link the page shows is then downloaded: it must give
a file (200, not empty) of the right type. Before the fix the "From pack" button of the Flow simulation card gave a 404 ("not made"):
a simulation / FEA job card holds no file of its own, its report and video are in "Saved simulation runs". And an output with two
files (flow report PDF + video MP4) had only one "From pack" button, for the first file, so the video could not be taken alone."""
import html
import json
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from backend.app import output_pack
from tests.test_output_pack import _make, _part, client

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")

# the first bytes of each file type the Files tab offers
MAGIC = {"pdf": b"%PDF", "zip": b"PK\x03\x04", "xlsx": b"PK\x03\x04", "png": b"\x89PNG", "step": b"ISO-10303", "html": b"<!DOCTYPE",
         "dxf": b"  0\nSECTION", "mp4": b"ftyp"}


def _draw(outputs: dict) -> str:
    """The Files tab HTML that part-extra.js draws for this /outputs answer."""
    src = (ROOT / "frontend" / "part-extra.js").read_text(encoding="utf-8")
    op = (ROOT / "frontend" / "output-pack.js").read_text(encoding="utf-8")
    code = """
const box = { innerHTML: "" };
const other = { querySelector: () => ({}), insertAdjacentHTML() {} };
const document = { getElementById: (id) => (id === "ofBox" ? box : null), addEventListener() {}, querySelectorAll: () => [] };
const window = { DTC: { api: async () => ANSWER, status() {} }, RevTab: { banner: () => "" } };
const ANSWER = """ + json.dumps(outputs) + """;
""" + op.replace("window.OutputPacks =", "window.OutputPacks =", 1) + "\n" + src + """
(async () => {
  window.PartExtra.blocks(new Proxy({}, { get: () => other }), { id: ANSWER.part_id, part_code: "T-1" });
  window.PartExtra.show("files", { id: ANSWER.part_id, part_code: "T-1" });
  for (let i = 0; i < 50 && !box.innerHTML.includes("of-card"); i++) await new Promise((r) => setTimeout(r, 10));
  console.log(JSON.stringify(box.innerHTML));
  process.exit(0);
})();
"""
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _cards(page: str) -> dict:
    """{card label: [(button text, href)]} of the Files tab."""
    out = {}
    for card in page.split('<div class="of-card')[1:]:
        label = html.unescape(re.search(r"<b>(.*?)</b>", card).group(1))
        out[label] = [(re.sub(r"<[^>]+>|\s+", " ", t).strip(), html.unescape(h))
                      for h, t in re.findall(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', card, re.S)]
    return out


def _type_of(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower()


def _check_file(url: str):
    r = client.get(url)
    assert r.status_code == 200, f"{url}: {r.status_code} {r.text[:200]}"
    assert r.content, f"{url}: empty file"
    name = re.search(r'filename="([^"]+)"', r.headers.get("content-disposition", ""))
    assert name, f"{url}: no file name"
    t = _type_of(name.group(1))
    if t in MAGIC:
        assert MAGIC[t] in r.content[:16], f"{url}: {name.group(1)} is not a {t} file"
    return name.group(1), r.content


@pytest.mark.skipif(not NODE, reason="Node.js is needed to run the page code")
def test_every_button_on_the_files_tab_downloads_its_own_file(monkeypatch):
    cat = dict(output_pack.CATALOGUE)
    cat["mould"] = [x for x in cat["mould"] if not (x["kind"] == "job" and x.get("path") == "fea")]          # FEA has its own tests (minutes)
    monkeypatch.setattr(output_pack, "CATALOGUE", cat)
    from backend.app import sim_jobs
    pid = _part("FT")
    j = client.post(f"/api/parts/{pid}/flow-simulation", json={"gate_from": "design", "video": True}).json()   # Simulation 2 in its step
    assert sim_jobs.wait(j["id"], 900)["status"] == "done"
    if {x["step"]: x for x in client.get(f"/api/parts/{pid}/steps").json()["steps"]}["sim2"]["state"] == "Fail":
        assert client.post(f"/api/parts/{pid}/steps/sim2/risk", json={"reason": "accepted for the test part"}).status_code == 200
    p = _make(pid)
    assert p["status"] == "done"

    o = client.get(f"/api/parts/{pid}/outputs").json()
    import os
    if os.environ.get("DTC_DUMP_OUTPUTS"):
        Path(os.environ["DTC_DUMP_OUTPUTS"]).write_text(json.dumps(o))
    cards = _cards(_draw(o))
    assert len(cards) == o["files_total"] and len(cards) >= 30

    # 1) the job card holds no file: it has no "From pack" (was a 404), only "Go to tab"
    flow = cards["Flow simulation"]
    assert not [b for b in flow if b[0].startswith("⬇ From pack")]
    # 2) an output with two files has a button for each, and each gives its own file
    runs = [b for b in cards["Saved simulation runs (PDF, video)"] if b[0].startswith("⬇ From pack")]
    assert [t for t, _ in runs] == ["⬇ From pack PDF", "⬇ From pack MP4"]
    got = [_check_file(u)[0] for _, u in runs]
    assert _type_of(got[0]) == "pdf" and _type_of(got[1]) == "mp4"

    # 3) every other button of every card gives a file of the right type; Open and From pack give the same file
    checked = 0
    for label, buttons in cards.items():
        names = {}
        for text, href in buttons:
            url = parse_qs(urlparse(href).query)["src"][0] if href.startswith("/viewer?") else href     # 🧊 View opens this file
            assert url.startswith(f"/api/parts/{pid}/"), f"{label}: {href}"
            name, content = _check_file(url)
            names[text] = (name, len(content))
            checked += 1
        open_ = names.get("Open") or names.get("⬇")
        pack = names.get("⬇ From pack")
        if open_ and pack:
            assert open_[0] == pack[0], f"{label}: Open gives {open_[0]}, From pack gives {pack[0]}"
            assert _type_of(pack[0]) in label.lower() or label.startswith(("Simulation video", "Shot 3D", "3D viewer")) or \
                _type_of(pack[0]) in ("xlsx", "zip", "pdf", "mp4", "png"), label
    assert checked >= 60
    # every "ready" card (but the job card, whose files are on the runs card) has at least one file to download from the pack
    for g in o["groups"]:
        for it in g["items"]:
            if it["state"] == "ready" and it["kind"] != "job":
                assert it["pack_files"], it["label"]
