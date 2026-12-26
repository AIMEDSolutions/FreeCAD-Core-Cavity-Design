# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 Zaki ur Rahman

"""Run every geometry step on small test parts inside FreeCAD."""
import math
import os
import shutil
import tempfile
import traceback

import FreeCAD as App
import Part

from . import features as ft, files, geometry as geo, logic

V = App.Vector
Z = V(0, 0, 1)


def near(a, b, rel=1e-3):
    if abs(a - b) > rel * max(abs(a), abs(b), 1e-9):
        raise AssertionError("expected %.4f, got %.4f" % (b, a))


def full_mold(part, holes):
    sides = geo.analyse(part, Z)
    if logic.OTHER in sides:
        raise AssertionError("unassigned faces: %s" % sides)
    cavity = [f for f, s in zip(part.Faces, sides) if s == logic.CAVITY]
    wires = geo.boundary_wires(cavity)
    if len(wires) != holes + 1:
        raise AssertionError("expected %d loops, got %d" % (holes + 1, len(wires)))
    parting = [geo.run_off(wires[0], Z, 120)]
    parting += [geo.fill(w.Edges) for w in wires[1:]]
    block = geo.workpiece(part, "Box", 20, 20, 20, 20, Z)
    res = geo.split_mold(block, part, parting, Z)
    near(res["Cavity"].Volume + res["Core"].Volume + part.Volume, block.Volume)
    if res["Loose"]:
        raise AssertionError("loose pieces in the mold")


def t_shrink():
    box = Part.makeBox(100, 50, 20)
    near(geo.scaled(box, 1.012, 1.012, 1.012, V()).BoundBox.XLength, 101.2, 1e-6)
    near(geo.scaled(box, 1.01, 1.02, 1.0, V()).Volume, 1e5 * 1.01 * 1.02, 1e-6)


def t_drafted_cup():
    cup = Part.makeCone(30, 27, 20).cut(Part.makeCone(28, 25.3, 18))
    full_mold(cup.cut(Part.makeCone(4, 6, 6, V(0, 0, 16))), 1)


def t_vertical_box():
    full_mold(Part.makeBox(60, 40, 20).cut(Part.makeBox(56, 36, 18, V(2, 2, 0))), 0)


def t_stepped_parting():
    pts = [V(0, 0, 0), V(30, 0, 8), V(60, 0, 0), V(60, 0, 25), V(0, 0, 25), V(0, 0, 0)]
    full_mold(Part.Face(Part.makePolygon(pts)).extrude(V(0, 40, 0)).Solids[0], 0)


def x_edge(plane, x):
    return [e for e in plane.Edges if abs(e.CenterOfMass.x - x) < 1e-6][0]


def on_surface(surface, curve):
    for p in curve.discretize(9):
        gap = surface.distToShape(Part.Vertex(p))[0]
        if gap > 0.02:
            raise AssertionError("curve is %.3f mm off the surface" % gap)


def t_blend():
    a, b = Part.makePlane(10, 10), Part.makePlane(10, 10, V(20, 0, 5))
    e1, e2 = x_edge(a, 10), x_edge(b, 20)
    if geo.blend([(e1, a), (e2, b)]).Area < 100:
        raise AssertionError("blend is too small")


def t_blend_more():
    e1 = Part.makeLine(V(0, 0, 0), V(0, 10, 0))
    e2 = Part.makeLine(V(20, 10, 0), V(20, 0, 0))
    g1 = Part.Arc(V(0, 0, 0), V(10, 0, 4), V(20, 0, 0)).toShape()
    g2 = Part.Arc(V(20, 10, 0), V(10, 10, 2), V(0, 10, 0)).toShape()
    for curves in ((e1, e2, g1), (e1, e2, g1, g2), (g1, e1, g2, e2)):
        surface = geo.blend([(c, None) for c in curves])
        for c in curves:
            on_surface(surface, c)
    e3 = Part.makeLine(V(0, 10, 0), V(20, 0, 0))
    if geo.blend([(e1, None), (e3, None), (g1, None)]).Area < 50:
        raise AssertionError("triangle patch is too small")


def window_box(length=60):
    box = Part.makeBox(length, 40, 20).cut(
        Part.makeBox(length - 4, 36, 18, V(2, 2, 0)))
    return box.cut(Part.makeBox(6, 10, 6, V(-2, 15, 7)))


def t_slider():
    part = window_box()
    sides = geo.analyse(part, Z)
    window = [f for f, s in zip(part.Faces, sides) if s == logic.OTHER]
    if len(window) != 4:
        raise AssertionError("found %d undercut faces, expected 4" % len(window))
    wires = geo.boundary_wires(
        [f for f, s in zip(part.Faces, sides) if s == logic.CAVITY])
    block = geo.workpiece(part, "Box", 20, 20, 20, 20, Z)
    env = geo.envelope(window, block, V(-1, 0, 0), 4)
    slider = geo.side_core(block, part, env)
    res = geo.split_mold(block, part, [geo.run_off(wires[0], Z, 120)], Z, [env])
    near(res["Cavity"].Volume + res["Core"].Volume + slider.Volume + part.Volume,
         block.Volume)


