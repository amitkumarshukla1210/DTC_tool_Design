"""Owner, 24 Dec 2026, after switching the costing data to the PostgreSQL on the laptop: Admin -> About did not say where
the costing data is ("Database sqlite" there is the projects database). Now About has a line 'Costing database':
'SQLite file <path>' or 'PostgreSQL <address>' with the password as stars. Checked in a real browser on a real app; the
PostgreSQL test run (DTC_TEST_COSTING_PG) checks the PostgreSQL line, the normal run the file line."""

import os
import shutil
import subprocess

import pytest

from tests.test_project_access_browser import PW, app  # noqa: F401  (the real app fixture)
from tests.test_restart_pages_show_kept import ROOT


def test_admin_about_says_where_the_costing_data_is(app):  # noqa: F811
    node = shutil.which("node")
    if not node:
        pytest.skip("node is needed for the browser check")
    want = "PostgreSQL" if os.environ.get("COSTING_DATABASE_URL") else "SQLite file"
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "about_costing_check.js"), app, PW, want],
                       cwd=ROOT, capture_output=True, text=True, timeout=300)
    print(r.stdout, r.stderr)
    assert r.returncode == 0 and r.stdout.strip().endswith("OK"), r.stdout + r.stderr
