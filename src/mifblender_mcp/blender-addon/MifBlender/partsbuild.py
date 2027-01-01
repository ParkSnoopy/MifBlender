# Copyright 2026 Mifsopo. All Rights Reserved.
"""build_parts(...) in run_python: turned, swept, boxed and lofted parts of one prop, closed and unwrapped, as one mesh.

WHY (2026-12-27): 13 of 16 measured builds in plain Python wrote a lathe, a sweep or a rounded box by hand, about 1,950 characters
each time, and the part they spent the most on was not the shape but its UV strips. The tools for one part a call were used in none
of 20 builds. So the shapes stay in the script, as rows of a list, and the closing, the winding and the unwrap are done here:

    legs = [dict(kind='turned', a=(x, y, 0), b=(x, y, .45), profile=[(0, .016), (.3, .022), (1, .018)], material='Oak') for ...]
    o = build_parts('Chair', legs + [dict(kind='box', size=(.42, .40, .03), at=(0, 0, .46), bevel=.004, material='Oak'),
                                     dict(kind='swept', path=points, section=.008, material='Iron')])

Every part is one closed loose piece with its faces out, so texels(o).part is its place in the list. A UV island is a strip along the
part, a disc or a flat side, all at one scale (a row's `detail` makes its islands larger), packed into the tile. Two attributes on
the face corners hold the place on the part in scene units: `along` its length and `around` it.
"""
from __future__ import annotations

import math

import bpy
from mathutils import Euler, Matrix, Vector
from mathutils.geometry import normal as poly_normal

from .ops_common import MifOpError

KINDS = {
    "turned": ({"a", "b", "profile"}, {"segments", "open"}),
    "swept": ({"path", "section"}, {"scale", "closed", "up", "segments", "twist"}),
    "box": ({"size"}, {"at", "rot", "bevel"}),
    "loft": ({"rings"}, {"closed", "open"}),
}
COMMON = {"kind", "material", "detail", "name", "sharp"}
POLE = 1e-7                 # a ring narrower than this is one vertex
STRIP_RATIO = 1.8           # a strip whose widest ring is this many times its narrowest starts anew, or its texture is stretched
FACES_MAX = 500000


class _Mesh:
    def __init__(self):
        self.v, self.f, self.uv, self.along, self.around, self.slot, self.isle, self.sharp = [], [], [], [], [], [], [], []
        self.isles = 0

    def isle_new(self):
        self.isles += 1
        return self.isles - 1

    def face(self, corners, uvs, places, isle, slot):
        self.f.append(tuple(corners))
        self.uv.append(uvs)
        self.along.append([p[0] for p in places])
        self.around.append([p[1] for p in places])
        self.isle.append(isle)
        self.slot.append(slot)


def _bad(k, row, text):
    raise MifOpError("build_parts: row %d%s: %s Nothing was made." % (k, " (%s)" % row["name"] if row.get("name") else "", text))


def _vec(k, row, key, n=3):
    try:
        v = Vector([float(x) for x in row[key]])
        if len(v) == n and all(math.isfinite(x) for x in v):
            return v
    except (TypeError, ValueError):
        pass
    return _bad(k, row, "%s is %d numbers, got %r." % (key, n, row[key]))


def _points(k, row, key, n, least):
    try:
        out = [Vector([float(x) for x in p]) for p in row[key]]
    except (TypeError, ValueError):
        out = []
    if len(out) < least or any(len(p) != n or not all(math.isfinite(x) for x in p) for p in out):
        _bad(k, row, "%s is a list of at least %d points of %d numbers." % (key, least, n))
    return out


