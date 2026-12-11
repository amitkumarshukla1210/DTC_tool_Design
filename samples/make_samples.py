"""Generate simple sample STEP parts with known geometry.

Run from the repository root:  python samples/make_samples.py
"""

from pathlib import Path

import cadquery as cq

OUT = Path(__file__).resolve().parent


def plate_with_hole():
    """100 x 60 x 20 mm block with a Ø20 mm through hole (along Z)."""
    return cq.Workplane("XY").box(100, 60, 20).faces(">Z").workplane().hole(20)


def plastic_cover():
    """Open-top shell 120 x 80 x 30 mm, 2.5 mm wall, with 4 bosses."""
    shell = cq.Workplane("XY").box(120, 80, 30).edges("|Z").fillet(5).faces(">Z").shell(-2.5)
    points = [(x, y) for x in (-45, 45) for y in (-25, 25)]
    base = cq.Workplane("XY").workplane(offset=-12.5).pushPoints(points)
    bosses = base.circle(4).extrude(20)
    cores = base.circle(1.5).extrude(20)
    return shell.union(bosses).cut(cores)


def sheet_metal_bracket():
    """L-bracket, 2 mm sheet, 50 mm wide, legs 80 mm and 40 mm."""
    return (
        cq.Workplane("XZ")
        .polyline([(0, 0), (80, 0), (80, 2), (2, 2), (2, 40), (0, 40)])
        .close()
        .extrude(-50)
    )


def example_bracket(radius: float = 0.0):
    """Work-instruction example: L mounting bracket, 2 mm galvanised sheet, 40 mm wide, legs 250 mm and 80 mm,
    four Ø8.5 holes in the long leg and two in the short leg. Rev A has a 0.5 mm inside bend radius (too tight), Rev B a 2 mm
    inside bend radius (the correction asked by the forming simulation)."""
    t, w = 2.0, 40.0
    prof = cq.Workplane("XZ").polyline([(0, 0), (250, 0), (250, t), (t, t), (t, 80), (0, 80)]).close().extrude(-w)
    if radius:
        prof = prof.edges("|Y").edges(cq.selectors.NearestToPointSelector((t, w / 2, t))).fillet(radius)
        prof = prof.edges("|Y").edges(cq.selectors.NearestToPointSelector((0, w / 2, 0))).fillet(radius + t)
    long_holes = cq.Workplane("XY").pushPoints([(60, w / 2), (110, w / 2), (160, w / 2), (210, w / 2)]).circle(4.25).extrude(10).translate((0, 0, -5))
    short_holes = cq.Workplane("YZ").pushPoints([(w / 2, 35), (w / 2, 65)]).circle(4.25).extrude(10).translate((-5, 0, 0))
    return prof.cut(long_holes).cut(short_holes)


def large_plastic_tub():
    """Large moulded part (about 12 kg PP): open tub 1050 x 700 x 420 mm, 6 mm wall, rounded corners, 4 ribs under the floor.
    Needs a mould for a 3000 t class injection machine."""
    tub = (cq.Workplane("XY").box(1050, 700, 420).edges("|Z").fillet(60).faces("<Z").edges().fillet(30)
           .faces(">Z").shell(-6))
    ribs = cq.Workplane("XY").workplane(offset=-210).pushPoints([(x, 0) for x in (-315, -105, 105, 315)]).rect(6, 600).extrude(-40)
    return tub.union(ribs)


def large_sheet_tray():
    """Large deep-drawn sheet part (about 16 kg): tray 1400 x 900 mm, 120 mm deep, 1.2 mm sheet, corner radius 60 mm.
    Needs a drawing die on a large press."""
    return (cq.Workplane("XY").box(1400, 900, 120).edges("|Z").fillet(60).faces("<Z").edges().fillet(15)
            .faces(">Z").shell(-1.2))


def large_sheet_channel():
    """Large bent sheet part (about 18 kg): U channel 1600 mm long, 300 mm base, 100 mm flanges, 3 mm sheet, inside radius 6 mm,
    8 Ø14 holes in the base."""
    t, r = 3.0, 6.0
    prof = (cq.Workplane("YZ").polyline([(0, 0), (300, 0), (300, 100), (300 - t, 100), (300 - t, t), (t, t), (t, 100), (0, 100)])
            .close().extrude(1600))
    prof = prof.edges("|X").edges(cq.selectors.NearestToPointSelector((800, t, t))).fillet(r)
    prof = prof.edges("|X").edges(cq.selectors.NearestToPointSelector((800, 300 - t, t))).fillet(r)
    prof = prof.edges("|X").edges(cq.selectors.NearestToPointSelector((800, 0, 0))).fillet(r + t)
    prof = prof.edges("|X").edges(cq.selectors.NearestToPointSelector((800, 300, 0))).fillet(r + t)
    holes = cq.Workplane("XY").pushPoints([(x, y) for x in (200, 600, 1000, 1400) for y in (90, 210)]).circle(7).extrude(20).translate((0, 0, -10))
    return prof.cut(holes)


