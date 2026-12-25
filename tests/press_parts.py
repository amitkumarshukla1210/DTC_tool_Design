"""Synthetic press parts for the die tests (never a customer's CAD): cups, Z, angles, flanged webs folded from their flat pattern."""
import math

import cadquery as cq


def cup(D=80, H=60, t=1.2, R=6, F=0):
    o = cq.Workplane("XY").circle(D / 2).extrude(H).faces(">Z").edges().fillet(R)
    s = o.cut(cq.Workplane("XY").circle(D / 2 - t).extrude(H - t).faces(">Z").edges().fillet(R - t))
    return (s.union(cq.Workplane("XY").circle(D / 2 + F).circle(D / 2 - t).extrude(t)) if F else s).val()


def angle(L=80, A=50, B=40, deg=45, t=2.0):
    """A sharp-cornered angle bent by deg."""
    a = math.radians(deg)
    x, y, nx, ny = A + B * math.cos(a), B * math.sin(a), -math.sin(a) * t, math.cos(a) * t
    return cq.Workplane("XZ").polyline([(0, 0), (A, 0), (x, y), (x + nx, y + ny), (A - t * math.tan(a / 2), t), (0, t)]).close().extrude(L).val()


def shell(L=100, W=70, H=20, t=1.5, sides=("x+", "x-", "y+", "y-"), up=(), lip=0, ang=90, r=1.5):
    """A flat web with flanges on the given sides; the sides in `up` go the other way; lip: a second bend on y+ (< 0 = outwards)."""
    from shapely.geometry import box
    from shapely.ops import unary_union

    from backend.app.stage_parts import fold
    D = lambda a: math.radians(a) * (r + 0.4 * t)
    dev, g = D(ang), 4
    h, F = dev / 2, dev + H - r - t
    polys, bends = [box(0, 0, L, W)], []

    def bend(line, far, u, a=ang):
        bends.append({"line": line, "far_side": far, "up": u, "angle_deg": a, "inner_radius_mm": r, "developed_mm": D(a)})
    for k in sides:
        u = 1 if k in up else -1
        if k == "x+":
            polys.append(box(L, g, L + F, W - g))
            bend([[L + h, g], [L + h, W - g]], [L + h + 5, W / 2], u)
        if k == "x-":
            polys.append(box(-F, g, 0, W - g))
            bend([[-h, g], [-h, W - g]], [-h - 5, W / 2], u)
        if k == "y-":
            polys.append(box(g, -F, L - g, 0))
            bend([[g, -h], [L - g, -h]], [L / 2, -h - 5], u)
        if k == "y+":
            e = W + F
            polys.append(box(g, W, L - g, e))
            bend([[g, W + h], [L - g, W + h]], [L / 2, W + h + 5], u)
            if lip:
                polys.append(box(g, e, L - g, e + D(90) + abs(lip)))
                bend([[g, e + D(90) / 2], [L - g, e + D(90) / 2]], [L / 2, e + D(90) / 2 + 5], u if lip > 0 else -u, 90)
    o = unary_union(polys)
    x0, y0, _, _ = o.bounds
    m = lambda q: [q[0] - x0, q[1] - y0]
    for q in bends:
        q["line"], q["far_side"] = [m(z) for z in q["line"]], m(q["far_side"])
    return fold({"outline": [m(q) for q in o.exterior.coords], "holes": [], "bends": bends}, t, set(range(len(bends))))
