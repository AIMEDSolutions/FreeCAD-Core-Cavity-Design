# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 Zaki ur Rahman

"""Geometry built on FreeCAD's Part module. No GUI code here."""
import itertools
import math
import os

import FreeCAD as App
import Part

from . import logic

V = App.Vector


def unit(v):
    v = V(v)
    if v.Length < 1e-9:
        raise ValueError("The direction must not be zero.")
    return v.normalize()


# ---------------------------------------------------------------- import

def solidify(shape, tol=0.01):
    """Return shape with solids; loose surfaces are sewn together."""
    if shape.Solids:
        return shape
    work = shape.copy()
    work.sewShape(tol)
    solids = []
    for shell in work.Shells:
        if shell.isClosed():
            solid = Part.Solid(shell)
            if solid.Volume < 0:
                solid.reverse()
            solids.append(solid)
    if not solids:
        raise ValueError("The geometry is not a closed solid. Repair it first "
                         "(Part > Check geometry).")
    return solids[0] if len(solids) == 1 else Part.makeCompound(solids)


def read_part(path):
    if os.path.splitext(path)[1].lower() == ".stl":
        import Mesh
        shape = Part.Shape()
        shape.makeShapeFromMesh(Mesh.Mesh(path).Topology, 0.05)
        return solidify(shape, 0.05).removeSplitter()
    shape = Part.read(path)
    if shape.isNull():
        raise ValueError("No geometry found in this file.")
    return solidify(shape)


def scaled(shape, fx, fy, fz, center):
    """Scale about center. A uniform scale keeps planes and cylinders exact."""
    if abs(fx - fy) < 1e-12 and abs(fx - fz) < 1e-12:
        out = shape.copy()
        out.scale(fx, center)
        return out
    m = App.Matrix()
    m.move(center * -1)
    m.scale(fx, fy, fz)
    m.move(center)
    return shape.transformGeometry(m)


def bake(shape):
    """The same shape with its placement worked into the geometry.

    A feature keeps its own Placement when its Shape is set during a rebuild, so
    a position that is stored in the shape's placement would be lost.
    """
    place = shape.Placement
    if place.Base.Length < 1e-12 and abs(place.Rotation.Angle) < 1e-12:
        return shape
    out = shape.copy()
    out.Placement = App.Placement()
    out.transformShape(place.toMatrix(), True)
    return out


# -------------------------------------------------------------- topology

class EdgeMap:
    """Which faces use which edge."""

    def __init__(self, faces):
        self.buckets = {}
        for i, face in enumerate(faces):
            for edge in face.Edges:
                if edge.Degenerated:
                    continue
                entry = self.find(edge)
                if entry is None:
                    entry = [edge, [], False]
                    self.buckets.setdefault(edge.hashCode(), []).append(entry)
                entry[1].append(i)
                if edge.isSeam(face):
                    entry[2] = True

    def find(self, edge):
        for entry in self.buckets.get(edge.hashCode(), []):
            if entry[0].isSame(edge):
                return entry
        return None

    def entries(self):
        for bucket in self.buckets.values():
            for entry in bucket:
                yield entry

    def neighbours(self, count):
        out = [set() for _ in range(count)]
        for _, users, _ in self.entries():
            for i in users:
                out[i].update(j for j in users if j != i)
        return out

    def free_edges(self):
        return [e for e, users, seam in self.entries()
                if len(users) == 1 and not seam]


def sort_edges(edges, tol=1e-5):
    """Like Part.sortEdges, but the edges stay the same objects.

    Part.sortEdges returns copies of reversed edges, which can no longer be found
    in the part they came from.
    """
    ends, left, out = [], list(range(len(edges))), []
    for e in edges:
        tips = [v.Point for v in e.Vertexes]
        ends.append((tips[0], tips[-1]))
    while left:
        chain = [left.pop(0)]
        start, end = ends[chain[0]]
        for front in (False, True):
            while (start - end).Length > tol or len(chain) == 1:
                at = start if front else end
                hit = None
                for i in left:
                    a, b = ends[i]
                    if (a - at).Length < tol:
                        hit = (i, b)
                    elif (b - at).Length < tol:
                        hit = (i, a)
                    if hit:
                        break
                if hit is None or (len(chain) == 1 and edges[chain[0]].isClosed()):
                    break
                left.remove(hit[0])
                if front:
                    chain.insert(0, hit[0])
                    start = hit[1]
                else:
                    chain.append(hit[0])
                    end = hit[1]
        out.append([edges[i] for i in chain])
    return out


def boundary_wires(faces):
    """Closed boundary loops of a face set, the largest (outer) one first."""
    edges = EdgeMap(faces).free_edges()
    if not edges:
        raise ValueError("These faces have no open boundary.")
    wires = [Part.Wire(group) for group in sort_edges(edges)]
    if not all(w.isClosed() for w in wires):
        raise ValueError("The boundary is not a closed loop. Check which faces "
                         "belong to the cavity and core sides.")
    wires.sort(key=lambda w: w.BoundBox.DiagonalLength, reverse=True)
    return wires


def wire_normal(wire):
    pts = [(p.x, p.y, p.z) for p in wire.discretize(90)]
    return logic.loop_normal(pts)


def bodies(shape, direction):
    """Face numbers of each separate part, as [[numbers], ...].

    Solids that lie above each other along the pull direction, such as the
    solids of one assembly, count as one part.
    """
    solids = shape.Solids
    count = len(shape.Faces)
    if len(solids) < 2 or sum(len(x.Faces) for x in solids) != count:
        return [list(range(count))]
    turn = App.Placement(V(), App.Rotation(V(0, 0, 1), unit(direction)))
    back = turn.inverse().toMatrix()
    outlines, starts, at = [], [], 0
    for solid in solids:
        points = [back.multVec(p) for e in solid.Edges
                  if not getattr(e, "Degenerated", False)
                  for p in e.discretize(2 if e.Curve.__class__.__name__ == "Line"
                                        else 12)]
        outlines.append(logic.hull([(p.x, p.y) for p in points]))
        starts.append(range(at, at + len(solid.Faces)))
        at += len(solid.Faces)
    near = logic.overlapping(outlines)
    groups = logic.components(range(len(solids)), near)
    groups.sort(key=min)
    return [[i for k in sorted(g) for i in starts[k]] for g in groups]


def parting_loops(shape, cavity, core, direction):
    """[(kind, wire)]: Main of every part first, then Pull, Side and Lifter."""
    faces, out = shape.Faces, []
    cavity, core = set(cavity), set(core)
    for group in bodies(shape, direction):
        place = {old: new for new, old in enumerate(group)}
        out += body_loops([faces[i] for i in group],
                          [place[i] for i in group if i in cavity],
                          [place[i] for i in group if i in core], direction)
    order = (logic.MAIN, logic.PULL, logic.SIDE, logic.LIFTER)
    return sorted(out, key=lambda x: order.index(x[0]))


def body_loops(faces, cavity, core, direction):
    """The loops of one part.

    Main is the loop with the largest area seen along the pull direction.
    Lifter loops border undercuts that only the core side surrounds.
    """
    d = unit(direction)
    way = (d.x, d.y, d.z)
    found = []
    for wire in boundary_wires([faces[i] for i in cavity]):
        n = wire_normal(wire)
        found.append((abs(sum(a * b for a, b in zip(n, way))), n, wire))
    main = max(range(len(found)), key=lambda i: found[i][0])
    out = [(logic.MAIN, found[main][2])]
    out += [(logic.opening_kind(n, way), wire)
            for i, (_, n, wire) in enumerate(found) if i != main]

    cavity, core = set(cavity), set(core)
    other = set(range(len(faces))) - cavity - core
    if other and core:
        edges = EdgeMap(faces)
        near = edges.neighbours(len(faces))
        inner = set()
        for group in logic.components(other, near):
            if not any(near[i] & cavity for i in group):
                inner |= group
        if inner:
            for wire in boundary_wires([faces[i] for i in sorted(core)]):
                users = set()
                for edge in wire.Edges:
                    entry = edges.find(edge)
                    users |= set(entry[1]) if entry else set()
                if users & inner:
                    out.append((logic.LIFTER, wire))
    return out


