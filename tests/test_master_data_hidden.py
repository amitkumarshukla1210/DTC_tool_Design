"""Owner, 27 Dec 2026: "all Master data (price, design rule) should save in database so from front end no one can see": pages and data for the admin only."""
import re
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from backend.app import auth
from backend.app.main import app
from tests.test_parts_delete_many import _parts, running  # noqa: F401  (fixture)
from tests.test_server_mode import PW, login, make, server  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[1]

MAIN = (Path(__file__).resolve().parents[1] / "backend" / "app" / "main.py").read_text(encoding="utf-8")
DATA = ["/api/master-data", "/api/master-data/download", "/api/mould-db", "/api/mould-db/schema", "/api/mould-db/download", "/api/costing-setup", "/api/costing-setup/download",
        "/api/register-setup", "/api/rates", "/api/rates/grid", "/api/rates/history?category=material&item=ABS&country=IN", "/api/rates/review", "/api/rates/download",
        "/api/price-master/meta", "/api/price-master/grid", "/api/price-master/export.xlsx", "/api/examples", "/api/examples/export.xlsx",
        "/api/master-codes/general", "/api/tool-bom/grade-prices", "/api/labour-rate/skilled", "/api/settings"]
PAGES = ["/master-data", "/master-data/prices", "/master-data/examples", "/rates"]


@pytest.mark.parametrize("role", ["viewer", "engineer", "approver", "head"])
def test_only_the_admin_gets_prices_and_rules(server, role):  # noqa: F811
    make(server, "user", role)
    login(server, "user")
    assert server.get("/api/auth/me").json()["permissions"]["see_master_data"] is False
    for p in DATA:
        assert server.get(p).status_code == 403, p
    for p in PAGES:
        r = server.get(p, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/dashboard", p
    # the pages for the daily work still get what they need: names, no prices
    meta = server.get("/api/rm/meta").json()
    assert len(meta["materials"]) > 50 and set(meta["materials"][0]) == {"part_type", "material", "density_g_cm3"}
    std = server.get("/api/tool-bom/choices").json()["standard_parts"]
    assert std and not any("price" in x for x in std)
    for p in ("/api/register-meta", "/api/parts", "/api/register-setup/drawing", "/estimate", "/parts"):
        assert server.get(p).status_code == 200, p


def test_the_admin_sees_them_and_can_give_the_permission(server):  # noqa: F811
    make(server, "anna", "engineer")
    login(server)
    for p in DATA[:3] + PAGES + ["/api/rates"]:
        assert server.get(p).status_code == 200, p
    assert server.put("/api/admin/permissions", json={"permissions": [{"action": "see_master_data", "min_role": "engineer"}]}).status_code == 200
    server.post("/api/auth/logout")
    login(server, "anna")
    assert server.get("/api/master-data").status_code == 200 and server.get("/rates").status_code == 200


def test_menu_month_and_picture_in_a_real_browser(running, tmp_path):  # noqa: F811
    node = shutil.which("node")
    if not node:
        pytest.skip("node is needed for the browser check")
    c = httpx.Client(base_url=running, timeout=300)
    login(c)
    for role in ("engineer", "viewer"):
        assert c.post("/api/users", json={"username": role[:4], "password": PW, "role": role, "name": role}).status_code == 200
    _parts(c, "PIC", 2)
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "parts_month_check.js"), running, PW, str(tmp_path)], cwd=ROOT, capture_output=True, text=True, timeout=300)
    print(r.stdout, r.stderr)
    assert r.returncode == 0 and r.stdout.strip().endswith("OK"), r.stdout + r.stderr


def test_nobody_gets_them_without_a_login(server):  # noqa: F811
    for p in DATA:
        assert server.get(p).status_code == 401, p


def test_no_other_get_address_starts_with_a_name_of_master_data():
    """A new address that gives out prices or rules must be in auth.SECRET_PATHS."""
    gets = re.findall(r'@app\.get\("(/api/[^"]+)"', MAIN)
    words = ("master", "mould-db", "setup", "price", "rates", "examples", "labour-rate")
    left = [g for g in gets if any(w in g.split("{")[0] for w in words) and not g.startswith(auth.SECRET_PATHS)]
    assert set(left) <= {"/api/admin/auto-rates"}, left
