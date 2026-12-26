# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 Zaki ur Rahman

"""Parametric document objects. Each one rebuilds when its input changes."""
import json
import os

import FreeCAD as App
import Part

from . import ICONS, geometry as geo, logic

COLORS = {logic.CAVITY: (0.20, 0.45, 0.90), logic.CORE: (0.90, 0.50, 0.10),
          logic.OTHER: (0.85, 0.10, 0.45)}


# Colour of each kind of surface. A later version can read these from Preferences.
SURFACE_COLORS = {
    "RunOff": (0.95, 0.80, 0.10),        # yellow
    "ShutOff": (0.80, 0.10, 0.10),       # red
    "Extrude": (0.10, 0.75, 0.80),       # cyan
    "Fill": (0.50, 0.85, 0.20),          # light green
    "Blend": (0.55, 0.30, 0.80),         # purple
    "Join": (0.05, 0.45, 0.25),          # dark green
    "Trim": (0.60, 0.35, 0.15),          # brown
    "SplitSurface": (0.15, 0.20, 0.50),  # navy
    "Offset": (0.95, 0.65, 0.75),        # light pink
    "Extract": (0.65, 0.65, 0.40),       # olive
    "Pattern": (0.60, 0.75, 1.00)}       # light blue


def color_surface(obj):
    color = SURFACE_COLORS.get(kind(obj))
    if color is not None and App.GuiUp and obj.ViewObject is not None:
        obj.ViewObject.ShapeColor = color


def color_old_surface(document, name):
    """Surfaces from older versions are still in FreeCAD's default colour."""
    if document not in App.listDocuments():
        return
    obj = App.getDocument(document).getObject(name)
    if obj is None or obj.ViewObject is None:
        return
    view = App.ParamGet("User parameter:BaseApp/Preferences/View")
    value = view.GetUnsigned("DefaultShapeColor", 0)
    plain = [tuple((value >> s & 255) / 255 for s in (24, 16, 8))] if value else []
    plain += [(0.8, 0.8, 0.8), (0.447, 0.475, 0.502)]  # FreeCAD 0.x and 1.x
    now = obj.ViewObject.ShapeColor[:3]
    if any(max(abs(a - b) for a, b in zip(now, p)) < 0.01 for p in plain):
        color_surface(obj)


class Feature:
    Type = ""
    error = ""
    props = ()

    def __init__(self, obj):
        self.ensure(obj)
        obj.Proxy = self

    def ensure(self, obj):
        """Add properties that are missing, also in files from older versions."""
        for kind, name, doc, default in self.props:
            if name not in obj.PropertiesList:
                obj.addProperty(kind, name, "Mold", doc)
                if default is not None:
                    setattr(obj, name, default)
            elif kind == ENUM and list(
                    obj.getEnumerationsOfProperty(name)) != default:
                value = getattr(obj, name)  # an older version had fewer choices
                setattr(obj, name, default)
                setattr(obj, name, value)

    def onDocumentRestored(self, obj):
        self.ensure(obj)
        if App.GuiUp and self.Type in SURFACE_COLORS:
            from PySide import QtCore  # the view is restored after the object
            QtCore.QTimer.singleShot(
                0, lambda d=obj.Document.Name, n=obj.Name: color_old_surface(d, n))

    def execute(self, obj):
        self.error = ""
        try:
            self.build(obj)
        except Exception as exc:
            self.error = str(exc) or exc.__class__.__name__
            raise

    def dumps(self):
        return None

    def loads(self, state):
        return None

    __getstate__ = dumps

    def __setstate__(self, state):
        return None


class ViewFeature:
    """Tree icon, double-click, and deleting together with what depends on it."""
    icon = "Workbench"

    def __init__(self, vobj):
        vobj.Proxy = self

    def attach(self, vobj):
        self.Object = vobj.Object

    def getIcon(self):
        obj = getattr(self, "Object", None)
        name = obj.Proxy.Type if obj is not None and obj.Proxy else "Workbench"
        return os.path.join(ICONS, name + ".svg")

    def updateData(self, obj, prop):
        if getattr(obj.Proxy, "Type", "") == "Separate" and prop in (
                "Shape", "CavityFaces", "CoreFaces"):
            paint(obj)

    def onDelete(self, vobj, subs):
        from . import panels
        return panels.delete_with_dependents(vobj.Object)

    def canDelete(self, *_):
        return True  # onDelete asks about everything that depends on it

    def doubleClicked(self, vobj):
        from . import commands
        commands.edit(vobj.Object)
        return True

    def dumps(self):
        return None

    def loads(self, state):
        return None

    __getstate__ = dumps

    def __setstate__(self, state):
        return None


def paint(obj):
    if not hasattr(obj, "CavityFaces") or not hasattr(obj, "CoreFaces"):
        return
    count = len(obj.Shape.Faces)
    if not count or not obj.ViewObject:
        return
    cavity, core = set(obj.CavityFaces), set(obj.CoreFaces)
    obj.ViewObject.DiffuseColor = [
        COLORS[logic.CAVITY if i in cavity else logic.CORE if i in core
               else logic.OTHER] for i in range(count)]


