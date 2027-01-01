"""One line about each mesh a modeling call touched: closed or open, its shells, genus, volume and size.

WHY (2026-12-25). mesh_quality and mesh_stats answer these facts when asked, so a hole a cut opened or a stray piece was
found in a render, or not at all. Every call that changes a mesh's elements now answers `check`, a row per object, read
off the finished mesh by one measuring function.

One door, as game_ready_build: server._execute calls before() and finish(), so no op carries its own copy. A batch is
checked once, at its end. `check: false` beside an op's params turns it off for the call; set_game_ready_on_build
check:false for the session.

run_python has a door of its own (script_marks, script_report): a line a mesh, the fault first.
"""
import bpy

STATE = {"on": True}
MAX_VERTS = 150000        # an object over this answers counts only
MAX_TOTAL = 400000        # vertices measured for one reply
MAX_ROWS = 6
MAX_MEASURED = 60
MAX_NEAR_VERTS = 20000    # vertices of the object and its neighbours read for one near-miss look
MAX_NEAR = 6              # neighbours looked at

# Calls that bring a mesh in, take one away, copy one or put an older one back: they do not model. run_python answers its
# own changed meshes.
_SKIP = frozenset({
    "undo", "redo", "open_file", "new_file", "file_recover", "clear_scene", "delete_object", "delete_collection", "delete_scene",
    "import_scene", "import_mesh", "append_from_file", "library_override", "duplicate_object", "duplicate_collection",
    "add_collection_instance", "rename_object", "batch_rename", "remap_datablock", "purge_orphans", "run_python", "create_scene",
    "set_current_scene", "bake_mesh_cache", "gen_asset", "gen_mesh", "gen_status", "reference_sheet", "capture_views",
    "open_for_review", "gltf_validate", "io_roundtrip_check", "export_mesh", "export_scene", "render_still"})


def applies(endpoint, params):
    if not isinstance(endpoint, str) or endpoint in _SKIP or not isinstance(params, dict):
        return False
    from . import extensions, ops_undo                                  # noqa: PLC0415
    if extensions.is_extension(endpoint):
        return False
    return endpoint == "batch" or ops_undo.changes_scene(endpoint, params)


def take_flag(endpoint, params):
    """(True to check this call, refusal text or None). `check` is taken off params: no op declares it."""
    if not applies(endpoint, params):
        return False, None
    if "check" not in params:
        return STATE["on"], None
    want = params.pop("check")
    if not isinstance(want, bool):
        return False, ("check must be true or false, got %r: false leaves the check row of each touched mesh out of the "
                       "reply. NOTHING was run." % (want,))
    return want, None


def before():
    sig = {}
    for o in bpy.data.objects:
        me = o.data if o.type == "MESH" else None
        if me is not None:
            sig[o.name] = (me.as_pointer(), len(me.vertices), len(me.edges), len(me.polygons), len(me.loops))
    return sig


def _components(np, n, a, b):
    """The root of each of n items after joining a[i] with b[i]."""
    parent = np.arange(n)
    while len(a):
        ra, rb = parent[a], parent[b]
        apart = ra != rb
        if not apart.any():
            break
        a, b, ra, rb = a[apart], b[apart], ra[apart], rb[apart]
        np.minimum.at(parent, np.maximum(ra, rb), np.minimum(ra, rb))
        while True:
            up = parent[parent]
            if (up == parent).all():
                break
            parent = up
    return parent


def _num(v):
    return float("%.4g" % v)


