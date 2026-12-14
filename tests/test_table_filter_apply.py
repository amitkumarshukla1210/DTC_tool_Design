"""Column filters (frontend/table-filter.js), Amit 14 Dec 2026: "make drop down in table for multi selection, clear all, apply".
Each column dropdown takes several values; Select all / Clear all change only the ticks; the table changes on Apply (or Enter);
Cancel / Esc change nothing."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "frontend" / "table-filter.js").read_text(encoding="utf-8")
CSS = (ROOT / "frontend" / "style.css").read_text(encoding="utf-8")


def test_dropdown_has_clear_all_and_apply():
    for text in ('data-a="all">Select all', 'data-a="none">Clear all', 'class="tf-apply">Apply', 'class="tf-cancel">Cancel'):
        assert text in JS
    assert ".tf-pop .tf-apply" in CSS and ".tf-pop .tf-apply:disabled" in CSS


def test_ticks_do_not_filter_before_apply():
    """A tick only redraws the list; save() (which filters the table) runs on Apply or Enter only."""
    change = JS[JS.index('list.addEventListener("change"'):JS.index('popup.querySelector(".tf-actions")')]
    assert "save()" not in change and "draw()" in change
    assert 'applyBtn.addEventListener("click", save)' in JS
    assert 'if (e.key === "Enter") { e.preventDefault(); save(); }' in JS


def test_filter_in_a_browser():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    if subprocess.run([node, "-e", "require('playwright')"], capture_output=True).returncode:
        pytest.skip("playwright for node not installed")
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "table_filter_check.js")], capture_output=True, text=True, timeout=120)
    if "Executable doesn't exist" in r.stderr:
        pytest.skip("no browser for playwright on this PC")
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr


def test_filter_box_stays_readable_in_dark_mode():
    css = (ROOT / "frontend" / "style.css").read_text(encoding="utf-8")
    assert ".tf-pop { color-scheme: light; }" in css
    assert "color: #1f2937" in css.split(".tf-pop .tf-actions button")[1].split("}")[0]
    assert "color: #111" in css.split(".tf-pop .tf-search")[1].split("}")[0]