L, F, VEC = "App::PropertyLength", "App::PropertyFloat", "App::PropertyVector"
LINK, LINKS = "App::PropertyLink", "App::PropertyLinkList"
SUBS, ENUM = "App::PropertyLinkSubList", "App::PropertyEnumeration"
INTS, STRS = "App::PropertyIntegerList", "App::PropertyStringList"
UP = App.Vector(0, 0, 1)


def is_mold_part(obj):
    """Parts that Open Mold moves; their true position is the closed one."""
    return kind(obj) in ("MoldHalf", "SideCore", "Component", "Rest")


def plane_of(link):
    """(point, normal, curved face) of a picked plane, datum plane or face."""
    obj, names = link
    name = names if isinstance(names, str) else (names[0] if names else "")
    if is_plane(obj):
        place = obj.getGlobalPlacement()
        return place.Base, place.Rotation.multVec(UP), None
    shape = geo.closed(obj.Shape) if is_mold_part(obj) else obj.Shape
    face = shape.getElement(name) if name else shape.Faces[0]
    plane = face.findPlane()
    if plane is None:
        return None, None, face
    return plane.Position, plane.Axis, None


def is_plane(obj):
    """Origin planes and datum planes, which are endless."""
    return obj.isDerivedFrom("App::Plane") or obj.isDerivedFrom("PartDesign::Plane")


def picked(links, kind):
    """[(sub-shape, owner shape)] from a LinkSubList."""
    out = []
    for obj, names in links:
        shape = geo.closed(obj.Shape) if is_mold_part(obj) else obj.Shape
        for name in ([names] if isinstance(names, str) else names):
            if name.startswith(kind):
                out.append((shape.getElement(name), shape))
    if not out:
        raise ValueError("Select at least one %s." % kind.lower())
    return out


class Shrinkage(Feature):
    Type = "Shrinkage"
    props = ((LINK, "Source", "Imported part", None),
             ("App::PropertyBool", "Uniform", "Use ShrinkX for all axes", True),
             (F, "ShrinkX", "Shrinkage in X, percent", 0.0),
             (F, "ShrinkY", "Shrinkage in Y, percent", 0.0),
             (F, "ShrinkZ", "Shrinkage in Z, percent", 0.0),
             (ENUM, "Formula", "How percent becomes a scale",
              ["1 + S", "1 / (1 - S)"]),
             (VEC, "Center", "Fixed point of the scaling", None))

    def ensure(self, obj):
        old = "ShrinkX" in obj.PropertiesList and "Uniform" not in obj.PropertiesList
        Feature.ensure(self, obj)
        if old:
            obj.Uniform = obj.ShrinkX == obj.ShrinkY == obj.ShrinkZ
        # Change these in the dialog, so that the mold is rebuilt only once.
        for name in ("Uniform", "ShrinkX", "ShrinkY", "ShrinkZ", "Formula"):
            obj.setEditorMode(name, 1)

    def build(self, obj):
        each = ([obj.ShrinkX] * 3 if obj.Uniform
                else [obj.ShrinkX, obj.ShrinkY, obj.ShrinkZ])
        f = [logic.scale_factor(s, obj.Formula) for s in each]
        obj.Shape = geo.scaled(geo.bake(obj.Source.Shape), f[0], f[1], f[2],
                               obj.Center)


class Position(Feature):
    """Turns a part and places it, also beside another part of the mold."""
    Type = "Position"
    props = ((LINK, "Source", "Part to place", None),
             (LINK, "Reference", "Part from which the distance is measured", None),
             (ENUM, "Measure", "How the distance is measured",
              ["Centre to centre", "Gap between parts"]),
             (ENUM, "Level", "Height beside the other part",
              ["Align bottoms", "Align tops", "Align centres", "Keep"]),
             ("App::PropertyDistance", "MoveX", "Distance in X", None),
             ("App::PropertyDistance", "MoveY", "Distance in Y", None),
             ("App::PropertyDistance", "MoveZ", "Extra distance in Z", None),
             (F, "TurnX", "Turn about X, degrees", 0.0),
             (F, "TurnY", "Turn about Y, degrees", 0.0),
             (F, "TurnZ", "Turn about Z, degrees", 0.0))

    def build(self, obj):
        ref = obj.Reference.Shape if obj.Reference is not None else None
        obj.Shape = geo.positioned(
            obj.Source.Shape, (obj.TurnX, obj.TurnY, obj.TurnZ),
            (obj.MoveX.Value, obj.MoveY.Value, obj.MoveZ.Value), ref,
            obj.Measure, obj.Level)


class Layout(Feature):
    """All cavities of the mold: copies of one part, or different parts."""
    Type = "Layout"
    props = ((LINKS, "Sources", "Parts in the mold", None),
             (ENUM, "Kind", "Arrangement of the copies",
              [logic.ONCE, logic.PAIR, logic.GRID, logic.CIRCLE]),
             (VEC, "Direction", "Pull direction", UP),
             (ENUM, "Spacing", "How the distance is measured",
              ["Gap between parts", "Centre to centre"]),
             ("App::PropertyInteger", "CountX", "Parts in X", 2),
             ("App::PropertyInteger", "CountY", "Parts in Y", 2),
             (L, "StepX", "Distance in X", 30.0),
             (L, "StepY", "Distance in Y", 30.0),
             (ENUM, "Axis", "Second part of a pair is beside it in", ["X", "Y"]),
             (ENUM, "Facing", "The opposite parts",
              [logic.TURN, logic.SAME, logic.MIRROR]),
             (F, "Angle", "Turn of the opposite part, degrees", 180.0),
             ("App::PropertyInteger", "Number", "Parts on the circle", 4),
             (L, "Radius", "Radius to the part centres", 100.0),
             (ENUM, "Spread", "Places on the circle",
              ["Full circle", "Angle between parts"]),
             (F, "Between", "Angle between parts, degrees", 45.0),
             (F, "Start", "Angle of the first part, degrees", 0.0),
             ("App::PropertyBool", "Follow", "Parts turn with the circle", True),
             ("App::PropertyInteger", "Copies", "Number of copies made", 1))

    def spots(self, obj):
        shapes = [o.Shape for o in obj.Sources]
        return logic.layout_spots(
            obj.Kind, geo.group_size(shapes, obj.Direction),
            (max(obj.CountX, 1), max(obj.CountY, 1)),
            (obj.StepX.Value, obj.StepY.Value),
            obj.Spacing == "Gap between parts", obj.Facing,
            obj.Angle if obj.Kind == logic.PAIR else 180.0, obj.Axis,
            max(obj.Number, 1), obj.Radius.Value, obj.Spread == "Full circle",
            obj.Between, obj.Start, obj.Follow)

    def matrices(self, obj):
        """The movement from the first cavity to each cavity."""
        return geo.layout_matrices([o.Shape for o in obj.Sources], self.spots(obj),
                                   obj.Direction)

    def build(self, obj):
        shapes = [o.Shape for o in obj.Sources]
        if not shapes:
            raise ValueError("Pick at least one part.")
        spots = self.spots(obj)
        obj.Copies = len(spots)
        obj.Shape = geo.layout(shapes, spots, obj.Direction)


class SplitPart(Feature):
    Type = "SplitPart"
    props = ((LINK, "Source", "Part whose faces are split", None),
             (ENUM, "Method", "Where to split",
              ["Plane", "Silhouette", "Tool object"]),
             (VEC, "Direction", "Pull direction", UP),
             ("App::PropertyDistance", "Height",
              "Plane height along the pull direction", None),
             (LINK, "Tool", "Surface used as the cutter", None))

    def build(self, obj):
        shape = obj.Source.Shape
        if obj.Method == "Plane":
            tools = [geo.plane_at(shape, obj.Direction, obj.Height.Value)]
        elif obj.Method == "Silhouette":
            tools = geo.silhouette(shape, obj.Direction)
        elif obj.Tool is None:
            raise ValueError("Select the part first, then the cutting surface.")
        else:
            tools = obj.Tool.Shape.Faces
        obj.Shape = geo.split_faces(shape, tools)


class Separate(Feature):
    Type = "Separate"
    props = ((LINK, "Source", "Part with shrinkage", None),
             (VEC, "Direction", "Pull direction, towards the cavity", UP),
             (F, "DraftTolerance", "Below this angle a face is vertical", 0.1),
             (ENUM, "VerticalTo", "Side for vertical faces that touch both",
              ["Cavity", "Core"]),
             ("App::PropertyBool", "CheckUndercuts",
              "Mark faces the part itself blocks", True),
             (INTS, "CavityFaces", "Cavity face numbers, from 0", None),
             (INTS, "CoreFaces", "Core face numbers, from 0", None),
             ("App::PropertyInteger", "FaceCount", "Faces when analysed", 0),
             (STRS, "FaceTypes", "Surface types when analysed", None),
             (STRS, "ManualFaces", "Faces assigned by hand", None),
             ("App::PropertyFloatList", "FaceDots",
              "Directions of the faces when analysed", None),
             ("App::PropertyInteger", "LostManual",
              "Hand-assigned faces not found after the last change", 0))

    def build(self, obj):
        shape = geo.bake(obj.Source.Shape)
        # A new shrinkage value keeps the faces, so their sides stay as they are.
        types = [f.Surface.__class__.__name__ for f in shape.Faces]
        changed = bool(obj.FaceTypes) and logic.types_changed(obj.FaceTypes, types)
        if not changed and obj.FaceDots:  # a part that was turned over
            changed = logic.turned(obj.FaceDots, self.dots(obj))
        if obj.FaceCount != len(types) or changed:
            self.analyse(obj)
            self.restore_manual(obj)
        obj.FaceTypes = types
        obj.Shape = shape

    def dots(self, obj):
        d = geo.unit(obj.Direction)
        return [geo.samples(f, 3)[0][1].dot(d) for f in obj.Source.Shape.Faces]

    def remember_manual(self, obj):
        """Store the faces whose side differs from the automatic result."""
        shape = obj.Shape
        if obj.FaceCount != len(shape.Faces):
            return
        auto = geo.analyse(shape, obj.Direction, obj.DraftTolerance,
                           obj.VerticalTo, obj.CheckUndercuts)
        cavity, core = set(obj.CavityFaces), set(obj.CoreFaces)
        out = []
        for i, face in enumerate(shape.Faces):
            side = (logic.CAVITY if i in cavity else logic.CORE if i in core
                    else logic.OTHER)
            if side != auto[i]:
                out.append(json.dumps([side, geo.signature(face)]))
        obj.ManualFaces = out

    def restore_manual(self, obj):
        obj.LostManual = 0
        if not obj.ManualFaces:
            return
        shape = obj.Source.Shape
        now = [geo.signature(f) for f in shape.Faces]
        cavity, core, lost = set(obj.CavityFaces), set(obj.CoreFaces), 0
        for text in obj.ManualFaces:
            side, sig = json.loads(text)
            i = logic.best_match(sig, now, shape.BoundBox.DiagonalLength)
            if i is None:
                lost += 1
                continue
            for k in same_faces(obj, i):
                cavity.discard(k)
                core.discard(k)
                if side == logic.CAVITY:
                    cavity.add(k)
                elif side == logic.CORE:
                    core.add(k)
        obj.CavityFaces, obj.CoreFaces = sorted(cavity), sorted(core)
        obj.LostManual = lost

    def analyse(self, obj):
        shape = obj.Source.Shape
        sides = geo.analyse(shape, obj.Direction, obj.DraftTolerance,
                            obj.VerticalTo, obj.CheckUndercuts)
        obj.CavityFaces = [i for i, s in enumerate(sides) if s == logic.CAVITY]
        obj.CoreFaces = [i for i, s in enumerate(sides) if s == logic.CORE]
        obj.FaceCount = len(sides)
        obj.FaceDots = self.dots(obj)


