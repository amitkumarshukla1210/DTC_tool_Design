"""Bug 2 (Dec 2026): the GPU server (Ubuntu 22.04) runs Python 3.10; five files had f-strings only Python 3.12 can read, so every
sheet-metal job failed there ("invalid decimal literal (die_cost.py, line 167)").

Two checks, so it cannot come back: the scan below finds such an f-string on any computer with Python 3.12 or newer, also without
Python 3.10; and every file is compiled by the real Python 3.10 when it is installed (.github/workflows/python-versions.yml has
3.10 and 3.12 and does it for every push)."""

import io
import os
import shutil
import subprocess
import sys
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = ("backend", "gpu_worker")
FILES = sorted(p for d in FOLDERS for p in (ROOT / d).rglob("*.py"))


def needs_312(source: str) -> list[tuple[int, str]]:
    """(line, why) of every f-string that Python 3.10 / 3.11 cannot read: inside {...} the quote of the f-string itself, a
    backslash, a comment, or (one-line strings) a new line."""
    out, open_ = [], []
    for t in tokenize.generate_tokens(io.StringIO(source).readline):
        kind = tokenize.tok_name[t.type]
        if kind == "FSTRING_START":
            q = t.string.lstrip("rRbBfF")
            out += [(t.start[0], f"f-string {q} inside f-string {p}") for p in open_ if q.startswith(p)]
            open_.append(q)
        elif kind == "FSTRING_END":
            open_.pop()
        elif open_ and kind == "STRING":
            out += [(t.start[0], f"{t.string} inside f-string {p}") for p in open_ if p in t.string]
            out += [(t.start[0], "backslash inside {...}")] if "\\" in t.string else []
        elif open_ and kind == "COMMENT":
            out.append((t.start[0], "comment inside {...}"))
        elif open_ and kind == "NL" and len(open_[-1]) == 1:
            out.append((t.start[0], "new line inside {...}"))
    return out


@pytest.mark.skipif(sys.version_info < (3, 12), reason="older Pythons cannot split f-strings; they compile the files instead")
def test_the_scan_finds_the_five_reported_kinds():
    q = '"'
    assert needs_312("f'{r['a']:.1f}'") and needs_312("f\"{f\"{x}\" if y else \"\"}\"") and needs_312(f"f{q}{{d[{q}a{q}]:g}}{q}")
    assert needs_312("f\"{'\\n'.join(a)}\"")
    assert not needs_312("f\"{r['a']:.1f} {f'{b}' if b else ''}\"") and not needs_312('f"""{d["a"]}"""')


@pytest.mark.skipif(sys.version_info < (3, 12), reason="older Pythons cannot split f-strings; they compile the files instead")
def test_no_file_of_the_gpu_server_needs_python_312():
    bad = [f"{p.relative_to(ROOT)}:{n} {why}" for p in FILES for n, why in needs_312(p.read_text(encoding="utf-8"))]
    assert len(FILES) > 100 and bad == []


def _python(v: str) -> str | None:
    for p in (os.environ.get(f"DTC_TEST_PYTHON{v.replace('.', '')}"), shutil.which(f"python{v}")):
        if p and subprocess.run([p, "-c", f"import sys; sys.exit('%d.%d' % sys.version_info[:2] != '{v}')"]).returncode == 0:
            return p
    return None


@pytest.mark.parametrize("version", ["3.10", "3.12"])
def test_every_file_compiles_on(version):
    py = _python(version)
    if not py:
        pytest.skip(f"Python {version} is not installed here (GitHub runs this check on it)")
    code = ("import sys\nbad = 0\nfor f in sys.stdin.read().splitlines():\n    try:\n        compile(open(f, encoding='utf-8').read(), f, 'exec')\n"
            "    except SyntaxError as e:\n        bad += 1; print(f, e.lineno, e.msg)\nsys.exit(bool(bad))")
    r = subprocess.run([py, "-I", "-c", code], input="\n".join(map(str, FILES)), capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