def loop_signature(wire):
    c, n = wire.BoundBox.Center, V(*wire_normal(wire))
    n = unit(n) if n.Length > 1e-9 else V(0, 0, 1)
    return ("Loop", (c.x, c.y, c.z), (n.x, n.y, n.z), wire.Length)


# ------------------------------------------------------------ separation

def samples(face, n=7):
    """Sample (point, outward normal) pairs inside the trimmed face."""
    u0, u1, v0, v1 = face.ParameterRange
    out = []
    for i in range(n):
        for j in range(n):
            u = u0 + (u1 - u0) * (0.01 + 0.98 * i / (n - 1))
            v = v0 + (v1 - v0) * (0.01 + 0.98 * j / (n - 1))
            if face.isPartOfDomain(u, v):
                try:
                    out.append((face.valueAt(u, v), face.normalAt(u, v)))
                except Exception:  # singular point such as a cone tip
                    continue
    if not out:  # very narrow face
        u, v = face.Surface.parameter(face.CenterOfMass)
        out.append((face.valueAt(u, v), face.normalAt(u, v)))
    return out


def is_undercut(shape, face, pts, way):
    """True when the part itself blocks the face along `way`."""
    center = face.CenterOfMass
    point, normal = min(pts, key=lambda s: (s[0] - center).Length)
    eps = 1e-3
    start = point + normal * eps
    reach = shape.BoundBox.DiagonalLength * 2 + 10
    ray = Part.makeLine(start, start + way * reach)
    return ray.distToShape(shape)[0] < eps * 0.01


def analyse(shape, direction, tol=0.1, preference=logic.CAVITY, undercuts=True):
    """Return one side name per face of the shape."""
    groups = bodies(shape, direction)
    if len(groups) > 1:  # parts beside each other cannot block each other
        faces, out = shape.Faces, [None] * len(shape.Faces)
        for group in groups:
            one = Part.makeCompound([faces[i] for i in group])
            for i, side in zip(group, analyse_one(one, direction, tol, preference,
                                                  undercuts)):
                out[i] = side
        return out
    return analyse_one(shape, direction, tol, preference, undercuts)


def analyse_one(shape, direction, tol, preference, undercuts):
    d = unit(direction)
    faces = shape.Faces
    sides = []
    for face in faces:
        pts = samples(face)
        side = logic.side_from_dots([n.dot(d) for _, n in pts], tol)
        if undercuts and side in (logic.CAVITY, logic.CORE):
            if is_undercut(shape, face, pts, d if side == logic.CAVITY else d * -1):
                side = logic.OTHER
        sides.append(side)
    return logic.resolve_vertical(
        sides, EdgeMap(faces).neighbours(len(faces)), preference)


def cut_faces(faces, tools):
    """Split each face with the tools and return all pieces."""
    _, pieces = faces[0].generalFuse(faces[1:] + list(tools), 1e-5)
    out = []
    for face, parts in zip(faces, pieces):
        out += [f for p in parts for f in p.Faces] or [face]
    return out


def split_faces(shape, tools):
    """Imprint tool faces or edges on the faces of a solid; volume is unchanged."""
    before = len(shape.Faces)
    solids = []
    for solid in shape.Solids:
        work = Part.makeCompound(cut_faces(solid.Faces, tools))
        work.sewShape(1e-4)
        solids.append(solidify(work, 1e-3))
    out = solids[0] if len(solids) == 1 else Part.makeCompound(solids)
    if len(out.Faces) <= before:
        raise ValueError("No face was split. The tool must cross the faces.")
    if abs(out.Volume - shape.Volume) > 1e-3 * abs(shape.Volume):
        raise ValueError("The split damaged the part, so it was not used.")
    return out


def silhouette(shape, direction):
    """Edges where a curved face turns from the cavity to the core side."""
    d = unit(direction)
    up = V(1, 0, 0) if abs(d.x) < 0.9 else V(0, 1, 0)
    lines = shape.reflectLines(d, V(0, 0, 0), up, "OutLine", True, True)
    edges = list(lines.Edges)
    try:
        edges += shape.reflectLines(d, V(0, 0, 0), up, "OutLine", False, True).Edges
    except Exception:
        pass
    if not edges:
        raise ValueError("No silhouette found on curved faces.")
    return edges


def plane_at(shape, direction, height):
    """Large square face normal to direction, at a height along it."""
    d = unit(direction)
    box = shape.BoundBox
    size = box.DiagonalLength * 2 + 10
    center = box.Center + d * (height - box.Center.dot(d))
    return square(center, d, size)


def square(center, d, half):
    rot = App.Rotation(V(0, 0, 1), d)
    pts = [center + rot.multVec(V(x * half, y * half, 0))
           for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1))]
    return Part.Face(Part.makePolygon(pts))


# -------------------------------------------------------- parting surface

def heights(wire, d):
    return [p.dot(d) for e in wire.Edges for p in e.discretize(9)]


NEAR_FLAT = 0.02  # mm; imported parts are rarely flat to the last digit


def flat_hole(wire, d):
    """(plane normal, point, hole face) for a flat or almost flat loop, or None."""
    h = heights(wire, d)
    spread = max(h) - min(h)
    c = wire.BoundBox.Center
    if spread < 1e-4:
        return d, c + d * (h[0] - c.dot(d)), Part.Face(wire)
    if spread < NEAR_FLAT:
        # Lie at the highest point, where the sheet meets the part all around,
        # and reach slightly into the part so that no gap is left.
        point = c + d * (max(h) - c.dot(d))
        pts = []
        for p in ordered_points(wire):
            pts.append(p + d * (max(h) - p.dot(d)))
        hole = Part.Face(Part.makePolygon(pts + pts[:1]))
        try:
            hole = Part.Face(hole.OuterWire.makeOffset2D(-NEAR_FLAT))
        except Exception:
            pass
        return d, point, hole
    plane = wire.findPlane()
    if plane is not None and abs(plane.Axis.dot(d)) > 0.5:
        return unit(plane.Axis), plane.Position, Part.Face(wire)
    return None


def ordered_points(wire):
    """Points along a closed loop; every corner is included."""
    pts = []
    edges = Part.sortEdges(wire.Edges)[0]
    for i, e in enumerate(edges):
        line = e.discretize(2 if e.Curve.__class__.__name__ == "Line" else 24)
        after = edges[(i + 1) % len(edges)]
        tips = [v.Point for v in after.Vertexes]
        if len(edges) > 1 and (min((line[0] - t).Length for t in tips)
                               < min((line[-1] - t).Length for t in tips)):
            line = line[::-1]
        pts += line[:-1]
    return pts


def main_wire(shape):
    """The largest closed loop of a sketch or another curve object."""
    wires = [w for w in shape.Wires if w.isClosed()]
    if not wires and shape.Edges:
        wires = [w for w in map(Part.Wire, Part.sortEdges(shape.Edges))
                 if w.isClosed()]
    if not wires:
        raise ValueError("The sketch has no closed loop.")
    return max(wires, key=lambda w: w.BoundBox.DiagonalLength)


def fill_between(inner, outer, direction):
    """Surface from the parting line to an outer sketch.

    One flat sheet when both lie in one plane, otherwise straight strips from
    one loop to the other.
    """
    d = unit(direction)
    flat = flat_hole(inner, d)
    if flat is not None:
        n, point, hole = flat
        off = [(p - point).dot(n) for e in outer.Edges for p in e.discretize(9)]
        if max(map(abs, off)) < NEAR_FLAT:
            moved_outer = outer.copy()
            moved_outer.translate(n * -(sum(off) / len(off)))
            sheet = Part.Face(moved_outer)
            out = sheet.cut(hole)
            if abs(sheet.Area - hole.Area - out.Area) > 1e-3 * sheet.Area:
                raise ValueError("The sketch must go around the parting line "
                                 "without crossing it.")
            return out
    return Part.makeLoft([inner, outer], False, True)


def run_off(wire, direction, size, mode="Auto"):
    """Surface from the parting line outwards.

    Planar: one sheet with the parting line cut out, also for a tilted plane.
    Radial: each edge is ruled to an enlarged copy of itself, which follows
    stepped parting lines and leaves no gaps at the corners.
    """
    d = unit(direction)
    flat = flat_hole(wire, d) if mode != "Radial" else None
    if mode == "Planar" and flat is None:
        raise ValueError("This parting line is not flat. Use Auto, Radial or "
                         "Sketch.")
    if flat is not None:
        n, point, hole = flat
        c = wire.BoundBox.Center
        c = c - n * (c - point).dot(n)
        # a tilted sheet needs more length for the same reach
        half = (wire.BoundBox.DiagonalLength / 2 + size) / abs(n.dot(d))
        return square(c, n, half).cut(hole)
    c = wire.BoundBox.Center
    radii = []
    for e in wire.Edges:
        for p in e.discretize(9):
            r = p - c
            radii.append((r - d * r.dot(d)).Length)
    if min(radii) < 1e-3:
        raise ValueError("The parting line passes through its own centre. "
                         "Build this area with Extrude, Blend and Fill.")
    k = (max(radii) + size) / min(radii)
    frame = App.Placement(c, App.Rotation(V(0, 0, 1), d)).toMatrix()
    stretch = App.Matrix()
    stretch.scale(k, k, 1.0)
    m = frame * stretch * frame.inverse()
    faces = []
    for e in wire.Edges:
        outer = e.transformGeometry(m).Edges[0]
        faces += Part.makeRuledSurface(e, outer).Faces
    return join(faces, 1e-4)


def closed_wires(shape):
    """Every closed loop of a curve object, the largest first."""
    wires = [w for w in map(Part.Wire, Part.sortEdges(shape.Edges)) if w.isClosed()]
    if not wires:
        raise ValueError("This line is not a closed loop.")
    return sorted(wires, key=lambda w: w.BoundBox.DiagonalLength, reverse=True)


def affine_edge(edge, func):
    """Copy of an edge moved by an affine function of the point. Exact."""
    if edge.Curve.__class__.__name__ in ("Line", "LineSegment"):
        a, b = [v.Point for v in edge.Vertexes]
        return Part.makeLine(a, b), Part.makeLine(func(a), func(b))
    curve = edge.Curve.toBSpline(edge.FirstParameter, edge.LastParameter)
    other = curve.copy()
    for i, pole in enumerate(curve.getPoles()):
        other.setPole(i + 1, func(pole))
    return curve.toShape(), other.toShape()


def collar(wire, d, height, margin):
    """Surface from a stepped loop out to a flat loop. Returns (faces, hole)."""
    c = wire.BoundBox.Center
    radii = []
    for e in wire.Edges:
        for p in e.discretize(9):
            r = p - c
            radii.append((r - d * r.dot(d)).Length)
    if min(radii) < 1e-3:
        raise ValueError("A parting line passes through its own centre. Build this "
                         "area with Extrude, Blend and Fill.")
    k = 1 + margin / min(radii)

    def out(p):
        r = p - c
        r = r - d * r.dot(d)
        flat = c + r * k
        return flat + d * (height - flat.dot(d))
    faces, rim = [], []
    for e in wire.Edges:
        a, b = affine_edge(e, out)
        faces += Part.makeRuledSurface(a, b).Faces
        rim.append(b)
    return faces, Part.Face(Part.Wire(Part.sortEdges(rim)[0]))


def run_off_many(wires, direction, size, mode="Auto", outer=None):
    """One run-off for all parts of a mold with several cavities.

    Flat parting lines at one height give one sheet with a hole for each part.
    A stepped line, or a line at another height, gets a narrow collar that
    brings it to the height of the sheet.
    """
    if len(wires) == 1:
        if outer is not None:
            return fill_between(wires[0], outer, direction)
        return run_off(wires[0], direction, size, mode)
    if mode == "Radial":
        raise ValueError("Radial works for one part only. Use Auto for several.")
    d = unit(direction)
    flats, levels = [], []
    for wire in wires:
        h = heights(wire, d)
        flats.append(max(h) if max(h) - min(h) < NEAR_FLAT else None)
        levels.append((min(h) + max(h)) / 2)
    if outer is not None:
        h = heights(outer, d)
        if max(h) - min(h) > NEAR_FLAT:
            raise ValueError("The outer sketch must be square to the pull direction.")
        height = sum(h) / len(h)
    else:
        known = [x for x in flats if x is not None] or levels
        height = max(known, key=lambda x: sum(abs(x - y) < NEAR_FLAT for y in known))
        height = max(x for x in known if abs(x - height) < NEAR_FLAT)
    level = [x is not None and abs(x - height) < NEAR_FLAT for x in flats]
    if mode == "Planar" and not all(level):
        raise ValueError("The parting lines are not in one plane. Use Auto, or align "
                         "the parts with Position Part.")
    if outer is not None:
        rim = outer.copy()
        rim.translate(d * (height - sum(heights(rim, d)) / len(heights(rim, d))))
        sheet = Part.Face(bake(rim))
    else:
        box = Part.makeCompound(wires).BoundBox
        c = box.Center
        sheet = square(c + d * (height - c.dot(d)), d, box.DiagonalLength / 2 + size)
    for margin in (10.0, 5.0, 2.0, 1.0):
        faces, holes = [], []
        for wire, flat in zip(wires, level):
            if flat:
                hole = flat_hole(wire, d)[2].copy()
                at = heights(hole.OuterWire, d)
                if abs(max(at) - height) > 1e-7:
                    hole.translate(d * (height - max(at)))
                holes.append(bake(hole))
            else:
                more, hole = collar(wire, d, height, margin)
                faces += more
                holes.append(hole)
        if all(a.distToShape(b)[0] > 1e-3
               for a, b in itertools.combinations(holes, 2)):
            break
    else:
        raise ValueError("The parts are too close together for one parting surface. "
                         "Increase their distance.")
    out = sheet.cut(holes)
    if abs(sheet.Area - sum(x.Area for x in holes) - out.Area) > 1e-3 * sheet.Area:
        raise ValueError("The sketch must go around all parting lines without "
                         "crossing them.")
    return join([out] + faces, 1e-4) if faces else out


def filled(edges):
    """Curved patch. Edges joined in order also work in FreeCAD 1.0."""
    groups = Part.sortEdges(edges)
    if len(groups) == 1:
        edges = Part.Wire(groups[0]).Edges
    return Part.makeFilledFace(edges)


# ------------------------------------------------------------- shut-offs

def revolution_axis(faces, tol=1e-4):
    """(point, direction) shared by faces of revolution, or None.

    Planes square to the axis also belong, such as a flat bottom or rim.
    """
    found, planes = [], []
    for face in faces:
        surf = face.Surface
        name = surf.__class__.__name__
        if name in ("Cone", "Cylinder", "Toroid", "Sphere"):
            found.append((surf.Center, unit(surf.Axis)))
        elif name == "SurfaceOfRevolution":
            found.append((surf.Location, unit(surf.Direction)))
        elif name == "Plane":
            planes.append(unit(surf.Axis))
        else:
            return None
    if not found:
        return None
    p, d = found[0]
    for q, e in found[1:]:
        if abs(abs(d.dot(e)) - 1) > tol:
            return None
        r = q - p
        if (r - d * r.dot(d)).Length > tol * 100:
            return None
    if any(abs(abs(d.dot(n)) - 1) > tol for n in planes):
        return None
    return p, d


def angle_about(point, center, axis, ref):
    r = point - center
    r = r - axis * r.dot(axis)
    if r.Length < 1e-9:
        return None
    side = axis.cross(ref)
    return math.atan2(r.dot(side), r.dot(ref))


def revolved_cap(loop, side_faces, part, why=None):
    """Shut-off that lies on a wall made by revolving, bounded by the loop.

    The profile of the wall is taken from the faces beside the opening and
    revolved over the angle of the opening, so the shut-off follows the wall
    exactly. Returns None when the wall is not a wall of revolution.
    """
    axis = revolution_axis(side_faces)
    if axis is None:
        if why is not None:
            why.append(1)
        return None
    center, d = axis
    ref = V(1, 0, 0) if abs(d.x) < 0.9 else V(0, 1, 0)
    ref = unit(ref - d * ref.dot(d))
    angles = [angle_about(p, center, d, ref) for e in loop.Edges
              for p in e.discretize(12)]
    angles = [a for a in angles if a is not None]
    if not angles:
        if why is not None:
            why.append(2)
        return None
    mid = math.atan2(sum(math.sin(a) for a in angles), sum(math.cos(a) for a in angles))
    spread = [math.remainder(a - mid, 2 * math.pi) for a in angles]
    low, high = min(spread) - math.radians(2), max(spread) + math.radians(2)
    if high - low > math.radians(300):
        if why is not None:
            why.append(3)
        return None
    # Profile: each face cut by a half plane through the axis, turned to one angle.
    profile = []
    target = mid + low
    for face in side_faces:
        surf = face.Surface
        u0, u1, v0, v1 = face.ParameterRange
        if surf.__class__.__name__ == "Plane":
            # A flat ring square to the axis: the profile is a straight line.
            radii = []
            for e in face.Edges:
                for p in e.discretize(24):
                    r = p - center
                    radii.append((r - d * r.dot(d)).Length)
            h = (face.Vertexes[0].Point - center).dot(d)
            way = App.Rotation(d, math.degrees(target)).multVec(ref)
            if max(radii) - min(radii) < 1e-6:
                continue
            e = Part.makeLine(center + d * h + way * min(radii),
                              center + d * h + way * max(radii))
        else:
            # u goes round the axis on every surface of revolution.
            curve = surf.uIso((u0 + u1) / 2)
            e = curve.toShape(v0, v1)
            at = angle_about(e.valueAt((e.FirstParameter + e.LastParameter) / 2),
                             center, d, ref)
            if at is None:
                continue
            e = e.copy()
            e.Placement = App.Placement(V(), App.Rotation(d, math.degrees(target - at)),
                                        center).multiply(e.Placement)
        if e.Length < 1e-6:
            continue
        m = e.valueAt((e.FirstParameter + e.LastParameter) / 2)
        if not any(old.distToShape(Part.Vertex(m))[0] < 1e-5 for old in profile):
            profile.append(e)
    if not profile:
        if why is not None:
            why.append(4)
        return None
    wall = []
    for e in profile:
        wall += e.revolve(center, d, math.degrees(high - low)).Faces
    if not wall:
        if why is not None:
            why.append(5)
        return None
    pieces = cut_faces(wall, [loop])
    if why is not None:
        why.append([(type(e.Curve).__name__, round(e.Length, 1)) for e in profile])
        why.append([(type(f.Surface).__name__, round(f.Area, 1),
                     round(f.distToShape(loop)[0], 5),
                     round(min(part.distToShape(Part.Vertex(p))[0]
                               for p, _ in samples(f, 3)), 4)) for f in pieces])
    inside = []
    for piece in pieces:
        if piece.distToShape(loop)[0] > 1e-4:
            continue
        pts = [p for p, _ in samples(piece, 3)]
        if all(part.distToShape(Part.Vertex(p))[0] > 1e-3 for p in pts):
            inside.append(piece)
    # Keep only pieces closed in by the loop: every edge is on the loop or is
    # shared with another kept piece.
    while True:
        drop = []
        for i, piece in enumerate(inside):
            for e in piece.Edges:
                if getattr(e, "Degenerated", False) or e.Length < 1e-7:
                    continue
                if any(e.isSame(x) for j, other in enumerate(inside) if j != i
                       for x in other.Edges):
                    continue
                m = e.valueAt((e.FirstParameter + e.LastParameter) / 2)
                if loop.distToShape(Part.Vertex(m))[0] > 1e-4:
                    drop.append(i)
                    break
        if not drop:
            break
        inside = [p for i, p in enumerate(inside) if i not in drop]
    if not inside:
        if why is not None:
            why.append(6)
        return None
    cap = join(inside, 1e-4)
    edge = sum(e.Length for e in loop.Edges)
    free = Part.makeCompound(cap.Faces)
    rim = sum(e.Length for e in free.Edges
              if sum(1 for f in cap.Faces for x in f.Edges if x.isSame(e)) == 1)
    if abs(rim - edge) > 0.02 * edge and abs(cap.BoundBox.DiagonalLength -
                                             loop.BoundBox.DiagonalLength) > 0.05 * edge:
        if why is not None:
            why += [7, rim, edge, cap.BoundBox, [(type(f.Surface).__name__, round(f.Area, 1))
                                                 for f in inside]]
        return None
    return cap


def wall_faces(faces, tol=1e-4):
    """The faces that turn about the axis most of them share, and flat faces
    square to it. The other faces, such as the sides of a slot, are left out."""
    axes = []
    for face in faces:
        found = revolution_axis([face], tol)
        if found is not None:
            axes.append(found)
    best, count = None, 0
    for p, d in axes:
        n = sum(1 for q, e in axes if abs(abs(d.dot(e)) - 1) < tol
                and ((q - p) - d * (q - p).dot(d)).Length < tol * 100)
        if n > count:
            best, count = (p, d), n
    if best is None:
        return []
    p, d = best
    out = []
    for face in faces:
        name = face.Surface.__class__.__name__
        if name == "Plane":
            if abs(abs(unit(face.Surface.Axis).dot(d)) - 1) < tol:
                out.append(face)
            continue
        found = revolution_axis([face], tol)
        if found is not None:
            q, e = found
            if abs(abs(d.dot(e)) - 1) < tol and ((q - p) - d * (q - p).dot(d)).Length \
                    < tol * 100:
                out.append(face)
    return out


def shut_off(loop, faces, edges, cavity=(), core=()):
    """Surface that closes an opening of the part.

    Flat when the loop is flat. When the wall around the opening was made by
    revolving, the surface follows that wall exactly. Otherwise a curved patch.
    edges is the EdgeMap of faces.
    """
    wire = loop if loop.isClosed() else Part.Wire(Part.sortEdges(loop.Edges)[0])
    if wire.isClosed() and wire.findPlane() is not None:
        return Part.Face(wire)
    beside, every = set(), True
    for e in wire.Edges:
        entry = edges.find(e)
        found = set(entry[1]) if entry else set()
        beside |= found
        every = every and bool(found)
    if every:
        wall = wall_faces([faces[i] for i in sorted(beside)])
        if wall:
            box = wire.BoundBox
            box.enlarge(1.0)
            near = Part.makeCompound([f for f in faces if f.BoundBox.intersect(box)])
            try:
                cap = revolved_cap(wire, wall, near)
            except Exception:  # an unusual wall: fall back to the patch
                cap = None
            if cap is not None:
                return cap
    return fill(wire.Edges)


def fill(edges):
    """Patch over a closed loop: flat when possible, otherwise curved."""
    wire = Part.Wire(Part.sortEdges(edges)[0])
    if wire.isClosed() and len(Part.sortEdges(edges)) == 1:
        if wire.findPlane() is not None:
            return Part.Face(wire)
    return filled(edges)


def join(shapes, tol):
    faces = [f for s in shapes for f in s.Faces]
    if not faces:
        raise ValueError("There are no faces to join.")
    out = Part.makeCompound(faces)
    out.sewShape(tol)
    return out


def cross_cut(first, second):
    """Cut two sets of faces with each other. Returns (pieces, pieces)."""
    faces = list(first) + list(second)
    _, parts = faces[0].generalFuse(faces[1:], 1e-5)
    out = []
    for face, pieces in zip(faces, parts):
        out.append([f for p in pieces for f in p.Faces] or [face])
    n = len(first)
    return ([f for x in out[:n] for f in x], [f for x in out[n:] for f in x])


