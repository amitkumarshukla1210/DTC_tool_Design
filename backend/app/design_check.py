"""Design self-checks (stage 78d): after every tool design the software checks its own work, so a part with a feature it
does not know how to tool is never passed silently.

Why: the STEP files to come will hold features no rule foresaw today. Each design is checked against what the part
needs, found independently from the 3D model; whatever is not covered becomes a note "Designer review needed: ..." on the
design (shown in red), and the toolmaker review checklist row "Every feature of the part has a tool element" stays
open until it is cleared.

    moulds / dies / patterns   the core and cavity separate; every undercut found in the 3D model (mould concept) has a
                               side action whose shape is cut from the part (side core of a hole), not left to the designer;
                               each half comes off the part along the opening (release check: no face locks the cavity or
                               the core, stage 78e)
    forging dies               the finisher impression: no undercut locks a die half, walls have draft, the flash is thick
                               enough and fits the gutter, the parting plane is at the largest section (R6 part 2)
    sheet-metal dies           every hole of the 3D model has a punch in some die (flat piercing or cam piercing); no hole
                               is so close to a bend that piercing it flat cracks or distorts it (crack check, red)
Only facts are compared here; every limit comes from master data (sizing / design / crack rules).
"""
from __future__ import annotations

PREFIX = "Designer review needed: "
MOULD = ("plastic", "die_casting", "eps", "blow", "foundry")


def _say(des: dict, text: str) -> None:
    note = PREFIX + text
    if note not in des["notes"]:
        des["notes"] = list(des["notes"]) + [note]


