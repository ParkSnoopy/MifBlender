# Copyright 2026 Mifsopo. All Rights Reserved.
"""What a game-ready check sees and cannot rule on: named with its number, its place and the call that settles it.

WHY (measured 2026-12-27 on a kit of 60 props with 46 planted faults). gameReady passed all five props with a face missing,
all five with split vertices along a third of their edges, and the one part that faced inward on such a mesh, because an
open edge is right on a sheet and split vertices are how a file format stores a hard edge. That is true, and it left the
caller with a "pass" and, in the summary over many objects, not one word. So these do not fail a mesh; they are listed.

  openings       a loop of open edges in a part that is otherwise closed: a missing face, or a barrel without its lid.
                 Told from a sheet by the area its loop spans against the part's surface: a sheet's border spans the whole
                 of it, a missing face a small share. Counted after the split vertices are joined, on a copy.
  splitVertices  vertices on open edges that lie on another one: faces that touch without being joined.
  facesInward    a part that is closed once joined and faces in. The winding check reads closed parts only.
  copiedMaterials  slots that hold Name.001 while Name says the same thing: two draw calls for one material.
  missingImages  a texture whose file is not there and is not packed.
  sheenWeightLost  a sheen weight between 0 and 1: Blender's glTF exporter writes the tint only, so the file has all of it.
  originAway     the origin outside the mesh's own box by over a tenth of its longest side.
  uvOutside      UVs past 0-1: right for a tiling texture, wrong for a bake.
"""
from __future__ import annotations

import os

import bmesh
import bpy
import mathutils

from . import viewerlight

# A missing side of a cube spans a sixth of it against five sides left, 0.2; one sheet spans all of itself, 1, and a half
# sphere's rim half of it. Between them there is no measured line: a third is a choice.
OPENING_SHARE = 1.0 / 3.0
ORIGIN_SHARE = 0.1
MAX_FACES = 200000

MEANS = {
    "openings": "a hole in a part that is otherwise closed: a missing face, or meant (a barrel without its lid)",
    "splitVertices": "faces that touch without being joined: a fault on a modeled mesh, usual on one read from a game file",
    "facesInward": "a part whose faces all point in, seen once its split vertices are joined",
    "copiedMaterials": "two materials with the same content under two names",
    "missingImages": "the texture's file is not there and it is not packed: it exports without it",
    "sheenWeightLost": "a glTF written by Blender's own exporter has this sheen at full strength: bl_export_scene writes it right",
    "originAway": "the origin lies outside the mesh, so it is placed and turned round a point beside it",
    "uvOutside": "UVs past 0-1: right for a tiling texture, wrong for a bake or an atlas",
}


def _loops(edges):
    """Boundary edges grouped into loops (edges joined end to end)."""
    left, out = set(edges), []
    while left:
        todo, loop = [left.pop()], []
        while todo:
            e = todo.pop()
            loop.append(e)
            for v in e.verts:
                for n in v.link_edges:
                    if n in left:
                        left.remove(n)
                        todo.append(n)
        out.append(loop)
    return out


def _span(loop, middle):
    """The area a loop spans, from its directed edges about its middle (each edge walked as its one face walks it)."""
    total = mathutils.Vector()
    for e in loop:
        lp = e.link_loops[0]
        a, b = lp.vert.co - middle, lp.link_loop_next.vert.co - middle
        total += a.cross(b)
    return 0.5 * total.length


def _surface(obj, world):
    """(openings, split vertex count, inward part count, the distance they were joined at in mesh units), in world space on
    a joined copy."""
    me = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        rim = [v for v in bm.verts if any(len(e.link_faces) == 1 for e in v.link_edges)]
        if not rim:
            return [], 0, 0, 0.0
        size = max((max(c) - min(c) for c in zip(*(v.co for v in bm.verts))), default=0.0)
        near = float("%.1g" % max(size * 1e-6, 1e-9))
        before = len(bm.verts)
        bmesh.ops.remove_doubles(bm, verts=rim, dist=near)
        split = before - len(bm.verts)
        bm.transform(world)
        if world.determinant() < 0.0:                       # a mirrored scale turns the winding, not the look
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
        inward = 0
        if split:
            from .ops_mesh import _winding_scan             # noqa: PLC0415 - that file reads this one
            bm.faces.index_update()
            bm.edges.index_update()
            inward = len(_winding_scan(bm, None)[1])
        part, area, seen = {}, [], set()
        for f0 in bm.faces:
            if f0 in seen:
                continue
            todo, total = [f0], 0.0
            seen.add(f0)
            while todo:
                f = todo.pop()
                part[f] = len(area)
                total += f.calc_area()
                for e in f.edges:
                    for g in e.link_faces:
                        if g not in seen:
                            seen.add(g)
                            todo.append(g)
            area.append(total)
        rows = []
        for loop in _loops([e for e in bm.edges if len(e.link_faces) == 1]):
            pts = [v.co for v in {v for e in loop for v in e.verts}]
            middle = sum(pts, mathutils.Vector()) / len(pts)
            whole = area[part[loop[0].link_faces[0]]]
            share = _span(loop, middle) / whole if whole > 0.0 else 1.0
            if share < OPENING_SHARE:
                rows.append({"at": [round(c, 4) for c in middle], "edges": len(loop), "shareOfPart": round(share, 4),
                             "across": round(max(max(c) - min(c) for c in zip(*pts)), 4)})
        rows.sort(key=lambda r: -r["shareOfPart"])
        return rows, split, inward, near
    finally:
        bm.free()


