# Copyright 2026 Mifsopo. All Rights Reserved.
"""Round tubes kept round down an LOD chain (build_lod_chain minSides).

WHY (found 2026-12-12 on a set of trees). The lower LODs of some trunks came back with three or four sides, one whole trunk
as five triangles, and nothing said so: a round trunk read as a square column. Edge collapse spends a mesh's triangles where
the error is largest over the WHOLE mesh, so a thin tube beside a big crown pays for it.

WHAT. Each loose part that is long and round is found on LOD0 by cutting it across its long axis and counting the corners of
the cut. In each LOD such a part is reduced on its own, to the lowest share of its triangles that still leaves minSides
corners at every cut; the rest of the mesh is reduced a little further so the LOD keeps its triangle count.
"""
from __future__ import annotations

import math

import bmesh
import bpy

from .ops_common import own_layers
from .ops_common import loose_part_labels, mesh_local_size, remove_objects

LONG = 3.0                      # design choice: length over thickness from which a round part is a tube, not a disc or a ball
ROUND = 2.0                     # design choice: widest over narrowest reach from a cut's middle that still reads as round
_CUTS = (0.2, 0.35, 0.5, 0.65, 0.8)
_TURN = math.radians(3.0)       # a corner of a cut turns at least this; a 100-sided ring turns 3.6 degrees
MAX_TUBES = 200                 # the longest are kept; the rest are counted
_TRIES = 6
_REST_FLOOR = 0.05


def _hull(pts):
    pts = sorted(set(pts))
    if len(pts) < 3:
        return pts

    def half(seq):
        out = []
        for p in seq:
            while len(out) > 1 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                                    - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0.0:
                out.pop()
            out.append(p)
        return out[:-1]
    return half(pts) + half(reversed(pts))


def _corners(pts):
    """How many corners a cut has: of its convex hull, those that turn by _TURN or more, small steps added up."""
    h = _hull(pts)
    if len(h) < 3:
        return len(h), 0.0
    turned, n = 0.0, 0
    for i, p in enumerate(h):
        a, b = h[i - 1], h[(i + 1) % len(h)]
        u, v = (p[0] - a[0], p[1] - a[1]), (b[0] - p[0], b[1] - p[1])
        turned += math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])
        if turned >= _TURN:
            n, turned = n + 1, 0.0
    cx, cy = sum(p[0] for p in h) / len(h), sum(p[1] for p in h) / len(h)
    reach = [math.hypot(p[0] - cx, p[1] - cy) for p in h]
    return n, max(reach) / max(min(reach), 1e-12)


class Tube:
    """A long part's axis and span, taken from LOD0 so that every LOD is cut in the same places."""

    def __init__(self, co):
        import numpy as np                                   # noqa: PLC0415
        mid = co.mean(axis=0)
        _w, vecs = np.linalg.eigh(np.cov((co - mid).T))
        self.mid, self.frame = mid, vecs[:, ::-1].T          # long axis first
        p = (co - mid) @ self.frame.T
        self.lo, self.length = float(p[:, 0].min()), float(np.ptp(p[:, 0]))
        self.thick = float(max(np.ptp(p[:, 1]), np.ptp(p[:, 2])))

    def sides(self, co, tris):
        """(fewest corners over the cuts, worst roundness) - 0 corners where a cut meets nothing."""
        import numpy as np                                   # noqa: PLC0415
        p = (co - self.mid) @ self.frame.T
        least, worst = None, 0.0
        for share in _CUTS:
            d = p[:, 0] - (self.lo + share * self.length)
            pts = []
            for i, j in ((0, 1), (1, 2), (2, 0)):
                a, b = tris[:, i], tris[:, j]
                hit = (d[a] < 0.0) != (d[b] < 0.0)
                a, b = a[hit], b[hit]
                t = (d[a] / (d[a] - d[b]))[:, None]
                q = p[a, 1:] + (p[b, 1:] - p[a, 1:]) * t
                pts += [tuple(r) for r in np.round(q, 7).tolist()]
            n, out_of_round = _corners(pts)
            least = n if least is None else min(least, n)
            worst = max(worst, out_of_round)
        return least or 0, worst


def _arrays(me):
    import numpy as np                                       # noqa: PLC0415
    me.calc_loop_triangles()
    co, tri = np.empty(len(me.vertices) * 3), np.empty(len(me.loop_triangles) * 3, dtype=np.int32)
    face, edges = np.empty(len(me.loop_triangles), dtype=np.int32), np.empty(len(me.edges) * 2, dtype=np.int32)
    me.vertices.foreach_get("co", co)
    me.loop_triangles.foreach_get("vertices", tri)
    me.loop_triangles.foreach_get("polygon_index", face)
    me.edges.foreach_get("vertices", edges)
    return co.reshape(-1, 3), tri.reshape(-1, 3), face, edges.reshape(-1, 2)


def find(me, min_sides):
    """[{part, tube, faces (polygon indices), sides, triangles}] of the long round parts with min_sides corners or more, longest
    first, and how many were left out past MAX_TUBES."""
    import numpy as np                                       # noqa: PLC0415
    if not len(me.polygons):
        return [], 0
    co, tri, face, edges = _arrays(me)
    lab = loose_part_labels(len(co), edges)
    tl = lab[tri[:, 0]]
    order = np.argsort(tl, kind="stable")
    cuts = np.nonzero(np.diff(tl[order]))[0] + 1
    found = []
    for idx in np.split(order, cuts):
        if len(idx) < 4 * min_sides // 2:                    # fewer triangles than one ring of quads needs
            continue
        verts = np.unique(tri[idx])
        tube = Tube(co[verts])
        if not tube.thick > 0.0 or tube.length < LONG * tube.thick:
            continue
        n, out_of_round = tube.sides(co, tri[idx])
        if n >= min_sides and out_of_round <= ROUND:
            found.append({"part": int(tl[idx[0]]), "tube": tube, "faces": np.unique(face[idx]), "sides": n,
                          "triangles": len(idx)})
    found.sort(key=lambda r: -r["tube"].length)
    return found[:MAX_TUBES], max(0, len(found) - MAX_TUBES)


def _only(me, faces, keep, name):
    """A copy of me with only `faces` (a boolean per polygon) or, keep False, without them."""
    out = own_layers(me.copy())
    out.name = name
    bm = bmesh.new()
    try:
        bm.from_mesh(out)
        bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[f for f in bm.faces if bool(faces[f.index]) != keep], context="FACES")
        bm.to_mesh(out)
    except Exception:
        bpy.data.meshes.remove(out)
        raise
    finally:
        bm.free()
    return out


def _collapsed(me, ratio):
    """A new mesh: me collapsed to `ratio` of its triangles."""
    ob = bpy.data.objects.new("MifLodTube", me)
    try:
        bpy.context.scene.collection.objects.link(ob)
        mod = ob.modifiers.new("MifLOD", "DECIMATE")
        mod.decimate_type, mod.ratio = "COLLAPSE", ratio
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        return own_layers(bpy.data.meshes.new_from_object(ob.evaluated_get(dg)))
    finally:
        remove_objects([ob])


def _count(me):
    me.calc_loop_triangles()
    return len(me.loop_triangles)


class Keeper:
    """The tubes of one LOD0 mesh and the reduced copies made of them. close() removes its working meshes."""

    def __init__(self, me, min_sides):
        import numpy as np                                   # noqa: PLC0415
        self.min_sides = min_sides
        self.tubes, self.left_out = find(me, min_sides)
        self.triangles = _count(me)
        self.source = me                         # the caller keeps LOD0 alive until close()
        self.parts, self.rest = [], None
        if not self.tubes:
            return
        every = np.zeros(len(me.polygons), dtype=bool)
        try:
            for i, t in enumerate(self.tubes):
                mine = np.zeros(len(me.polygons), dtype=bool)
                mine[t["faces"]] = True
                every |= mine
                self.parts.append(_only(me, mine, True, "MifLodTube%d" % i))
            if not every.all():
                self.rest = _only(me, every, False, "MifLodRest")
        except Exception:
            self.close()
            raise

    def sides(self, i, me):
        co, tri, _f, _e = _arrays(me)
        return self.tubes[i]["tube"].sides(co, tri)[0] if len(tri) else 0

    def build(self, ratio, name, sharpen):
        """The LOD mesh at `ratio`, and its report row. sharpen(mesh, degrees) marks hard edges: on a tube only the turns no
        ring of eight sides makes (45 degrees), so a kept trunk still shades round."""
        import numpy as np                                   # noqa: PLC0415
        made, under, raised, grown = [], [], 0, []
        extra_rest = None
        try:
            for i, src in enumerate(self.parts):
                want = min(self.min_sides, self.tubes[i]["sides"])
                made.append(_collapsed(src, ratio))
                searched = self.sides(i, made[-1]) < want
                if searched:
                    lo, hi = ratio, 1.0
                    bpy.data.meshes.remove(made.pop())
                    made.append(src.copy())
                    for _ in range(_TRIES):
                        mid = (lo + hi) / 2.0
                        trial = _collapsed(src, mid)
                        try:
                            if self.sides(i, trial) >= want:
                                hi = mid
                                trial, made[-1] = made[-1], trial
                            else:
                                lo = mid
                        finally:
                            bpy.data.meshes.remove(trial)
                got = made[-1]
                # A bent board can pass the roundness test. Judge the final candidate against its own LOD0,
                # allowing the same absolute error across a thin edge as along the board.
                before, after = mesh_local_size(src), mesh_local_size(got)
                if any(b - a > 0.01 * max(before) for a, b in zip(before, after)):
                    grown.append(i)
                    bpy.data.meshes.remove(made.pop())
                    continue
                raised += int(searched)
                sharpen(got, 60.0)
                n = self.sides(i, got)
                if n < want:
                    under.append({"part": self.tubes[i]["part"], "sides": n})
            spent = sum(_count(m) for m in made)
            plain = self.rest
            if grown:
                # Give the original faces back to the common collapse, including when every tube grew.
                if made:
                    kept = np.zeros(len(self.source.polygons), dtype=bool)
                    for i, t in enumerate(self.tubes):
                        if i not in grown:
                            kept[t["faces"]] = True
                    extra_rest = _only(self.source, kept, False, "MifLodRest")
                    plain = extra_rest
                else:
                    plain = self.source
            if plain is not None:
                rest = _count(plain)
                share = (self.triangles * ratio - spent) / max(1, rest)
                made.append(_collapsed(plain, min(1.0, max(_REST_FLOOR, share))))
                sharpen(made[-1], None)
            bm = bmesh.new()
            out = None
            try:
                for m in made:
                    bm.from_mesh(m)
                out = made[0].copy()
                out.name = name
                bm.to_mesh(out)
                out.update()
            except Exception:
                if out is not None:
                    bpy.data.meshes.remove(out)
                raise
            finally:
                bm.free()
        finally:
            for m in made:
                bpy.data.meshes.remove(m)
            if extra_rest is not None:
                bpy.data.meshes.remove(extra_rest)
        row = {"count": len(self.tubes), "minSides": self.min_sides, "keptRound": raised, "triangles": spent}
        if under:
            row.update(underMinSides=under[:50], underMinSidesTotal=len(under), underMinSidesTruncated=len(under) > 50)
        if grown:
            row.update(grownParts=[self.tubes[i]["part"] for i in grown[:50]], grownPartsTotal=len(grown),
                       grownPartsTruncated=len(grown) > 50,
                       growthNote="These LOD0 parts grew by over 1% of their longest side and were collapsed with the rest.")
        return out, row

    def close(self):
        for m in self.parts + ([self.rest] if self.rest is not None else []):
            bpy.data.meshes.remove(m)
        self.parts, self.rest = [], None