def same_faces(sep, i):
    """A face number and the same face on every copy of a cavity layout."""
    if kind(sep.Source) != "Layout" or sep.Source.Copies < 2:
        return [i]
    each = len(sep.Source.Shape.Faces) // sep.Source.Copies
    return [i % each + k * each for k in range(sep.Source.Copies)]


def side_faces(sep, side):
    faces = sep.Shape.Faces
    cavity, core = set(sep.CavityFaces), set(sep.CoreFaces)
    if side == logic.CAVITY:
        ids = cavity
    elif side == logic.CORE:
        ids = core
    else:
        ids = set(range(len(faces))) - cavity - core
    return [faces[i] for i in sorted(ids)]


class SideSurface(Feature):
    Type = "SideSurface"
    props = ((LINK, "Separation", "Core and cavity separation", None),
             (ENUM, "Side", "Which faces", ["Cavity", "Core", "Other"]))

    def build(self, obj):
        faces = side_faces(obj.Separation, obj.Side)
        obj.Shape = Part.makeCompound(faces) if faces else Part.Shape()


class Extract(Feature):
    Type = "Extract"
    props = ((SUBS, "Faces", "Copied faces", None),)

    def build(self, obj):
        obj.Shape = Part.makeCompound([f for f, _ in picked(obj.Faces, "Face")])


class Offset(Feature):
    Type = "Offset"
    props = ((LINK, "Source", "Surface", None),
             ("App::PropertyDistance", "Distance", "Offset distance", None))

    def build(self, obj):
        src = geo.join([obj.Source.Shape], 1e-4)
        obj.Shape = src.makeOffsetShape(obj.Distance.Value, 1e-3)


KEEP = ["Both", "Front", "Back"]
SIGN = {"Front": 1, "Back": -1}


class SplitSurface(Feature):
    Type = "SplitSurface"
    props = ((LINK, "Source", "Surface to split", None),
             (LINK, "Tool", "Cutting surface", None),
             (ENUM, "Keep", "Side of the cutting surface that stays", KEEP))

    def build(self, obj):
        src = obj.Source.Shape
        if obj.Keep == "Both":  # made with an older version
            faces = geo.cut_faces(src.Faces, obj.Tool.Shape.Faces)
            if len(faces) <= len(src.Faces):
                raise ValueError("The second surface does not cross the first one.")
            obj.Shape = Part.makeCompound(faces)
            return
        halves = geo.split_surface(src, obj.Tool.Shape)
        obj.Shape = geo.join([Part.makeCompound(halves[SIGN[obj.Keep]])], 1e-4)


class Trim(Feature):
    """Two surfaces cut each other; one side of each stays, joined into one."""
    Type = "Trim"
    props = ((LINK, "First", "First surface", None),
             (LINK, "Second", "Second surface", None),
             (ENUM, "KeepFirst", "Side of the first surface that stays", KEEP[1:]),
             (ENUM, "KeepSecond", "Side of the second surface that stays",
              KEEP[1:]))

    def build(self, obj):
        a, b = geo.trim_parts(obj.First.Shape, obj.Second.Shape)
        obj.Shape = geo.join([Part.makeCompound(
            a[SIGN[obj.KeepFirst]] + b[SIGN[obj.KeepSecond]])], 1e-3)


class Join(Feature):
    Type = "Join"
    props = ((LINKS, "Surfaces", "Surfaces to join", None),
             (L, "Tolerance", "Largest gap to close", 0.01))

    def build(self, obj):
        obj.Shape = geo.join([s.Shape for s in obj.Surfaces], obj.Tolerance.Value)


class Pattern(Feature):
    """Surfaces or sketches of one cavity, repeated on every cavity.

    Linked to the cavity layout: another number, distance or angle there moves
    these copies too.
    """
    Type = "Pattern"
    props = ((LINKS, "Sources", "Surfaces or sketches of one cavity", None),
             (LINK, "Layout", "Cavity layout that is followed", None),
             ("App::PropertyInteger", "Home",
              "Cavity where the surfaces were made, 0 finds it", 0))

    def steps(self, obj):
        """The movement from the cavity of the sources to each cavity."""
        if obj.Layout is None:
            raise ValueError("The cavity layout was deleted.")
        found = obj.Layout.Proxy.matrices(obj.Layout)
        if len(found) < 2:
            raise ValueError("The cavity layout has only one cavity.")
        if obj.Home > len(found):
            raise ValueError("The layout has only %d cavities." % len(found))
        home = obj.Home - 1 if obj.Home > 0 else geo.home_copy(
            [geo.bake(s.Shape) for s in obj.Sources], obj.Layout.Shape, found,
            obj.Layout.Direction)
        back = found[home].inverse()
        return [None if k == home else m * back for k, m in enumerate(found)]

    def items(self, obj):
        """Every copy of every source as its own shape."""
        shapes = [geo.bake(s.Shape) for s in obj.Sources]
        return [s if m is None else geo.relocated(s, m)
                for m in self.steps(obj) for s in shapes]

    def build(self, obj):
        if not obj.Sources:
            raise ValueError("Pick at least one surface.")
        obj.Shape = Part.makeCompound(self.items(obj))


def sep_loops(sep):
    return geo.parting_loops(sep.Shape, sep.CavityFaces, sep.CoreFaces,
                             sep.Direction)


def main_lines(sep):
    """The main parting line of every part in the mold."""
    return [w for k, w in sep_loops(sep) if k == logic.MAIN]


GROUPS = ["All", logic.MAIN, logic.PULL, logic.SIDE, logic.LIFTER, "Picked"]


class LoopFeature(Feature):
    """Follows some of the parting loops, also after the part changes."""
    allowed = ()
    props = ((LINK, "Separation", "Core and cavity separation", None),
             (ENUM, "Group", "Which parting loops", GROUPS),
             (STRS, "Loops", "The loops, when Group is Picked", None))

    def wires(self, obj):
        loops = [x for x in sep_loops(obj.Separation) if x[0] in self.allowed]
        if obj.Group == "Picked":
            size = obj.Separation.Shape.BoundBox.DiagonalLength
            now = [geo.loop_signature(w) for _, w in loops]
            hits = [logic.best_match(json.loads(t), now, size) for t in obj.Loops]
            lost = hits.count(None)
            if lost:
                App.Console.PrintWarning("%s: %d opening(s) no longer exist.\n"
                                         % (obj.Label, lost))
            loops = [loops[i] for i in sorted({h for h in hits if h is not None})]
        elif obj.Group != "All":
            loops = [x for x in loops if x[0] == obj.Group]
        if not loops:
            raise ValueError("The part has no such opening. Double-click this "
                             "feature to choose again, or delete it.")
        return [w for _, w in loops]


class PartingLine(LoopFeature):
    Type = "PartingLine"
    allowed = (logic.MAIN, logic.PULL, logic.SIDE, logic.LIFTER)
    props = LoopFeature.props + (
        ("App::PropertyBool", "Custom", "Made from picked edges", False),
        (SUBS, "Edges", "Edges of a custom parting line", None))

    def build(self, obj):
        if obj.Custom:
            edges = [e for e, _ in picked(self.on_all_copies(obj), "Edge")]
            obj.Shape = Part.makeCompound(
                [Part.Wire(group) for group in Part.sortEdges(edges)])
            return
        obj.Shape = Part.makeCompound(self.wires(obj))


    def on_all_copies(self, obj):
        """The picked edges, repeated on every copy of a cavity layout."""
        out = []
        for owner, names in obj.Edges:
            names = [names] if isinstance(names, str) else list(names)
            source = owner.Source if kind(owner) == "Separate" else None
            if kind(source) == "Layout" and source.Copies > 1:
                each = len(owner.Shape.Edges) // source.Copies
                picks = {(int(n[4:]) - 1) % each for n in names}
                names = ["Edge%d" % (i + k * each + 1)
                         for k in range(source.Copies) for i in sorted(picks)]
            new = [n for n in names if (owner.Name, n) not in
                   {(o.Name, x) for o, xs in out for x in xs}]
            out.append((owner, new))
        return out