def pet_bottle():
    """500 ml PET bottle (blow moulding): body Ø65 x 160 mm, shoulder, neck Ø28 x 20 mm, 0.5 mm wall, axis along X."""
    prof = (cq.Workplane("XY").moveTo(0, 0).lineTo(32.5, 0).lineTo(32.5, 160).threePointArc((26, 180), (14, 195))
            .lineTo(14, 215).lineTo(0, 215).close())
    body = prof.revolve(360, (0, 0, 0), (0, 1, 0))
    return body.faces(">Y").shell(-0.5).rotate((0, 0, 0), (0, 0, 1), -90)


def demo_assembly():
    """Base plate + bracket group (2 identical brackets) + 4 identical pins + 1 look-alike pin."""
    plate = cq.Workplane("XY").box(200, 120, 10)
    bracket = (cq.Workplane("XZ").polyline([(0, 0), (40, 0), (40, 4), (4, 4), (4, 30), (0, 30)])
               .close().extrude(-25))
    pin = cq.Workplane("XY").circle(4).extrude(20)
    group = cq.Assembly(name="bracket_group")
    group.add(bracket, name="bracket", loc=cq.Location((0, 0, 5)))
    group.add(bracket, name="bracket_2", loc=cq.Location((60, 0, 5)))
    assy = cq.Assembly(name="demo_assembly")
    assy.add(plate, name="base_plate")
    assy.add(group, name="bracket_group", loc=cq.Location((-80, -20, 0)))
    for i, (x, y) in enumerate([(-90, -50), (90, -50), (-90, 50), (90, 50)]):
        assy.add(pin, name=f"pin_{i + 1}", loc=cq.Location((x, y, 5)))
    assy.add(cq.Workplane("XY").circle(4).extrude(20), name="locating_pin", loc=cq.Location((0, 50, 5)))
    return assy


def welded_frame():
    """Stage 72a: welded sub-assembly + bolts. Base plate 300 × 200 × 5 with 4 holes Ø9; two upright plates 200 × 80 × 5
    standing on their 5 mm edge (fillet seams, T-joints); a stiffener 120 × 60 × 2 lying flat on the base (lap: spot welds);
    4 bolts M8 × 25 through the base holes."""
    base = (cq.Workplane("XY").box(300, 200, 5, centered=(True, True, False))
            .faces(">Z").workplane().pushPoints([(-130, -80), (130, -80), (-130, 80), (130, 80)]).hole(9))
    upright = cq.Workplane("XY").box(200, 5, 80, centered=(True, True, False))
    stiffener = cq.Workplane("XY").box(120, 60, 2, centered=(True, True, False))
    bolt = (cq.Workplane("XY").circle(4).extrude(25).faces(">Z").workplane().polygon(6, 14).extrude(5.5))
    assy = cq.Assembly(name="welded_frame")
    assy.add(base, name="base_plate")
    assy.add(upright, name="upright_plate", loc=cq.Location((0, -50, 5)))
    assy.add(upright, name="upright_plate_2", loc=cq.Location((0, 50, 5)))
    assy.add(stiffener, name="stiffener", loc=cq.Location((0, 0, 5)))
    for i, (x, y) in enumerate([(-130, -80), (130, -80), (-130, 80), (130, 80)]):
        assy.add(bolt, name=f"bolt_m8_{i + 1}", loc=cq.Location((x, y, -20)))
    return assy


def insert_moulded_housing():
    """Plastic housing 80 x 50 x 20 mm (2.5 mm wall) with 4 bosses; a brass threaded insert
    (tube Ø6 / Ø3.4 x 8 mm) sits in a blind hole in each boss; plus a loose cover screwed on top."""
    points = [(x, y) for x in (-30, 30) for y in (-17, 17)]
    shell = cq.Workplane("XY").box(80, 50, 20).faces(">Z").shell(-2.5)
    bosses = cq.Workplane("XY").workplane(offset=-7.5).pushPoints(points).circle(5).extrude(17.5)
    holes = cq.Workplane("XY").workplane(offset=2).pushPoints(points).circle(3).extrude(8)
    housing = shell.union(bosses).cut(holes)
    insert = cq.Workplane("XY").circle(3).circle(1.7).extrude(8)
    cover = cq.Workplane("XY").box(80, 50, 2).translate((0, 0, 11))
    assy = cq.Assembly(name="housing_assembly")
    body = cq.Assembly(name="housing_with_inserts")
    body.add(housing, name="housing")
    for i, (x, y) in enumerate(points):
        body.add(insert, name=f"threaded_insert_{i + 1}", loc=cq.Location((x, y, 2)))
    assy.add(body, name="housing_with_inserts")
    assy.add(cover, name="cover")
    return assy