def measure(obj, max_verts=MAX_VERTS):
    """{object, watertight, boundaryEdges, nonManifoldEdges, shells, genus, volumeCm3, sizeCm, faces} of a mesh object, as
    it stands in the file (modifiers not applied). genus and the volume only of a closed mesh.
    doubledFaces counts extra copies on the same vertices, in either winding. They prevent a watertight verdict."""
    from .ops_mesh import _cm_per_unit                                  # noqa: PLC0415
    me = obj.data
    nv, ne, nf, nl = len(me.vertices), len(me.edges), len(me.polygons), len(me.loops)
    row = {"object": obj.name, "faces": nf}
    if nv > max_verts:
        row.update(vertices=nv, skipped="over %d vertices: counts only, mesh_quality measures it" % max_verts)
        return row
    if not nf:
        row.update(watertight=False, vertices=nv, edges=ne)
        return row
    import numpy as np                                                  # noqa: PLC0415
    co = np.empty(nv * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3).astype(np.float64)
    lv, le = np.empty(nl, dtype=np.int32), np.empty(nl, dtype=np.int32)
    me.loops.foreach_get("vertex_index", lv)
    me.loops.foreach_get("edge_index", le)
    start, total = np.empty(nf, dtype=np.int32), np.empty(nf, dtype=np.int32)
    me.polygons.foreach_get("loop_start", start)
    me.polygons.foreach_get("loop_total", total)
    face = np.empty(nl, dtype=np.int64)
    order = np.argsort(start, kind="stable")
    face[:] = np.repeat(order, total[order])
    following = np.arange(nl) + 1
    last = start + total - 1
    following[last] = start
    uses = np.bincount(le, minlength=ne)
    boundary, wire, many = int((uses == 1).sum()), int((uses == 0).sum()), int((uses > 2).sum())
    # An importer drops the second copy even when every edge has exactly two uses. Compare sorted corner
    # indices in batches of equal width, so a triangle and a quad never share a key.
    doubled = 0
    by_width = np.argsort(total, kind="stable")
    for ids in np.split(by_width, np.nonzero(np.diff(total[by_width]))[0] + 1):
        if len(ids) < 2:
            continue
        width = int(total[ids[0]])
        if width < 3:
            continue
        corners = np.sort(lv[start[ids, None] + np.arange(width)], axis=1)
        keys = corners.view(np.dtype((np.void, width * corners.itemsize))).ravel()
        doubled += len(ids) - len(np.unique(keys))
    if doubled:
        row["doubledFaces"] = doubled
    row["watertight"] = not (boundary or wire or many or doubled)
    row["boundaryEdges"], row["nonManifoldEdges"] = boundary, many
    if wire:
        row["looseEdges"] = wire
    used = np.zeros(nv, dtype=bool)
    used[lv] = True
    ev = np.empty(ne * 2, dtype=np.int32)
    me.edges.foreach_get("vertices", ev)
    touched = used.copy()
    touched[ev] = True
    if not touched.all():
        row["looseVerts"] = int((~touched).sum())
    # the two loops of each edge between two faces
    by_edge = np.argsort(le, kind="stable")
    pair = by_edge[uses[le[by_edge]] == 2]
    l1, l2 = pair[0::2], pair[1::2]
    # shells: faces joined over an edge, whatever number of faces it has
    same = by_edge[1:][le[by_edge][1:] == le[by_edge][:-1]]
    prev = by_edge[:-1][le[by_edge][1:] == le[by_edge][:-1]]
    shell = _components(np, nf, face[prev], face[same])
    row["shells"] = len(np.unique(shell))
    flipped = int((lv[l1] == lv[l2]).sum())
    if flipped:
        row["flippedEdges"] = flipped                                   # neighbours whose normals disagree
    world = np.array(obj.matrix_world, dtype=np.float64)
    cm = _cm_per_unit()
    if row["watertight"]:
        # A VERTEX WHERE TWO SOLIDS TOUCH IS COUNTED ONCE FOR EACH: the corners round it are joined over the edges they
        # share, and each fan is one vertex of the surface, so the Euler number stays that of the closed shells.
        n1, n2 = following[l1], following[l2]
        turned = lv[l1] == lv[l2]
        a = np.concatenate([l1, n1])
        b = np.concatenate([np.where(turned, l2, n2), np.where(turned, n2, l2)])
        fans = len(np.unique(_components(np, nl, a, b)))
        twice = 2 * row["shells"] - (fans - ne + nf)
        if twice >= 0 and twice % 2 == 0:
            row["genus"] = twice // 2
        first = start[face]
        mid = (np.arange(nl) != first) & (np.arange(nl) != last[face])
        p = co - co.mean(axis=0)
        a3, b3, c3 = p[lv[first[mid]]], p[lv[np.nonzero(mid)[0]]], p[lv[following[mid]]]
        vol = float(np.einsum("ij,ij->i", a3, np.cross(b3, c3)).sum() / 6.0)
        row["volumeCm3"] = _num(abs(vol * np.linalg.det(world[:3, :3])) * cm ** 3)
        if vol < 0 and not flipped:
            row["insideOut"] = True
    pts = co[touched] @ world[:3, :3].T
    row["sizeCm"] = [_num(v) for v in (pts.max(axis=0) - pts.min(axis=0)) * cm]
    return row