def _images(mats):
    todo, seen, out = [m.node_tree for m in mats if m.node_tree], set(), []
    while todo:
        tree = todo.pop()
        if tree in seen:
            continue
        seen.add(tree)
        for n in tree.nodes:
            if getattr(n, "node_tree", None) is not None:
                todo.append(n.node_tree)
            im = getattr(n, "image", None)
            if im is not None and im not in out:
                out.append(im)
    return out


def rows(obj, uv_outside=0):
    """[{what, measured, ..., fix}] for one mesh object; an empty list when there is nothing to decide."""
    me, name, out = obj.data, obj.name, []

    def row(what, measured, fix=None, **more):
        out.append(dict(what=what, measured=measured, **more, **({"fix": fix} if fix else {})))

    if len(me.polygons) <= MAX_FACES:
        openings, split, inward, near = _surface(obj, obj.matrix_world)
        if openings:
            row("openings", len(openings), {"call": "fill_mesh_loop", "args": {"object": name, "loopNear": openings[0]["at"]}},
                places=openings[:5])
        if split:
            row("splitVertices", split, {"call": "clean_mesh", "args": {"object": name, "mergeDistance": near}})
        if inward:
            row("facesInward", inward, {"call": "clean_mesh", "args": {"object": name, "mergeDistance": near,
                                                                        "recalcNormals": True}})
    mats = [m for m in dict.fromkeys(me.materials) if m is not None]
    from .ops_datablock import _DUP_SUFFIX, _fingerprint     # noqa: PLC0415
    copies = []
    for m in mats:
        hit = _DUP_SUFFIX.match(m.name)
        base = bpy.data.materials.get(hit.group(1)) if hit else None
        if base is not None and base.library is None and m.library is None \
                and _fingerprint("MATERIAL", base) == _fingerprint("MATERIAL", m):
            copies.append(m.name)
    if copies:
        row("copiedMaterials", len(copies), {"call": "remap_datablock", "args": {
            "kind": "MATERIAL", "mode": "DEDUPE", "names": sorted({_DUP_SUFFIX.match(n).group(1) for n in copies})}}, names=copies)
    lost = [im.name for im in _images(mats) if im.source == "FILE" and im.packed_file is None and im.filepath
            and not im.is_dirty and not os.path.isfile(bpy.path.abspath(im.filepath, library=im.library))]
    if lost:
        row("missingImages", len(lost), names=lost)
    thin = [m.name for m, _w, _t in viewerlight.sheens(mats)]
    if thin:
        row("sheenWeightLost", len(thin), names=thin)
    if me.vertices:
        box = [mathutils.Vector(c) for c in obj.bound_box]
        lo, hi = ([f(v[k] for v in box) for k in range(3)] for f in (min, max))
        k3 = [abs(s) for s in obj.matrix_world.to_scale()]
        away = mathutils.Vector([max(lo[k], 0.0, -hi[k]) * k3[k] for k in range(3)]).length
        if away > ORIGIN_SHARE * max((hi[k] - lo[k]) * k3[k] for k in range(3)):
            row("originAway", round(away, 4), {"call": "set_origin", "args": {"object": name, "mode": "bottom"}})
    if uv_outside:
        row("uvOutside", uv_outside)
    return out


def over_set(rows_by_object):
    """{what: {objects, means}} over many objects, so one line says where to look."""
    out = {}
    for name, found in rows_by_object:
        for r in found or []:
            out.setdefault(r["what"], {"objects": [], "means": MEANS[r["what"]]})["objects"].append(name)
    return {k: out[k] for k in MEANS if k in out}