def piece_sides(pieces, tool):
    """+1 or -1 for each piece: the side of the tool that it lies on."""
    sheet = Part.makeCompound(list(tool))
    near = [set() for _ in pieces]
    for edge, users, _ in EdgeMap(pieces).entries():
        if len(set(users)) < 2:
            continue
        if all(sheet.distToShape(Part.Vertex(p))[0] < 1e-4
               for p, _ in edge_stations(edge, (0.2, 0.5, 0.8))):
            continue  # this edge is the cut
        for i in users:
            near[i].update(j for j in users if j != i)
    out = [1] * len(pieces)
    for group in logic.components(range(len(pieces)), near):
        touching = [i for i in group if pieces[i].distToShape(sheet)[0] < 1e-4]
        best = None
        for i in touching or group:
            for p, _ in samples(pieces[i], 5):
                gap, points, info = sheet.distToShape(Part.Vertex(p))
                if gap < 1e-5 or (best is not None and gap >= best[0]):
                    continue
                for (q, _), facts in zip(points, info):
                    if facts[0] == "Face":
                        n = sheet.Faces[facts[1]].normalAt(*facts[2])
                        best = (gap, 1 if (p - q).dot(n) > 0 else -1)
                        break
        for i in group:
            out[i] = best[1] if best else 1
    return out


def halves_of(pieces, tool, before, name="The surface"):
    """{1: faces, -1: faces} on the two sides of a tool."""
    sides = piece_sides(pieces, tool)
    out = {k: [f for f, s in zip(pieces, sides) if s == k] for k in (1, -1)}
    if len(pieces) <= before or not out[1] or not out[-1]:
        raise ValueError("%s is not cut completely by the other one. The cutting "
                         "surface must reach past it on every side." % name)
    return out


def split_surface(source, tool):
    a, b = source.Faces, tool.Faces
    return halves_of(cut_faces(a, b), b, len(a), "The surface to split")


def outer_side(halves):
    """The side that reaches farthest, then the larger one."""
    def reach(k):
        c = Part.makeCompound(halves[k])
        return round(c.BoundBox.DiagonalLength, 3), c.Area, k
    return max(halves, key=reach)


def trim_parts(first, second):
    """({side: faces} of the first, the same of the second surface)."""
    a, b = first.Faces, second.Faces
    pa, pb = cross_cut(a, b)
    return (halves_of(pa, b, len(a), "The first surface"),
            halves_of(pb, a, len(b), "The second surface"))


def larger_side(halves):
    return max(halves, key=lambda k: sum(f.Area for f in halves[k]))


def sweepable(edges, direction):
    """Edges without straight ones along the direction, which make no face."""
    d, out = unit(direction), []
    for e in edges:
        a, b = ends(e)
        along = e.Curve.__class__.__name__ in ("Line", "LineSegment") \
            and (b - a).cross(d).Length < 1e-6 * max(e.Length, 1.0)
        if not along:
            out.append(e)
    if not out:
        raise ValueError("The edges run along the direction, so they make no "
                         "surface. Choose another direction.")
    return out


def extrude_edges(edges, direction, length, symmetric=False):
    edges = sweepable(edges, direction)
    way = unit(direction) * length
    faces = []
    for e in edges:
        if symmetric:
            e = e.copy()
            e.translate(way * -1)
        faces += e.extrude(way * (2 if symmetric else 1)).Faces
    return join(faces, 1e-4)


def extrude_to_plane(edges, direction, point, normal, symmetric=False):
    """Extrude along direction up to a plane; symmetric goes as far back too."""
    edges = sweepable(edges, direction)
    d, n = unit(direction), unit(normal)
    slope = d.dot(n)
    if abs(slope) < 1e-6:
        raise ValueError("The direction runs along this plane and never meets it.")

    def gap(p):
        return (point - p).dot(n) / slope
    gaps = [gap(p) for e in edges for p in e.discretize(9)]
    if max(map(abs, gaps)) < 1e-6:
        raise ValueError("The edges already lie in this plane.")
    if min(gaps) < -1e-6 and max(gaps) > 1e-6:
        raise ValueError("The plane crosses the edges. Choose a plane on one side.")
    if max(gaps) - min(gaps) < 1e-6:
        return extrude_edges(edges, d * (1 if gaps[0] > 0 else -1), abs(gaps[0]),
                             symmetric)
    faces = []
    for e in edges:
        _, end = affine_edge(e, lambda p: p + d * gap(p))
        start = (affine_edge(e, lambda p: p - d * gap(p))[1] if symmetric
                 else affine_edge(e, lambda p: p)[0])
        faces += Part.makeRuledSurface(start, end).Faces
    return join(faces, 1e-4)


def extrude_to_face(edges, direction, limit):
    """Extrude up to a curved face, towards the side where the face is."""
    edges = sweepable(edges, direction)
    d = unit(direction)
    box = Part.makeCompound(list(edges) + [limit]).BoundBox
    reach = box.DiagonalLength * 1.5 + 1
    for way in (d * reach, d * -reach):
        kept = []
        for e in edges:
            middle = Part.Vertex(edge_stations(e, [0.5])[0][0])
            far = middle.copy()
            far.translate(way)
            for piece in cut_faces(e.extrude(way).Faces, [limit]):
                if piece.distToShape(middle)[0] < 1e-5:
                    if piece.distToShape(far)[0] < 1e-5:
                        kept = None
                        break
                    kept.append(piece)
            if kept is None:
                break
        if kept:
            return join(kept, 1e-4)
    raise ValueError("The extrusion does not meet this face completely. Choose a "
                     "larger face or a plane.")


# ------------------------------------------------------- choosing edges

def edge_numbers(shape):
    """Function that gives the number (from 0) of an edge in shape."""
    table = {}
    for i, e in enumerate(shape.Edges):
        table.setdefault(e.hashCode(), []).append((e, i))

    def find(edge):
        for e, i in table.get(edge.hashCode(), []):
            if e.isSame(edge):
                return i
        return None
    return find


def tangent_chain(shape, start, degrees=2.0):
    """Numbers of the edges that continue smoothly from edge number start."""
    edges = shape.Edges
    tips = []
    for e in edges:
        if getattr(e, "Degenerated", False) or e.Length < 1e-9:
            tips.append(())
            continue
        (p, a), (q, b) = edge_stations(e, (0.0, 1.0))
        tips.append(((p, a * -1), (q, b)))  # both point out of the edge
    find, users = edge_numbers(shape), {}
    for i, face in enumerate(shape.Faces):
        for e in face.Edges:
            users.setdefault(find(e), set()).add(i)
    limit, chain = math.cos(math.radians(degrees)), [start]
    for side in (1, 0):
        now, end = start, side
        while True:
            point, way = tips[now][end]
            found = []
            for j, tip in enumerate(tips):
                if j in chain:
                    continue
                for k, (p, out) in enumerate(tip):
                    if (p - point).Length < 1e-5 and -way.dot(out) > limit:
                        shared = users.get(now, set()) & users.get(j, set())
                        found.append((not shared, way.dot(out), j, 1 - k))
            if not found:
                break
            _, _, now, end = min(found)
            chain.append(now)
    return sorted(chain)


def face_loops(shape, face):
    """[(text, edge numbers)] of the outer and inner loops of a face."""
    find, out = edge_numbers(shape), []
    outer = face.OuterWire
    inner = 0
    for wire in sorted(face.Wires, key=lambda w: not w.isSame(outer)):
        numbers = sorted({find(e) for e in wire.Edges} - {None})
        if wire.isSame(outer):
            text = "Outer loop"
        else:
            inner += 1
            text = "Inner loop %d" % inner
        out.append(("%s, %.1f mm" % (text, wire.Length), numbers))
    return out


def loops_through(shape, start):
    """Closed loops that use an edge: of its faces, or its smooth chain."""
    edge, options = shape.Edges[start], []

    def add(text, numbers):
        if all(numbers != n for _, n in options):
            options.append((text, numbers))
    chain = tangent_chain(shape, start)
    if Part.Wire(Part.sortEdges([shape.Edges[i] for i in chain])[0]).isClosed():
        add("Smooth loop", chain)
    for i, face in enumerate(shape.Faces):
        if any(e.isSame(edge) for e in face.Edges):
            for text, numbers in face_loops(shape, face):
                if start in numbers:
                    add("Face%d: %s" % (i + 1, text.lower()), numbers)
    if not shape.Faces:
        for group in sort_edges(shape.Edges):
            find = edge_numbers(shape)
            numbers = sorted({find(e) for e in group} - {None})
            if start in numbers:
                add("Connected line", numbers)
    return options


def edge_stations(edge, fractions):
    """(point, tangent) at each fraction of the edge's length."""
    out = []
    for f in fractions:
        p = edge.getParameterByLength(edge.Length * f)
        out.append((edge.valueAt(p), edge.tangentAt(p)))
    return out


def locate(edge, point, count=60):
    """(fraction, distance) of the edge point nearest to `point`."""
    def gap(f):
        return (edge_stations(edge, [f])[0][0] - point).Length
    best = min(range(count + 1), key=lambda i: gap(i / count))
    lo, hi = max(best - 1, 0) / count, min(best + 1, count) / count
    for _ in range(40):
        a, b = lo + (hi - lo) / 3, hi - (hi - lo) / 3
        if gap(a) < gap(b):
            hi = b
        else:
            lo = a
    f = min((0.0, 1.0, (lo + hi) / 2), key=gap)
    return f, gap(f)


def cross_tangent(face, point, tangent):
    """Direction that leaves the face across its edge, or None."""
    if face is None:
        return None
    u, v = face.Surface.parameter(point)
    c = tangent.cross(face.normalAt(u, v))
    if c.Length < 1e-9:
        return None
    c.normalize()
    step = max(face.BoundBox.DiagonalLength * 1e-3, 1e-4)
    if face.isPartOfDomain(*face.Surface.parameter(point + c * step)):
        c = c * -1
    return c


def ends(edge):
    return [p for p, _ in edge_stations(edge, (0.0, 1.0))]


def guide_fit(guide, first, second):
    """(total gap, guide is reversed, place on first, place on second)."""
    a, b = ends(guide)
    options = []
    for rev, p, q in ((False, a, b), (True, b, a)):
        f, g1 = locate(first, p)
        s, g2 = locate(second, q)
        options.append((g1 + g2, rev, f, s))
    return min(options)


def arrange(edges, tol):
    """Choose the main pair of edges; the other one or two become guides.

    The order of selection does not matter. Returns None when no pair fits,
    as for a triangle of three edges.
    """
    best = None
    for i, j in itertools.combinations(range(len(edges)), 2):
        pi, pj = ends(edges[i]), ends(edges[j])
        if min((p - q).Length for p in pi for q in pj) < tol:
            continue
        fits = [(k, guide_fit(edges[k], edges[i], edges[j]))
                for k in range(len(edges)) if k not in (i, j)]
        cost = max([f[0] for _, f in fits] + [0.0])
        if best is None or cost < best[0] - tol:
            best = (cost, i, j, fits)
    return best


def blend_grid(main, guides, tangent=True, tension=1.0, across=15, along=31):
    """Points of the blend. main: [(edge, face)] * 2; guides: from guide_fit."""
    (edge1, face1), (edge2, face2) = main
    a, b = ends(edge1), ends(edge2)
    if guides:
        # The guides say which points of the two edges belong together.
        flip = guides[0][1][3] > 0.5
        if len(guides) == 2:
            g, h = sorted((f[2], f[3]) for _, f in guides)
            flip = g[1] > h[1]
        elif abs(guides[0][1][2] - 0.5) < 0.25:
            flip = ((a[0] - b[0]).Length + (a[1] - b[1]).Length
                    > (a[0] - b[1]).Length + (a[1] - b[0]).Length)
        elif guides[0][1][2] > 0.5:
            flip = not flip
    else:
        flip = ((a[0] - b[0]).Length + (a[1] - b[1]).Length
                > (a[0] - b[1]).Length + (a[1] - b[0]).Length)
    marks = sorted((f[2], 1 - f[3] if flip else f[3], e, f[1]) for e, f in guides)
    pairs = [(m[0], m[1]) for m in marks]
    if not pairs or pairs[0][0] > 0.01:
        pairs.insert(0, (0.0, 0.0))
    if pairs[-1][0] < 0.99:
        pairs.append((1.0, 1.0))
    if any(q[0] - p[0] < 1e-3 or q[1] - p[1] < 1e-3
           for p, q in zip(pairs, pairs[1:])):
        raise ValueError("The cross curves must meet the two main curves at "
                         "matching, separate places.")
    low, high = pairs[0][0], pairs[-1][0]
    stops = [low + (high - low) * i / (along - 1) for i in range(along)]
    for m in marks:  # the surface passes exactly through each guide
        k = min(range(along), key=lambda i: abs(stops[i] - m[0]))
        stops[k] = m[0]
    second = [logic.piecewise(s, pairs) for s in stops]
    sa = edge_stations(edge1, stops)
    sb = edge_stations(edge2, [1 - s if flip else s for s in second])
    times = [i / (across - 1.0) for i in range(across)]

    def row(p, tp, q, tq):
        span = q - p
        m0 = m1 = span
        if tangent:
            c0, c1 = cross_tangent(face1, p, tp), cross_tangent(face2, q, tq)
            if c0 is not None:
                m0 = c0 * (span.Length * tension)
            if c1 is not None:
                m1 = c1 * (-span.Length * tension)
        return [p * (2 * t**3 - 3 * t**2 + 1) + m0 * (t**3 - 2 * t**2 + t)
                + q * (3 * t**2 - 2 * t**3) + m1 * (t**3 - t**2) for t in times]

    grid = [row(p, tp, q, tq) for (p, tp), (q, tq) in zip(sa, sb)]
    shifts = []
    for at, _, edge, rev in marks:
        base = grid[stops.index(at)]
        pts = [p for p, _ in edge_stations(edge, [1 - t if rev else t for t in times])]
        d = [p - q for p, q in zip(pts, base)]
        # keep the main edges exact even when the guide misses them slightly
        d = [v - d[0] * (1 - t) - d[-1] * t for v, t in zip(d, times)]
        shifts.append((at, d))
    places = [at for at, _ in shifts]
    for s, line in zip(stops, grid):
        for at, d in shifts:
            w = logic.guide_weight(s, at, places)
            for i in range(across):
                line[i] = line[i] + d[i] * w
    return grid


def blend(sides, tangent=True, tension=1.0):
    """Surface through two, three or four edges. sides: [(edge, face or None)]."""
    edges = [e for e, _ in sides]
    if not 2 <= len(edges) <= 4:
        raise ValueError("Select two, three or four curves.")
    size = max(e.Length for e in edges)
    tol = max(size * 5e-3, 1e-3)
    found = arrange(edges, tol)
    if found is None:
        if len(edges) == 3:
            return filled(edges)
        raise ValueError("The curves touch each other. Use Fill here.")
    cost, i, j, fits = found
    if cost > tol:
        raise ValueError("The third and fourth curve must start on one main "
                         "curve and end on the other. Gap: %.3f mm." % cost)
    grid = blend_grid((sides[i], sides[j]), [(edges[k], f) for k, f in fits],
                      tangent, tension)
    surface = Part.BSplineSurface()
    surface.interpolate(grid)
    return surface.toShape()


# ---------------------------------------------------------------- layout

def turned(shape, rotation, about):
    """Rotated copy with the rotation worked into the geometry."""
    out = shape.copy()
    out.Placement = App.Placement(V(), rotation, about) * out.Placement
    return bake(out)


def mirrored(shape, point, normal):
    solids = []
    for solid in bake(shape).Solids:
        out = bake(solid.mirror(point, normal))
        out = out.Solids[0]
        if out.Volume < 0:
            out.reverse()
        solids.append(out)
    return solids[0] if len(solids) == 1 else Part.makeCompound(solids)