def t_link_and_export():
    """Link a FreeCAD file, change it, update, and export everything."""
    active = App.ActiveDocument.Name if App.ActiveDocument else None
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "part.FCStd")
    made = []
    try:
        src = App.newDocument("MoldTestPart")
        made.append(src.Name)
        item = src.addObject("Part::Feature", "Item")
        item.Shape = window_box(60)
        src.saveAs(path)
        App.closeDocument(made.pop())
        name = files.list_solids(path)[0][0]

        doc = App.newDocument("MoldTest")
        made.append(doc.Name)
        part = doc.addObject("Part::Feature", "Part")
        files.set_link(part, path, name)
        part.Shape = files.load(path, name)
        sep = ft.create(doc, ft.Separate, "Separation", Source=part)
        doc.recompute()
        block = ft.create(doc, ft.Workpiece, "Block", Source=sep)
        run = ft.create(doc, ft.RunOff, "Run-off", Separation=sep, Size=200)
        other = sorted(set(range(sep.FaceCount)) - set(sep.CavityFaces)
                       - set(sep.CoreFaces))
        side = ft.create(doc, ft.SideCore, "Slider", Separation=sep,
                         Workpiece=block, Direction=V(-1, 0, 0),
                         Faces=[(sep, ["Face%d" % (i + 1) for i in other])])
        halves = [ft.create(doc, ft.MoldHalf, s, Separation=sep, Workpiece=block,
                            Parting=[run], SideCores=[side], Side=s)
                  for s in ("Cavity", "Core")]
        doc.recompute()

        def check():
            for o in halves + [side]:
                if o.Proxy.error:
                    raise AssertionError(o.Label + ": " + o.Proxy.error)
            near(sum(o.Shape.Volume for o in halves + [side, part]),
                 block.Shape.Volume)
        check()

        src = App.openDocument(path, True)
        made.append(src.Name)
        src.getObject(name).Shape = window_box(80)
        src.save()
        App.closeDocument(made.pop())
        notes = files.update(doc, [(part, files.load(path, name))])
        if notes:
            raise AssertionError("; ".join(notes))
        near(sep.Shape.BoundBox.XLength, 80, 1e-5)
        check()

        volume = sum(o.Shape.Volume for o in halves + [side])
        for o in halves + [side]:
            o.OpenDistance = 50
            o.Proxy.place(o)
        for ext in (".step", ".igs", ".brep", ".stl", ".FCStd"):
            out = files.targets(halves + [side], folder, "mold", ext, True)[0]
            files.write(*out)
        near(Part.read(os.path.join(folder, "mold.step")).Volume, volume)
        job = ft.create(doc, ft.Export, "Export", Parts=halves + [side],
                        Folder=folder)
        doc.recompute()
        if len(files.run_export(job)[0]) != 3 or len(job.Files) != 3:
            raise AssertionError("expected 3 exported files")
    finally:
        for name in made:
            if name in App.listDocuments():
                App.closeDocument(name)
        if active:
            App.setActiveDocument(active)
        shutil.rmtree(folder, ignore_errors=True)


def t_uneven_shrink():
    """Different shrinkage per axis must work through the whole mold."""
    box = Part.makeBox(60, 40, 20).cut(Part.makeBox(56, 36, 18, V(2, 2, 0)))
    full_mold(geo.scaled(box, 1.012, 1.02, 1.005, V()), 0)
    cup = Part.makeCone(30, 27, 20).cut(Part.makeCone(28, 25.3, 18))
    full_mold(geo.scaled(cup, 1.012, 1.02, 1.005, V()), 0)


def t_panels():
    """Create and edit features through their panels, without showing them."""
    if not App.GuiUp:
        return
    from . import panels
    active = App.ActiveDocument.Name if App.ActiveDocument else None
    doc = App.newDocument("MoldPanelTest")
    panel = None
    try:
        part = doc.addObject("Part::Feature", "Item")
        part.Shape = Part.makeBox(100, 50, 20)
        doc.recompute()

        def field(name):
            return [f for f in panel.fields if f.name == name][0]

        panel = panels.ShrinkagePanel(doc)
        panel.pick(part.Name, "Face1")
        field("ShrinkX").set(1.0)
        panel.apply()
        obj = panel.objs[0]
        near(obj.Shape.Volume, 1e5 * 1.01 ** 3, 1e-6)
        panel.close()

        panel = panels.ShrinkagePanel(doc, [obj])
        field("ShrinkX").set(2.0)
        panel.apply()
        near(obj.Shape.Volume, 1e5 * 1.02 ** 3, 1e-6)
        field("Uniform").set(False)
        field("ShrinkY").set(1.0)
        field("ShrinkZ").set(0.0)
        panel.apply()
        near(obj.Shape.Volume, 1e5 * 1.02 * 1.01, 1e-6)
        panel.reject()
        near(obj.Shape.Volume, 1e5 * 1.01 ** 3, 1e-6)

        panel = panels.ExtrudePanel(doc)
        panel.pick(part.Name, "Edge1")
        panel.pick(part.Name, "Face1")  # its loop: three more edges
        if len(panel.picks[0].items) != 4:
            raise AssertionError("wrong picks: %s" % panel.picks[0].items)
        field("Direction").set(V(1, 0, 0))
        panel.apply()
        if not panel.objs[0].Shape.Faces:
            raise AssertionError("nothing was extruded")
        count = len(doc.Objects)
        panel.reject()
        if len(doc.Objects) != count - 1:
            raise AssertionError("Cancel left an object behind")
    finally:
        if panel is not None and not panel.closed:
            panel.close()
        App.closeDocument(doc.Name)
        if active:
            App.setActiveDocument(active)


def opened_box():
    """Box with a top opening, a side window and an inner pocket."""
    box = window_box()
    box = box.cut(Part.makeBox(15, 12, 6, V(20, 14, 16)))
    return box.cut(Part.makeBox(2, 10, 4, V(57, 15, 8)))


def t_loops():
    part = opened_box()
    sides = geo.analyse(part, Z)
    loops = geo.parting_loops(
        part, [i for i, s in enumerate(sides) if s == logic.CAVITY],
        [i for i, s in enumerate(sides) if s == logic.CORE], Z)
    kinds = [k for k, _ in loops]
    if kinds != [logic.MAIN, logic.PULL, logic.SIDE, logic.LIFTER]:
        raise AssertionError("found %s" % kinds)
    for (_, wire), length in zip(loops, (200, 54, 32, 28)):
        near(wire.Length, length, 1e-6)


def t_exact_block():
    part = window_box()
    b = geo.sized_workpiece(part, "Box", 200, 150, 60, 40, Z, 0,
                            part.BoundBox.Center).BoundBox
    for got, want in ((b.XLength, 200), (b.YLength, 150), (b.ZMax, 60),
                      (b.ZMin, -40), (b.Center.x, 30), (b.Center.y, 20)):
        near(got, want, 1e-6)
    try:
        geo.sized_workpiece(part, "Box", 50, 150, 60, 40, Z, 0, part.BoundBox.Center)
    except ValueError:
        return
    raise AssertionError("a block smaller than the part was accepted")


def t_loop_panels():
    """Separate and combined parting lines, and an exact block, in dialogs."""
    if not App.GuiUp:
        return
    from . import panels
    active = App.ActiveDocument.Name if App.ActiveDocument else None
    doc = App.newDocument("MoldLoopTest")
    panel = None
    try:
        part = doc.addObject("Part::Feature", "Item")
        part.Shape = opened_box()
        ft.create(doc, ft.Separate, "Separation", Source=part)
        doc.recompute()
        for how, count in ((panels.EACH, 4), (panels.BY_TYPE, 4), (panels.ONE, 1)):
            panel = panels.PartingLinePanel(doc)
            panel.field("Result").set(how)
            panel.apply()
            if len(panel.objs) != count:
                raise AssertionError("%s made %d lines" % (how, len(panel.objs)))
            panel.close()
            panel.finish()
            found = len(panels.all_of(doc, "PartingLine"))
            if found != count:
                raise AssertionError("%d lines left, expected %d" % (found, count))
        panel = panels.PartingLinePanel(doc, panel.objs)
        panel.pick("no such object", "")
        panel.pick(panel.sep.Name, panel.list.edges[2][0])
        panel.apply()
        if len(panel.objs[0].Shape.Wires) != 3:
            raise AssertionError("clicking an edge did not switch its loop")
        panel.close()
        panel = panels.WorkpiecePanel(doc)
        for f in panel.fields:
            if f.name == "SizeBy":
                f.set("Exact size")
            elif f.name in ("SizeX", "SizeY"):
                f.set(180)
        panel.apply()
        near(panel.objs[0].Shape.BoundBox.YLength, 180, 1e-6)
    finally:
        if panel is not None and not panel.closed:
            panel.close()
        App.closeDocument(doc.Name)
        if active:
            App.setActiveDocument(active)


def t_imported_block():
    """Workpiece from a saved file: two plates, placed by origin and offset."""
    active = App.ActiveDocument.Name if App.ActiveDocument else None
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "plates.FCStd")
    made = []
    try:
        src = App.newDocument("MoldTestBlock")
        made.append(src.Name)
        item = src.addObject("Part::Feature", "Plates")
        item.Shape = Part.makeCompound([
            Part.makeBox(120, 100, 40, V(-30, -30, 10)),
            Part.makeBox(120, 100, 30, V(-30, -30, -20))])
        src.saveAs(path)
        App.closeDocument(made.pop())
        name = files.list_solids(path)[0][0]
        doc = App.newDocument("MoldTest")
        made.append(doc.Name)
        part = doc.addObject("Part::Feature", "Part")
        part.Shape = Part.makeBox(60, 40, 20).cut(
            Part.makeBox(56, 36, 18, V(2, 2, 0)))
        sep = ft.create(doc, ft.Separate, "Separation", Source=part)
        doc.recompute()
        block = ft.create(doc, ft.Workpiece, "Block", Source=sep,
                          SizeBy="Imported file", BlockFile=path, OffsetZ=-10,
                          BlockShape=files.load_block(path, name))
        run = ft.create(doc, ft.RunOff, "Run-off", Separation=sep, Size=200)
        halves = [ft.create(doc, ft.MoldHalf, s, Separation=sep, Workpiece=block,
                            Parting=[run], Side=s) for s in ("Cavity", "Core")]
        doc.recompute()
        for o in halves:
            if o.Proxy.error:
                raise AssertionError(o.Proxy.error)
        near(block.Shape.BoundBox.ZMax, 40, 1e-6)
        near(block.Shape.Volume, 120 * 100 * 70, 1e-6)
        near(sum(o.Shape.Volume for o in halves + [part]), block.Shape.Volume)
        if geo.outside_volume(part.Shape, geo.moved(block.Shape, 0, 0, -30)) < 1:
            raise AssertionError("a part outside the block was not noticed")
    finally:
        for name in made:
            if name in App.listDocuments():
                App.closeDocument(name)
        if active:
            App.setActiveDocument(active)
        shutil.rmtree(folder, ignore_errors=True)


def rectangle(x0, y0, x1, y1, z):
    pts = [V(x0, y0, z), V(x1, y0, z), V(x1, y1, z), V(x0, y1, z), V(x0, y0, z)]
    return Part.makePolygon(pts)


def t_one_sheet():
    """Flat, almost flat and tilted parting lines give one run-off face."""
    for drop in (0.0, 0.004, 6.0):
        pts = [V(0, 0, 0), V(60, 0, drop), V(60, 0, 25), V(0, 0, 25), V(0, 0, 0)]
        part = Part.Face(Part.makePolygon(pts)).extrude(V(0, 40, 0)).Solids[0]
        sides = geo.analyse(part, Z)
        wire = geo.boundary_wires(
            [f for f, s in zip(part.Faces, sides) if s == logic.CAVITY])[0]
        if len(geo.run_off(wire, Z, 120).Faces) != 1:
            raise AssertionError("more than one face at slope %s" % drop)
        full_mold(part, 0)


def t_sketch_run_off():
    part = Part.makeBox(60, 40, 20)
    inner = rectangle(0, 0, 60, 40, 0)
    block = geo.workpiece(part, "Box", 20, 20, 20, 20, Z)
    flat = geo.fill_between(inner, rectangle(-50, -50, 110, 90, 0), Z)
    if len(flat.Faces) != 1:
        raise AssertionError("the flat fill has %d faces" % len(flat.Faces))
    sloped = geo.fill_between(inner, rectangle(-50, -50, 110, 90, -8), Z)
    for surface in (flat, sloped):
        res = geo.split_mold(block, part, [surface], Z)
        near(res["Cavity"].Volume + res["Core"].Volume + part.Volume, block.Volume)


def t_component():
    """Punch by sketch, slider by joined surface, from finished mold parts."""
    active = App.ActiveDocument.Name if App.ActiveDocument else None
    doc = App.newDocument("MoldComponentTest")
    try:
        part = doc.addObject("Part::Feature", "Part")
        part.Shape = Part.makeBox(60, 40, 20).cut(
            Part.makeBox(56, 36, 18, V(2, 2, 0)))
        sep = ft.create(doc, ft.Separate, "Separation", Source=part)
        doc.recompute()
        block = ft.create(doc, ft.Workpiece, "Block", Source=sep)
        run = ft.create(doc, ft.RunOff, "Run-off", Separation=sep, Size=200)
        cavity, core = [
            ft.create(doc, ft.MoldHalf, x, Separation=sep, Workpiece=block,
                      Parting=[run], Side=x, OpenDistance=40)
            for x in ("Cavity", "Core")]
        sketch = doc.addObject("Part::Feature", "Sketch")
        sketch.Shape = rectangle(2, 2, 58, 38, 0)
        wall = doc.addObject("Part::Feature", "Wall")
        wall.Shape = geo.join([Part.makeBox(40, 20, 15, V(-45, 10, 2))], 1e-4)
        wall.Shape = Part.makeCompound(wall.Shape.Faces)
        doc.recompute()

        def cut(sources, tool, kind):
            comp = ft.create(doc, ft.Component, kind, Separation=sep,
                             Sources=sources, Tools=[tool], Kind=kind,
                             Direction=V(-1, 0, 0), OpenDistance=40)
            rests = [ft.create(doc, ft.Rest, "Rest", Separation=sep, Component=comp,
                               Source=x, OpenDistance=40) for x in sources]
            doc.recompute()
            for o in [comp] + rests:
                if o.Proxy.error:
                    raise AssertionError("%s: %s" % (kind, o.Proxy.error))
            return comp, rests

        punch, plates = cut([core], sketch, "Punch")
        near(punch.Shape.Volume, 56 * 36 * (18 + 30))
        slider, _ = cut([cavity], wall, "Slider")
        near(slider.Shape.Volume, 25 * 20 * 15)  # the part of the wall in the block
        parts = files.mold_parts(doc)
        if len(parts) != 4 or core.Name in [p.Name for p in parts]:
            raise AssertionError("wrong list of finished parts")
        near(sum(p.Shape.Volume for p in parts) + part.Shape.Volume,
             block.Shape.Volume)
        near(files.closed_shape(plates[0]).BoundBox.ZMin, -30, 1e-5)
        near(plates[0].Shape.BoundBox.ZMin, -70, 1e-5)
    finally:
        App.closeDocument(doc.Name)
        if active:
            App.setActiveDocument(active)


def new_doc(name):
    """(document, name of the document that was active)."""
    active = App.ActiveDocument.Name if App.ActiveDocument else None
    return App.newDocument(name), active


def close_doc(doc, active):
    App.closeDocument(doc.Name)
    if active and active in App.listDocuments():
        App.setActiveDocument(active)


def check_errors(doc):
    notes = files.problems(doc)
    if notes:
        raise AssertionError("; ".join(notes))


def tray(x=60, y=40, z=20):
    return Part.makeBox(x, y, z).cut(Part.makeBox(x - 4, y - 4, z - 2, V(2, 2, 0)))


def mold_of(doc, source):
    """Separation, block, run-off and both halves on a source."""
    sep = ft.create(doc, ft.Separate, "Separation", Source=source)
    doc.recompute()
    block = ft.create(doc, ft.Workpiece, "Block", Source=sep)
    run = ft.create(doc, ft.RunOff, "Run-off", Separation=sep, Size=600)
    shut = []
    if any(k in (logic.PULL, logic.SIDE) for k, _ in ft.sep_loops(sep)):
        shut = [ft.create(doc, ft.ShutOff, "Shut-off", Separation=sep)]
    halves = [ft.create(doc, ft.MoldHalf, s, Separation=sep, Workpiece=block,
                        Parting=[run] + shut, Side=s) for s in ("Cavity", "Core")]
    doc.recompute()
    check_errors(doc)
    near(sum(h.Shape.Volume for h in halves) + sep.Shape.Volume, block.Shape.Volume)
    return sep, block, run, halves


def t_layouts():
    """Every arrangement must give a complete mold."""
    for values, count in (
            (dict(Kind="Pair"), 2), (dict(Kind="Pair", Facing="Mirrored", Axis="Y"), 2),
            (dict(Kind="Rectangular", CountX=3, CountY=2), 6),
            (dict(Kind="Circular", Number=5, Radius=90), 5),
            (dict(Kind="Circular", Number=8, Radius=100), 8),
            (dict(Kind="Circular", Number=3, Radius=120, Spread="Angle between parts",
                  Between=45, Follow=False), 3)):
        doc, active = new_doc("MoldLayoutTest")
        try:
            part = doc.addObject("Part::Feature", "Part")
            shape = tray().cut(Part.makeBox(8, 6, 30, V(10, 8, -5)))  # one-sided
            part.Shape = shape
            lay = ft.create(doc, ft.Layout, "Layout", Sources=[part], **values)
            doc.recompute()
            check_errors(doc)
            near(lay.Shape.Volume, shape.Volume * count)
            if lay.Copies != count or len(lay.Shape.Solids) != count:
                raise AssertionError("%s made %d parts" % (values, lay.Copies))
            sep = mold_of(doc, lay)[0]
            if len(ft.main_lines(sep)) != count:
                raise AssertionError("%d main lines" % len(ft.main_lines(sep)))
            first = {i % (len(lay.Shape.Faces) // count) for i in sep.CavityFaces}
            if len(first) * count != len(sep.CavityFaces):
                raise AssertionError("the copies are separated differently")
        finally:
            close_doc(doc, active)


def t_circle_turn():
    """On a circle, parts turn with it or stay straight."""
    box = Part.makeBox(40, 10, 5)
    for follow, width in ((True, 10), (False, 40)):
        spots = logic.layout_spots(logic.CIRCLE, (40, 10), number=2, radius=60,
                                   full=False, between=90, follow=follow)
        near(geo.layout([box], spots, Z).Solids[1].BoundBox.XLength, width, 1e-5)


def t_family():
    """Two different parts, at different heights, then one of them changes."""
    doc, active = new_doc("MoldFamilyTest")
    try:
        a = doc.addObject("Part::Feature", "A")
        a.Shape = tray()
        b = doc.addObject("Part::Feature", "B")
        b.Shape = tray(30, 50, 12)
        pos = ft.create(doc, ft.Position, "B placed", Source=b, Reference=a,
                        Measure="Gap between parts", MoveX=25, TurnZ=90)
        doc.recompute()
        near(pos.Shape.BoundBox.XMin, 85, 1e-5)
        near(pos.Shape.BoundBox.XLength, 50, 1e-5)
        lay = ft.create(doc, ft.Layout, "Layout", Sources=[a, pos])
        doc.recompute()
        sep = mold_of(doc, lay)[0]
        a.Shape = tray(80)
        doc.recompute()
        check_errors(doc)
        near(pos.Shape.BoundBox.XMin, 105, 1e-5)
        pos.MoveZ = 4  # now the parting lines are at two heights
        doc.recompute()
        check_errors(doc)
        near(sum(o.Shape.Volume for o in doc.Objects if ft.kind(o) == "MoldHalf")
             + sep.Shape.Volume,
             [o for o in doc.Objects if ft.kind(o) == "Workpiece"][0].Shape.Volume)
        before = set(sep.CavityFaces)
        pos.TurnX = 180  # upside down: its cavity faces are other ones
        doc.recompute()
        if set(sep.CavityFaces) == before:
            raise AssertionError("turning a part over did not separate it again")
    finally:
        close_doc(doc, active)


def t_edge_loops():
    plate = Part.makeBox(40, 30, 5)
    plate = plate.makeFillet(5, [e for e in plate.Edges
                                 if abs(e.BoundBox.ZLength - 5) < 1e-6])
    plate = plate.cut(Part.makeCylinder(4, 5, V(20, 15, 0)))
    top = [f for f in plate.Faces if f.BoundBox.ZMin > 4.9][0]
    loops = geo.face_loops(plate, top)
    if [len(n) for _, n in loops] != [8, 1]:
        raise AssertionError("loops of the face: %s" % loops)
    chain = geo.tangent_chain(plate, loops[0][1][0])
    if chain != loops[0][1]:
        raise AssertionError("the tangent chain has %d edges" % len(chain))
    box = Part.makeBox(10, 10, 10)
    if geo.tangent_chain(box, 0) != [0] or len(geo.loops_through(box, 0)) != 2:
        raise AssertionError("sharp corners were not respected")


def t_extrude():
    ring = Part.makeCircle(10)
    line = Part.makeLine(V(0, 0, 0), V(0, 20, 0))
    near(geo.extrude_edges([line], V(1, 0, 0), 15, True).BoundBox.XMin, -15, 1e-6)
    flat = geo.extrude_to_plane([ring], Z, V(0, 0, 8), Z)
    near(flat.BoundBox.ZMax, 8, 1e-5)
    both = geo.extrude_to_plane([ring], Z, V(0, 0, 8), Z, True)
    near(both.BoundBox.ZMin, -8, 1e-5)
    tilted = geo.extrude_to_plane([ring], Z, V(0, 0, 20), V(0.5, 0, 1), True)
    top = [p.z for e in tilted.Edges for p in e.discretize(200)]
    near(max(top), 25, 1e-3)  # the box of a spline is larger than the spline
    near(min(top), -25, 1e-3)
    tube = [f for f in Part.makeCylinder(30, 100, V(50, 10, -50)).Faces
            if f.findPlane() is None][0]
    near(geo.extrude_to_face([line], V(1, 0, 0), tube).BoundBox.XMax,
         50 - (900 - 100) ** 0.5, 1e-3)


def crossing():
    """Open tube standing through a plate."""
    tube = Part.makeCircle(10, V(0, 0, -10)).extrude(V(0, 0, 40))
    return Part.makePlane(60, 60, V(-30, -30, 0)), tube


def t_split_trim():
    plate, tube = crossing()
    hole = math.pi * 100
    halves = geo.split_surface(plate, tube)
    outer = geo.outer_side(halves)
    near(Part.makeCompound(halves[outer]).Area, 3600 - hole, 1e-4)
    near(Part.makeCompound(halves[-outer]).Area, hole, 1e-4)
    doc, active = new_doc("MoldTrimTest")
    try:
        a = doc.addObject("Part::Feature", "Plate")
        b = doc.addObject("Part::Feature", "Tube")
        a.Shape, b.Shape = plate, Part.makeCompound([tube])
        areas = set()
        for first in ("Front", "Back"):
            for second in ("Front", "Back"):
                trim = ft.create(doc, ft.Trim, "Trim", First=a, Second=b,
                                 KeepFirst=first, KeepSecond=second)
                doc.recompute()
                check_errors(doc)
                if len(trim.Shape.Shells) != 1:
                    raise AssertionError("the trimmed pieces are not joined")
                areas.add(round(trim.Shape.Area))
        want = {round(p + t) for p in (3600 - hole, hole)
                for t in (20 * math.pi * 10, 20 * math.pi * 30)}
        if areas != want:
            raise AssertionError("areas %s, expected %s" % (areas, want))
    finally:
        close_doc(doc, active)


def t_custom_line():
    """A custom line that goes round the top edge of a box."""
    doc, active = new_doc("MoldCustomTest")
    try:
        part = doc.addObject("Part::Feature", "Part")
        part.Shape = Part.makeBox(60, 40, 20)
        sep = ft.create(doc, ft.Separate, "Separation", Source=part)
        doc.recompute()
        names = ["Edge%d" % (i + 1) for i, e in enumerate(sep.Shape.Edges)
                 if e.BoundBox.ZMin > 19]
        line = ft.create(doc, ft.PartingLine, "Line", Separation=sep, Custom=True,
                         Edges=[(sep, names)])
        run = ft.create(doc, ft.RunOff, "Run-off", Separation=sep, Inner=line)
        doc.recompute()
        check_errors(doc)
        near(line.Shape.Length, 200, 1e-6)
        near(run.Shape.BoundBox.ZMin, 20, 1e-5)
    finally:
        close_doc(doc, active)


def t_exported_work():
    """Work built on an exported part survives Update Exported Parts."""
    doc, active = new_doc("MoldWorkTest")
    folder = tempfile.mkdtemp()
    work = None
    try:
        part = doc.addObject("Part::Feature", "Part")
        part.Shape = tray()
        halves = mold_of(doc, part)[3]
        job = ft.create(doc, ft.Export, "Export", Parts=halves, Folder=folder,
                        Format="FreeCAD (.FCStd)")
        doc.recompute()
        files.run_export(job)
        path = [p for p in job.Files if "Cavity" in p][0]
        work = App.openDocument(path, True)
        body = [o for o in work.Objects if o.TypeId == "PartDesign::Body"][0]
        top = max(range(len(body.Shape.Faces)),
                  key=lambda i: body.Shape.Faces[i].CenterOfMass.z)
        hole = work.addObject("PartDesign::SubtractiveCylinder", "Hole")
        body.addObject(hole)
        hole.Radius, hole.Height = 3, 200
        hole.AttachmentSupport = [(body.BaseFeature, "Face%d" % (top + 1))] \
            if hasattr(hole, "AttachmentSupport") else None
        hole.MapMode = "FlatFace"
        hole.AttachmentOffset = App.Placement(V(5, 5, -100), App.Rotation())
        work.recompute()
        if not hole.isValid() or body.Shape.Volume >= halves[0].Shape.Volume - 1:
            raise AssertionError("the test hole was not made")
        work.save()
        App.closeDocument(work.Name)
        work = None
        part.Shape = tray(90)
        doc.recompute()
        check_errors(doc)
        names, notes, repair = files.run_export(job)
        if len(names) != 2 or notes or repair:
            raise AssertionError("%s %s" % (notes, repair))
        work = App.openDocument(path, True)
        body = [o for o in work.Objects if o.TypeId == "PartDesign::Body"][0]
        if work.getObject("Hole") is None or not work.getObject("Hole").isValid():
            raise AssertionError("the hole was lost")
        near(body.Shape.BoundBox.XLength, 150, 1e-5)
        if body.Shape.Volume >= halves[0].Shape.Volume - 1:
            raise AssertionError("the hole no longer cuts")
    finally:
        if work is not None:
            App.closeDocument(work.Name)
        close_doc(doc, active)
        shutil.rmtree(folder, ignore_errors=True)


def t_dependents():
    """Deleting a feature takes along what is built from it, and no more."""
    if not App.GuiUp:
        return
    from . import panels
    doc, active = new_doc("MoldDeleteTest")
    try:
        part = doc.addObject("Part::Feature", "Part")
        part.Shape = opened_box()
        sep = ft.create(doc, ft.Separate, "Separation", Source=part)
        doc.recompute()
        main = ft.create(doc, ft.PartingLine, "Main", Separation=sep, Group="Main")
        pull = ft.create(doc, ft.PartingLine, "Pull", Separation=sep, Group="Pull")
        run = ft.create(doc, ft.RunOff, "Run-off", Separation=sep, Inner=main)
        shut = ft.create(doc, ft.ShutOff, "Shut", Separation=sep, Group="Pull")
        off = ft.create(doc, ft.Offset, "Offset", Source=shut, Distance=1)
        doc.recompute()

        def names(obj):
            return {o.Label for o in panels.dependents([obj])}
        for obj, want in ((main, {"Run-off"}), (pull, {"Shut", "Offset"}),
                          (off, set()), (run, set()),
                          (sep, {"Main", "Pull", "Run-off", "Shut", "Offset"})):
            if names(obj) != want:
                raise AssertionError("%s takes along %s" % (obj.Label, names(obj)))
    finally:
        close_doc(doc, active)


def bossed():
    """Tray with a round window, which needs a punch in every cavity."""
    shell = tray().fuse(Part.makeCylinder(1, 4.5, V(15, 18.5, 14)))
    return shell.cut(Part.makeCylinder(5, 30, V(15, 12, 0))).removeSplitter()


def t_pattern():
    """One punch surface, copied to all cavities, cuts a punch in each."""
    for values in (dict(Kind="Rectangular", CountX=5, CountY=2),
                   dict(Kind="Circular", Number=5, Radius=100),
                   dict(Kind="Pair"), dict(Kind="Pair", Facing="Mirrored")):
        doc, active = new_doc("MoldPatternTest")
        try:
            part = doc.addObject("Part::Feature", "Part")
            part.Shape = bossed()
            lay = ft.create(doc, ft.Layout, "Layout", Sources=[part], **values)
            doc.recompute()
            sep, block, run, (cavity, core) = mold_of(doc, lay)
            last = lay.Copies - 1
            moves = lay.Proxy.matrices(lay)
            for k, m in enumerate(moves):  # the copies lie where the parts lie
                own = geo.relocated(part.Shape, m)
                near(own.common(lay.Shape.Solids[k]).Volume, part.Shape.Volume)
            for home in (0, last):
                tool = doc.addObject("Part::Feature", "Tool")
                wall = Part.makeCircle(8, V(15, 12, -60)).extrude(V(0, 0, 78))
                top = Part.Face(Part.Wire(Part.makeCircle(8, V(15, 12, 18))))
                tool.Shape = geo.relocated(Part.makeCompound([wall, top]), moves[home])
                ring = doc.addObject("Part::Feature", "Ring")
                ring.Shape = geo.relocated(Part.Wire(Part.makeCircle(4, V(15, 12, 0))),
                                           moves[home])
                for source, kinds in ((tool, ("Smaller piece", "Picked faces")),
                                      (ring, ("Smaller piece",))):
                    pat = ft.create(doc, ft.Pattern, "Copies", Sources=[source],
                                    Layout=lay)
                    doc.recompute()
                    for take in kinds:
                        faces = []
                        if take == "Picked faces":
                            at = moves[home].multVec(V(15, 18.5, 14))
                            i = [i for i, f in enumerate(geo.closed(core.Shape).Faces)
                                 if f.distToShape(Part.Vertex(at))[0] < 1e-6][0]
                            faces = [(core, "Face%d" % (i + 1))]
                        comp = ft.create(doc, ft.Component, "Punch", Separation=sep,
                                         Sources=[core], Tools=[pat], Take=take,
                                         Faces=faces)
                        doc.recompute()
                        check_errors(doc)
                        if len(comp.Shape.Solids) != lay.Copies:
                            raise AssertionError("%s, %s: %d punches for %d cavities" % (
                                values, take, len(comp.Shape.Solids), lay.Copies))
                        doc.removeObject(comp.Name)
                    doc.removeObject(pat.Name)
            if lay.Kind == "Circular":  # more cavities: the copies follow
                tool.Shape = Part.makeCompound([wall, top])
                pat = ft.create(doc, ft.Pattern, "Copies", Sources=[tool], Layout=lay)
                comp = ft.create(doc, ft.Component, "Punch", Separation=sep,
                                 Sources=[core], Tools=[pat])
                lay.Number, lay.Radius = 6, 130
                doc.recompute()
                check_errors(doc)
                if len(comp.Shape.Solids) != 6:
                    raise AssertionError("the punches did not follow the layout")
        finally:
            close_doc(doc, active)


def t_export_one():
    """A component with a punch in every cavity is exported as one punch."""
    for values, want in ((dict(Kind="Rectangular", CountX=4, CountY=2), 1),
                         (dict(Kind="Circular", Number=6, Radius=110), 1),
                         (dict(Kind="Pair", Facing="Mirrored"), 1),  # round punch
                         (dict(Kind="Pair", Facing="Mirrored"), 2)):  # one-handed
        doc, active = new_doc("MoldExportOneTest")
        folder = tempfile.mkdtemp()
        try:
            part = doc.addObject("Part::Feature", "Part")
            part.Shape = bossed()
            lay = ft.create(doc, ft.Layout, "Layout", Sources=[part], **values)
            doc.recompute()
            sep, block, run, (cavity, core) = mold_of(doc, lay)
            tool = doc.addObject("Part::Feature", "Tool")
            wall = Part.makeCircle(8, V(15, 12, -60)).extrude(V(0, 0, 78))
            top = Part.Face(Part.Wire(Part.makeCircle(8, V(15, 12, 18))))
            shape = Part.makeCompound([wall, top])
            if want == 2:  # a punch with a corner on one side only
                w = Part.makeLine(V(7, 4, -60), V(25, 4, -60))
                w = Part.Wire([w, Part.makeLine(V(25, 4, -60), V(15, 20, -60)),
                               Part.makeLine(V(15, 20, -60), V(7, 4, -60))])
                shape = Part.makeCompound(
                    w.extrude(V(0, 0, 78)).Faces + [Part.Face(
                        geo.moved(w, 0, 0, 78))])
            tool.Shape = shape
            pat = ft.create(doc, ft.Pattern, "Copies", Sources=[tool], Layout=lay)
            comp = ft.create(doc, ft.Component, "Punch", Separation=sep,
                             Sources=[core], Tools=[pat])
            doc.recompute()
            check_errors(doc)
            for repeated, count in (("One of each kind", want),
                                    ("All copies", lay.Copies)):
                job = ft.create(doc, ft.Export, "Export", Parts=[comp],
                                Folder=folder, Format="BREP (.brep)",
                                Repeated=repeated)
                doc.recompute()
                files.run_export(job)
                got = Part.read(job.Files[0])
                if len(got.Solids) != count:
                    raise AssertionError("%s, %s: %d punches in the file"
                                         % (values, repeated, len(got.Solids)))
                if count == 1:  # the punch of the first cavity
                    first = lay.Shape.Solids[0]
                    if got.distToShape(first)[0] > 1e-6:
                        raise AssertionError("not the punch of cavity 1")
                doc.removeObject(job.Name)
        finally:
            close_doc(doc, active)
            shutil.rmtree(folder, ignore_errors=True)


def t_colors():
    if not App.GuiUp:
        return
    colors = list(ft.SURFACE_COLORS.values()) + list(ft.COLORS.values())
    for i, a in enumerate(colors):
        for b in colors[:i]:
            if sum(abs(x - y) for x, y in zip(a, b)) < 0.25:
                raise AssertionError("%s and %s look alike" % (a, b))
    doc, active = new_doc("MoldColorTest")
    try:
        part = doc.addObject("Part::Feature", "Part")
        part.Shape = tray()
        run = mold_of(doc, part)[2]
        for x, y in zip(run.ViewObject.ShapeColor, ft.SURFACE_COLORS["RunOff"]):
            near(x, y, 0.01)
    finally:
        close_doc(doc, active)


def t_revolved_shutoff():
    """A hole in a cone wall is closed on the cone, not by a bulging patch."""
    outer = Part.makeCone(60, 30, 40)
    shell = outer.cut(Part.makeCone(57, 27, 40, V(0, 0, 3)))
    for k in range(4):
        hole = Part.makeCylinder(6, 80, V(0, 0, 20), V(1, 0, 0))
        hole.rotate(V(), V(0, 0, 1), 90 * k + 45)  # away from the seam
        shell = shell.cut(hole)
    faces = shell.Faces
    cone = [f for f in faces if f.Surface.__class__.__name__ == "Cone"
            and abs(f.Surface.Radius - 60) < 1e-6][0]
    holes = [w for w in cone.Wires if not w.isSame(cone.OuterWire)]
    if len(holes) != 4:
        raise AssertionError("%d holes in the cone" % len(holes))
    full = [f for f in outer.Faces if f.Surface.__class__.__name__ == "Cone"][0]
    each = (full.Area - cone.Area) / 4  # the cone area that one hole takes away
    edges = geo.EdgeMap(faces)
    for wire in holes:
        cap = geo.shut_off(wire, faces, edges)
        if any(f.Surface.__class__.__name__ == "BSplineSurface" for f in cap.Faces):
            raise AssertionError("the hole was closed by a free patch")
        for face in cap.Faces:
            for p, _ in geo.samples(face):
                if full.distToShape(Part.Vertex(p))[0] > 1e-5:
                    raise AssertionError("the shut-off is off the cone wall")
        near(cap.Area, each)


TESTS = (("Shrinkage", t_shrink), ("Drafted cup with hole", t_drafted_cup),
         ("Box with vertical walls", t_vertical_box),
         ("Non-flat parting line", t_stepped_parting),
         ("Blend with 2 curves", t_blend),
         ("Blend with 3 and 4 curves", t_blend_more),
         ("Slider", t_slider),
         ("FreeCAD link, update and export", t_link_and_export),
         ("Different shrinkage in X, Y, Z", t_uneven_shrink),
         ("Dialogs: create, edit, cancel", t_panels),
         ("Several parting lines", t_loops),
         ("Workpiece with exact size", t_exact_block),
         ("Dialogs: parting lines and size", t_loop_panels),
         ("Workpiece from a file", t_imported_block),
         ("Run-off as one sheet", t_one_sheet),
         ("Run-off to a sketch", t_sketch_run_off),
         ("Split component: punch and slider", t_component),
         ("Multi-cavity layouts", t_layouts),
         ("Turning on a circle", t_circle_turn),
         ("Two different parts in one mold", t_family),
         ("Tangent edges and loops", t_edge_loops),
         ("Extrude: symmetric, to plane, to face", t_extrude),
         ("Split and trim surfaces", t_split_trim),
         ("Custom parting line", t_custom_line),
         ("Update exported part, keep later work", t_exported_work),
         ("Deleting with dependents", t_dependents),
         ("Copy to all cavities, punches", t_pattern),
         ("Surface colours", t_colors),
         ("Export one punch of each kind", t_export_one),
         ("Shut-off on a wall of revolution", t_revolved_shutoff))


def run():
    lines = ["Core Cavity Design 0.9.0, FreeCAD " + ".".join(App.Version()[:3])]
    for name, test in TESTS:
        try:
            test()
            lines.append("OK    " + name)
        except Exception as exc:
            lines.append("FAIL  %s: %s" % (name, exc))
            App.Console.PrintError(traceback.format_exc() + "\n")
    return "\n".join(lines)
