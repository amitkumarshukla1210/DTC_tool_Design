"""The owner does not want red anywhere: warnings and error marks are dark grey with white text.

Static check (no server needed): no red colour code is left in the pages, the theme, or the PDF / Excel code, and the
"Uses example rates" banner is dark grey with readable white text. Engineering colour scales on pictures (heat maps of
simulation / FEA results) are not colour codes in these files and are not checked here.
"""
import colorsys
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DARK_GREY = "#374151"
HEX = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
WORD = re.compile(r"(?<![\w-])(red|crimson|firebrick|tomato)(?![\w-])\s*[;!)}]", re.I)   # a CSS colour keyword used as a value


def _files():
    for pat in ("frontend/*.css", "frontend/*.js", "frontend/*.html", "theme/*.css"):
        yield from ROOT.glob(pat)
    yield from (ROOT / "backend" / "app").rglob("*.py")


def _is_red(h: str) -> bool:
    h = h if len(h) == 6 else "".join(c * 2 for c in h)
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    return (hue < 0.04 or hue > 0.94) and sat > 0.35 and 0.15 < light < 0.92


def _contrast(a: str, b: str) -> float:
    def lum(h):
        def ch(v):
            v = int(v, 16) / 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        h = h.lstrip("#")
        return 0.2126 * ch(h[0:2]) + 0.7152 * ch(h[2:4]) + 0.0722 * ch(h[4:6])
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_no_red_colour_code_anywhere():
    found = []
    for f in _files():
        if "vendor" in f.parts:
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if any(_is_red(m.group(1)) for m in HEX.finditer(line)):
                found.append(f"{f.relative_to(ROOT)}:{n}: {line.strip()[:120]}")
            if f.suffix == ".css" and WORD.search(line):
                found.append(f"{f.relative_to(ROOT)}:{n}: {line.strip()[:120]}")
    assert not found, "red colour still used:\n" + "\n".join(found)


def test_danger_colour_is_dark_grey():
    theme = (ROOT / "theme" / "dtc-theme.css").read_text(encoding="utf-8")
    assert re.search(r"--danger:\s*#374151", theme)


def test_example_banner_is_dark_grey_with_white_text():
    css = (ROOT / "frontend" / "style.css").read_text(encoding="utf-8")
    rule = re.search(r"\.example-banner\s*\{([^}]*)\}", css).group(1)
    assert re.search(r"background:\s*#374151", rule) and re.search(r"color:\s*#fff\b", rule)
    assert _contrast(DARK_GREY, "#ffffff") >= 7, "white on dark grey must stay easy to read"


def test_pdf_and_excel_banners_are_dark_grey():
    pdf = (ROOT / "backend" / "app" / "pdf_report.py").read_text(encoding="utf-8")
    xl = (ROOT / "backend" / "app" / "register.py").read_text(encoding="utf-8")
    assert 'HexColor("#374151")' in pdf and "color='#ffffff'" in pdf
    assert 'fgColor="374151"' in xl and 'color="FFFFFF"' in xl