def machined_shaft():
    """Turned shaft along Z: Ø40 x 30 collar, Ø25 x 60 journal, Ø16 x 20 spigot, Ø8 centre bore 15 deep, 2 cross holes Ø6."""
    body = (cq.Workplane("XY").circle(20).extrude(30)
            .faces(">Z").workplane().circle(12.5).extrude(60)
            .faces(">Z").workplane().circle(8).extrude(20)
            .faces(">Z").workplane().hole(8, 15))
    cross = cq.Workplane("YZ").workplane(offset=-30).center(0, 15).circle(3).extrude(60)
    return body.cut(cross)


def machined_block():
    """Milled block 80 x 50 x 30 mm with a 40 x 20 x 10 pocket and 4 drilled holes Ø8."""
    pts = [(x, y) for x in (-30, 30) for y in (-15, 15)]
    return (cq.Workplane("XY").box(80, 50, 30)
            .faces(">Z").workplane().rect(40, 20).cutBlind(-10)
            .faces(">Z").workplane().pushPoints(pts).hole(8))


def forged_flange():
    """Machined forged flange (stage 71a): Ø120 x 20 disc, Ø60 hub 30 high, Ø30 bore through, 4 bolt holes Ø12 on Ø90."""
    pts = [(45, 0), (-45, 0), (0, 45), (0, -45)]
    return (cq.Workplane("XY").circle(60).extrude(20)
            .faces(">Z").workplane().circle(30).extrude(30)
            .faces(">Z").workplane().hole(30)
            .faces("<Z").workplane().pushPoints(pts).hole(12))


def dc_motor():
    """Stage 72a example: a small DC motor with two sub-assemblies (rotor, brush holder); die-cast, pressed, machined, moulded
    and bought parts."""
    housing = (cq.Workplane("XY").circle(30).circle(27).extrude(80)
               .union(cq.Workplane("XY").circle(30).circle(5).extrude(3)))
    end_cover = cq.Workplane("XY").circle(30).circle(5).extrude(1.2)
    magnet = (cq.Workplane("XY").circle(27).circle(23).extrude(40)
              .intersect(cq.Workplane("XY").center(30, 0).rect(60, 60).extrude(40)))
    shaft = cq.Workplane("XY").circle(4).extrude(110)
    lamination = cq.Workplane("XY").polygon(12, 44).circle(4).extrude(0.5)
    commutator = cq.Workplane("XY").circle(7).circle(4).extrude(10)
    winding = cq.Workplane("XY").circle(21).circle(14).extrude(18)
    holder = cq.Workplane("XY").circle(26).circle(8).extrude(3)
    brush = cq.Workplane("XY").box(6, 6, 10, centered=(True, True, False))
    terminal = cq.Workplane("XY").box(20, 6, 0.8, centered=(True, True, False))
    lead_wire = cq.Workplane("XY").circle(1).extrude(60)
    bearing = cq.Workplane("XY").circle(11).circle(4).extrude(7)
    pulley = cq.Workplane("XY").circle(15).circle(4).extrude(12).faces(">Z").workplane().circle(12).circle(4).cutBlind(-4)
    gear = cq.Workplane("XY").polygon(24, 32).circle(4).extrude(6)
    screw = cq.Workplane("XY").circle(2).extrude(10).faces(">Z").workplane().circle(3.5).extrude(2.5)

    rotor = cq.Assembly(name="rotor_assy")
    rotor.add(shaft, name="shaft")
    for i in range(30):
        rotor.add(lamination, name=f"lamination_{i + 1}", loc=cq.Location((0, 0, 25 + i * 0.5)))
    rotor.add(commutator, name="commutator", loc=cq.Location((0, 0, 72)))
    rotor.add(winding, name="winding_wire", loc=cq.Location((0, 0, 23)))
    brushes = cq.Assembly(name="brush_holder_assy")
    brushes.add(holder, name="brush_holder")
    for i, x in enumerate((-12, 12)):
        brushes.add(brush, name=f"carbon_brush_{i + 1}", loc=cq.Location((x, 0, 3)))
        brushes.add(terminal, name=f"terminal_{i + 1}", loc=cq.Location((x * 1.5, 10, 3)))
        brushes.add(lead_wire, name=f"lead_wire_{i + 1}", loc=cq.Location((x * 1.5, 14, 3.8)))
    motor = cq.Assembly(name="dc_motor")
    motor.add(housing, name="motor_housing")
    motor.add(end_cover, name="end_cover", loc=cq.Location((0, 0, 80)))
    for i, a in enumerate((0, 180)):
        motor.add(magnet, name=f"ferrite_magnet_{i + 1}", loc=cq.Location((0, 0, 20), (0, 0, 1), a))
    motor.add(rotor, name="rotor_assy", loc=cq.Location((0, 0, -10)))
    motor.add(brushes, name="brush_holder_assy", loc=cq.Location((0, 0, 74)))
    for i, z in enumerate((3.5, 81.2)):
        motor.add(bearing, name=f"ball_bearing_{i + 1}", loc=cq.Location((0, 0, z)))
    motor.add(pulley, name="pulley", loc=cq.Location((0, 0, 88.2)))
    motor.add(gear, name="drive_gear", loc=cq.Location((0, 0, -10)))
    for i, x in enumerate((-24, 24)):
        motor.add(screw, name=f"screw_m4_{i + 1}", loc=cq.Location((x, 0, 81.2)))
    return motor


