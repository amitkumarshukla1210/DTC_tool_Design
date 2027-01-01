"""Table headings, Amit 1 Jan 2027: "some header text up and down, make them in center; if required write table head in two lines".
The ▾ filter button used to be added after the heading text; in a narrow column (Rev, Project, Sourcing, File, Action) it
wrapped onto a line of its own and, with the parts list headings aligned to the bottom, lifted the text above the others.
Now text and ▾ sit in one box (.tf-head), the headings are centred, and long ones wrap inside their label on two lines."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "frontend" / "table-filter.js").read_text(encoding="utf-8")
STYLE = (ROOT / "frontend" / "style.css").read_text(encoding="utf-8")
REGISTER = (ROOT / "frontend" / "register.css").read_text(encoding="utf-8")


def test_label_and_button_share_one_box():
    assert 'head.className = "tf-head"' in JS and 'text.className = "tf-label"' in JS
    assert "th.appendChild(head)" in JS and "th.appendChild(b)" not in JS
    rule = STYLE.split(".tf-head {")[1].split("}")[0]
    assert "inline-flex" in rule and "align-items: center" in rule


def test_parts_list_headings_centred_not_bottom():
    rule = REGISTER.split(".parts-list th {")[1].split("}")[0]
    assert "vertical-align: middle" in rule and "bottom" not in rule
    assert ".parts-list th .tf-label" in REGISTER


def test_headings_in_a_browser():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    if subprocess.run([node, "-e", "require('playwright')"], capture_output=True).returncode:
        pytest.skip("playwright for node not installed")
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "table_header_align_check.js")], capture_output=True, text=True, timeout=120)
    if "Executable doesn't exist" in r.stderr:
        pytest.skip("no browser for playwright on this PC")
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr
