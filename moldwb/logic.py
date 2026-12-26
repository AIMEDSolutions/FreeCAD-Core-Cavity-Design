# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 Zaki ur Rahman

"""Decisions that need no CAD kernel, so they can be tested anywhere."""
import math

CAVITY, CORE, OTHER, VERTICAL = "Cavity", "Core", "Other", "Vertical"


def scale_factor(percent, formula="1 + S"):
    """Scale for a shrinkage in percent: 1.2 gives 1.012 with '1 + S'."""
    s = percent / 100.0
    if not -0.5 < s < 0.5:
        raise ValueError("Shrinkage must be between -50 and 50 percent.")
    return 1.0 + s if formula == "1 + S" else 1.0 / (1.0 - s)


def side_from_dots(dots, tol_degrees):
    """Side of one face from dot(normal, pull direction) at its sample points."""
    limit = math.sin(math.radians(tol_degrees))
    up, down = max(dots) > limit, min(dots) < -limit
    if up and down:
        return OTHER
    if up:
        return CAVITY
    if down:
        return CORE
    return VERTICAL


def resolve_vertical(sides, neighbours, preference):
    """Give each connected group of vertical faces to the side it touches.

    A group that touches both sides (outer walls, through holes) or neither
    goes to `preference`. Side walls of a window (they touch undercut faces but
    no cavity or core face) are undercuts too, and must not join inner walls
    to outer walls.
    """
    sides = [OTHER if side == VERTICAL
             and any(sides[j] == OTHER for j in neighbours[i])
             and not any(sides[j] in (CAVITY, CORE) for j in neighbours[i])
             else side for i, side in enumerate(sides)]
    out, seen = list(sides), set()
    for start, side in enumerate(sides):
        if side != VERTICAL or start in seen:
            continue
        group, stack, touched = [], [start], set()
        seen.add(start)
        while stack:
            i = stack.pop()
            group.append(i)
            for j in neighbours[i]:
                if sides[j] == VERTICAL:
                    if j not in seen:
                        seen.add(j)
                        stack.append(j)
                elif sides[j] in (CAVITY, CORE):
                    touched.add(sides[j])
        result = touched.pop() if len(touched) == 1 else preference
        for i in group:
            out[i] = result
    return out


def classify_pieces(extents, low, high, tol):
    """Name split solids from their (min, max) reach along the pull direction."""
    names = []
    for lo, hi in extents:
        bottom, top = lo <= low + tol, hi >= high - tol
        names.append("Both" if top and bottom else CAVITY if top
                     else CORE if bottom else "Loose")
    return names


def best_match(target, candidates, size, limit=0.1):
    """Index of the candidate most like target, or None.

    Each item is (kind, center xyz, direction xyz, measure). `size` is the
    part's diagonal, so the limit is relative to the part.
    """
    best, best_score = None, limit
    for i, (kind, center, way, measure) in enumerate(candidates):
        # A scale that differs per axis turns planes and circles into splines.
        other = kind != target[0]
        if other and not (kind.startswith("BSpline")
                          or target[0].startswith("BSpline")):
            continue
        dot = abs(sum(a * b for a, b in zip(way, target[2])))
        if dot < 0.8:
            continue
        score = math.dist(center, target[1]) / size + 0.2 * (1 - dot)
        score += 0.05 * abs(measure - target[3]) / max(measure, target[3], 1e-9)
        score += 0.02 if other else 0.0
        if score < best_score:
            best, best_score = i, score
    return best


def smooth(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def guide_weight(s, at, others):
    """Influence of a guide curve at `at`: 1 there, 0 at other guides and ends."""
    left = max([o for o in others if o < at] + [0.0])
    right = min([o for o in others if o > at] + [1.0])
    if abs(s - at) < 1e-9:
        return 1.0
    if s < at:
        return smooth((s - left) / (at - left))
    return smooth((right - s) / (right - at))


def piecewise(x, pairs):
    """Linear interpolation through sorted (x, y) pairs."""
    for (x0, y0), (x1, y1) in zip(pairs, pairs[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pairs[-1][1]


def file_name(label):
    """A safe file name from an object label, in any language."""
    name = "".join(c if c.isalnum() or c in " ._-" else "_" for c in label)
    return name.strip(" .") or "part"


def types_changed(old, new):
    """True when the faces are different, not just rewritten as splines."""
    return len(old) != len(new) or any(
        a != b and not a.startswith("BSpline") and not b.startswith("BSpline")
        for a, b in zip(old, new))


MAIN, PULL, SIDE, LIFTER = "Main", "Pull", "Side", "Lifter"


def loop_normal(points):
    """Area vector of a closed loop of (x, y, z) points (Newell's method)."""
    n = [0.0, 0.0, 0.0]
    for (x0, y0, z0), (x1, y1, z1) in zip(points, points[1:] + points[:1]):
        n[0] += (y0 - y1) * (z0 + z1) / 2
        n[1] += (z0 - z1) * (x0 + x1) / 2
        n[2] += (x0 - x1) * (y0 + y1) / 2
    return tuple(n)


def opening_kind(normal, direction):
    """Pull when the opening faces the pull direction within 45 degrees.

    Openings in drafted or leaning walls still count as Side.
    """
    size = math.sqrt(sum(a * a for a in normal)) or 1.0
    along = abs(sum(a * b for a, b in zip(normal, direction))) / size
    return PULL if along > 0.7071 else SIDE


def components(members, neighbours):
    """Connected groups inside a set of face numbers."""
    left, out = set(members), []
    while left:
        stack, group = [left.pop()], set()
        while stack:
            i = stack.pop()
            group.add(i)
            near = neighbours[i] & left
            left -= near
            stack += near
        out.append(group)
    return out


def check_block(part, block):
    """Error text when the part sticks out of the block, else ''.

    Both are (x min, x max, y min, y max, z min, z max) in the pull frame.
    """
    names = ("X", "X", "Y", "Y", "core side", "cavity side")
    out = []
    for i, name in enumerate(names):
        short = block[i] - part[i] if i % 2 == 0 else part[i] - block[i]
        if short > -1e-6:
            text = "%s: %.2f mm too small" % (name, max(short, 0))
            if text not in out:
                out.append(text)
    return "; ".join(out)


def hull(points):
    """Convex outline of (x, y) points."""
    pts = sorted(set((round(x, 6), round(y, 6)) for x, y in points))
    if len(pts) < 3:
        return pts

    def half(row):
        out = []
        for p in row:
            while len(out) > 1 and (
                    (out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                    - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]
    return half(pts) + half(pts[::-1])


def hulls_overlap(a, b, tol=1e-6):
    """False when a straight line separates the two outlines."""
    for shape in (a, b):
        for (x0, y0), (x1, y1) in zip(shape, shape[1:] + shape[:1]):
            nx, ny = y1 - y0, x0 - x1
            size = math.hypot(nx, ny)
            if size < 1e-12:
                continue
            pa = [(x * nx + y * ny) / size for x, y in a]
            pb = [(x * nx + y * ny) / size for x, y in b]
            if max(pa) <= min(pb) + tol or max(pb) <= min(pa) + tol:
                return False
    return True


def overlapping(outlines):
    """Neighbour sets of the outlines that overlap."""
    near = [set() for _ in outlines]
    for i, a in enumerate(outlines):
        for j in range(i):
            if hulls_overlap(a, outlines[j]):
                near[i].add(j)
                near[j].add(i)
    return near


ONCE, PAIR, GRID, CIRCLE = ("No copies", "Pair", "Rectangular", "Circular")
SAME, TURN, MIRROR = ("Same", "Turned", "Mirrored")


def layout_spots(kind, size, count=(2, 1), step=(0, 0), gap=True, facing=TURN,
                 angle=180.0, axis="X", number=4, radius=100.0, full=True,
                 between=45.0, start=0.0, follow=True):
    """[(x, y, degrees, mirror axis)] of every copy; the first one stays.

    size is (x, y) of one part. With gap, step is the free space between parts,
    else it is the distance of their centres.
    """
    if kind == ONCE:
        return [(0.0, 0.0, 0.0, "")]
    if kind == CIRCLE:
        if full:
            between = 360.0 / number
        elif between * number > 360 + 1e-6:
            raise ValueError("%d parts at %g degrees need more than a full circle."
                             % (number, between))
        out = []
        a0 = math.radians(start)
        for i in range(number):
            a = a0 + math.radians(between * i)
            out.append((radius * (math.cos(a) - math.cos(a0)),
                        radius * (math.sin(a) - math.sin(a0)),
                        between * i if follow else 0.0, ""))
        return out
    if kind == PAIR:
        count = (2, 1) if axis == "X" else (1, 2)
    pitch = []
    for i in (0, 1):
        own = size[i]
        if kind == PAIR and facing == TURN and gap:  # room for the turned copy
            a = math.radians(angle)
            other = (abs(size[i] * math.cos(a)) + abs(size[1 - i] * math.sin(a)))
            own = (size[i] + other) / 2
        pitch.append(step[i] + own if gap else step[i])
    out = []
    for row in range(count[1]):
        for col in range(count[0]):
            second = col % 2 if kind == PAIR and axis == "X" else row % 2
            out.append((col * pitch[0], row * pitch[1],
                        angle if second and facing == TURN else 0.0,
                        axis if kind == PAIR and second and facing == MIRROR
                        else "Y" if second and facing == MIRROR else ""))
    return out


def turned(old, new):
    """True when faces now point elsewhere, as after turning a part over."""
    return len(old) != len(new) or any(abs(a - b) > 0.2 for a, b in zip(old, new))


def pick_target(tag, label, found):
    """Index of an exported object in its file. found: [(tag, label)]."""
    for i, (t, _) in enumerate(found):
        if tag and t == tag:
            return i
    for i, (_, name) in enumerate(found):
        if name == label:
            return i
    return 0 if len(found) == 1 else None