def positioned(shape, angles, move, reference=None, measure="Centre to centre",
               level="Keep"):
    """Turn a part about its centre, then place it beside another part.

    angles and move are (x, y, z). Without a reference the part moves from where
    it is. 'Gap' measures the free space between the bounding boxes.
    """
    turn = App.Rotation(V(1, 0, 0), angles[0])
    turn = App.Rotation(V(0, 1, 0), angles[1]) * turn
    turn = App.Rotation(V(0, 0, 1), angles[2]) * turn
    out = turned(shape, turn, shape.BoundBox.Center)
    if reference is None:
        return bake(moved(out, *move))
    a, b = reference.BoundBox, out.BoundBox
    shift = a.Center - b.Center
    sizes = ((a.XLength, b.XLength), (a.YLength, b.YLength))
    step = list(move)
    if measure == "Gap between parts":
        for i in (0, 1):
            if abs(step[i]) > 1e-9:
                step[i] += math.copysign(sum(sizes[i]) / 2, step[i])
    z = {"Align bottoms": a.ZMin - b.ZMin, "Align tops": a.ZMax - b.ZMax,
         "Align centres": shift.z}.get(level, 0.0)
    return bake(moved(out, shift.x + step[0], shift.y + step[1], z + step[2]))


def layout(shapes, spots, direction):
    """Copies of a group of parts. spots come from logic.layout_spots.

    Each spot is (x, y, degrees, mirror axis or ''), measured from the centre of
    the group, in the plane square to the pull direction.
    """
    frame = App.Rotation(V(0, 0, 1), unit(direction))
    solids = [s for shape in shapes for s in bake(shape).Solids]
    center = Part.makeCompound(solids).BoundBox.Center
    out = []
    for x, y, degrees, mirror in spots:
        for solid in solids:
            new = solid
            if mirror:
                normal = V(1, 0, 0) if mirror == "X" else V(0, 1, 0)
                new = mirrored(new, center, frame.multVec(normal))
            turn = App.Rotation(unit(direction), degrees)
            new = turned(new, turn, center)
            step = frame.multVec(V(x, y, 0))
            out += bake(moved(new, step.x, step.y, step.z)).Solids
    for i, j in itertools.combinations(range(len(out)), 2):
        if i // len(solids) != j // len(solids) or len(shapes) > 1:
            a, b = out[i].BoundBox, out[j].BoundBox
            if a.intersect(b) and out[i].common(out[j]).Volume > 1e-6:
                raise ValueError("Some parts overlap. Increase the distance.")
    return out[0] if len(out) == 1 else Part.makeCompound(out)


def layout_matrices(shapes, spots, direction):
    """The movement of every copy that layout() makes, as matrices."""
    d = unit(direction)
    frame = App.Rotation(V(0, 0, 1), d)
    center = Part.makeCompound([s for shape in shapes
                                for s in bake(shape).Solids]).BoundBox.Center
    out = []
    for x, y, degrees, mirror in spots:
        move = App.Placement(frame.multVec(V(x, y, 0)), App.Rotation())
        turn = App.Placement(V(), App.Rotation(d, degrees), center)
        m = (move * turn).toMatrix()
        if mirror:
            n = frame.multVec(V(1, 0, 0) if mirror == "X" else V(0, 1, 0))
            m = m * mirror_matrix(center, n)
        out.append(m)
    return out


def mirror_matrix(point, n):
    a = 2 * point.dot(n)
    return App.Matrix(1 - 2 * n.x * n.x, -2 * n.x * n.y, -2 * n.x * n.z, a * n.x,
                      -2 * n.y * n.x, 1 - 2 * n.y * n.y, -2 * n.y * n.z, a * n.y,
                      -2 * n.z * n.x, -2 * n.z * n.y, 1 - 2 * n.z * n.z, a * n.z,
                      0, 0, 0, 1)


def relocated(shape, matrix):
    """Copy of a surface or curve moved, turned or mirrored by a matrix."""
    out = bake(shape)
    if matrix.determinant() < 0:
        out = bake(out.mirror(V(), V(1, 0, 0)))
        matrix = matrix * mirror_matrix(V(), V(1, 0, 0))
    out = out.copy()
    out.transformShape(matrix, True)
    return out


def home_copy(shapes, part, matrices, direction):
    """Number of the cavity where surfaces were made: the one they touch."""
    d = unit(direction)
    tool = Part.makeCompound(list(shapes))
    each = len(part.Solids) // len(matrices)

    def rank(k):
        own = Part.makeCompound(part.Solids[k * each:(k + 1) * each])
        gap = own.BoundBox.Center - tool.BoundBox.Center
        return (round(own.distToShape(tool)[0], 2),
                round((gap - d * gap.dot(d)).Length, 3), k)
    return min(map(rank, range(len(matrices))))[2]


def solid_key(solid, mirrored):
    """Same for solids that are copies of each other, wherever they lie."""
    m = solid.MatrixOfInertia
    a = [[m.A11, m.A12, m.A13], [m.A21, m.A22, m.A23], [m.A31, m.A32, m.A33]]
    # Invariants of the inertia matrix do not change when the solid is moved.
    trace = a[0][0] + a[1][1] + a[2][2]
    minors = (a[0][0] * a[1][1] - a[0][1] * a[1][0] + a[0][0] * a[2][2]
              - a[0][2] * a[2][0] + a[1][1] * a[2][2] - a[1][2] * a[2][1])
    size = max(solid.Volume, 1e-9)
    return (solid.Volume, solid.Area, trace / size, minors / size ** 2,
            len(solid.Faces), mirrored)


def same_key(a, b, tol=1e-4):
    return a[4:] == b[4:] and all(
        abs(x - y) <= tol * max(abs(x), abs(y), 1e-9) for x, y in zip(a[:4], b[:4]))


def symmetric(solid):
    """True when the solid is its own mirror image, so left and right are one."""
    p = solid.PrincipalProperties
    c = solid.CenterOfMass
    for axis in ("FirstAxisOfInertia", "SecondAxisOfInertia", "ThirdAxisOfInertia"):
        other = bake(solid.mirror(c, p[axis]))
        if abs(solid.common(other).Volume - solid.Volume) < 1e-4 * solid.Volume:
            return True
    return False


def one_of_each(solids, cavities=(), moves=()):
    """One solid of each kind; the one in the lowest cavity number is kept.

    cavities are the shapes of each cavity and moves the matrices from the first
    cavity to each. A piece of another cavity is brought back to the first one
    to find its kind. A piece of a mirrored cavity is the opposite hand, which
    is another kind unless the piece is symmetric.
    """
    def cavity(solid):
        if not cavities:
            return 0
        c = solid.BoundBox.Center
        return min(range(len(cavities)), key=lambda k: (
            cavities[k].distToShape(Part.Vertex(c))[0], k))

    def same(a, b):
        if not same_key(solid_key(a, False), solid_key(b, False), 1e-3):
            return False
        if not moves:
            return True
        if not a.BoundBox.intersect(b.BoundBox):
            return False
        return abs(a.common(b).Volume - a.Volume) < 1e-4 * a.Volume
    found = []  # (solid at home, opposite hand, solid)
    for solid in sorted(solids, key=cavity):
        k = cavity(solid)
        home = relocated(solid, moves[k].inverse()) if moves else solid
        flip = bool(moves) and moves[k].determinant() < 0 and not symmetric(solid)
        if not any(f == flip and same(home, old) for old, f, _ in found):
            found.append((home, flip, solid))
    out = [s for _, _, s in found]
    return out[0] if len(out) == 1 else Part.makeCompound(out)


def group_size(shapes, direction):
    """Size of a group of parts across the pull direction."""
    turn = App.Placement(V(), App.Rotation(V(0, 0, 1), unit(direction)))
    local = Part.makeCompound([bake(s) for s in shapes]).copy()
    local.transformShape(turn.inverse().toMatrix(), True)
    return local.BoundBox.XLength, local.BoundBox.YLength


# ------------------------------------------------------------------ mold