def near_misses(obj, shells=2, budget=MAX_NEAR_VERTS, seconds=None):
    """[{to, gapMm, move, (part)}] of the parts of obj that stand off a neighbour, or off another of its own parts, by under
    1 % of the smaller one's size and do not touch: a handle 0.3 mm off its mug looks joined in the numbers and in most
    views. move (world units) closes it. [] when nothing is near, or there is too much to read for a one-line check."""
    from mathutils import Vector                                        # noqa: PLC0415
    from . import assembly                                              # noqa: PLC0415
    from .ops_handoff import _HULL_PREFIXES                              # noqa: PLC0415

    def box(o):
        pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
        return [min(p[k] for p in pts) for k in range(3)], [max(p[k] for p in pts) for k in range(3)]
    dg = bpy.context.evaluated_depsgraph_get()

    def drawn(o):                                                        # what is compared is the mesh its modifiers leave
        me = o.evaluated_get(dg).data
        return len(me.vertices) if me is not None and hasattr(me, "vertices") else len(o.data.vertices)
    left = budget - drawn(obj)
    if left < 0 or not obj.data.polygons or obj.hide_get():
        return []
    lo, hi = box(obj)
    size, near = max(hi[k] - lo[k] for k in range(3)), []
    for o in bpy.context.view_layer.objects:
        if o is obj or o.type != "MESH" or not o.data.polygons or o.name.startswith(_HULL_PREFIXES) or o.hide_get():
            continue
        a, b = box(o)
        gap = sum(max(0.0, a[k] - hi[k], lo[k] - b[k]) ** 2 for k in range(3)) ** 0.5
        if gap <= 0.01 * min(size, max(b[k] - a[k] for k in range(3))):
            near.append((gap, drawn(o), o.name, o))
    take = [obj]
    for _gap, count, _name, o in sorted(near, key=lambda r: r[:3])[:MAX_NEAR]:
        if count <= left:
            take.append(o)
            left -= count
    if len(take) == 1 and shells < 2:                                   # one piece with nothing beside it
        return []
    out = []
    for r in assembly.part_gaps(take, None, True, only=obj.name, seconds=seconds).get("nearTouches") or []:
        here, there = (r["a"], r["b"]) if r["a"]["object"] == obj.name else (r["b"], r["a"])
        sign = 1.0 if r["fix"]["move"] == here else -1.0
        row = {"to": there["object"], "gapMm": _num(r["gapMm"]), "move": [_num(sign * v) for v in r["fix"]["by"]]}
        if "part" in here:
            row["part"] = here["part"]
        if "part" in there:
            row["toPart"] = there["part"]
        out.append(row)
    return out


def rows(was, limit=MAX_ROWS):
    """(rows, what was left out or None) for every mesh object that is new or whose elements changed since before()."""
    from .ops_handoff import _HULL_PREFIXES                              # noqa: PLC0415
    changed, seen = [], set()
    for name, sig in before().items():
        obj = bpy.data.objects.get(name)
        if was.get(name) == sig or sig[0] in seen or obj is None or name.startswith(_HULL_PREFIXES):
            continue
        seen.add(sig[0])                                                 # objects sharing one mesh answer once
        changed.append(obj)
    if not changed:
        return [], None
    bpy.context.view_layer.update()                                      # matrix_world of an object just moved
    out, left, near_left = [], MAX_TOTAL, limit                          # near misses only for as many as are shown
    for obj in changed[:MAX_MEASURED]:
        row = measure(obj, max_verts=min(MAX_VERTS, max(left, 0)) if left < MAX_VERTS else MAX_VERTS)
        if "skipped" not in row:
            left -= len(obj.data.vertices)
            if near_left > 0:
                near_left -= 1
                close = near_misses(obj, row.get("shells", 2))
                if close:
                    row["nearTouches"] = close[:3]
                    if len(close) > 3:
                        row["nearTouchCount"] = len(close)
        out.append(row)
    if len(changed) <= limit:
        return out, None
    out.sort(key=lambda r: r.get("watertight", True) and "nearTouches" not in r)                    # the open ones are the ones to see
    rest = out[limit:]
    more = {"objects": len(changed) - limit, "watertight": sum(1 for r in rest if r.get("watertight")),
            "open": sum(1 for r in rest if r.get("watertight") is False)}
    if len(changed) > MAX_MEASURED:
        more["notMeasured"] = len(changed) - MAX_MEASURED
    return out[:limit], more


