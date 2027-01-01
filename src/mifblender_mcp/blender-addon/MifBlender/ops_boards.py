# Copyright 2026 Mifsopo. All Rights Reserved.
"""build_staves and build_strap: boards laid side by side along a curve, and a flat iron strap that follows a shape, with rivets
(2026-12-28).

THE GAP. A prop asked for board by board was built with typed calls up to its curved parts: the lid's staves were placed one by one
with worked-out angles, the strap over them was a mesh typed in by hand and the rivets a loop. Here one call lays the boards, each a
closed solid with its joints cut to the angle they meet at, and one call runs the strap over whatever is there.

The plane geometry is boards_math.py (no bpy, tested offline); the boards are build_prop's own, so they carry the same grain, tones
and wear; the rivets are op_fasteners'.
"""
from __future__ import annotations

import math
import random
import time

import bpy
from mathutils import Vector

from . import boards_math as bm
from .game_ready_build import over_budget_note
from .ops_common import (MifOpError, finite_floats, get_object, reject_unknown, remove_objects, rnd, take, take_bool,
                         take_float, take_int)

_STAVES_KEYS = ("path", "closed", "arc", "along", "outward", "length", "count", "width", "thickness", "gap", "wear", "detail", "seed",
                "color", "color2", "material", "name", "collection", "takeOverName")
_STRAP_KEYS = ("objects", "object", "axis", "at", "open", "path", "closed", "outward", "width", "thickness", "clearance", "rivets",
               "wear", "seed", "color", "material", "name", "collection", "takeOverName")
_ARC_KEYS = ("center", "radius", "axis", "start", "end")
_RIVET_KEYS = ("spacing", "size", "kind", "height", "segments")
_MAX_BOARDS = 400
_MAX_POINTS = 2000
_SHARP = math.radians(30.0)


def _vec(raw, what, tail):
    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        raise MifOpError("%s is [x, y, z], got %r. %s" % (what, raw, tail))
    return Vector(finite_floats(list(raw), what))


def _direction(raw, what, tail):
    """X, Y, Z or [x, y, z], as a unit vector."""
    if isinstance(raw, str):
        if raw.upper() not in ("X", "Y", "Z"):
            raise MifOpError("%s is X, Y, Z or [x, y, z], got %r. %s" % (what, raw, tail))
        raw = [1.0 if raw.upper() == c else 0.0 for c in "XYZ"]
    v = _vec(raw, what, tail)
    if v.length < 1e-9:
        raise MifOpError("%s has no length. %s" % (what, tail))
    return v.normalized()


class _Plane:
    """The plane across `axis` through `origin`: 0 degrees is level and 90 is up; round Z, 0 is +X and 90 is +Y."""

    def __init__(self, origin, axis):
        self.o, self.n = origin, axis
        up = Vector((0.0, 1.0, 0.0)) if abs(axis.z) > 0.9 else Vector((0.0, 0.0, 1.0))
        self.v = (up - axis * up.dot(axis)).normalized()
        self.u = self.v.cross(axis).normalized()

    def flat(self, p):
        d = p - self.o
        return (d.dot(self.u), d.dot(self.v))

    def way(self, d):
        """A direction in the plane, back in the world."""
        return self.u * d[0] + self.v * d[1]

    def world(self, p):
        return self.o + self.way(p)


