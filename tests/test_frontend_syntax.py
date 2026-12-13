"""Every page script parses (stage 77h): a syntax error in one .js file breaks its whole page, and the Python tests do not
load the pages. Needs Node.js (skipped without it)."""
import shutil
import subprocess
from pathlib import Path

import pytest

FRONT = Path(__file__).resolve().parents[1] / "frontend"


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js not installed")
def test_every_page_script_parses():
    bad = []
    for f in sorted(FRONT.rglob("*.js")):
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        if r.returncode:
            bad.append(f"{f.relative_to(FRONT)}: {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else 'error'}")
    assert bad == []
