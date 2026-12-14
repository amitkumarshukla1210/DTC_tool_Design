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
    css = (FRONT / "page-head.css").read_text(encoding="utf-8")
    assert ".head-bar .ph-title" in css
    assert (FRONT / "register.css").read_text(encoding="utf-8").startswith('@import url("/static/page-head.css");')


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


# Round 2, Amit 14 Dec 2026: Output packs, Harness & PCB, Estimate, Rates and Master data "like part page in one line with
# heading", and the Output packs table gets the Parts-style column filter.
MORE = [("output-packs.html", "Output packs"), ("bom.html", "Harness &amp; PCB"), ("index.html", "Estimate"), ("rates.html", "Rates"),
        ("master-data.html", "Master data")]


@pytest.mark.parametrize("page,title", MORE)
def test_more_pages_have_the_compact_head(page, title):
    head = _head(page)
    assert 'class="bg-grey page-head compact"' in head
    assert re.search(r'<h1 class="ph-title"[^>]*>' + re.escape(title) + "</h1>", head)
    assert "head-bar" in head and "section-head" not in head and "kicker" not in head
    assert len(re.findall(r'class="frow"', head)) <= 2
    html = (FRONT / page).read_text(encoding="utf-8")
    assert "/static/register.css" in html or "/static/page-head.css" in html     # the head-bar styles are loaded


@pytest.mark.parametrize("page,needed", [
    ("output-packs.html", ['id="filters"', 'name="project_id"', 'name="part_type"', 'name="q"', 'name="all"', 'id="status"']),
    ("bom.html", ['id="uploadForm"', 'name="file"', 'name="name"', 'id="project"', 'name="cpl"', 'name="layers"', 'name="thickness_mm"',
                  'name="width_mm"', 'name="height_mm"', 'type="submit"', 'id="uploadStatus"', 'id="toolStatus"']),
    ("rates.html", ['id="country"', 'id="month"', 'id="tabs"', 'data-tab="mhr"', 'data-tab="grid"', 'data-tab="library"',
                    'data-tab="review"', 'id="reviewCount"']),
    ("master-data.html", ['data-dataset="general"', 'data-dataset="mould"', 'data-dataset="setup"', 'data-dataset="register"',
                          'href="/master-data/prices"', 'href="/master-data/examples"', 'href="/rates#library"']),
])
def test_more_pages_keep_every_control(page, needed):
    head = _head(page)
    for i in needed:
        assert i in head, (page, i)


def test_estimate_keeps_its_upload_form():
    html = (FRONT / "index.html").read_text(encoding="utf-8")
    for i in ('id="partBanner"', 'id="form"', 'id="file"', 'id="partType"'):
        assert i in html, i


def test_output_packs_table_has_the_column_filter():
    html = (FRONT / "output-packs.html").read_text(encoding="utf-8")
    assert '<script src="/static/table-filter.js"></script>' in html
    js = (FRONT / "output-packs.js").read_text(encoding="utf-8")
    assert 'id="packsTable"' in js and "partCode" in js
    pack = (FRONT / "output-pack.js").read_text(encoding="utf-8")
    # the part is the filter value of every revision row (the cell is empty after the first row), and the Progress column
    # filters on one status word
    assert 'data-tf-value="${esc(opts.partCode || "")}"' in pack
    assert "STATUS_WORD" in pack
    tf = (FRONT / "table-filter.js").read_text(encoding="utf-8")
    assert "td.dataset.tfValue" in tf


def test_output_packs_filter_in_a_browser():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    if subprocess.run([node, "-e", "require('playwright')"], capture_output=True).returncode:
        pytest.skip("playwright for node not installed")
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "output_packs_filter_check.js")], capture_output=True, text=True, timeout=120)
    if "Executable doesn't exist" in r.stderr:
        pytest.skip("no browser for playwright on this PC")
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr
