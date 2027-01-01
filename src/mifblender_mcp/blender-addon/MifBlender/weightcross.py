"""Weights taken from the wrong limb, found and put right after a transfer by nearest surface (2026-12-28).

WHAT GOES WRONG. Where two parts of a body come close - the crotch, an armpit, fingers - the skin nearest to a garment's vertex
can be the OTHER part's. On a trouser leg lofted round the left thigh 40 vertices took the right thigh's weights, and in a stride
the edges beside them were pulled to 8.9 times their length.

WHY NOT SIMPLY THE NEAREST SKIN THAT FACES THE SAME WAY. A lining faces the body, so for it that rule picks the far limb. The facing
only offers a second candidate; the garment decides. A patch is changed when the second candidate agrees better with the weights
just outside the patch than what it has, which a lining's never does, and where both say nearly the same nothing is touched.

DATA PATH. Called between the operator and the filters of transfer_weights, with both meshes in rest: evaluated source triangles
and the weights of their corners -> weights per destination vertex -> the source's groups on the destination.
"""
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.interpolate import poly_3d_calc

import bpy

DIFFER = 0.1            # design choice: the share of its weight a vertex has on other bones before the two candidates count as different
FACING = 0.2            # design choice: cosine between the vertex's and the skin's normal from which they face the same way
FAR = 0.25              # design choice: no second candidate further off than this share of the source's diagonal


def _unit(w, bones):
    """The shares on the bones (every group where no skeleton is known): masks and region groups move nothing and would thin it out."""
    w = {k: v for k, v in w.items() if k in bones} if bones else w
    total = sum(w.values())
    return {k: v / total for k, v in w.items()} if total > 1e-9 else {}


def _apart(a, b):
    """0 the same share on the same bones, 1 nothing in common; both are shares that add up to 1."""
    return 0.5 * sum(abs(a.get(k, 0.0) - b.get(k, 0.0)) for k in set(a) | set(b))


def _source(src):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = src.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        me.calc_loop_triangles()
        mw = ev.matrix_world
        co = [mw @ v.co for v in me.vertices]
        tris = [tuple(t.vertices) for t in me.loop_triangles]
        names = [g.name for g in src.vertex_groups]
        weights = [{names[g.group]: g.weight for g in v.groups if g.group < len(names) and g.weight > 0.0} for v in me.vertices]
    finally:
        ev.to_mesh_clear()
    return co, tris, weights


def _second(tree, co, tris, weights, at, normal, near, far):
    """The weights of the nearest skin that faces the vertex's way, or None."""
    reach = max(near * 2.0, far / 32.0)
    while True:
        best = min((h for h in tree.find_nearest_range(at, reach) if h[1].dot(normal) > FACING), key=lambda h: h[3], default=None)
        if best is not None:
            tri = tris[best[2]]
            share = poly_3d_calc([co[i] for i in tri], best[0])
            out = {}
            for i, s in zip(tri, share):
                for k, w in weights[i].items():
                    out[k] = out.get(k, 0.0) + w * s
            return out
        if reach >= far:
            return None
        reach = min(reach * 2.0, far)


def mend(src, dst, write=True, bones=()):
    """{} when no vertex took another limb's weights, else {vertices, patches, worst: [{at, had, now}]}; written unless told not to."""
    co, tris, weights = _source(src)
    if not tris or not dst.data.polygons:
        return {}
    tree = BVHTree.FromPolygons(co, tris, all_triangles=True)
    lo, hi = (Vector([f(c[i] for c in co) for i in range(3)]) for f in (min, max))
    far = (hi - lo).length * FAR
    dw = dst.matrix_world
    turn = dw.to_3x3().inverted_safe().transposed()
    me = dst.data
    names = {g.index: g.name for g in dst.vertex_groups}
    known = {g.name for g in src.vertex_groups}

    def has(i):
        return {names[g.group]: g.weight for g in me.vertices[i].groups if names.get(g.group) in known and g.weight > 0.0}
    other = {}
    for v in me.vertices:
        at, normal = dw @ v.co, (turn @ v.normal).normalized()
        _p, skin, _i, near = tree.find_nearest(at)
        if skin is None or skin.dot(normal) >= FACING:
            continue
        second = _second(tree, co, tris, weights, at, normal, near, far)
        if second and _apart(_unit(has(v.index), bones), _unit(second, bones)) > DIFFER:
            other[v.index] = second
    if not other:
        return {}
    beside = {i: [] for i in other}
    for e in me.edges:
        a, b = e.vertices
        if a in other:
            beside[a].append(b)
        if b in other:
            beside[b].append(a)
    seen, rows, patches = set(), [], 0
    for start in other:
        if start in seen:
            continue
        patch, todo = [], [start]
        seen.add(start)
        while todo:
            i = todo.pop()
            patch.append(i)
            for j in beside[i]:
                if j in other and j not in seen:
                    seen.add(j)
                    todo.append(j)
        rim = [(i, j) for i in patch for j in beside[i] if j not in other]
        now = sum(_apart(_unit(has(i), bones), _unit(has(j), bones)) for i, j in rim)
        then = sum(_apart(_unit(other[i], bones), _unit(has(j), bones)) for i, j in rim)
        if not rim or then >= now:
            continue                                        # a lining, or a seam where two limbs really meet
        patches += 1
        rows += patch
    if not rows:
        return {}
    told = []
    for i in rows:
        old, new = _unit(has(i), bones), _unit(other[i], bones)
        if len(told) < 3 and max(old, key=old.get, default=None) != max(new, key=new.get, default=None):
            told.append({"vertex": i, "at": [round(c, 4) for c in dw @ me.vertices[i].co], "had": max(old, key=old.get, default=None),
                         "now": max(new, key=new.get, default=None)})
    if write:
        for i in rows:
            for g in list(me.vertices[i].groups):
                if names.get(g.group) in known:
                    dst.vertex_groups[g.group].remove([i])
            for k, w in other[i].items():
                (dst.vertex_groups.get(k) or dst.vertex_groups.new(name=k)).add([i], w, "REPLACE")
    return {"vertices": len(rows), "patches": patches, "mended": write, "examples": told}
