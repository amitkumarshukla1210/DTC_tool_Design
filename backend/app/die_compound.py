"""Compound die: blanking and piercing in one press stroke (clubbing rule, die_club).

Turned over against a blanking die, so both cuts are made at one place:

    lower half   cutting post = the blanking punch (blank outline - clearance) with the piercing die openings in it, slugs fall down
                 through it; round it a spring stripper plate that carries the strip and lifts the scrap web off the post
    upper half   cutting ring = the blanking die (blank outline), piercing punches in the punch holder, spring knock-out pad between
                 them that pushes the blank out of the ring

Closed position, z = 0 under the bottom shoe. The parts are held by die_fixing (screws, stop bolts) like every other die."""

from __future__ import annotations

import math

import cadquery as cq
from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union

from .tool_design import (Comp, Plate, Rules, _circle_of, _line, _mat, _move, _offset, _pad_springs, _pillar_d, _prism, _pts_of, _round_up,
                          _screw_len, _spread, refresh, review)


def compound_die_design(part: dict, fp: dict, t: float, die: dict, lines: list, strip: dict | None = None) -> dict:
    """3D design of a blanking + piercing die; the same dictionary as tool_design.die_design."""
    rules = Rules("sheet_metal")
    base = die["base"]
    SL, SW = float(base["length_mm"]), float(base["width_mm"])
    if die.get("base_turned"):
        SL, SW = SW, SL
    shoe_h = float(base.get("clamp_plates_mm") or rules("die_plate_min_mm"))
    DL, DW, DH = (float(die["die_plate"][k]) for k in ("die_l", "die_w", "die_h"))
    c = rules("cut_clearance_pct") / 100 * t
    pd = _pillar_d(rules, SW)
    pe = rules("pillar_edge_factor") * pd
    sd, se, dd = rules("screw_d_mm"), rules("screw_edge_mm"), rules("dowel_d_mm")
    back_h, holder_h, strip_h, pback_h = (rules(k) for k in ("backing_h_mm", "punch_plate_h_mm", "stripper_h_mm", "punch_backing_h_mm"))
    p_entry, entry, gap = rules("punch_entry_mm"), rules("trim_entry_mm", 1), rules("stripper_opening_mm")
    pad_gap, pad_h = rules("knockout_gap_mm", 0.5), rules("knockout_pad_h_mm", 25)
    sod, sl = rules("spring_od_mm"), rules("spring_len_mm")
    closed = rules("spring_closed_factor") * sl
    ph_x = rules("punch_head_extra_mm")
    tol = {k: rules.text(k) for k in ("plate_thk_tol", "plate_flatness", "plate_parallelism", "fit_pillar", "fit_bush", "fit_dowel", "fit_punch", "punch_tol",
                                      "die_opening_tol", "finish_working", "finish_general", "heat_treat_note")}
    plate_notes = [f"Thickness {tol['plate_thk_tol']} mm", f"Flatness {tol['plate_flatness']}, parallelism {tol['plate_parallelism']}",
                   f"Ground faces {tol['finish_general']}"]
    hard = [tol["heat_treat_note"], f"Working faces {tol['finish_working']}"]
    notes, comps = [], []
    ox, oy = -fp["length_mm"] / 2, -fp["width_mm"] / 2
    outline, holes = _move(fp["outline"], ox, oy), [_move(h, ox, oy) for h in fp["holes"]]
    edge = float((strip or {}).get("edge_mm") or max(2.0, 1.5 * t))
    bridge = float((strip or {}).get("bridge_mm") or max(1.5, 1.2 * t))
    # ----- heights (closed) -----
    web_z = entry + t                                             # the strip web is pressed this far below the edge of the post
    z_back = shoe_h
    z_post = shoe_h + back_h
    top = z_post + max(DH, closed + strip_h + web_z)              # cutting edge of the post = underside of the blank
    z_web = top - web_z                                           # top of the stripper plate = underside of the strip web
    z_ring = top - entry
    ring_h = max(DH, entry + t + pad_h + closed - holder_h - pback_h)
    z_hold, z_pback = z_ring + ring_h, z_ring + ring_h + holder_h
    z_shoe = z_pback + pback_h
    # ----- lower half -----
    bshoe, back, tshoe = Plate(SL, SW, shoe_h), Plate(DL, DW, back_h), Plate(SL, SW, shoe_h)
    pillars = [(-SL / 2 + pe, -SW / 2 + pe), (SL / 2 - pe, -SW / 2 + pe), (-SL / 2 + pe, SW / 2 - pe), (SL / 2 - pe, SW / 2 - pe)]
    if pillars[3][0] - pd / 2 < DL / 2 and pillars[3][1] - pd / 2 < DW / 2:
        notes.append("Cutting ring runs into the guide pillars: choose a bigger die set.")
    bush_od, bush_len = rules("bush_od_factor") * pd, rules("bush_len_factor") * pd
    for x, y in pillars:
        bshoe.hole(x + SL / 2, y + SW / 2, pd, "fit", f"Ø{pd:g} {rules.text('fit_bush', 'H7')} pillar seat")
        tshoe.hole(x + SL / 2, y + SW / 2, bush_od, "fit", f"Ø{bush_od:g} {rules.text('fit_bush', 'H7')} bush seat")
    die_mat, die_hard = _mat(rules, _line(lines, "Die plate"), "")
    pm, phd = _mat(rules, _line(lines, "Blanking", "Piercing punch"), die_mat)
    base_mat = base.get("material") or ""
    relief = rules("slug_relief_mm")
    post_pts = _offset(outline, -c)
    b = Polygon(post_pts).bounds
    openings = [_offset(h, c) for h in holes]
    cuts = [_prism(o, z_post - 1, top - z_post + 2).val() for o in openings]
    for o in openings:
        back.opening(_move(_offset(o, relief), DL / 2, DW / 2), "Slug relief")
        bshoe.opening(_move(_offset(o, 2 * relief), SL / 2, SW / 2), "Slug escape")
    # two dowels set the post on the shoe, clear of the die openings
    dowels = _spread(Polygon(post_pts).buffer(-(dd / 2 + 4)).difference(unary_union([Polygon(o).buffer(dd / 2 + 2 * relief + 3) for o in openings] or [Point(0, 0).buffer(0.01)])),
                         2, 3 * dd)
    for x, y in dowels:
        cuts.append(cq.Solid.makeCylinder(dd / 2, 1.5 * dd + 1, cq.Vector(x, y, z_post - 1)))
        back.hole(x + DL / 2, y + DW / 2, dd, "fit", f"Ø{dd:g} {tol['fit_dowel']} dowel")
        bshoe.hole(x + SL / 2, y + SW / 2, dd, "fit", f"Ø{dd:g} {tol['fit_dowel']} dowel", depth=1.5 * dd)
    if len(dowels) < 2:
        notes.append("Designer review needed: no room for two dowels in the cutting post: set it in a pocket of the backing plate.")
    post = _prism(post_pts, z_post, top - z_post).val().cut(*cuts) if cuts else _prism(post_pts, z_post, top - z_post).val()
    comps.append(Comp("Die plate (cutting post, lower)", post.translate(cq.Vector(-b[0], -b[1], -z_post)), [(b[0], b[1], z_post)], material=die_mat, hardness=die_hard,
                      color="hard", size=(b[2] - b[0], b[3] - b[1], top - z_post),
                      # drawn as a plate: its dowel holes here and the threads of its screws (die_fixing) stand in the hole table
                      holes=[{"x": round(x - b[0], 3), "y": round(y - b[1], 3), "d": dd, "kind": "fit", "label": f"Ø{dd:g} {tol['fit_dowel']} dowel",
                              "depth": 1.5 * dd, "top": False, "cb_d": None, "cb_h": None} for x, y in dowels],
                      openings=[{"pts": _move(post_pts, -b[0], -b[1]), "label": "Post profile = blank − clearance", "tol": tol["punch_tol"]}]
                      + [{"pts": _move(o, -b[0], -b[1]), "label": "Piercing die opening = hole + clearance", "tol": tol["die_opening_tol"]} for o in openings],
                      notes=[f"Blanking punch and piercing die in one block: outline = blank − {c:.3f} mm per side; openings = hole + {c:.3f} mm per side",
                             f"Land {rules('die_land_mm'):g} mm then {rules('die_relief_deg'):g}° relief for the slugs", *hard]))
    comps.append(back.comp("Backing plate (die)", [(-DL / 2, -DW / 2, z_back)], live=True, material=_mat(rules, _line(lines, "Backing plate"), die_mat)[0],
                           hardness=_mat(rules, _line(lines, "Backing plate"), die_mat)[1], color="hard", notes=plate_notes + [tol["heat_treat_note"]]))
    # strip stripper: carries the strip level with the edge of the post when the die is open
    lower = Plate(DL, DW, strip_h)
    lower.opening(_move(_offset(outline, gap), DL / 2, DW / 2), f"Opening = post + {gap + c:.2f} mm per side")
    pin, sw = rules("gauge_pin_d_mm"), fp["width_mm"] + 2 * edge
    ys, xe = sw / 2 + rules("nest_gap_mm") + pin / 2, fp["length_mm"] / 2 + bridge + pin / 2
    pins = [(x, y) for x in (-fp["length_mm"] * 0.3, fp["length_mm"] * 0.3) for y in (-ys, ys)] + [(xe, 0.0)]
    # the stop pin stands where the outline reaches its end: the strip web comes against it
    pins = [q for q in pins if abs(q[0]) + pin < DL / 2 and abs(q[1]) + pin < DW / 2]
    if len(pins) < 5:
        notes.append("Designer review needed: the cutting ring is too small for the strip guide pins: choose a bigger die plate (Sizing rules → die_wall_mm).")
    head_h, flush = 4.0, z_ring - z_web
    head_x = max(0.5, min(2.0, bridge - 0.5))                     # the head of the stop pin passes the post beside it
    for x, y in pins:
        lower.hole(x + DL / 2, y + DW / 2, pin + 0.1, "thru", f"Ø{pin + 0.1:g} spring guide pin")
    rise = web_z + max(1.0, 0.5 * t)                              # the pins stand this far above the strip when the die is open
    psp = z_web - strip_h - rise - head_h
    comps_std = []
    if pins:
        plen = head_h + rise + strip_h + flush
        body = cq.Workplane("XY").circle(pin / 2).extrude(plen).union(cq.Workplane("XY").circle(pin / 2 + head_x).extrude(head_h)).val()
        comps_std.append(Comp(f"Strip guide pin (spring) Ø{pin:g}", body, [(x, y, psp) for x, y in pins], kind="std",
                              std=f"Spring guide pin with head Ø{pin:g} × {plen:.0f}", size=(pin + 2 * head_x, pin + 2 * head_x, plen), color="std", drawing="none",
                              notes=["Guides the strip on both sides and stops its web; pressed down flush by the cutting ring, so the ring stays whole"]))
        comps_std.append(Comp(f"Guide pin spring Ø{pin:g}", cq.Workplane("XY").circle(pin / 2).circle(pin / 2 - 1.5).extrude(psp - z_post).val(),
                              [(x, y, z_post) for x, y in pins], kind="std", std=f"Pressure spring Ø{pin:g}, closed {psp - z_post:.0f} mm, stroke {rise:.1f} mm",
                              size=(pin, pin, psp - z_post), color="std", drawing="none"))
    m = sod / 2 + 2
    band = box(-DL / 2 + m, -DW / 2 + m, DL / 2 - m, DW / 2 - m).difference(Polygon(_offset(outline, gap)).buffer(m)).difference(
        unary_union([Point(q).buffer(m + pin / 2 + 3) for q in pins] or [Point(0, 0).buffer(0.01)]))
    springs = _spread(band, 8 if max(DL, DW) > 400 else 4, sod + 6)
    if len(springs) < 2:
        notes.append("Designer review needed: no room for the stripper springs beside the cutting post: choose a bigger die plate or gas springs.")
    z_s0, z_s1 = z_post, z_web - strip_h
    if springs:
        comps_std.append(Comp(f"Die spring Ø{sod:g} × {sl:g} (strip stripper)", cq.Workplane("XY").circle(sod / 2).circle(sod / 4).extrude(z_s1 - z_s0).val(),
                              [(x, y, z_s0) for x, y in springs], kind="std", std=f"Die spring ISO 10243 Ø{sod:g} × {sl:g}", size=(sod, sod, sl), color="std", drawing="none",
                              notes=[f"Closed length {z_s1 - z_s0:.1f} mm of {sl:g}"]))
    sm, sh = _mat(rules, _line(lines, "Stripper plate"), base_mat)
    comps.append(lower.comp("Stripper ring (strip, lower)", [(-DL / 2, -DW / 2, z_web - strip_h)], live=True, material=sm, hardness=sh, color="plate",
                            notes=plate_notes + ["Spring loaded: carries the strip, clamps its web against the cutting ring and strips it off the post"]))
    # ----- upper half -----
    ring, hold, pback = Plate(DL, DW, ring_h), Plate(DL, DW, holder_h), Plate(DL, DW, pback_h)
    ring.opening(_move(outline, DL / 2, DW / 2), "Cutting ring opening = blank outline (wire cut)", tol["die_opening_tol"])
    corners = [(se, se), (DL - se, se), (se, DW - se), (DL - se, DW - se)] + ([(DL / 2, se), (DL / 2, DW - se)] if DL > 400 else [])
    grip = shoe_h - (sd + 1) + pback_h + holder_h
    slen = _screw_len(grip, sd)
    for x, y in corners:
        tshoe.hole(x - DL / 2 + SL / 2, y - DW / 2 + SW / 2, sd + 1, "cbore", f"M{sd:g}", cb_d=1.6 * sd + 1, cb_h=sd + 1)
        pback.hole(x, y, sd + 1, "thru", f"Ø{sd + 1:g} screw clearance")
        hold.hole(x, y, sd + 1, "thru", f"Ø{sd + 1:g} screw clearance")
        ring.hole(x, y, sd * 0.85, "tap", f"M{sd:g} tapped", depth=min(ring_h - 2, max(2 * sd, slen - grip + 3)))
    updowels = [(se, DW / 2), (DL - se, DW / 2)]
    for x, y in updowels:
        for p in (pback, hold):
            p.hole(x, y, dd, "fit", f"Ø{dd:g} {tol['fit_dowel']} dowel")
        ring.hole(x, y, dd, "fit", f"Ø{dd:g} {tol['fit_dowel']} dowel", depth=1.5 * dd)
        tshoe.hole(x - DL / 2 + SL / 2, y - DW / 2 + SW / 2, dd, "fit", f"Ø{dd:g} {tol['fit_dowel']} dowel", depth=1.5 * dd, from_top=False)
    punches, heads = {}, []
    z_tip, plen, hh = top - p_entry, z_pback - (top - p_entry), 1.5 * ph_x
    pline = _line(lines, "Piercing punch")
    for h in holes:
        circ = _circle_of(h)
        hold.opening(_move(h, DL / 2, DW / 2), "Punch seat", tol["fit_punch"])
        if circ:
            x, y, r = circ
            hd = 2 * r + ph_x
            hold.hole(x + DL / 2, y + DW / 2, 2 * r, "cbore", "punch head", cb_d=hd, cb_h=hh)
            heads.append(Point(x, y).buffer(hd / 2))
            name = f"Piercing punch Ø{2 * r:.2f}"
            if name in punches:
                punches[name].locs.append((x, y, z_tip))
                continue
            std = " ".join(q for q in (pline.get("std_part") or "", pline.get("part_number") or "") if q)
            punches[name] = Comp(name, cq.Workplane("XY").circle(r).extrude(plen).union(cq.Workplane("XY").workplane(offset=plen - hh).circle(hd / 2).extrude(hh)).val(),
                                 [(x, y, z_tip)], kind="std" if std else "made", material=pline.get("grade") or pm, hardness=rules.hardness(pline.get("grade") or pm),
                                 make=pline.get("make") or "", std=f"{std} - order Ø{2 * r:.2f} × {plen:g}" if std else "", size=(hd, hd, plen), color="hard",
                                 drawing="solid", notes=[f"Ø{2 * r:.3f} {tol['punch_tol']} (piercing: punch = hole size)", tol["heat_treat_note"]])
        else:
            head = _offset(h, ph_x / 2)
            hold.pocket(_move(head, DL / 2, DW / 2), hh, "Punch head seat", tol["fit_punch"])
            heads.append(Polygon(head))
            x0, y0 = min(q[0] for q in head), min(q[1] for q in head)
            lo, he = _move(h, -x0, -y0), _move(head, -x0, -y0)
            name = f"Piercing punch (profile) {max(q[0] for q in lo) - min(q[0] for q in lo):.1f} × {max(q[1] for q in lo) - min(q[1] for q in lo):.1f}"
            twin = next((q for q in punches.values() if q.name.startswith(name) and Polygon(q.openings[0]["pts"]).symmetric_difference(Polygon(lo)).area < 0.02), None)
            if twin is not None:                                  # the same punch at another place: one line of the parts list
                twin.locs.append((x0, y0, z_tip))
                continue
            n = sum(1 for q in punches if q.startswith(name))
            name += f" #{n + 1}" if n else ""
            punches[name] = Comp(name, _prism(lo, 0, plen).union(_prism(he, plen - hh, hh)).val(), [(x0, y0, z_tip)], material=pm, hardness=phd,
                                 size=(max(q[0] for q in he), max(q[1] for q in he), plen), color="hard", drawing="solid",
                                 openings=[{"pts": lo, "label": "Punch profile = hole size", "tol": tol["punch_tol"]},
                                           {"pts": he, "label": f"Head {ph_x / 2:g} mm per side × {hh:g} (held in the punch holder)", "tol": tol["punch_tol"]}],
                                 notes=[f"Profile = hole outline (piercing: punch = hole size), {tol['punch_tol']} mm",
                                        f"Head {ph_x / 2:g} mm per side × {hh:g} mm: held between the punch holder and the backing plate", *hard])
    # knock-out pad with its springs, through the punch holder up to the top shoe
    kpts = _offset(outline, -pad_gap)
    kb = Polygon(kpts).bounds
    pad = _prism(kpts, 0, pad_h).val().cut(*[_prism(_offset(h, gap), -1, pad_h + 2).val() for h in holes]) if holes else _prism(kpts, 0, pad_h).val()
    kom, koh = _mat(rules, _line(lines, "Knock-out pad", "Stripper plate"), base_mat)
    z_pad = top + t
    comps.append(ring.comp("Cutting ring (upper)", [(-DL / 2, -DW / 2, z_ring)], live=True, material=die_mat, hardness=die_hard, color="hard",
                           notes=plate_notes + hard + [f"Blanking die: goes {entry:g} mm past the edge of the cutting post"]))
    comps.append(hold.comp("Punch holder plate", [(-DL / 2, -DW / 2, z_hold)], live=True, material=_mat(rules, _line(lines, "Punch holder"), base_mat)[0],
                           hardness=_mat(rules, _line(lines, "Punch holder"), base_mat)[1], color="plate", notes=plate_notes + [f"Punch seats {tol['fit_punch']}"]))
    comps.append(pback.comp("Backing plate (punch)", [(-DL / 2, -DW / 2, z_pback)], live=True, material=_mat(rules, _line(lines, "Backing plate"), die_mat)[0],
                            hardness=_mat(rules, _line(lines, "Backing plate"), die_mat)[1], color="hard", notes=plate_notes + [tol["heat_treat_note"]]))
    comps += punches.values()
    comps.append(Comp("Knock-out pad (upper)", pad.translate(cq.Vector(-kb[0], -kb[1], 0)), [(kb[0], kb[1], z_pad)], material=kom, hardness=koh, color="plate",
                      size=(kb[2] - kb[0], kb[3] - kb[1], pad_h), drawing="solid",
                      openings=[{"pts": _move(_offset(h, gap), -kb[0], -kb[1]), "label": "Punch opening + gap", "tol": ""} for h in holes],
                      notes=[f"Blank outline − {pad_gap:g} mm per side; spring loaded, held by stop bolts",
                             f"Holds the blank flat, strips it off the piercing punches and pushes it out of the ring (stroke {entry + t + 1:.1f} mm)"]))
    room = Polygon(kpts).difference(unary_union([q.buffer(1.0) for q in heads] or [Point(0, 0).buffer(0.01)]))
    inner = room.buffer(-(sod / 2 + 1.5))
    at = _spread(inner, 8 if max(DL, DW) > 400 else 4, sod + 6)
    if at:
        for x, y in at:
            hold.hole(x + DL / 2, y + DW / 2, sod + 1, "thru", f"Ø{sod + 1:g} spring pocket (knock-out pad)")
            pback.hole(x + DL / 2, y + DW / 2, sod + 1, "thru", f"Ø{sod + 1:g} spring pocket (knock-out pad)")
        ks = z_shoe - z_pad - pad_h
        comps_std.append(Comp(f"Die spring Ø{sod:g} × {sl:g} (knock-out pad)", cq.Workplane("XY").circle(sod / 2).circle(sod / 4).extrude(ks).val(),
                              [(x, y, z_pad + pad_h) for x, y in at], kind="std", std=f"Die spring ISO 10243 Ø{sod:g} × {sl:g}", size=(sod, sod, sl), color="std",
                              drawing="none", notes=[f"Closed length {ks:.1f} mm of {sl:g}"]))
    else:
        one = _pad_springs(rules, max(getattr(room, "geoms", [room]), key=lambda g: g.area), z_pad + pad_h, z_shoe, "knock-out pad")
        for x, y, _z in one.locs:
            hold.hole(x + DL / 2, y + DW / 2, one.size[0] + 1, "thru", f"Ø{one.size[0] + 1:g} spring pocket (knock-out pad)")
            pback.hole(x + DL / 2, y + DW / 2, one.size[0] + 1, "thru", f"Ø{one.size[0] + 1:g} spring pocket (knock-out pad)")
        comps_std.append(one)
    comps.insert(0, bshoe.comp("Bottom shoe (die set)", [(-SL / 2, -SW / 2, 0.0)], live=True, material=base_mat, make=base.get("make") or "", color="shoe",
                               notes=plate_notes + [f"Part of die set {base.get('series', '')} {base.get('size_code', '')}"]))
    comps.insert(1, tshoe.comp("Top shoe (die set)", [(-SL / 2, -SW / 2, z_shoe)], live=True, material=base_mat, make=base.get("make") or "", color="shoe",
                               notes=plate_notes + [f"Part of die set {base.get('series', '')} {base.get('size_code', '')}"]))
    # ----- standard parts -----
    shut = z_shoe + shoe_h
    comps_std.append(Comp(f"Guide pillar Ø{pd:g}", cq.Workplane("XY").circle(pd / 2).extrude(shut - 5).val(), [(x, y, 0.0) for x, y in pillars], kind="std",
                          make=base.get("make") or "", std=f"Guide pillar Ø{pd:g} {tol['fit_pillar']} × {_round_up(shut - 5, 5):g} (die set {base.get('series', '')} "
                          f"{base.get('size_code', '')})", size=(pd, pd, shut - 5), color="std", drawing="none", notes=[f"Ø{pd:g} {tol['fit_pillar']}"]))
    comps_std.append(Comp(f"Guide bush Ø{pd:g}", cq.Workplane("XY").circle(bush_od / 2).circle(pd / 2).extrude(bush_len).val(), [(x, y, shut - bush_len) for x, y in pillars],
                          kind="std", make=base.get("make") or "", std=f"Guide bush Ø{pd:g} {tol['fit_bush']} × OD {bush_od:g} × {bush_len:g}",
                          size=(bush_od, bush_od, bush_len), color="std", drawing="none"))
    sline = _line(lines, "Screws")
    down = cq.Workplane("XY").workplane(offset=-slen).circle(sd / 2).extrude(slen).union(cq.Workplane("XY").circle(0.75 * sd).extrude(sd)).val()
    comps_std.append(Comp(f"Socket head cap screw M{sd:g} × {slen:g} (cutting ring)", down, [(x - DL / 2, y - DW / 2, z_shoe + shoe_h - (sd + 1)) for x, y in corners],
                          kind="std", make=sline.get("make") or "", std=f"ISO 4762 M{sd:g} × {slen:g} - 12.9", size=(1.5 * sd, 1.5 * sd, slen + sd), color="screw", drawing="none"))
    ul = math.floor(holder_h + pback_h + 3 * dd - 3)
    comps_std.append(Comp(f"Dowel pin Ø{dd:g} × {ul:g}", cq.Workplane("XY").circle(dd / 2).extrude(ul).val(), [(x - DL / 2, y - DW / 2, z_hold - 1.5 * dd + 1) for x, y in updowels],
                          kind="std", make=sline.get("make") or "", std=f"ISO 8734 Ø{dd:g} m6 × {ul:g}", size=(dd, dd, ul), color="screw", drawing="none"))
    if dowels:
        ll = math.floor(back_h + 3 * dd - 3)
        comps_std.append(Comp(f"Dowel pin Ø{dd:g} × {ll:g} (cutting post)", cq.Workplane("XY").circle(dd / 2).extrude(ll).val(), [(x, y, shoe_h - 1.5 * dd + 1) for x, y in dowels],
                              kind="std", make=sline.get("make") or "", std=f"ISO 8734 Ø{dd:g} m6 × {ll:g}", size=(dd, dd, ll), color="screw", drawing="none"))
    from .stage_parts import _plate
    comps.append(Comp("Cut blank (reference)", _plate(outline, holes, t), [(0.0, 0.0, top)], kind="ref", size=(fp["length_mm"], fp["width_mm"], t), color="ref", drawing="none"))
    comps += comps_std
    refresh(comps)
    order = [q for q in comps if q.kind == "made"] + [q for q in comps if q.kind == "std"] + [q for q in comps if q.kind == "ref"]
    for i, q in enumerate(order, start=1):
        q.no = f"{i:02d}" if q.kind != "ref" else "REF"
    notes = [f"Compound die: blanking and piercing of {len(holes)} hole(s) in one stroke. The cutting post stands on the bottom shoe, the cutting ring hangs on the top shoe.",
             *notes, f"Closed (bottom of stroke): shut height {shut:.1f} mm; strip {sw:.1f} mm wide between the spring guide pins.",
             "The knock-out pad pushes the blank back out of the ring on the way up: take it off with air or a tilted press.",
             f"Press {((die.get('press') or {}).get('machine_id')) or '-'} for {die.get('force_t') or 0:.1f} t."]
    out = {"name": die["name"], "key": die["key"], "components": order, "notes": notes, "shut_height": round(shut, 1),
           "die_set": f"{base.get('series', '')} {base.get('size_code', '')} {SL:.0f} × {SW:.0f}", "rules_are_examples": rules.is_example, "punch_len": plen, "compound": True}
    out["review"] = review(out, fp, die)
    bad = [r for r in out["review"] if not r["ok"]]
    out["notes"].insert(0, f"Design review: {len(out['review']) - len(bad)} of {len(out['review'])} checks passed" + (": " + "; ".join(r["check"] for r in bad) if bad else "."))
    return out