def workpiece(shape, kind, mx, my, up, down, direction):
    """Block around the part. Margins up/down follow the pull direction."""
    d = unit(direction)
    place = App.Placement(V(0, 0, 0), App.Rotation(V(0, 0, 1), d))
    local = shape.copy()
    local.transformShape(place.inverse().toMatrix(), True)
    b = local.BoundBox
    if kind == "Cylinder":
        r = (b.XLength**2 + b.YLength**2) ** 0.5 / 2 + max(mx, my)
        out = Part.makeCylinder(r, b.ZLength + up + down,
                                V(b.Center.x, b.Center.y, b.ZMin - down))
    else:
        out = Part.makeBox(b.XLength + 2 * mx, b.YLength + 2 * my,
                           b.ZLength + up + down,
                           V(b.XMin - mx, b.YMin - my, b.ZMin - down))
    out.transformShape(place.toMatrix(), True)
    return out


def envelope(faces, block, direction, margin):
    """Straight prism around faces, running along direction out of the block."""
    d = unit(direction)
    place = App.Placement(V(0, 0, 0), App.Rotation(V(0, 0, 1), d))
    inverse = place.inverse().toMatrix()
    local = Part.makeCompound(faces).copy()
    local.transformShape(inverse, True)
    b = local.BoundBox
    outer = block.copy()
    outer.transformShape(inverse, True)
    start = round(b.ZMin, 4)
    out = Part.makeBox(b.XLength + 2 * margin, b.YLength + 2 * margin,
                       outer.BoundBox.ZMax + 1 - start,
                       V(b.XMin - margin, b.YMin - margin, start))
    out.transformShape(place.toMatrix(), True)
    return out


def side_core(block, part, env):
    """The slider or lifter: everything in the envelope that is not the part."""
    out = block.cut(part).common(env)
    if not out.Solids or out.Volume < 1e-6:
        raise ValueError("The slider or lifter is empty. Check its faces and "
                         "direction.")
    return out.Solids[0] if len(out.Solids) == 1 else out


def signature(sub):
    """Describe a face or edge so it can be found again in a changed part."""
    c = sub.CenterOfMass
    if sub.ShapeType == "Face":
        kind, size = sub.Surface.__class__.__name__, sub.Area ** 0.5
        way = samples(sub, 3)[0][1]
    else:
        kind, size = sub.Curve.__class__.__name__, sub.Length
        way = edge_stations(sub, [0.5])[0][1]
    return (kind, (c.x, c.y, c.z), (way.x, way.y, way.z), size)


def merge_block(shape):
    """One block from an imported shape, also when it holds several plates."""
    solids = shape.Solids
    if not solids:
        raise ValueError("The imported workpiece is not a solid.")
    out = solids[0].copy()
    if len(solids) > 1:
        out = out.fuse(solids[1:]).removeSplitter()
    return out


def moved(shape, x, y, z):
    out = shape.copy()
    out.translate(V(x, y, z))
    return out


def closed(shape):
    """Shape without its placement: mold parts in the closed position."""
    out = shape.copy()
    out.Placement = App.Placement()
    return out


def cutters(shapes, sources, direction):
    """Faces that cut. Sketches are extruded through along the direction."""
    d = unit(direction)
    out = []
    for shape in shapes:
        if shape.Faces:
            out += shape.Faces
            continue
        wire, box = main_wire(shape), Part.makeCompound(sources).BoundBox
        reach = box.DiagonalLength + (wire.BoundBox.Center - box.Center).Length + 10
        low = wire.copy()
        low.translate(d * -reach)
        out += low.extrude(d * (2 * reach)).Faces
    return out


def split_component(sources, tools, take, points=()):
    """Cut a component out of mold parts. Returns (component, [rests])."""
    component, rests = [], []
    for source in sources:
        rest = []
        for solid in source.Solids:
            pieces = solid.generalFuse(tools, 1e-4)[0].Solids
            if take == "Picked faces":
                mine = [any(p.isInside(q, 1e-4, False) for q in points)
                        for p in pieces]
            elif len(pieces) < 2:
                mine = [False] * len(pieces)
            else:
                big = max(range(len(pieces)), key=lambda i: pieces[i].Volume)
                mine = [(i == big) == (take == "Larger piece")
                        for i in range(len(pieces))]
            for piece, yes in zip(pieces, mine):
                (component if yes else rest).append(piece)
        rests.append(rest)
    if not component or not all(rests):
        raise ValueError(
            "The surface does not cut this mold part into two pieces.\n"
            "Check that the surface is joined without gaps and reaches past the "
            "mold part, or pick other faces of the component.")
    whole = component[0]
    if len(component) > 1:
        whole = whole.fuse(component[1:]).removeSplitter()
    return whole, [x[0] if len(x) == 1 else Part.makeCompound(x) for x in rests]


def inner_point(face):
    """A point just inside the solid behind a face."""
    center = face.CenterOfMass
    point, normal = min(samples(face), key=lambda q: (q[0] - center).Length)
    return point - normal * 0.01


def outside_volume(part, block):
    """Volume of the part that is not covered by the block."""
    rest = part.cut(block)
    return rest.Volume if rest.Solids else 0.0


def sized_workpiece(shape, kind, sx, sy, up, down, direction, height, center):
    """Block of an exact size. up/down are measured from the parting height."""
    d = unit(direction)
    place = App.Placement(V(0, 0, 0), App.Rotation(V(0, 0, 1), d))
    inverse = place.inverse()
    local = shape.copy()
    local.transformShape(inverse.toMatrix(), True)
    b = local.BoundBox
    c = inverse.multVec(center)
    if kind == "Cylinder":
        sy = sx
    limits = (c.x - sx / 2, c.x + sx / 2, c.y - sy / 2, c.y + sy / 2,
              height - down, height + up)
    problem = logic.check_block(
        (b.XMin, b.XMax, b.YMin, b.YMax, b.ZMin, b.ZMax), limits)
    if problem:
        raise ValueError("The part does not fit in this block. " + problem)
    if kind == "Cylinder":
        out = Part.makeCylinder(sx / 2, up + down, V(c.x, c.y, height - down))
        if local.cut(out).Volume > 1e-6 * local.Volume:
            raise ValueError("The corners of the part stick out of this cylinder.")
    else:
        out = Part.makeBox(sx, sy, up + down,
                           V(limits[0], limits[2], height - down))
    out.transformShape(place.toMatrix(), True)
    return out


def split_mold(block, part, parting, direction, envelopes=()):
    """Return {'Cavity': shape, 'Core': shape, 'Loose': [solids]}."""
    d = unit(direction)
    hollow = block.cut(part)
    if abs(hollow.Volume - block.Volume) < 1e-9 * block.Volume:
        raise ValueError("The part is not inside the workpiece.")
    for env in envelopes:
        hollow = hollow.cut(env)
    solids = hollow.Solids
    tools = [f for s in parting for f in s.Faces]
    result, _ = solids[0].generalFuse(solids[1:] + tools, 1e-4)
    reach = [[v.Point.dot(d) for v in s.Vertexes] for s in result.Solids]
    ref = [v.Point.dot(d) for v in block.Vertexes]
    names = logic.classify_pieces([(min(r), max(r)) for r in reach],
                                  min(ref), max(ref), 1e-3)
    groups = {logic.CAVITY: [], logic.CORE: [], "Loose": [], "Both": []}
    for name, solid in zip(names, result.Solids):
        groups[name].append(solid)
    if groups["Both"] or not groups[logic.CAVITY] or not groups[logic.CORE]:
        raise ValueError(
            "The parting surface does not cut the block into two halves.\n"
            "Check that:\n"
            "- the run-off reaches past every side of the workpiece\n"
            "- every through hole has a shut-off surface\n"
            "- there are no gaps between the parting surfaces")

    def pack(items):
        return items[0] if len(items) == 1 else Part.makeCompound(items)

    return {logic.CAVITY: pack(groups[logic.CAVITY]),
            logic.CORE: pack(groups[logic.CORE]), "Loose": groups["Loose"]}