class RunOff(Feature):
    Type = "RunOff"
    props = ((LINK, "Separation", "Core and cavity separation", None),
             (L, "Size", "Reach beyond the parting line", 100.0),
             (ENUM, "Mode", "Shape of the run-off",
              ["Auto", "Planar", "Radial", "Sketch"]),
             (LINK, "Outer", "Outer sketch, for the Sketch mode", None),
             (LINK, "Inner", "Parting line that it starts from", None))

    def lines(self, obj):
        line = obj.Inner
        if line is None:
            return main_lines(obj.Separation)
        if kind(line) != "PartingLine":
            return [geo.main_wire(line.Shape)]
        if line.Custom:
            return geo.closed_wires(line.Shape)
        if line.Group in ("All", logic.MAIN):
            return main_lines(line.Separation)
        return line.Proxy.wires(line)

    def build(self, obj):
        outer = None
        if obj.Mode == "Sketch":
            if obj.Outer is None:
                raise ValueError("Pick the outer sketch.")
            outer = geo.main_wire(obj.Outer.Shape)
        obj.Shape = geo.run_off_many(self.lines(obj), obj.Separation.Direction,
                                     obj.Size.Value, obj.Mode, outer)


class ShutOff(LoopFeature):
    Type = "ShutOff"
    allowed = (logic.PULL, logic.SIDE)

    def build(self, obj):
        sep = obj.Separation
        faces = sep.Shape.Faces
        edges = geo.EdgeMap(faces)
        cavity, core = set(sep.CavityFaces), set(sep.CoreFaces)
        out, swollen = [], 0
        for w in self.wires(obj):
            cap = geo.shut_off(w, faces, edges, cavity, core)
            if cap.BoundBox.DiagonalLength > 1.5 * w.BoundBox.DiagonalLength + 1:
                swollen += 1
            out.append(cap)
        if swollen:
            App.Console.PrintWarning(
                "%s: %d shut-off surface(s) bulge far past their opening. Make them "
                "by hand with Extrude, Fill and Join, then use them in Split Mold.\n"
                % (obj.Label, swollen))
        obj.Shape = Part.makeCompound(out)


class Extrude(Feature):
    Type = "Extrude"
    props = ((SUBS, "Edges", "Parting edges", None),
             (VEC, "Direction", "Extrusion direction", App.Vector(1, 0, 0)),
             (L, "Length", "Extrusion length, on each side when symmetric", 100.0),
             (ENUM, "End", "Where the extrusion ends",
              ["Length", "Up to face or plane"]),
             ("App::PropertyBool", "Symmetric", "Same length on both sides", False),
             ("App::PropertyLinkSubListGlobal", "Limit", "Face or plane where it ends", None))

    def build(self, obj):
        edges = [e for e, _ in picked(obj.Edges, "Edge")]
        if obj.End == "Length":
            obj.Shape = geo.extrude_edges(edges, obj.Direction, obj.Length.Value,
                                          obj.Symmetric)
            return
        if not obj.Limit:
            raise ValueError("Pick the face or plane where the extrusion ends.")
        point, normal, curved = plane_of(obj.Limit[0])
        if curved is None:
            obj.Shape = geo.extrude_to_plane(edges, obj.Direction, point, normal,
                                             obj.Symmetric)
        elif obj.Symmetric:
            raise ValueError("Symmetric needs a plane or a flat face. This face is "
                             "curved.")
        else:
            obj.Shape = geo.extrude_to_face(edges, obj.Direction, curved)


class Blend(Feature):
    Type = "Blend"
    props = ((SUBS, "Edges", "Two, three or four curves", None),
             (ENUM, "Continuity", "Connection to the neighbour faces",
              ["Tangent", "Straight"]),
             (F, "Tension", "Strength of the tangency", 1.0))

    def build(self, obj):
        sides = []
        for edge, owner in picked(obj.Edges, "Edge"):
            near = [f for f in owner.Faces if any(e.isSame(edge) for e in f.Edges)]
            sides.append((edge, near[0] if near else None))
        obj.Shape = geo.blend(sides, tangent=obj.Continuity == "Tangent",
                              tension=obj.Tension)


class Fill(Feature):
    Type = "Fill"
    props = ((SUBS, "Edges", "Edges around the opening", None),)

    def build(self, obj):
        obj.Shape = geo.fill([e for e, _ in picked(obj.Edges, "Edge")])


SIZE_BY = ["Margins", "Exact size", "Imported file"]