# ONE LINE ABOUT EACH MESH A SCRIPT CHANGED, THE FAULT FIRST (2026-12-27). run_python read counts back since 2026-12-09
# ({faces, parts, edgesNotOnTwoFaces}); in nine measured builds nobody acted on one, and a prop went out with 396 open edges
# that its own script had printed twice. A bare count says neither whether it is a fault nor where. Now: what is wrong, where,
# and the call that mends it; a sheet's own border is said to be one; parts that hover are named; a mesh that only moved
# is looked at for that alone.
SCRIPT_ROWS = 12
SCRIPT_SECONDS = 0.3          # for the whole report: a build calls run_python ten times and more
SCRIPT_HASHED = 3000000       # vertices read for "has it moved", one script
SCRIPT_OPENINGS = 20000       # faces of a mesh whose openings are looked for


def script_marks():
    """{object name: (mesh, counts, checksum of its points, its place)}, before a script and after it."""
    import zlib                                                          # noqa: PLC0415
    import numpy as np                                                   # noqa: PLC0415
    marks, points, left = {}, {}, SCRIPT_HASHED
    for o in bpy.data.objects:
        me = o.data if o.type == "MESH" else None
        if me is None:
            continue
        key = me.as_pointer()
        if key not in points:
            nv, crc = len(me.vertices), None
            if 0 < nv <= left and me.library is None:
                left -= nv
                co = np.empty(nv * 3, dtype=np.float32)
                me.vertices.foreach_get("co", co)
                crc = zlib.crc32(co.tobytes())
            points[key] = (key, nv, len(me.edges), len(me.polygons), len(me.loops), crc)
        place = tuple(round(v, 6) for r in o.matrix_basis for v in r)
        marks[o.name] = (points[key], place, o.parent.name if o.parent is not None else None)
    return marks


def _long(v):
    """A length in cm as a person writes it."""
    return "%.4g cm" % v if v >= 1.0 else "%.3g mm" % (v * 10.0)


def script_line(row, openings=(), near=(), triangles=None):
    """(the line, True when something in it is a fault)."""
    name, bad = row["object"], []
    if openings:
        first = openings[0]
        bad.append("%d OPENING%s in a part that is otherwise closed, the largest %s across at %s (bl_fill_mesh_loop closes one that is not meant)" % (
            len(openings), "S" if len(openings) > 1 else "", first["said"], first["at"]))
    if row.get("insideOut"):
        bad.append("FACES POINT INWARD (bl_recalc_normals)")
    elif row.get("flippedEdges"):
        bad.append("neighboring faces disagree which side is out along %d edges (bl_recalc_normals)" % row["flippedEdges"])
    if row.get("nonManifoldEdges"):
        bad.append("%d edges join more than two faces" % row["nonManifoldEdges"])
    if row.get("doubledFaces"):
        bad.append("%d doubled faces may leave holes on import (bl_mesh_quality)" % row["doubledFaces"])
    for r in near[:2]:
        who = "part %d" % r["part"] if "part" in r else "it"
        to = ("its part %d" % r["toPart"] if r["to"] == name and "toPart" in r else r["to"])
        bad.append("%s HOVERS %.3g mm from %s: move by %s" % (who, r["gapMm"], to, r["move"]))
    if len(near) > 2:
        bad.append("%d more near misses" % (len(near) - 2))
    fault = bool(bad)
    if "skipped" in row:
        return "%d faces, not measured (%s)" % (row["faces"], row["skipped"]), False
    if not row["faces"]:
        return "no faces, %d vertices" % row.get("vertices", 0), False
    tail = []
    if row.get("watertight"):
        tail.append("closed")
    elif row.get("boundaryEdges") and not openings:
        tail.append("open: %d border edges" % row["boundaryEdges"])
    elif row.get("boundaryEdges"):
        tail.append("%d open edges" % row["boundaryEdges"])
    loose = [("%d loose %s" % (row[k], word)) for k, word in (("looseEdges", "edges"), ("looseVerts", "vertices")) if row.get(k)]
    tail += loose
    tail.append("%d part%s" % (row["shells"], "" if row["shells"] == 1 else "s"))
    if triangles is not None:
        tail.append("%d triangles" % triangles)
    if row.get("sizeCm"):
        tail.append(" x ".join("%.4g" % v for v in row["sizeCm"]) + " cm")
    if row.get("volumeCm3") and row["volumeCm3"] >= 0.01:
        tail.append("%.4g cm3" % row["volumeCm3"])
    return "; ".join(bad + [", ".join(tail)]), fault