def _frames(path, closed, up):
    """(point, x axis, y axis, tangent, miter axis, miter factor) along a path; the axes are carried on without a twist."""
    n = len(path)
    step = [(path[(i + 1) % n] - path[i]).normalized() for i in range(n if closed else n - 1)]
    tang, miter = [], []
    for i in range(n):
        a = step[i - 1] if closed or i else step[0]
        b = step[i % len(step)] if closed or i < n - 1 else step[-1]
        t = a + b
        t = t.normalized() if t.length > 1e-6 else a.copy()
        tang.append(t)
        out = b - a
        out -= t * out.dot(t)
        miter.append((out.normalized(), min(2.5, 1.0 / max(1e-6, a.dot(t)))) if out.length > 1e-6 else (None, 1.0))
    x = None
    if up is not None:
        x = up - tang[0] * up.dot(tang[0])
        x = None if x.length < 1e-4 else x.normalized()
    if x is None:
        x = tang[0].orthogonal().normalized()
    xs = [x]
    for i in range(1, n):
        x = tang[i - 1].rotation_difference(tang[i]) @ xs[-1]
        x = (x - tang[i] * x.dot(tang[i])).normalized()
        xs.append(x)
    if closed:                                              # what is left over at the end is spread over the loop
        last = tang[-1].rotation_difference(tang[0]) @ xs[-1]
        over = math.atan2(last.cross(xs[0]).dot(tang[0]), last.dot(xs[0]))
        xs = [Matrix.Rotation(over * i / n, 3, tang[i]) @ v for i, v in enumerate(xs)]
    return [(path[i], xs[i], tang[i].cross(xs[i]), tang[i]) + miter[i] for i in range(n)]


def _section(k, row, seg):
    s = row["section"]
    if isinstance(s, (int, float)) and not isinstance(s, bool):
        if not s > 0:
            _bad(k, row, "section, a radius, is above 0.")
        return [Vector((s * math.cos(2 * math.pi * j / seg), s * math.sin(2 * math.pi * j / seg))) for j in range(seg)], True
    if isinstance(s, (tuple, list)) and len(s) in (2, 3) and all(isinstance(x, (int, float)) for x in s):
        w, h, c = s[0] / 2, s[1] / 2, (s[2] if len(s) == 3 else 0.0)
        if not (w > 0 and h > 0 and 0 <= c < min(w, h)):
            _bad(k, row, "section (width, height, bevel) is above 0, the bevel under half the smaller one.")
        if not c:
            return [Vector(p) for p in ((-w, -h), (w, -h), (w, h), (-w, h))], False
        return [Vector(p) for p in ((-w + c, -h), (w - c, -h), (w, -h + c), (w, h - c), (w - c, h), (-w + c, h), (-w, h - c), (-w, -h + c))], False
    return _points(k, row, "section", 2, 3), False


def _strips(widths, heights, closed, limit):
    """Rows of a lofted part cut into UV strips: [[row, ...], ...]."""
    out, run, long, lo, hi = [], [], 0.0, None, None
    for i, h in enumerate(heights):
        pair = [w for w in (widths[i], widths[(i + 1) % len(widths)]) if w > POLE]
        a, b = (min(pair), max(pair)) if pair else (1.0, 1.0)
        lo2, hi2 = (min(lo, a), max(hi, b)) if run else (a, b)
        if run and (long + h > limit or hi2 > STRIP_RATIO * lo2):
            out.append(run)
            run, long, lo2, hi2 = [], 0.0, a, b
        run.append(i)
        long, lo, hi = long + h, lo2, hi2
    return out + ([run] if run else [])