def _flat_path(params, axis_key, tail):
    """path as points of one plane: (plane, 2D points, closed). The boards' length, or the strap's width, runs across that plane."""
    raw = params["path"]
    if not isinstance(raw, (list, tuple)) or not 2 <= len(raw) <= _MAX_POINTS:
        raise MifOpError("path is 2 to %d points [x, y, z] in world metres. %s" % (_MAX_POINTS, tail))
    pts = []
    for p in raw:
        p = _vec(p, "a path point", tail)
        if not pts or (p - pts[-1]).length > 1e-6:
            pts.append(p)
    closed = take_bool(params, "closed", default=False)
    if closed and len(pts) > 2 and (pts[0] - pts[-1]).length <= 1e-6:
        pts.pop()
    if len(pts) < (3 if closed else 2):
        raise MifOpError("path has %d different points; %d or more are needed. %s" % (len(pts), 3 if closed else 2, tail))
    span = max((p - pts[0]).length for p in pts)
    if params.get(axis_key) is not None:
        axis = _direction(params[axis_key], axis_key, tail)
    else:
        far = max(pts, key=lambda p: (p - pts[0]).length) - pts[0]
        axis = max((far.cross(p - pts[0]) for p in pts), key=lambda v: v.length)
        if axis.length < 1e-5 * span * span:
            raise MifOpError("path is a straight line, so say which way %s in %s. %s"
                             % ("the boards run" if axis_key == "along" else "the strap is wide", axis_key, tail))
        axis = axis.normalized()
        # the same way round however the points were listed
        axis = -axis if max(axis, key=abs) < 0 else axis
    off = max(abs((p - pts[0]).dot(axis)) for p in pts)
    if off > max(1e-4, 1e-3 * span):
        raise MifOpError("path must lie in one plane across %s: a point is %.4g m out of it. %s" % (axis_key, off, tail))
    plane = _Plane(pts[0], axis)
    return plane, [plane.flat(p) for p in pts], closed


def _outside(params, plane, pts, closed, tail):
    """+1 when the outside is on the path's right, -1 on its left, and what decided it."""
    segs = bm.pieces(pts, closed)
    if params.get("outward") is not None:
        want = _vec(params["outward"], "outward", tail)
        w = (want.dot(plane.u), want.dot(plane.v))
        got = sum((b[1] - a[1]) * w[0] - (b[0] - a[0]) * w[1] for a, b in segs)
        if abs(got) < 1e-6 * max(1e-9, want.length) * sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in segs):
            raise MifOpError("outward runs along the path, so it does not say which side is out. %s" % tail)
        return (1 if got > 0 else -1), "outward"
    bend = bm.total_turn(pts, closed)
    if abs(bend) > math.radians(1.0):
        return (1 if bend > 0 else -1), "the outside of the bend"
    d = plane.way((segs[0][1][1] - segs[0][0][1], -(segs[0][1][0] - segs[0][0][0])))
    if abs(d.z) > 0.1 * d.length:
        return (1 if d.z > 0 else -1), "up"
    if abs(d.y) > 0.1 * d.length:
        return (1 if d.y < 0 else -1), "the front, -Y"
    return (1 if d.x > 0 else -1), "+X"


def _free_name(params, stem):
    if params.get("name"):
        return str(params["name"])
    taken, k = set(bpy.data.objects.keys()), 1
    while "SM_%s_%02da" % (stem, k) in taken:
        k += 1
    return "SM_%s_%02da" % (stem, k)


def _amounts(params, tail):
    wear = take_float(params, "wear", default=0.35)
    if not 0.0 <= wear <= 1.0:
        raise MifOpError("wear is 0 to 1, got %g. %s" % (wear, tail))
    seed = take_int(params, "seed", default=1)
    if seed < 0:
        raise MifOpError("seed is 0 or more, got %d. %s" % (seed, tail))
    mat = None
    if params.get("material") is not None:
        mat = bpy.data.materials.get(str(params["material"]))
        if mat is None:
            raise MifOpError("no material named %r. %s" % (params["material"], tail))
        both = [k for k in ("color", "color2") if params.get(k) is not None]
        if both:
            raise MifOpError("material is one of yours, so %s has nothing to color; pass one or the other. %s" % (", ".join(both), tail))
    return wear, seed, mat


def _above(params, key, default, tail, required=False):
    v = take_float(params, key, default=default, required=required)
    if v is not None and not v > 0:
        raise MifOpError("%s is above 0 metres, got %g. %s" % (key, v, tail))
    return v


def _object_of(c, params, stem, op, origin, smooth_angle):
    """The carpentry as one object, its origin where asked: (reply, object). Shares build_prop's way in through create_mesh."""
    from .ops_kit import _build_through_create_mesh, _resharpen   # noqa: PLC0415
    verts = [[v[i] - origin[i] for i in range(3)] for v in c.verts]
    sub = {k: params[k] for k in ("collection", "takeOverName") if params.get(k) is not None}
    sub["location"] = list(origin)
    name = _free_name(params, stem)
    out = _build_through_create_mesh(dict(sub, name=name), verts, c.faces, c.uvs, False, name, op)
    obj = bpy.data.objects.get(out.get("name") or "")
    if obj is None or obj.type != "MESH":
        raise MifOpError("create_mesh did not leave the object it named, %r." % out.get("name"))
    obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    _resharpen(obj.data, smooth_angle)
    return out, obj


def op_build_staves(params):
    """Lay boards side by side along a curve: a chest's rounded lid, a tub, a curved bench back, a run of planks - ONE mesh of separate
    boards, each a closed solid with eased edges, its grain along it, and its joints cut to the angle the boards meet at.

    WHERE, one of (world metres):
      arc {center [x, y, z], radius, axis, start, end}   the boards run along axis (X by default, Y, Z or [x, y, z]) and rest on a circle of
                        radius; start and end in degrees, 0 level and 90 up, default 0 to 180 (a lid); 0 to 360 is a tub
      path [[x, y, z], ...]   through these points, all in one plane; closed joins the last to the first. The boards rest ON the
                        path and run across its plane; along says which way when the path is straight
      outward [x, y, z]       path: which side the boards are on (default the outside of its bend, else up, else the front)
    length (metres)     each board's; its middle is at the path
    count, or width     how many boards, or about how wide (rounded so that whole boards fill the path); one of the two
    thickness 0.02, gap 0.0015 (metres, between two boards)
    wear 0-1 (0.35), detail full | low, seed   as in build_prop
    color, color2 (the wood's two tones), or material: one of yours
    name (default SM_Staves_01a), collection, takeOverName

    Reply: boards, boardWidth, offPath (how far the path stands off the straight boards at most), triangles.
    """
    tail = "NOTHING was created."
    reject_unknown(params, _STAVES_KEYS, "build_staves", {
        "radius": "it goes in arc {center, radius, axis, start, end}", "location": "the path or arc says where, in the world"})
    started = time.perf_counter()
    if (params.get("arc") is None) == (params.get("path") is None):
        raise MifOpError("pass one curve: arc {center, radius, axis} or path [[x, y, z], ...]. %s" % tail)
    span = _above(params, "length", None, tail, required=True)
    thick = _above(params, "thickness", 0.02, tail)
    gap = take_float(params, "gap", default=0.0015)
    if gap < 0:
        raise MifOpError("gap is 0 or above, got %g. %s" % (gap, tail))
    count, wide = take_int(params, "count", default=None), _above(params, "width", None, tail)
    if (count is None) == (wide is None):
        raise MifOpError("pass count, or width in metres - one of the two. %s" % tail)
    detail = take(params, "detail", default="full", kind=str)
    if detail not in ("full", "low"):
        raise MifOpError("detail is full or low, got '%s'. %s" % (detail, tail))
    wear, seed, mat = _amounts(params, tail)
    from .ops_kit import _Carpentry, _color_or, _weather_prop, _wood_material   # noqa: PLC0415
    color = _color_or(params, "color", (0.20, 0.115, 0.055), tail)
    color2 = _color_or(params, "color2", (0.085, 0.045, 0.02), tail)

    def how_many(run):
        n = count if count is not None else max(1, int(round(run / wide)))
        if not 1 <= n <= _MAX_BOARDS:
            raise MifOpError("that is %d boards; 1 to %d in one call. %s" % (n, _MAX_BOARDS, tail))
        return n
    if params.get("arc") is not None:
        a = params["arc"]
        if not isinstance(a, dict) or set(a) - set(_ARC_KEYS) or a.get("radius") is None or a.get("center") is None:
            raise MifOpError("arc is {center [x, y, z], radius, axis, start, end}, got %r. %s" % (a, tail))
        extra = [k for k in ("closed", "along", "outward") if params.get(k) is not None]
        if extra:
            raise MifOpError("%s belongs to path; an arc has its axis and its ends. %s" % (", ".join(extra), tail))
        radius = _above(a, "radius", None, tail)
        start, end = take_float(a, "start", default=0.0), take_float(a, "end", default=180.0)
        if not 0.0 < end - start <= 360.0 + 1e-9:
            raise MifOpError("arc runs from start up to end, at most 360 degrees; got %g to %g. %s" % (start, end, tail))
        plane = _Plane(_vec(a["center"], "arc.center", tail), _direction(a.get("axis", "X"), "arc.axis", tail))
        sweep = math.radians(min(360.0, end - start))
        n = how_many(sweep * radius)
        if sweep / n > math.pi / 2 + 1e-9:
            raise MifOpError("%d board(s) round %g degrees would meet at more than a right angle; use more. %s" % (n, end - start, tail))
        corners, closed = bm.arc(radius, math.radians(start), math.radians(start) + sweep, n)
        side, why, off = 1, "away from the arc's center", radius / math.cos(sweep / n / 2.0) - radius
    else:
        plane, pts, closed = _flat_path(params, "along", tail)
        side, why = _outside(params, plane, pts, closed, tail)
        n = how_many(bm.length(pts + ([pts[0]] if closed else [])))
        if closed and n < 3:
            raise MifOpError("a closed path takes 3 boards or more, got %d. %s" % (n, tail))
        corners, off = bm.resample(pts, closed, n)
    rows = bm.staves(corners, closed, side)
    for i, r in enumerate(rows):
        w = r["width"] - gap
        outer = w + thick * (math.tan(r["left"]) + math.tan(r["right"])) if max(abs(r["left"]), abs(r["right"])) < math.radians(50) else -1.0
        if w < 0.004 or outer < 0.25 * w:
            raise MifOpError("board %d would be %.4g m wide on the path and %.4g m on its outside, with %.4g m of thickness: use fewer "
                             "boards, thinner ones or a gentler bend. %s" % (i, w, max(outer, 0.0), thick, tail))
    c = _Carpentry(random.Random(seed), wear, detail == "low")
    for r in rows:
        w, out_w, across = r["width"] - gap, plane.way(r["out"]), plane.way(r["dir"])
        foot = plane.world(r["mid"])
        mid = foot + out_w * (0.5 * thick)
        v0 = len(c.verts)
        # board() puts its thickness along run x across; which way that looks does not matter, its section is the same both ways
        c.board("Stave", mid - plane.n * (0.5 * span), mid + plane.n * (0.5 * span), across, w, thick, sag=-out_w, gap=gap)
        # THE JOINT IS CUT TO ITS ANGLE: each side leans by half the turn at its joint, so neighbors meet along the whole edge
        for i in range(v0, len(c.verts)):
            p = Vector(c.verts[i])
            d = p - foot
            x, up = d.dot(across), d.dot(out_w)
            lean = math.tan(r["right"] if x > 0 else r["left"])
            c.verts[i] = list(p + across * (x / (0.5 * w) * up * lean))
    lo = [min(v[i] for v in c.verts) for i in range(3)]
    hi = [max(v[i] for v in c.verts) for i in range(3)]
    origin = [0.5 * (lo[0] + hi[0]), 0.5 * (lo[1] + hi[1]), lo[2]]
    reply, obj = _object_of(c, params, "Staves", "build_staves", origin, 35.0)
    from .ops_wood import write_grain   # noqa: PLC0415
    write_grain(obj, seed)
    if mat is None:
        mat = _wood_material("M_%s_Wood" % obj.name, color, color2, wear)
        if wear > 0.0:
            _weather_prop(mat, wear, seed)
    obj.data.materials.append(mat)
    attr = obj.data.color_attributes.new(name="Col", type="BYTE_COLOR", domain="CORNER")
    tones = []
    for tone, poly in zip(c.tones, obj.data.polygons):
        tones.extend((tone, (tone * 7.31) % 1.0, tone, 1.0) * poly.loop_total)      # build_prop's: R a tone, G how faded
    attr.data.foreach_set("color_srgb", tones)
    obj.data.update()
    reply.update({"boards": n, "boardWidth": round(rows[0]["width"] - gap, 5), "thickness": thick, "gap": gap, "length": span,
                  "closed": closed, "outside": why, "offPath": round(off, 5), "size": rnd([b - a for a, b in zip(lo, hi)], 4),
                  "triangles": sum(len(f) - 2 for f in c.faces), "material": mat.name, "wear": wear, "seed": seed,
                  "pivot": "the bottom center of the boards, Z up",
                  "next": "bl_build_strap(objects=['%s'], axis=..., at=...) runs an iron strap over them" % obj.name,
                  "elapsedSeconds": round(time.perf_counter() - started, 2)})
    if off > 0.5 * thick:
        reply.setdefault("warnings", []).append("the path stands up to %.4g m off the straight boards; more boards follow it closer" % off)
    if detail == "full":
        over_budget_note(reply, obj, "detail low makes the same boards at about a third of the triangles")
    return reply


def _band_points(objs, plane, half, tail):
    """Every point of these meshes' surfaces inside the strap's width, flat on its plane: vertices, and where edges cross its sides."""
    out, lo, hi = [], math.inf, -math.inf
    deps = bpy.context.evaluated_depsgraph_get()
    for o in objs:
        ev = o.evaluated_get(deps)
        me = ev.to_mesh()
        try:
            co = [ev.matrix_world @ v.co for v in me.vertices]
            used = {i for p in me.polygons for i in p.vertices}
            edges = [tuple(e.vertices) for e in me.edges]
        finally:
            ev.to_mesh_clear()
        at = [(p - plane.o).dot(plane.n) for p in co]
        for i in used:
            lo, hi = min(lo, at[i]), max(hi, at[i])
            if abs(at[i]) <= half:
                out.append(plane.flat(co[i]))
        for a, b in edges:
            if a not in used or b not in used:
                continue
            for lim in (-half, half):
                if (at[a] - lim) * (at[b] - lim) < 0:
                    out.append(plane.flat(co[a].lerp(co[b], (lim - at[a]) / (at[b] - at[a]))))
    if lo > hi:
        raise MifOpError("those objects have no faces. %s" % tail)
    if not out:
        raise MifOpError("the strap at that place touches none of them: along axis they reach from %.4g to %.4g m of it. %s" % (lo, hi, tail))
    return out


def op_build_strap(params):
    """Run a flat strap over a shape, or along a path, with rivets at a spacing: a chest's iron bands, a crate's straps, a door's strap.

    ROUND A SHAPE: objects [names] (one or more meshes, their evaluated surfaces) with
      axis              X, Y, Z or [x, y, z]: the strap is wide along it and goes round it
      at (metres)       where along axis, in the world (default the middle of the objects)
      open [x, y, z]    the side it leaves free: [0, 0, -1] leaves the bottom, and the strap ends at its two lower edges
      clearance         metres off the surface (default 0). The strap is pulled tight: it bridges a hollow, as iron does
    ALONG A PATH: path [[x, y, z], ...], closed, axis (which way it is wide; needed for a straight path), outward (which side is out)
    width, thickness (metres; default 0.03 and 0.003)
    rivets {spacing, size, kind RIVET | BOLT | BEAD, height, segments}   down the middle of every straight or curved run, a head clear
                        of each corner; size (default a third of the width) under the strap's width
    wear 0-1 (0.35), seed, color, or material: one of yours
    name (default SM_Strap_01a), collection, takeOverName

    Reply: length, corners, rivets (how many are seated), triangles. One object, rivets included.
    """
    tail = "NOTHING was created."
    reject_unknown(params, _STRAP_KEYS, "build_strap", {
        "spacing": "it goes in rivets {spacing, size, kind}", "skip": "the side left free is open", "location": "the shape or the path says where"})
    started = time.perf_counter()
    names = take(params, "objects", default=None, kind=list)
    if params.get("object") is not None:
        if names is not None:
            raise MifOpError("pass objects or object, not both. %s" % tail)
        names = [params["object"]]
    if (names is None) == (params.get("path") is None):
        raise MifOpError("pass objects for a strap round them, or path for one along it. %s" % tail)
    width, thick = _above(params, "width", 0.03, tail), _above(params, "thickness", 0.003, tail)
    if thick > width:
        raise MifOpError("a strap is wider than it is thick; got width %g and thickness %g. %s" % (width, thick, tail))
    wear, seed, mat = _amounts(params, tail)
    riv = params.get("rivets")
    if riv is not None:
        if not isinstance(riv, dict) or set(riv) - set(_RIVET_KEYS) or riv.get("spacing") is None:
            raise MifOpError("rivets is {spacing, size, kind, height, segments} with spacing in metres, got %r. %s" % (riv, tail))
        r_size = _above(riv, "size", width / 3.0, tail)
        r_step = _above(riv, "spacing", None, tail)
        r_kind = str(riv.get("kind") or "RIVET").upper()
        if r_kind not in ("RIVET", "BOLT", "BEAD"):
            raise MifOpError("rivets.kind is RIVET, BOLT or BEAD, got %r. %s" % (riv.get("kind"), tail))
        if r_size >= width or r_step < r_size:
            raise MifOpError("a rivet is narrower than the strap and no wider than its spacing; got size %g, width %g, spacing %g. %s"
                             % (r_size, width, r_step, tail))
        _above(riv, "height", None, tail)
        if not 3 <= take_int(riv, "segments", default=8) <= 32:
            raise MifOpError("rivets.segments is 3 to 32. %s" % tail)
    from .ops_kit import _Carpentry, _color_or, _prop_material, _weather_prop   # noqa: PLC0415
    color = _color_or(params, "color", (0.05, 0.045, 0.04), tail)
    if names is not None:
        wrong = [k for k in ("path", "closed", "outward") if params.get(k) is not None]
        if wrong or params.get("axis") is None:
            raise MifOpError("a strap round objects takes axis, at, open and clearance%s. %s"
                             % ("; not " + ", ".join(wrong) if wrong else ", and axis is needed", tail))
        if not names or any(not isinstance(x, str) for x in names):
            raise MifOpError("objects is a list of mesh names, got %r. %s" % (names, tail))
        objs = [get_object(x, want_mesh=True) for x in dict.fromkeys(names)]
        axis = _direction(params["axis"], "axis", tail)
        bpy.context.view_layer.update()
        ends = [(o.matrix_world @ Vector(b)).dot(axis) for o in objs for b in o.bound_box]
        at = take_float(params, "at", default=0.5 * (min(ends) + max(ends)))
        plane = _Plane(axis * at, axis)
        pts = bm.hull(_band_points(objs, plane, 0.5 * width, tail))
        if len(pts) >= 3:
            pts = bm.simplify(pts, 0.0002)
        if len(pts) < 3:
            raise MifOpError("what the strap would go round there is a line, not a shape. %s" % tail)
        side, why, closed = 1, "away from the objects", True
        clear = take_float(params, "clearance", default=0.0)
        if clear < 0:
            raise MifOpError("clearance is 0 or above, got %g. %s" % (clear, tail))
        if clear > 0:
            pts = [(p[0] + d[0] * clear, p[1] + d[1] * clear) for p, d in zip(pts, bm.outset(pts, True, 1)[0])]
        if params.get("open") is not None:
            free = _vec(params["open"], "open", tail)
            flat = (free.dot(plane.u), free.dot(plane.v))
            cut = bm.open_side(pts, flat, math.cos(math.radians(40.0))) if math.hypot(*flat) > 1e-9 else None
            if cut is None:
                raise MifOpError("no one side of the shape there looks along open %s; it is a direction across axis, like [0, 0, -1] "
                                 "for the bottom. %s" % (rnd(list(free), 3), tail))
            pts, closed = cut, False
    else:
        wrong = [k for k in ("at", "open", "clearance") if params.get(k) is not None]
        if wrong:
            raise MifOpError("%s goes with objects; a path is followed as it is. %s" % (", ".join(wrong), tail))
        objs = []
        plane, pts, closed = _flat_path(params, "axis", tail)
        side, why = _outside(params, plane, pts, closed, tail)
    push, worst = bm.outset(pts, closed, side)
    if worst > math.radians(150.0):
        raise MifOpError("the strap would fold back on itself: a corner turns %.0f degrees, 150 at most. %s" % (math.degrees(worst), tail))
    # the outer corners of a bend toward the outside lie closer than the inner ones; a piece shorter than that would turn over
    segs, k = bm.pieces(pts, closed), len(pts)
    for i, (a, b) in enumerate(segs):
        j = (i + 1) % k
        d = (b[0] - a[0], b[1] - a[1])
        moved = (d[0] + (push[j][0] - push[i][0]) * thick, d[1] + (push[j][1] - push[i][1]) * thick)
        if d[0] * moved[0] + d[1] * moved[1] <= 0:
            raise MifOpError("the strap's outside would fold at a piece %.4g m long: %.4g m is too thick for that bend. %s"
                             % (math.hypot(*d), thick, tail))
    seat, ease, half = min(0.0005, 0.1 * thick), 0.2 * thick, 0.5 * width
    section = [(-half, -seat), (half, -seat), (half, thick - ease), (half - ease, thick), (-half + ease, thick), (-half, thick - ease)]
    c = _Carpentry(random.Random(seed), wear)
    c.plain("Strap", 0, [[list(plane.world((p[0] + d[0] * h, p[1] + d[1] * h)) + plane.n * w) for w, h in section]
                         for p, d in zip(pts, push)], closed)
    lo = [min(v[i] for v in c.verts) for i in range(3)]
    hi = [max(v[i] for v in c.verts) for i in range(3)]
    reply, obj = _object_of(c, params, "Strap", "build_strap", [0.5 * (a + b) for a, b in zip(lo, hi)], 30.0)
    own = None
    if mat is None:
        own = mat = _prop_material("M_%s_Iron" % obj.name, color, 0.5, 0.85)
        if wear > 0.0:
            _weather_prop(mat, wear, seed, True)
    obj.data.materials.append(mat)
    seated, bare, corners = 0, 0, bm.corners_of(pts, closed, _SHARP)
    bpy.context.view_layer.update()
    if riv is not None:
        from .ops_fasteners import op_fasteners   # noqa: PLC0415
        top = [(p[0] + d[0] * thick, p[1] + d[1] * thick) for p, d in zip(pts, push)]
        rows, ring = [], closed and not corners                                         # no corner anywhere: evenly all the way round
        for run in bm.runs(top, closed, _SHARP):
            line = run[:-1] if ring else bm.trimmed(run, r_size)
            if line is None:
                long = bm.length(run)
                if long < 1.5 * r_size:
                    bare += 1
                    continue
                line, many = bm.trimmed(run, 0.499 * long), 1
            elif ring:
                many = max(1, int(round(bm.length(run) / r_step)))
            else:
                many = max(1, int(round(bm.length(line) / r_step))) + 1
                if bm.length(line) / (many - 1) < r_size:
                    line, many = bm.trimmed(run, 0.499 * bm.length(run)), 1
            rows.append((line, ring, many))
        try:
            for line, ring, many in rows:
                got = op_fasteners({"object": obj.name, "line": [list(plane.world(p)) for p in line], "closed": ring, "count": many,
                                    "size": r_size, "kind": r_kind, "join": True,
                                    **{k: riv[k] for k in ("height", "segments") if riv.get(k) is not None}})
                seated += got["seated"]
        except Exception as exc:
            data = obj.data
            remove_objects([obj])
            bpy.data.meshes.remove(data)
            if own is not None:
                bpy.data.materials.remove(own)
            raise MifOpError("the rivets could not be set (%s). %s" % (exc, tail)) from exc
    run_length = bm.length(pts + ([pts[0]] if closed else []))
    reply.update({"around": [o.name for o in objs] or None, "axis": rnd(list(plane.n), 4), "closed": closed, "outside": why,
                  "length": round(run_length, 4), "width": width, "thickness": thick, "corners": len(corners),
                  "points": len(pts), "rivets": seated, "size": rnd([b - a for a, b in zip(lo, hi)], 4),
                  "triangles": sum(len(p.vertices) - 2 for p in obj.data.polygons), "material": mat.name,
                  "vertices": len(obj.data.vertices), "pivot": "the middle of the strap",
                  "elapsedSeconds": round(time.perf_counter() - started, 2)})
    if bare:
        reply["warnings"] = ["%d run(s) between corners are too short for a rivet of %.4g m and have none" % (bare, r_size)]
    return reply


OPS = {"build_staves": op_build_staves, "build_strap": op_build_strap}