class Workpiece(Feature):
    Type = "Workpiece"
    props = ((LINK, "Source", "Separation or part", None),
             (ENUM, "Kind", "Block shape", ["Box", "Cylinder"]),
             (VEC, "Direction", "Pull direction", UP),
             (ENUM, "SizeBy", "How the block is made", SIZE_BY),
             (L, "SizeX", "Full size in X, or the diameter", 200.0),
             (L, "SizeY", "Full size in Y", 150.0),
             (L, "CavityHeight", "Cavity plate, from the parting height", 60.0),
             (L, "CoreHeight", "Core plate, from the parting height", 40.0),
             (ENUM, "CenterOn", "Centre of the block", ["Part centre", "Origin"]),
             ("App::PropertyString", "BlockFile", "File of the imported block", None),
             ("App::PropertyString", "BlockObject", "Object in that file", None),
             ("App::PropertyDistance", "OffsetX", "Moves the imported block in X",
              None),
             ("App::PropertyDistance", "OffsetY", "Moves the imported block in Y",
              None),
             ("App::PropertyDistance", "OffsetZ",
              "Moves the imported block up (+) or down (-)", None),
             ("Part::PropertyPartShape", "BlockShape", "Imported block", None),
             (L, "MarginX", "Margin on both X sides", 30.0),
             (L, "MarginY", "Margin on both Y sides", 30.0),
             (L, "MarginCavity", "Margin above the part", 30.0),
             (L, "MarginCore", "Margin below the part", 30.0))

    def ensure(self, obj):
        Feature.ensure(self, obj)
        for name in ("BlockFile", "BlockObject"):
            obj.setEditorMode(name, 1)
        obj.setEditorMode("BlockShape", 2)

    def build(self, obj):
        if obj.SizeBy == "Imported file":
            if obj.BlockShape.isNull():
                raise ValueError("Choose the file of the workpiece.")
            obj.Shape = geo.bake(geo.moved(obj.BlockShape, obj.OffsetX.Value,
                                           obj.OffsetY.Value, obj.OffsetZ.Value))
            return
        if obj.SizeBy == "Exact size":
            shape = obj.Source.Shape
            center = (App.Vector() if obj.CenterOn == "Origin"
                      else shape.BoundBox.Center)
            obj.Shape = geo.sized_workpiece(
                shape, obj.Kind, obj.SizeX.Value, obj.SizeY.Value,
                obj.CavityHeight.Value, obj.CoreHeight.Value, obj.Direction,
                parting_height(obj.Source, obj.Direction), center)
            return
        obj.Shape = geo.workpiece(
            obj.Source.Shape, obj.Kind, obj.MarginX.Value, obj.MarginY.Value,
            obj.MarginCavity.Value, obj.MarginCore.Value, obj.Direction)


def parting_height(source, direction):
    """Middle height of the main parting line, along the pull direction."""
    if kind(source) != "Separate":
        raise ValueError("An exact size needs the core and cavity separation.")
    h = [x for w in main_lines(source) for x in geo.heights(w, geo.unit(direction))]
    return (min(h) + max(h)) / 2


class SideCore(Feature):
    Type = "SideCore"
    props = ((LINK, "Separation", "Core and cavity separation", None),
             (LINK, "Workpiece", "Block", None),
             (ENUM, "Kind", "Type of side core", ["Slider", "Lifter"]),
             (SUBS, "Faces", "Undercut faces it forms", None),
             (LINK, "Body", "Own solid to use instead of the faces", None),
             (VEC, "Direction", "From the part outwards", App.Vector(1, 0, 0)),
             (L, "Margin", "Margin around the faces", 5.0),
             ("App::PropertyDistance", "OpenDistance", "Opening of the mold", None))

    def envelope(self, obj):
        if obj.Body is not None:
            return obj.Body.Shape
        return geo.envelope([f for f, _ in picked(obj.Faces, "Face")],
                            obj.Workpiece.Shape, obj.Direction, obj.Margin.Value)

    def build(self, obj):
        obj.Shape = geo.side_core(obj.Workpiece.Shape, obj.Separation.Shape,
                                  self.envelope(obj))
        self.place(obj)

    def place(self, obj):
        # Both ride on the core half. A slider retracts, a lifter rises.
        gap = obj.OpenDistance.Value
        way = geo.unit(obj.Direction) * (gap if obj.Kind == "Slider" else -gap)
        obj.Placement = App.Placement(
            way - geo.unit(obj.Separation.Direction) * gap, App.Rotation())


class MoldHalf(Feature):
    Type = "MoldHalf"
    props = ((LINK, "Separation", "Core and cavity separation", None),
             (LINK, "Workpiece", "Block", None),
             (LINKS, "Parting", "Run-off, shut-off and other parting surfaces", None),
             (LINKS, "SideCores", "Sliders and lifters cut from the halves", None),
             (ENUM, "Side", "Which half", ["Cavity", "Core"]),
             ("App::PropertyDistance", "OpenDistance", "Opening of the mold", None),
             ("App::PropertyInteger", "LoosePieces",
              "Pieces that belong to neither half", 0))

    def build(self, obj):
        sep = obj.Separation
        result = geo.split_mold(obj.Workpiece.Shape, sep.Shape,
                                [p.Shape for p in obj.Parting], sep.Direction,
                                [s.Proxy.envelope(s) for s in obj.SideCores])
        obj.LoosePieces = len(result["Loose"])
        obj.Shape = result[obj.Side]
        self.place(obj)

    def place(self, obj):
        way = geo.unit(obj.Separation.Direction)
        sign = 1 if obj.Side == logic.CAVITY else -1
        obj.Placement = App.Placement(way * (sign * obj.OpenDistance.Value),
                                      App.Rotation())


def root_side(obj):
    """+1 when a mold part comes from the cavity half, -1 from the core half."""
    while True:
        k = kind(obj)
        if k == "MoldHalf":
            return 1 if obj.Side == logic.CAVITY else -1
        if k == "Rest":
            obj = obj.Source
        elif k == "Component" and obj.Sources:
            obj = obj.Sources[-1]
        else:
            return -1