def _loft(M, rings, closed, caps, slot, detail, limit, discs):
    """Rings of points, each the same count or one point, joined into a closed surface. discs: per row, lay it out as a disc."""
    first = len(M.f)
    ids = []
    for r in rings:
        ids.append(list(range(len(M.v), len(M.v) + len(r))))
        M.v.extend(r)
    m = max(len(r) for r in rings)
    n = len(rings)
    rows = n if closed else n - 1
    full = [r if len(r) == m else r * m for r in rings]
    width = [sum((r[(j + 1) % m] - r[j]).length for j in range(m)) for r in full]
    height = [sum((full[(i + 1) % n][j] - full[i][j]).length for j in range(m)) / m for i in range(rows)]
    at = [0.0]
    for h in height:
        at.append(at[-1] + h)
    flat = [discs[i] if discs else False for i in range(rows)]
    groups, i = [], 0
    while i < rows:
        e = i
        while e + 1 < rows and flat[e + 1] == flat[i]:
            e += 1
        if flat[i]:                                          # a disc grows one way only
            run = [i]
            for q in range(i + 1, e + 1):
                if (width[q + 1] > width[q]) != (width[run[-1] + 1] > width[run[-1]]):
                    groups.append((True, run))
                    run = []
                run.append(q)
            groups.append((True, run))
        else:
            groups += [(False, [i + q for q in s]) for s in _strips(width[i:e + 2] if not closed else width, height[i:e + 1], closed, limit)]
        i = e + 1
    for disc, run in groups:
        isle = M.isle_new()
        area = 0.0
        quads = []
        for i in run:
            p, q = full[i], full[(i + 1) % n]
            for j in range(m):
                k = (j + 1) % m
                area += 0.5 * ((p[k] - p[j]).cross(q[j] - p[j]).length + (p[k] - q[k]).cross(q[j] - q[k]).length)
                quads.append((i, j, k))
        tall = sum(height[i] for i in run)
        u = area / tall / m if tall > 0 else 0.0
        if disc:                                             # rho is the distance walked from the narrow end
            grow = width[run[-1] + 1] > width[run[0]]
            narrow = (width[run[0]] if grow else width[run[-1] + 1]) / (2 * math.pi)
            base = at[run[0]] if grow else at[run[-1] + 1]
        for i, j, _k in quads:
            nxt = (i + 1) % n
            corners, uvs, places = [], [], []
            for ring, along, step in ((i, at[i], j), (i, at[i], j + 1), (nxt, at[i + 1], j + 1), (nxt, at[i + 1], j)):
                pole = len(ids[ring]) == 1
                v = ids[ring][0 if pole else step % m]
                if v in corners:
                    continue                                 # a pole's quad is a triangle
                if disc:
                    rho, ang = narrow + abs(along - base), 2 * math.pi * (j + 0.5 if pole else step) / m
                    uv = (rho * math.cos(ang) * (-1 if grow else 1), rho * math.sin(ang))
                else:
                    uv = ((j + 0.5 if pole else step) * u, along)
                corners.append(v)
                uvs.append((uv[0] * detail, uv[1] * detail))
                places.append((along, width[ring] * step / m))
            if len(corners) > 2:
                M.face(corners, uvs, places, isle, slot)
    if not closed:
        for end, want in ((0, caps[0]), (n - 1, caps[1])):
            r = rings[end]
            if len(r) < 3 or not want:
                continue
            nor = poly_normal(r)
            x = (r[0] - sum(r, Vector()) / len(r)).normalized()
            x = (x - nor * x.dot(nor)).normalized()
            y = nor.cross(x)
            mid = sum(r, Vector()) / len(r)
            flip = -1 if end == 0 else 1
            order = list(range(len(r)))[::flip]
            M.face([ids[end][j] for j in order], [(flip * (r[j] - mid).dot(x) * detail, (r[j] - mid).dot(y) * detail) for j in order],
                   [(at[end if end == 0 else rows], width[end] * j / len(r)) for j in order], M.isle_new(), slot)
    return first


def _box(M, size, bevel, mx, slot, detail):
    first = len(M.f)
    h, c = [s / 2 for s in size], bevel
    vid = {}

    def vert(sx, sy, sz, side):
        s = (sx, sy, sz)
        key = (s, side if c else 0)
        if key not in vid:
            p = Vector([s[a] * (h[a] if a == side or not c else h[a] - c) for a in range(3)])
            vid[key] = len(M.v)
            M.v.append(mx @ p)
        return vid[key]

    def side_uv(a, s, sg, on):
        """A corner in the plane of side a; one that lies on the next side is laid out flat beside it."""
        b, d = (a + 1) % 3, (a + 2) % 3
        out = [sg[q] * (h[q] - c + (c * math.sqrt(2.0) if q == on else 0.0)) for q in (b, d)]
        return (s * out[0] * detail, out[1] * detail)

    for a in range(3):
        b, d = (a + 1) % 3, (a + 2) % 3
        for s in (-1, 1):
            isle = M.isle_new()

            def put(points, a=a, s=s, isle=isle, b=b, d=d):
                """points: [(signs, the side the vertex lies on)], counter-clockwise seen from outside when s is 1."""
                pts = points if s > 0 else points[::-1]
                uvs = [side_uv(a, s, sg, on) for sg, on in pts]
                M.face([vert(*sg, on) for sg, on in pts], uvs, [(h[d] + sg[d] * h[d], h[b] + sg[b] * h[b]) for sg, on in pts], isle, slot)

            def sign(x, y, a=a, s=s, b=b, d=d):
                out = [0, 0, 0]
                out[a], out[b], out[d] = s, x, y
                return tuple(out)

            put([(sign(x, y), a) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
            if not c:
                continue
            for t in (-1, 1):                                # the bevel towards the next axis belongs to this side
                put([(sign(t, -1), a), (sign(t, -1), b), (sign(t, 1), b), (sign(t, 1), a)][::t])
                if a == 2:                                   # the corners belong to top and bottom
                    for y in (-1, 1):
                        put([(sign(t, y), a), (sign(t, y), b), (sign(t, y), d)][::t * y])
    return first


def _outward(M, first, verts_from):
    """The whole part turned round when it faces in (a clockwise section, a path walked the other way). True when it was."""
    o = M.v[verts_from]
    vol = 0.0
    for f in M.f[first:]:
        p = [M.v[i] - o for i in f]
        for k in range(1, len(p) - 1):
            vol += p[0].dot(p[k].cross(p[k + 1]))
    if vol >= 0:
        return False
    for i in range(first, len(M.f)):
        M.f[i] = M.f[i][::-1]
        M.uv[i] = [(-u, v) for u, v in M.uv[i][::-1]]
        M.along[i], M.around[i] = M.along[i][::-1], M.around[i][::-1]
    return True


def _material(k, row):
    m = row.get("material")
    if m is None or isinstance(m, bpy.types.Material):
        return m
    if not isinstance(m, str) or not m:
        _bad(k, row, "material is a material or its name, got %r." % (m,))
    made = bpy.data.materials.get(m)
    if made is None:
        made = bpy.data.materials.new(m)
        made.use_nodes = True
    return made


def _check(k, row):
    if not isinstance(row, dict) or row.get("kind") not in KINDS:
        raise MifOpError("build_parts: row %d is a dict with kind %s, got %s. Nothing was made." % (
            k, ", ".join(KINDS), repr(row.get("kind") if isinstance(row, dict) else row)[:60]))
    need, may = KINDS[row["kind"]]
    lack, extra = sorted(need - set(row)), sorted(set(row) - need - may - COMMON)
    if lack or extra:
        _bad(k, row, "%s%s takes %s, and may take %s." % (
            row["kind"], "".join([" lacks " + ", ".join(lack) + ";" if lack else "", " does not know " + ", ".join(extra) + ";" if extra else ""]),
            ", ".join(sorted(need)), ", ".join(sorted(may | COMMON - {"kind"}))))
    for key, least in (("segments", 3), ("detail", None), ("bevel", None)):
        v = row.get(key)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 or (key == "detail" and v == 0)
                              or (least and (v != int(v) or v < least))):
            _bad(k, row, "%s is a number%s, got %r." % (key, " of %d or more" % least if least else " above 0", v))


def _one(M, k, row, slot, limit):
    kind, detail = row["kind"], float(row.get("detail", 1.0))
    start = len(M.v)
    ends = row.get("open") or ()
    ends = ("start", "end") if ends is True else (ends,) if isinstance(ends, str) else tuple(ends)
    if set(ends) - {"start", "end"}:
        _bad(k, row, "open is 'start', 'end' or true, got %r." % (row["open"],))
    caps = ("start" not in ends, "end" not in ends)
    if kind == "box":
        size = _vec(k, row, "size")
        c = float(row.get("bevel", 0.0))
        if min(size) <= 0 or c * 2 >= min(size) * (1 - 1e-6):
            _bad(k, row, "size is above 0 and the bevel under half the smallest side, got %s and %g." % (tuple(round(x, 5) for x in size), c))
        rot = row.get("rot", (0, 0, 0))
        turn = rot.to_matrix().to_4x4() if hasattr(rot, "to_matrix") else rot.to_4x4() if isinstance(rot, Matrix) \
            else Euler(_vec(k, dict(row, rot=rot), "rot")).to_matrix().to_4x4()
        at = _vec(k, row, "at") if "at" in row else Vector((0, 0, 0))
        first = _box(M, size, c, Matrix.Translation(at) @ turn, slot, detail)
    elif kind == "turned":
        a, b = _vec(k, row, "a"), _vec(k, row, "b")
        prof = _points(k, row, "profile", 2, 2)
        t = b - a
        if t.length < 1e-9 or any(p[1] < 0 for p in prof):
            _bad(k, row, "a and b are two places and every profile point is (share of the way from a to b, radius of 0 or more).")
        seg = int(row.get("segments", 16))
        long, t = t.length, t.normalized()
        x = t.orthogonal().normalized() if abs(t.z) < 0.9999 else Vector((0, 1, 0))
        x = (x - t * x.dot(t)).normalized()
        y = t.cross(x)
        rings = []
        for s, r in prof:
            mid = a + (b - a) * s
            rings.append([mid] if r <= POLE else [mid + x * r * math.cos(2 * math.pi * j / seg) + y * r * math.sin(2 * math.pi * j / seg)
                                                  for j in range(seg)])
        discs = [abs(q[1] - p[1]) > 0.7 * math.hypot(q[1] - p[1], (q[0] - p[0]) * long) for p, q in zip(prof, prof[1:])]
        first = _loft(M, rings, False, caps, slot, detail, limit, discs)
    elif kind == "swept":
        path = _points(k, row, "path", 3, 2)
        closed = bool(row.get("closed"))
        if closed and (path[0] - path[-1]).length < 1e-7:
            path = path[:-1]
        if any((path[i] - path[i - 1]).length < 1e-9 for i in range(0 if closed else 1, len(path))) or (closed and len(path) < 3):
            _bad(k, row, "two path points in a row lie on one place (or a closed path has under 3 points).")
        sec, _round = _section(k, row, int(row.get("segments", 8)))
        sc = row.get("scale", 1.0)
        sc = [float(sc)] * len(path) if isinstance(sc, (int, float)) else [float(x) for x in sc]
        if len(sc) != len(path) or min(sc) < 0:
            _bad(k, row, "scale is one number or one per path point (%d), 0 or more." % len(path))
        tw = float(row.get("twist", 0.0))
        up = _vec(k, row, "up") if row.get("up") is not None else None
        rings, last = [], max(1, len(path) - 1)
        for i, (p, x, y, t, m, f) in enumerate(_frames(path, closed, up)):
            if tw:
                turn = Matrix.Rotation(tw * i / last, 3, t)
                x, y = turn @ x, turn @ y
            ring = []
            for q in sec:
                d = (x * q[0] + y * q[1]) * sc[i]
                if m is not None:
                    d = d + m * d.dot(m) * (f - 1.0)
                ring.append(p + d)
            rings.append([p] if sc[i] <= POLE else ring)
        first = _loft(M, rings, closed, (True, True), slot, detail, limit, None)
    else:
        rings = [_points(k, dict(row, rings=r), "rings", 3, 1) for r in row["rings"]]
        full = {len(r) for r in rings if len(r) > 1}
        if len(rings) < 2 or len(full) != 1 or min(full) < 3 or (row.get("closed") and any(len(r) == 1 for r in rings)):
            _bad(k, row, "rings is a list of 2 or more rings with the same number of points, 3 or more; an end may be one point.")
        first = _loft(M, rings, bool(row.get("closed")), caps, slot, detail, limit, None)
    if caps == (True, True):
        _outward(M, first, start)
    return first


def build_parts(name, rows, sharp=35.0, pack=True):
    """See the module's text. Returns the new object, linked to the active collection, at the world's origin."""
    if not isinstance(name, str) or not name:
        raise MifOpError("build_parts(name, rows): the first argument is the object's name. Nothing was made.")
    rows = [rows] if isinstance(rows, dict) else list(rows or ())
    if not rows:
        raise MifOpError("build_parts: rows is a list of dicts, one a part. Nothing was made.")
    for k, row in enumerate(rows):
        _check(k, row)
    for limit in (None, True):                               # the first pass finds the area, the second cuts the strips by it
        if limit:
            area = sum(poly_normal([M.v[i] for i in f]).length and _area([M.v[i] for i in f]) for f in M.f)
            limit = 0.9 * math.sqrt(area / 0.6) if area > 0 else math.inf
        M, slots, firsts = _Mesh(), [], []
        for k, row in enumerate(rows):
            key = row.get("material")
            key = key.name if isinstance(key, bpy.types.Material) else key
            if key not in slots:
                slots.append(key)
            firsts.append(_one(M, k, row, slots.index(key), limit or math.inf))
            if len(M.f) > FACES_MAX:
                _bad(k, row, "over %d faces with this part." % FACES_MAX)
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in M.v], [], M.f)
    by = {(r.get("material").name if isinstance(r.get("material"), bpy.types.Material) else r.get("material")): _material(k, r)
          for k, r in enumerate(rows)}
    if any(m is not None for m in by.values()):
        for s in slots:
            me.materials.append(by[s])
    me.polygons.foreach_set("material_index", M.slot)
    me.polygons.foreach_set("use_smooth", [True] * len(M.f))
    # each island in a place of its own, for the pack and for a reader when pack is off
    box = {}
    for isle, uvs in zip(M.isle, M.uv):
        b = box.setdefault(isle, [math.inf, math.inf, -math.inf, -math.inf])
        for u, v in uvs:
            b[0], b[1], b[2], b[3] = min(b[0], u), min(b[1], v), max(b[2], u), max(b[3], v)
    move, x = {}, 0.0
    for isle, b in box.items():
        move[isle] = (x - b[0], -b[1])
        x += (b[2] - b[0]) * 1.02 + 1e-4
    layer = me.uv_layers.new(name="UVMap")
    layer.data.foreach_set("uv", [c for isle, uvs in zip(M.isle, M.uv) for u, v in uvs for c in (u + move[isle][0], v + move[isle][1])])
    for key, vals in (("along", M.along), ("around", M.around)):
        me.attributes.new(key, "FLOAT", "CORNER").data.foreach_set("value", [x for f in vals for x in f])
    ends = firsts[1:] + [len(M.f)]
    limit_of = [math.radians(float(rows[k].get("sharp", sharp))) for k, (a, b) in enumerate(zip(firsts, ends)) for _ in range(a, b)]
    me.update(calc_edges=True)
    faces_of = {}
    for i, p in enumerate(me.polygons):
        for e in p.edge_keys:
            faces_of.setdefault(e, []).append(i)
    normals = [p.normal.copy() for p in me.polygons]
    hard = [len(faces_of.get(e.key, ())) == 2 and normals[faces_of[e.key][0]].angle(normals[faces_of[e.key][1]], 0.0)
            > limit_of[faces_of[e.key][0]] for e in me.edges]
    me.edges.foreach_set("use_edge_sharp", hard)
    if hasattr(me, "use_auto_smooth"):                       # before 4.1 a sharp edge needs it
        me.use_auto_smooth, me.auto_smooth_angle = True, math.pi
    me.validate(clean_customdata=False)
    ob = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(ob)
    bpy.context.view_layer.update()
    if pack:
        from . import ops_mesh as OM                         # noqa: PLC0415
        OM._scale_to_pack([(me, "UVMap")])
        # by their boxes: the strips are rectangles, and fitting their outlines took 10 seconds for the same chair and filled less
        OM._run_pack_islands(ob, "UVMap", OM._PACK_GAP, dict(OM._PACK_PINNED, shape_method="AABB", rotate_method="CARDINAL", margin_method="ADD"))
    return ob


def _area(p):
    total = Vector()
    for k in range(1, len(p) - 1):
        total += (p[k] - p[0]).cross(p[k + 1] - p[0])
    return 0.5 * total.length
