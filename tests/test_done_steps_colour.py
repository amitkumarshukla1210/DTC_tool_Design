"""Owner, 1 Jan 2027: in the step list of the part page a step that is done has its own colour, so he sees at a glance which steps
are done. Done = OK (Pass) or he went with the risk on the not-OK points (Risk accepted). Watch, Fail and steps not run keep
their own look; no red anywhere (a Fail is dark grey with white text); the open step stays dark navy."""
import colorsys
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_part_page_flow import _browser
from tests.test_rm_cost import add_part, project

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "frontend"


def _step_css() -> list[str]:
    css = (FRONT / "register.css").read_text()
    return [line for line in css.splitlines() if ".pp-step" in line or ".pp-tick" in line]


def test_done_means_pass_or_risk_accepted():
    js = (FRONT / "part-page.js").read_text()
    look = re.search(r"const LOOK = \{([^}]*)\}", js).group(1)
    assert dict(re.findall(r"(\w+): \"(\w+)\"", look)) == {"Pass": "done", "OK": "done", "Risk": "risk", "Watch": "watch", "Fail": "fail"}
    assert re.search(r'lk === "done" \|\| lk === "risk"', js)          # the tick: done and risk accepted only


def test_no_red_in_the_step_list_colours():
    for line in _step_css():
        for hx in re.findall(r"#([0-9a-fA-F]{6})\b", line):
            r, g, b = (int(hx[i:i + 2], 16) / 255 for i in (0, 2, 4))
            h, s, v = colorsys.rgb_to_hsv(r, g, b)
            assert not (s > 0.25 and (h * 360 < 18 or h * 360 > 340)), (hx, line)
        assert not re.search(r"\bred\b", line), line


def _rule(sel: str) -> str:
    css = (FRONT / "register.css").read_text()
    m = re.search(r"(?m)^" + re.escape(sel) + r"[^{]*\{([^}]*)\}", css)
    assert m, sel
    return m.group(1)


def test_each_look_has_its_colour():
    done = _rule(".pp-step.st-done, .pp-step.st-risk")
    assert "background: #f0fdf4" in done and "border-left-color: #16a34a" in done         # done: light green, green bar
    assert "background: #4b5563; color: #fff" in _rule(".pp-step.st-fail .pp-word")       # Fail: dark grey, white text
    assert "border-left-color: #f59e0b" in _rule(".pp-step.st-watch")                     # Watch: amber bar, white card
    assert "background" not in _rule(".pp-step.st-watch")
    assert "background: #16a34a" in _rule(".pp-tick")
    # the open step stays dark navy: its rule comes after the done colour, so it wins; hover does not turn it green
    css = (FRONT / "register.css").read_text()
    assert css.index(".pp-step.on {") > css.index(".pp-step.st-done, .pp-step.st-risk {")
    assert ".pp-step.st-done:not(.on):hover" in css


def test_the_step_list_draws_done_steps_in_their_own_look():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is needed")
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "done_steps_logic.js"), str(FRONT / "part-page.js")],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip().endswith("OK"), r.stdout + r.stderr


def _chromium() -> bool:
    node = shutil.which("node")
    if not node:
        return False
    r = subprocess.run([node, "-e", "const p = require('playwright').chromium.executablePath(); console.log(require('fs').existsSync(p))"],
                       cwd=ROOT, capture_output=True, text=True, timeout=60, env={**os.environ})
    return r.stdout.strip() == "true"


def test_done_steps_have_their_own_colour_in_the_browser():
    if not _chromium():
        pytest.skip("Chromium (Playwright) is needed for the browser check")
    pid = add_part(project("DS1"), code="DS-1")
    _browser("done_steps_check.js", pid)