def script_report(was, limit=SCRIPT_ROWS, seconds=SCRIPT_SECONDS):
    """{meshesChanged: {object: line}, meshesToCheck: [names], meshesMore: ...}, the faults first; {} when no mesh changed. Never
    raises: a read-back must not fail the script it describes."""
    if was is None:
        return {}
    import time                                                          # noqa: PLC0415
    began = time.perf_counter()

    def spent():
        return time.perf_counter() - began > seconds
    try:
        from . import to_decide                                          # noqa: PLC0415
        from .ops_handoff import _HULL_PREFIXES                          # noqa: PLC0415
        from .ops_mesh import _cm_per_unit                                # noqa: PLC0415
        shaped, moved, seen = [], [], set()
        for name, sig in script_marks().items():
            old = was.get(name)
            if old == sig or name.startswith(_HULL_PREFIXES):
                continue
            if old is not None and old[0] == sig[0]:
                moved.append(name)
            elif sig[0][0] not in seen:                                  # objects sharing one mesh answer once
                seen.add(sig[0][0])
                shaped.append(name)
        if not shaped and not moved:
            return {}
        bpy.context.view_layer.update()
        shown = {o.name for o in bpy.context.view_layer.objects}
        found, unread, cm = [], [], _cm_per_unit()
        for name in shaped:
            if spent():
                unread.append(name)
                continue
            obj = bpy.data.objects[name]
            row = measure(obj)
            holes = []
            if row.get("boundaryEdges") and row["faces"] <= SCRIPT_OPENINGS and not spent():
                holes = to_decide._surface(obj, obj.matrix_world)[0]
                for h in holes:
                    h["said"] = _long(h["across"] * cm)
            found.append([name, row, holes, [], len(obj.data.loops) - 2 * len(obj.data.polygons)])
        # what hovers is looked for last, in what time is left: the parts built or moved, each beside its neighbors
        by_name, not_near = {f[0]: f for f in found}, 0
        for name in [f[0] for f in found] + moved:
            left = seconds - (time.perf_counter() - began)
            if left <= 0:
                not_near += 1
                continue
            if name not in shown:
                continue
            f = by_name.get(name)
            try:
                close = near_misses(bpy.data.objects[name], f[1].get("shells", 2) if f else 1, budget=6000, seconds=left)
            except Exception:                                            # noqa: BLE001 - too many parts to compare, say
                not_near += 1
                continue
            if f:
                f[3] = close
            elif close:
                obj = bpy.data.objects[name]
                found.append([name, measure(obj), [], close, len(obj.data.loops) - 2 * len(obj.data.polygons)])
        lines = [(name,) + script_line(row, holes, close, tris) for name, row, holes, close, tris in found]
        lines.sort(key=lambda r: not r[2])
        out = {}
        if lines:
            out["meshesChanged"] = {name: said for name, said, _bad in lines[:limit]}
        bad = [name for name, _said, b in lines if b]
        if bad:
            out["meshesToCheck"] = bad[:limit]
        more = {}
        if len(lines) > limit:
            more["changedToo"] = len(lines) - limit
            if len(bad) > limit:
                more["withFaults"] = len(bad) - limit
        if unread:
            more["notMeasured"] = "%d meshes: the read-back's %.1f s are spent" % (len(unread), seconds)
        if not_near:
            more["notCheckedForGaps"] = not_near
        if more:
            out["meshesMore"] = more
        return out
    except Exception as exc:                                             # noqa: BLE001
        return {"meshesChangedError": "%s: %s" % (type(exc).__name__, str(exc)[:200])}


def finish(was, response):
    """Add `check` to a reply. Never raises: a check must not cost the call it describes."""
    if was is None or not isinstance(response, dict) or "check" in response or "variants" in response or response.get("nothingWritten"):
        return response
    try:
        found, more = rows(was)
        if found:
            response["check"] = found
        if more:
            response["checkMore"] = more
    except Exception as exc:                                             # noqa: BLE001
        response["checkError"] = "%s: %s" % (type(exc).__name__, exc)
    return response
