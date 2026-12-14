"""Compact page heads, Amit 14 Dec 2026: the Dashboard and Import heads in one or two lines like the Parts page, with the
headings "Project dashboard" and "Import parts", and the heading "Part" on the Parts page."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "frontend"


def _head(page):
    html = (FRONT / page).read_text(encoding="utf-8")
    start = html.index("<main>")
    return html[start:html.index("</section>", start)]


@pytest.mark.parametrize("page,title", [("dashboard.html", "Project dashboard"), ("import.html", "Import parts"), ("parts.html", "Part")])
def test_heading_inside_the_compact_bar(page, title):
    head = _head(page)
    assert 'class="bg-grey page-head compact"' in head
    assert re.search(r'<h1 class="ph-title"[^>]*>' + re.escape(title) + "</h1>", head)
    assert "head-bar" in head and "section-head" not in head and "kicker" not in head
    assert len(re.findall(r'class="frow"', head)) <= 2


def test_dashboard_keeps_every_button():
    head = _head("dashboard.html")
    for i in ("project", "newProject", "editProject", "newVariant", "openParts", "importLink", "rmRecalc", "pieceRecalc",
              "toolRecalc", "xlsx", "pdf"):
        assert f'id="{i}"' in head, i


def test_import_keeps_every_control():
    head = _head("import.html")
    for i in ('id="project"', 'id="variant"', 'id="tabs"', 'data-tab="step"', 'data-tab="excel"', 'href="/dashboard"'):
        assert i in head, i


def test_css_for_the_title():
    css = (FRONT / "register.css").read_text(encoding="utf-8")
    assert ".head-bar .ph-title" in css


def test_heads_in_a_browser():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    if subprocess.run([node, "-e", "require('playwright')"], capture_output=True).returncode:
        pytest.skip("playwright for node not installed")
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "page_heads_check.js")], capture_output=True, text=True, timeout=120)
    if "Executable doesn't exist" in r.stderr:
        pytest.skip("no browser for playwright on this PC")
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr
