"""Made-up photos for the Image to 3D.Step tests (drawn here, so the tests need no camera and no real part):
a footed cup with a handle (side, side, top) and a plate 100 x 50 mm with two 10 mm holes (top, side, side). 5 px = 1 mm."""
import io
from PIL import Image, ImageDraw

def png(im):
    b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()

def cup_side(handle=True, bg=(235, 235, 228), fg=(60, 90, 140)):
    im = Image.new("RGB", (600, 600), bg); d = ImageDraw.Draw(im)
    # profile: foot 46 wide at bottom, body widens to 86 at top, height 73 -> scale 5 px/mm
    s = 5; cx, y0 = 300, 520
    pts = [(-23, 0), (-23, 6), (-18, 14), (-30, 20), (-40, 45), (-43, 73), (43, 73), (40, 45), (30, 20), (18, 14), (23, 6), (23, 0)]
    d.polygon([(cx + x * s, y0 - y * s) for x, y in pts], fill=fg)
    if handle:
        d.ellipse([cx + 38 * s, y0 - 62 * s, cx + 58 * s, y0 - 32 * s], outline=fg, width=30)
    return png(im)

def cup_top(bg=(235, 235, 228), fg=(60, 90, 140)):
    im = Image.new("RGB", (600, 600), bg); d = ImageDraw.Draw(im)
    d.ellipse([85, 85, 515, 515], fill=fg)
    return png(im)

def plate_top(bg=(240, 240, 240), fg=(90, 90, 100)):
    im = Image.new("RGB", (640, 480), bg); d = ImageDraw.Draw(im)
    d.rectangle([70, 90, 570, 340], fill=fg)        # 500 x 250 px = 100 x 50 mm
    for x in (170, 470):
        d.ellipse([x - 25, 190, x + 25, 240], fill=bg)  # 10 mm holes
    return png(im)

def plate_side(bg=(240, 240, 240), fg=(90, 90, 100)):
    im = Image.new("RGB", (640, 480), bg); d = ImageDraw.Draw(im)
    d.rectangle([70, 220, 570, 250], fill=fg)
    return png(im)

def blank(bg=(235, 235, 228)):
    return png(Image.new("RGB", (400, 400), bg))


def bottle_side(bg=(232, 236, 240), fg=(40, 110, 90)):
    """A plain bottle: body 70 mm dia x 150 mm, shoulder, neck 28 mm dia. 3 px = 1 mm."""
    im = Image.new("RGB", (480, 620), bg); d = ImageDraw.Draw(im)
    s, cx, y0 = 3, 240, 560
    pts = [(-35, 0), (-35, 100), (-30, 115), (-20, 125), (-14, 132), (-14, 150), (14, 150), (14, 132), (20, 125), (30, 115),
           (35, 100), (35, 0)]
    d.polygon([(cx + x * s, y0 - y * s) for x, y in pts], fill=fg)
    return png(im)


def bottle_top(bg=(232, 236, 240), fg=(40, 110, 90)):
    im = Image.new("RGB", (480, 480), bg); d = ImageDraw.Draw(im)
    d.ellipse([135, 135, 345, 345], fill=fg)
    return png(im)


def box_top(bg=(240, 240, 240), fg=(150, 110, 60)):
    """A simple open box 120 x 80 mm (4 px = 1 mm), top view."""
    im = Image.new("RGB", (640, 480), bg); d = ImageDraw.Draw(im)
    d.rectangle([80, 80, 560, 400], fill=fg)
    return png(im)


def box_side(bg=(240, 240, 240), fg=(150, 110, 60)):
    im = Image.new("RGB", (640, 480), bg); d = ImageDraw.Draw(im)
    d.rectangle([80, 200, 560, 360], fill=fg)
    return png(im)


def cut_off(bg=(235, 235, 228), fg=(60, 90, 140)):
    """A part that runs out of the photo: no closed outline."""
    im = Image.new("RGB", (400, 400), bg); d = ImageDraw.Draw(im)
    d.rectangle([100, 100, 420, 300], fill=fg)
    return png(im)


def pale_cup_side():
    """Hard case (2 Jan 2027): a light cup in shade on a grey table of almost the same brightness, with a soft light
    spot and a soft shadow on the table, and a coloured band near the rim. Same profile and 5 px/mm as cup_side."""
    import numpy as np
    from PIL import ImageFilter
    h = w = 600
    yy, xx = np.mgrid[0:h, 0:w].astype(float)
    table = 150 + 20 * (xx / w) - 10 * (yy / h)                         # uneven light across the table
    table += 45 * np.exp(-(((xx - 470) / 40) ** 2 + ((yy - 120) / 30) ** 2))   # soft light spot
    table -= 30 * np.exp(-(((xx - 180) / 60) ** 2 + ((yy - 540) / 25) ** 2))   # soft shadow
    bg = Image.fromarray(np.dstack([table, table, table * 0.97]).clip(0, 255).astype("uint8"))
    part = Image.new("L", (w, h), 0); d = ImageDraw.Draw(part)
    s = 5; cx, y0 = 300, 520
    pts = [(-23, 0), (-23, 6), (-18, 14), (-30, 20), (-40, 45), (-43, 73), (43, 73), (40, 45), (30, 20), (18, 14), (23, 6), (23, 0)]
    d.polygon([(cx + x * s, y0 - y * s) for x, y in pts], fill=255)
    shade = 178 - 27 * (xx - 300) / 215                                  # cup lit from the left: 205 .. 151
    cup = Image.fromarray(np.dstack([shade, shade, shade * 0.98]).clip(0, 255).astype("uint8"))
    im = Image.composite(cup, bg, part)
    dd = ImageDraw.Draw(im)
    dd.rectangle([cx - 43 * s + 4, y0 - 68 * s, cx + 43 * s - 4, y0 - 65 * s], fill=(176, 140, 60))   # gold band
    return png(im.filter(ImageFilter.GaussianBlur(1.2)))