def _mould(part_id: int, rev: dict, des: dict) -> None:
    from . import register
    pt = des.get("part_type") or ""
    notes = des.get("notes") or []
    separated = not any(n.startswith("Core and cavity could not be separated") for n in notes)
    if not separated:
        _say(des, "core and cavity could not be separated - an opening joins the inside and the outside of the part that is "
                  "wider than side_hole_close_mm, or the part has no clear open side. Split the shut-offs and check the side "
                  "actions by hand.")
    found = register._found_actions(rev, pt)
    comps = des.get("components") or []
    shaped = sum(1 for c in comps if c.name.startswith("Slide ") and any("Side core" in str(x) for x in (c.notes or [])))
    cores = sum(1 for c in comps if c.name.startswith("Side core box"))
    per_cavity = max(1, sum(len(c.locs) for c in comps if c.name == "Cavity insert"))
    covered = (shaped // per_cavity if shaped else 0) + cores
    if found["slides"] - int(found.get("open_slides") or 0) > covered:      # R6: unshaped places have their own notes
        _say(des, f"{found['slides'] - int(found.get('open_slides') or 0) - covered} undercut(s) found in the 3D model are not holes through a side wall (e.g. a "
                  "snap fit, boss, rib or outside thread): no side core is cut for them - shape the slide face from the part "
                  "and check the slide stroke.")
    rel = des.get("release") or {}
    acts = rel.get("side_actions")
    if acts is not None:
        # R6 part 2: slides and lifters were shaped from the part; only what none of them frees is left to the designer
        lifted = sum(1 for c in comps if c.name.startswith("Lifter ") and any("shaped from the part" in str(x)
                                                                               for x in (c.notes or [])))
        if found["lifters"] - int(found.get("open_lifters") or 0) > lifted // per_cavity:
            _say(des, f"{found['lifters'] - int(found.get('open_lifters') or 0) - lifted // per_cavity} inward undercut(s) need lifters that could not be shaped "
                      "- shape them from the part and check the lifter angle and stroke.")
        for o in acts.get("open") or []:
            half = "cavity cannot lift off" if o["half"] == "cavity" else "core cannot draw out of"
            _say(des, f"a place where the {half} the part at {_at([o['at']])} is not freed by a shaped slide or lifter "
                      f"({o['why']}): shape the side action by hand.")
        if acts.get("stepped"):
            _say(des, f"{len(acts['stepped'])} place(s) where the cavity cannot lift off the part with a flat parting line "
                      f"(a bump or ledge on the outside wall), at {_at([a['at'] for a in acts['stepped']])}: it needs a "
                      "stepped parting line (a step under them).")
        if separated and rel.get("error"):
            _say(des, "the release check (can each half come off the part) could not run: check the draft by hand.")
        return
    if found["lifters"]:
        _say(des, f"{found['lifters']} inward undercut(s) need lifters: the lifter heads are not shaped - shape them from "
                  "the part and check the lifter angle and stroke.")
    if separated and rel.get("error"):
        _say(des, "the release check (can each half come off the part) could not run: check the draft by hand.")
    where = rel.get("where") or []
    if separated and rel.get("cavity") and found["slides"] <= covered:
        _say(des, f"{rel['cavity']} place(s) where the cavity cannot lift off the part - a face looks down with cavity steel "
                  f"under it (e.g. a bump or ledge on the outside wall), at {_at(where[:rel['cavity']])}. It needs a slide, "
                  "or a stepped parting line.")
    if separated and rel.get("core") and not found["lifters"]:
        _say(des, f"{rel['core']} place(s) where the core cannot draw out of the part - a face looks up with core steel over "
                  f"it (e.g. a bump or ledge on the inside wall), at {_at(where[rel.get('cavity', 0):])}. It needs a lifter "
                  "or a collapsible core.")


def _at(pts: list) -> str:
    return "; ".join(f"x {p[0]:g} y {p[1]:g} z {p[2]:g} mm" for p in pts[:5]) or "-"


def _sheet(part_id: int, designs: list) -> None:
    from . import register
    try:
        res = register.sheet_tools_result(part_id)
    except Exception:  # noqa: BLE001 - no sheet result: nothing to compare
        return
    f = res.get("features") or {}
    holes = int(f.get("hole_count") or 0)
    cam = int(f.get("cam_hole_count") or 0)
    comps = [c for _, des in designs for c in des.get("components") or []]
    flat_p = sum(len(c.locs) for c in comps if c.name.startswith("Piercing punch"))
    cam_p = sum(len(c.locs) for c in comps if c.name.startswith("Cam piercing punch"))
    last = designs[-1][1] if designs else None
    if last is None:
        return
    if flat_p < holes:
        _say(last, f"{holes - flat_p} of the {holes} hole(s) in the flat part have no piercing punch in any die.")
    if cam_p < cam:
        _say(last, f"{cam - cam_p} of the {cam} hole(s) in a drawn wall have no cam piercing punch in any die.")
    try:
        crack = register.crack_check_result(part_id)
    except Exception:  # noqa: BLE001
        return
    near = [r for r in crack.get("rows") or [] if r.get("feature") == "hole" and r.get("status") == "red"]
    for r in near:
        _say(last, f"{r['item']}: {r['message']} The software pierces holes in the flat blank: a hole this close to a bend needs "
                   "a cam piercing station after bending, or must be moved.")


def apply(part_id: int, rev: dict, designs: list) -> list:
    """The designs with their self-check notes added (in place) and a count per design."""
    if not designs:
        return designs
    pt = designs[0][1].get("part_type") or ""
    try:
        if pt in MOULD:
            for _, des in designs:
                _mould(part_id, rev, des)
        elif pt == "sheet_metal":
            _sheet(part_id, designs)
        elif pt == "forging":                 # R6 part 2: forging die self-check (undercut, draft, flash, parting plane)
            for _, des in designs:
                for text in (des.get("self_check") or {}).get("issues") or []:
                    _say(des, text)
    except Exception as exc:  # noqa: BLE001 - a self-check must never stop a design; say so instead
        _say(designs[-1][1], f"the design self-check could not run ({exc}); check the design by hand.")
    for _, des in designs:
        des["review_needed"] = sum(1 for n in des.get("notes") or [] if str(n).startswith(PREFIX))
    return designs