def sofa():
    """Stage 72a example: a 3-seater couch: welded steel frame (sub-assembly), moulded legs, foam, springs and fabric."""
    rail = cq.Workplane("XY").box(1800, 40, 40, centered=(True, True, False))
    cross = cq.Workplane("XY").box(40, 720, 40, centered=(True, True, False))
    leg_plate = cq.Workplane("XY").box(80, 80, 4, centered=(True, True, False)).faces(">Z").workplane().hole(8)
    frame = cq.Assembly(name="sofa_frame_assy")
    for i, y in enumerate((-380, 380)):
        frame.add(rail, name=f"frame_rail_{i + 1}", loc=cq.Location((0, y, 0)))
    for i, x in enumerate((-880, -293, 293, 880)):
        frame.add(cross, name=f"cross_member_{i + 1}", loc=cq.Location((x, 0, 0)))
    for i, (x, y) in enumerate(((-860, -360), (860, -360), (-860, 360), (860, 360))):
        frame.add(leg_plate, name=f"leg_plate_{i + 1}", loc=cq.Location((x, y, -4)))
    leg = (cq.Workplane("XY").add(cq.Solid.makeCone(25, 18, 120))
           .cut(cq.Workplane("XY").add(cq.Solid.makeCone(22.5, 15.5, 117.5)))
           .faces(">Z").workplane().hole(8))       # hollow moulded leg, 2.5 mm wall, open at the floor
    foam = cq.Workplane("XY").box(580, 720, 120, centered=(True, True, False))
    cushion = cq.Workplane("XY").box(580, 150, 500, centered=(True, True, False))
    spring = cq.Workplane("XY").circle(3).extrude(700)
    fabric = cq.Workplane("XY").box(1900, 900, 2, centered=(True, True, False))
    couch = cq.Assembly(name="sofa_3_seater")
    couch.add(frame, name="sofa_frame_assy", loc=cq.Location((0, 0, 130)))
    for i, (x, y) in enumerate(((-860, -360), (860, -360), (-860, 360), (860, 360))):
        couch.add(leg, name=f"sofa_leg_{i + 1}", loc=cq.Location((x, y, 6)))
    for i, x in enumerate((-590, 0, 590)):
        couch.add(foam, name=f"seat_foam_{i + 1}", loc=cq.Location((x, 0, 170)))
        couch.add(cushion, name=f"back_cushion_{i + 1}", loc=cq.Location((x, 300, 290)))
    for i in range(12):
        couch.add(spring, name=f"zigzag_spring_{i + 1}", loc=cq.Location((-825 + i * 150, -350, 170), (1, 0, 0), -90))
    couch.add(fabric, name="fabric_cover", loc=cq.Location((0, 0, 500)))
    return couch


if __name__ == "__main__":
    demo_assembly().export(str(OUT / "demo_assembly.step"))
    print("wrote", OUT / "demo_assembly.step")
    for name, fn in (("welded_frame", welded_frame), ("dc_motor", dc_motor), ("sofa_3_seater", sofa)):
        fn().export(str(OUT / f"{name}.step"))
        print("wrote", OUT / f"{name}.step")
    insert_moulded_housing().export(str(OUT / "insert_moulded_housing.step"))
    print("wrote", OUT / "insert_moulded_housing.step")
    for name, fn in [
        ("plate_with_hole", plate_with_hole),
        ("plastic_cover", plastic_cover),
        ("sheet_metal_bracket", sheet_metal_bracket),
        ("example_bracket_revA", lambda: example_bracket(0.5)),
        ("example_bracket_revB", lambda: example_bracket(2.0)),
        ("large_plastic_tub", large_plastic_tub),
        ("large_sheet_tray", large_sheet_tray),
        ("large_sheet_channel", large_sheet_channel),
        ("pet_bottle", pet_bottle),
        ("machined_shaft", machined_shaft),
        ("machined_block", machined_block),
        ("forged_flange", forged_flange),
    ]:
        path = OUT / f"{name}.step"
        cq.exporters.export(fn(), str(path))
        print("wrote", path)