COMPONENT_KINDS = ["Punch", "Slider", "Lifter", "Insert"]


class Component(Feature):
    """A piece cut out of one or more mold parts with a surface or sketch."""
    Type = "Component"
    props = ((LINK, "Separation", "Core and cavity separation", None),
             (LINKS, "Sources", "Mold parts that are cut", None),
             (LINKS, "Tools", "Cutting surfaces or sketches", None),
             (SUBS, "Faces", "Faces that belong to the component", None),
             (ENUM, "Take", "Which piece is the component",
              ["Smaller piece", "Larger piece", "Picked faces"]),
             (ENUM, "Kind", "Type of component", COMPONENT_KINDS),
             (VEC, "Direction", "Movement of a slider or lifter",
              App.Vector(1, 0, 0)),
             ("App::PropertyDistance", "OpenDistance", "Opening of the mold", None))

    def pieces(self, obj):
        sources = [geo.closed(x.Shape) for x in obj.Sources]
        shapes, patterns = [], [t for t in obj.Tools if kind(t) == "Pattern"]
        for t in obj.Tools:
            if kind(t) == "Pattern":  # each sketch copy cuts by itself
                shapes += t.Proxy.items(t)
            else:
                shapes.append(geo.closed(t.Shape) if is_mold_part(t) else t.Shape)
        points = []
        if obj.Take == "Picked faces":
            points = [geo.inner_point(f) for f, _ in picked(obj.Faces, "Face")]
            if patterns:  # a face picked on one cavity counts for all of them
                layout = patterns[0].Layout
                moves = layout.Proxy.matrices(layout)
                own = [geo.home_copy([Part.Vertex(p)], layout.Shape, moves,
                                     layout.Direction) for p in points]
                points = [m.multVec(moves[k].inverse().multVec(p))
                          for p, k in zip(points, own) for m in moves]
        return geo.split_component(
            sources, geo.cutters(shapes, sources, obj.Separation.Direction),
            obj.Take, points)

    def build(self, obj):
        obj.Shape = self.pieces(obj)[0]
        self.place(obj)

    def place(self, obj):
        gap = obj.OpenDistance.Value
        pull = geo.unit(obj.Separation.Direction) * root_side(obj)
        if obj.Kind in ("Slider", "Lifter"):
            way = geo.unit(obj.Direction) * (1 if obj.Kind == "Slider" else -1)
            move = pull * gap + way * gap
        else:
            move = pull * (gap / 2)  # stands between the part and its plate
        obj.Placement = App.Placement(move, App.Rotation())


class Rest(Feature):
    """What is left of a mold part after a component was cut out."""
    Type = "Rest"
    props = ((LINK, "Separation", "Core and cavity separation", None),
             (LINK, "Component", "The component that was cut out", None),
             (LINK, "Source", "Mold part before the cut", None),
             ("App::PropertyDistance", "OpenDistance", "Opening of the mold", None))

    def build(self, obj):
        comp = obj.Component
        if comp is None or obj.Source is None:
            raise ValueError("Its component was deleted. Delete this part too; "
                             "the uncut mold part is still in the tree.")
        names = [x.Name for x in comp.Sources]
        obj.Shape = comp.Proxy.pieces(comp)[1][names.index(obj.Source.Name)]
        self.place(obj)

    def place(self, obj):
        pull = geo.unit(obj.Separation.Direction) * root_side(obj)
        obj.Placement = App.Placement(pull * obj.OpenDistance.Value, App.Rotation())


class ImportedPart(Feature):
    """Holds the shape read from the linked file; Update replaces it."""
    Type = "Import"

    def build(self, obj):
        pass


class Export(Feature):
    """Remembers an export. Files are written on OK and by Update only."""
    Type = "Export"
    props = ((LINKS, "Parts", "Exported parts", None),
             (ENUM, "Format", "File format",
              ["STEP (.step)", "FreeCAD (.FCStd)", "Karigar Part (.kprt)", "IGES (.igs)",
               "BREP (.brep)",
               "STL (.stl)"]),
             ("App::PropertyBool", "Single", "All parts in one file", False),
             ("App::PropertyString", "Folder", "Folder of the files", None),
             ("App::PropertyBool", "AutoUpdate",
              "Tick in the Update Exported Parts dialog", True),
             ("App::PropertyBool", "AddBody",
              "Add a Part Design body in FreeCAD files", True),
             ("App::PropertyString", "Base", "First part of the file names", None),
             (ENUM, "Repeated",
              "Components with the same piece in every cavity, such as punches",
              ["One of each kind", "All copies"]),
             (STRS, "Files", "Files written last time", None))

    def build(self, obj):
        pass


def create(doc, cls, label, **values):
    """Add a feature. Call doc.recompute() afterwards."""
    obj = doc.addObject("Part::FeaturePython", "Mold" + cls.Type)
    cls(obj)
    obj.Label = label
    for name, value in values.items():
        setattr(obj, name, value)
    if App.GuiUp:
        ViewFeature(obj.ViewObject)
        color_surface(obj)
    return obj


def kind(obj):
    return getattr(getattr(obj, "Proxy", None), "Type", "")
