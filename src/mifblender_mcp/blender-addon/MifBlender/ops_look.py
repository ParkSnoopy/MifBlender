# Copyright 2026 Mifsopo. All Rights Reserved.
"""look: a picture of what the scene looks like now, with nothing to set up and nothing left behind (2026-12-27).

THE GAP, read off 24 measured builds. An assistant that shapes in Python wrote its own camera, lights and render settings in
every build, wrote the file, and then opened it with a second call - three to six times a build, a round trip each, and the
lights had to come out of the scene again. The tools that could do it need a camera first (render_still, render_viewport), draw
without light (capture_views) or change the scene (look_studio). This is one call after any change, and run_python carries it as
`look`, so the picture comes back with the reply of the script that made the shape.

THE SCENE IS NOT TOUCHED. The studio pictures render in a scene of their own that borrows the objects and is removed after,
so the person's camera, lights, world, engine and output are never written. A picture through a camera of the scene, or in the
scene's own light, renders the scene itself with a small size and few samples, and every setting is put back.
"""
from __future__ import annotations

import math
import os
import tempfile
import time

import bpy
import mathutils

from . import drawcheck, viewerlight
from .ops_common import MifOpError, get_object, reject_unknown, remove_objects, take, take_int
from .ops_lookdev import _ls_world, _render_visible_meshes

_NAME = "MifLook"
_KEYS = {"show", "objects", "light", "resolution", "samples"}
_TYPES = ("MESH", "CURVE", "CURVES", "SURFACE", "META", "FONT", "GPENCIL", "GREASEPENCIL", "VOLUME", "POINTCLOUD")
# the direction from the subject to the camera: degrees round it from the front (-Y), degrees up
VIEWS = {"corner": (35.0, 20.0), "back_corner": (215.0, 20.0), "front": (0.0, 0.0), "back": (180.0, 0.0),
         "right": (90.0, 0.0), "left": (-90.0, 0.0), "top": (0.0, 89.9), "bottom": (0.0, -89.9)}
MAX_SHOTS = 4
_PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
_LENS = 60.0
_SAMPLES = 24
# IN CYCLES HALF OF THAT, WITH THE DENOISER'S MIDDLE SETTING (2026-12-27). On a processor the usual picture took 32 to 38
# seconds of its time, and 16 to 19 so, close-ups 40 to 50 and 19 to 25: two chairs, two extinguishers and a robot, far and
# near, and side by side at full size neither cloth nor small letters nor worn paint showed a difference. Fewer bounces saved
# nothing. A number of samples that is asked for is drawn as asked.
_CYCLES_SAMPLES = 12
_VIEWER_SAMPLES, _VIEWER_SIZE = 8, 512   # a glance at the colors, not a picture to judge the shape by
_SHEET_SAMPLES = 10                   # a cell is small, and there are eight
SHEET = 8                             # cells of a frames picture, four in a row
# What moves with the frame is evaluated anew in another scene, from its first frame: these are drawn where they are
_SIMULATED = {"CLOTH", "SOFT_BODY", "FLUID", "DYNAMIC_PAINT", "PARTICLE_SYSTEM"}
_FOLDER = os.path.join(tempfile.gettempdir(), "MifBridge", "look")


def _bounds(objs, dg):
    pts = []
    for o in objs:
        ev = o.evaluated_get(dg)
        pts += [ev.matrix_world @ mathutils.Vector(c) for c in ev.bound_box]
        if o.type == "EMPTY" and o.instance_collection is not None:
            for i in dg.object_instances:
                if i.is_instance and i.parent is not None and i.parent.original == o:
                    pts += [i.matrix_world @ mathutils.Vector(c) for c in i.object.bound_box]
    lo = mathutils.Vector([min(p[i] for p in pts) for i in range(3)])
    hi = mathutils.Vector([max(p[i] for p in pts) for i in range(3)])
    return lo, hi


def _bent_backdrop(ob, dg):
    """Whether `ob` is a studio backdrop: one open sheet, a floor that bends up into one wall. Read off its faces, which all
    look up or to the one side the wall faces: a room has a second wall, a thing has an underside."""
    import numpy as np
    me = ob.evaluated_get(dg).data if ob.type == "MESH" else None
    if me is None or not 2 <= len(me.polygons) <= 20000 or len(me.edges) * 2 <= sum(p.loop_total for p in me.polygons):
        return False
    n = np.empty(len(me.polygons) * 3, dtype=np.float32)
    area = np.empty(len(me.polygons), dtype=np.float32)
    me.polygons.foreach_get("normal", n)
    me.polygons.foreach_get("area", area)
    n = n.reshape(-1, 3) @ np.array(ob.matrix_world.to_3x3().normalized().transposed(), dtype=np.float32)
    floor, wall = np.abs(n[:, 2]) > 0.98, np.abs(n[:, 2]) < 0.2
    whole = float(area.sum())
    if whole <= 0.0 or min(float(area[floor].sum()), float(area[wall].sum())) < 0.1 * whole:
        return False
    if float((n[floor, 2] * area[floor]).sum()) < 0.0:
        n = -n
    to = (n[wall, :2] * area[wall, None]).sum(axis=0)
    size = float(np.hypot(*to))
    if size < 0.9 * float((area[wall] * np.hypot(n[wall, 0], n[wall, 1])).sum()):
        return False                                         # walls that face each other, or round it
    to = to / size
    along, off = n[:, :2] @ to, n[:, :2] @ np.array((-to[1], to[0]))
    return bool(n[:, 2].min() > -0.1 and along.min() > -0.1 and np.abs(off).max() < 0.1)


def _without_ground(objs, dg):
    """objs without a ground sheet or a studio backdrop: one more than three times as wide as all the others together. It is
    drawn, but framing it left a 0.7 m figure on a 6 m floor a few pixels high, and a chair before its bent backdrop too
    (4 of 4 builds, 2026-12-27)."""
    if len(objs) < 2:
        return objs
    boxes = [(o, _bounds([o], dg)) for o in objs]
    flat = [o for o, (lo, hi) in boxes if hi.z - lo.z < 0.02 * max(hi.x - lo.x, hi.y - lo.y) or _bent_backdrop(o, dg)]
    rest = [o for o in objs if o not in flat]
    if not flat or not rest:
        return objs
    lo, hi = _bounds(rest, dg)
    wide = max(hi.x - lo.x, hi.y - lo.y, hi.z - lo.z)
    ground = {o.name for o, (a, b) in boxes if o in flat and max(b.x - a.x, b.y - a.y) > 3.0 * wide}
    return [o for o in objs if o.name not in ground]


def _angles(view):
    return VIEWS[view] if isinstance(view, str) else view


def _spot(word, tail):
    """A place to look at, {at, across, from}, as ((lo, hi), angles, what the reply calls it)."""
    reject_unknown(word, {"at", "across", "from"}, "look's show", notes={
        "view": "the side is from", "zoom": "across is how many metres the picture shows", "azimuth": "from: [degrees "
        "round from the front, degrees up]", "elevation": "from: [degrees round from the front, degrees up]"})
    def numbers(v, n):
        return isinstance(v, (list, tuple)) and len(v) == n and all(
            isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in v)
    at, across, side = word.get("at"), word.get("across"), word.get("from", "corner")
    if not numbers(at, 3):
        raise MifOpError("at is the point to look at, [x, y, z] in metres, got %r. %s" % (at, tail))
    if not numbers([across], 1) or across <= 0:
        raise MifOpError("across is how many metres the picture shows, got %r. %s" % (across, tail))
    if isinstance(side, str) and side.strip().lower().replace(" ", "_") in VIEWS:
        angles = VIEWS[side.strip().lower().replace(" ", "_")]
    elif numbers(side, 2) and -90 <= side[1] <= 90:
        angles = (float(side[0]), max(-89.9, min(89.9, float(side[1]))))
    else:
        raise MifOpError("from is one of %s, or [degrees round from the front, degrees up -90 to 90], got %r. %s"
                         % (", ".join(VIEWS), side, tail))
    return at, float(across), angles


def _stands(size, az, el):
    """(direction to the camera, right, up) of a view."""
    a, e = math.radians(az), math.radians(el)
    to = mathutils.Vector((math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)))
    right = mathutils.Vector((math.cos(a), math.sin(a), 0.0))
    return to, right, to.cross(right)


def _camera(sc, lo, hi, view, share):
    """A camera that holds the box lo..hi from the view's side, filling the picture. share is width / height."""
    data = bpy.data.cameras.new(_NAME)
    ob = bpy.data.objects.new(_NAME, data)
    sc.collection.objects.link(ob)
    data.lens = _LENS
    data.sensor_fit = "HORIZONTAL"
    tan_h = data.sensor_width / 2.0 / data.lens
    tan_v = tan_h / share
    centre = (lo + hi) / 2.0
    to, right, up = _stands(hi - lo, *_angles(view))
    far = 1e-4
    for i in range(8):
        c = mathutils.Vector([(hi if i >> k & 1 else lo)[k] for k in range(3)]) - centre
        depth = c.dot(to)
        far = max(far, depth + abs(c.dot(right)) / tan_h, depth + abs(c.dot(up)) / tan_v)
    far *= 1.06
    ob.location = centre + to * far
    ob.rotation_mode = "QUATERNION"
    ob.rotation_quaternion = mathutils.Matrix((right, up, to)).transposed().to_quaternion()
    size = max((hi - lo).length, 1e-4)
    data.clip_start = max(min(far * 0.01, size * 0.01), 1e-5)
    data.clip_end = far + size * 40.0
    return ob


def _spot_camera(sc, at, across, angles):
    """A camera whose picture is `across` metres wide at the point `at`, seen from `angles`."""
    data = bpy.data.cameras.new(_NAME)
    ob = bpy.data.objects.new(_NAME, data)
    sc.collection.objects.link(ob)
    data.lens, data.sensor_fit = _LENS, "HORIZONTAL"
    to, right, up = _stands(None, *angles)
    far = across * data.lens / data.sensor_width
    ob.location = mathutils.Vector(at) + to * far
    ob.rotation_mode = "QUATERNION"
    ob.rotation_quaternion = mathutils.Matrix((right, up, to)).transposed().to_quaternion()
    data.clip_start, data.clip_end = max(far * 0.01, 1e-5), far * 200.0
    return ob


def _studio(sc, lo, hi, made):
    """A floor under the subject and three soft lights in `sc`, sized to it."""
    centre, radius = (lo + hi) / 2.0, max((hi - lo).length / 2.0, 1e-4)
    for name, az, el, power in (("Key", 80.0, 45.0, 1.0), ("Fill", -30.0, 15.0, 0.3), ("Rim", 200.0, 40.0, 0.7)):
        data = bpy.data.lights.new(_NAME + name, "AREA")
        data.size = radius * 2.0
        data.energy = 4.0 * (4.0 * radius) ** 2 * power
        ob = bpy.data.objects.new(_NAME + name, data)
        sc.collection.objects.link(ob)
        made.append(ob)
        to, _r, _u = _stands(None, az, el)
        ob.location = centre + to * 4.0 * radius
        ob.rotation_euler = to.to_track_quat("Z", "Y").to_euler()
    me = bpy.data.meshes.new(_NAME + "Floor")
    s = radius * 12.0
    z = -radius * 0.002                                   # a hair under it, so a flat underside does not flicker
    me.from_pydata([(-s, -s, z), (s, -s, z), (s, s, z), (-s, s, z)], [], [(0, 1, 2, 3)])
    mat = bpy.data.materials.new(_NAME + "Floor")
    if bpy.app.version < (5, 0):
        mat.use_nodes = True
    node = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if node is not None:
        node.inputs["Base Color"].default_value = (0.18, 0.18, 0.18, 1.0)
        node.inputs["Roughness"].default_value = 0.9
    me.materials.append(mat)
    floor = bpy.data.objects.new(_NAME + "Floor", me)
    floor.location = (centre.x, centre.y, lo.z)
    sc.collection.objects.link(floor)
    made.append(floor)
    return floor, mat


def _put(undo, holder, attr, value):
    if hasattr(holder, attr) and getattr(holder, attr) != value:
        undo.append(lambda h=holder, a=attr, v=getattr(holder, attr): setattr(h, a, v))
        setattr(holder, attr, value)


def _quick_cycles(sc, undo, samples, fast=False, usual=False):
    if "CYCLES" not in sc.render.engine or not hasattr(sc, "cycles"):
        return
    values = (("samples", _CYCLES_SAMPLES if usual else samples), ("use_adaptive_sampling", True), ("adaptive_threshold", 0.05),
              ("use_denoising", True), ("denoiser", "OPENIMAGEDENOISE"))
    if usual:
        values += (("denoising_quality", "BALANCED"),)
    if fast:                                               # half of a small picture's time was the denoiser
        values += (("denoising_quality", "FAST"), ("denoising_prefilter", "NONE"), ("denoising_input_passes", "RGB"))
    for attr, value in values:
        try:
            _put(undo, sc.cycles, attr, value)
        except TypeError:                                  # a build without the denoiser
            pass


def _light_settings(sc, undo, width, height, samples):
    """A small quick picture on `sc`; what was there goes on `undo`."""
    r = sc.render
    for attr, value in (("resolution_x", width), ("resolution_y", height), ("resolution_percentage", 100),
                        ("use_border", False), ("use_sequencer", False), ("use_multiview", False),
                        ("film_transparent", False), ("use_file_extension", True), ("use_overwrite", True)):
        _put(undo, r, attr, value)
    img = r.image_settings
    _put(undo, img, "media_type", "IMAGE")
    _put(undo, img, "file_format", "PNG")
    _put(undo, img, "color_mode", "RGB")
    _put(undo, img, "color_depth", "8")
    if "EEVEE" in r.engine and hasattr(sc, "eevee"):
        _put(undo, sc.eevee, "taa_render_samples", samples)


def _keyed_values(objs):
    """[(holder, path, index, value)] of every keyed channel of the objects, their data and their materials."""
    from .ops_anim import _fcurves                           # noqa: PLC0415
    holders = set()
    for o in objs:
        slots = [s.material for s in o.material_slots if s.material]
        holders |= {o, o.data, getattr(o.data, "shape_keys", None), *slots, *(m.node_tree for m in slots)}
    out = []
    for h in holders - {None}:
        for c in _fcurves(h):
            try:
                got = h.path_resolve(c.data_path)
                out.append((h, c.data_path, c.array_index, got[c.array_index] if hasattr(got, "__len__")
                            and not isinstance(got, str) else got))
            except (ValueError, IndexError, TypeError):
                pass
    return out


def _put_keyed_back(values):
    """A render plays the current frame into the file, so a pose changed and not keyed yet was gone after it (any render does
    this). Those values come back; returns the names of what held one."""
    changed = set()
    for h, path, index, was in values:
        head, _dot, attr = path.rpartition(".")
        try:
            if path.endswith("]"):                           # a custom property: ["name"], perhaps behind a bone
                cut = path.rindex("[")
                holder, attr = h.path_resolve(path[:cut]) if cut else h, None
                key = path[cut + 2:-2]
            else:
                holder, key = h.path_resolve(head) if head else h, None
            now = holder[key] if key is not None else getattr(holder, attr)
            many = hasattr(now, "__len__") and not isinstance(now, str)
            if (now[index] if many else now) == was:
                continue
            if many:
                now[index] = was
            elif key is not None:
                holder[key] = was
            else:
                setattr(holder, attr, was)
            changed.add(h.name)
        except (ValueError, IndexError, TypeError, AttributeError, KeyError):
            pass
    return sorted(changed)


class KeptPose:
    """Around another tool's render: what was moved and not keyed is where it was afterwards, and `reply` says so. The picture
    itself shows the keyed place, since that is what Blender renders."""

    def __init__(self, sc):
        self.sc, self.names = sc, []

    def __enter__(self):
        self.frame, self.values = self.sc.frame_current, _keyed_values(getattr(self.sc, "objects", ()))
        return self

    def __exit__(self, *exc):
        if self.values and self.sc.frame_current == self.frame:
            self.names = _put_keyed_back(self.values)
        return False

    @property
    def reply(self):
        return {"changedWithoutKey": self.names, "changedWithoutKeyNote": "moved from their keys and not keyed: the picture shows "
                "them at their keys, and they stand again where they stood."} if self.names else {}


class _Playing:
    """`sc` as the scene the operators see. render(scene=...) sets that scene's frame to the open scene's first."""

    def __init__(self, sc):
        self.sc, self.win, self.was = sc, None, None

    def __enter__(self):
        self.over = bpy.context.temp_override(scene=self.sc, view_layer=self.sc.view_layers[0])
        self.over.__enter__()
        if bpy.context.scene != self.sc and bpy.context.window is not None:
            self.win = bpy.context.window                    # before 5.0 the window's scene wins over the override
            self.was, self.win.scene = self.win.scene, self.sc

    def __exit__(self, *exc):
        if self.win is not None:
            self.win.scene = self.was
        self.over.__exit__(*exc)
        return False


def _draw(sc, path, undo, samples, playing=False, fast=False, usual=False):
    _put(undo, sc.render, "filepath", path)
    t0 = time.time()
    if drawcheck.draws(sc.render.engine) and drawcheck.can_draw() and drawcheck.software():
        asked, steps = sc.render.engine, []
        drawcheck.use_cycles(sc, steps)
        undo += steps
        slow = "%s would draw on the processor here, which is slower than Cycles" % asked
    else:
        slow = None
    with drawcheck.engine(sc, tail="Nothing was drawn.") as other:
        _quick_cycles(sc, undo, samples, fast, usual)
        if playing:
            with _Playing(sc):
                bpy.ops.render.render(write_still=True)
        else:
            bpy.ops.render.render(write_still=True, scene=sc.name)
        engine = sc.render.engine
    if not os.path.isfile(path):
        raise MifOpError("the render wrote no file at %s. The scene is as it was." % path)
    return {"seconds": round(time.time() - t0, 1), "engine": engine,
            **({"engineReason": slow or other["engineReason"]} if slow or other else {})}


def _sweep():
    """Pictures of earlier looks older than a day go: nobody is told their names twice."""
    try:
        old = time.time() - 86400.0
        for name in os.listdir(_FOLDER):
            p = os.path.join(_FOLDER, name)
            if name.startswith("look_") and os.path.getmtime(p) < old:
                os.remove(p)
    except OSError:
        pass


def _plan(params, sc):
    """[(kind, name)] - view, close, camera or file - with every name checked before anything is drawn."""
    tail = "Nothing was drawn."
    show = params.get("show", ["corner"])
    if isinstance(show, str):
        show = [show]
    if show is True:
        show = ["corner"]
    if isinstance(show, dict):
        show = [show]
    if not isinstance(show, list) or not show or not all(isinstance(s, dict) or isinstance(s, str) and s.strip() for s in show):
        raise MifOpError("look takes a list of what to show, each one of %s, frames, camera, an object's name, a picture file "
                         "or a spot {at: [x, y, z], across: metres, from: side}; got %r. %s" % (", ".join(VIEWS), show, tail))
    if len(show) > MAX_SHOTS:
        raise MifOpError("a look shows at most %d pictures, got %d. %s" % (MAX_SHOTS, len(show), tail))
    out = []
    for word in show:
        if isinstance(word, dict):
            out.append(("spot", _spot(word, tail)))
            continue
        word = word.strip()
        key = word.lower().replace(" ", "_").replace("-", "_")
        ob = bpy.data.objects.get(word)
        if ob is not None and ob.type == "CAMERA":
            out.append(("camera", ob.name))
        elif ob is not None and ob.type in _TYPES:
            out.append(("close", ob.name))
        elif key in VIEWS:
            out.append(("view", key))
        elif key == "frames" or key.startswith("frames_") and key[7:] in VIEWS:
            if sc.frame_end <= sc.frame_start:
                raise MifOpError("the scene has one frame (%d), so frames has nothing to compare; name a view. %s"
                                 % (sc.frame_start, tail))
            out.append(("frames", key[7:] or "corner"))
        elif key == "camera":
            if sc.camera is None:
                raise MifOpError("the scene has no camera to look through; name a view (%s) instead. %s"
                                 % (", ".join(VIEWS), tail))
            out.append(("camera", sc.camera.name))
        elif word.lower().endswith(_PICTURES):
            path = os.path.abspath(bpy.path.abspath(word))
            if not os.path.isfile(path):
                raise MifOpError("there is no picture %s. %s" % (path, tail))
            out.append(("file", path))
        else:
            raise MifOpError("%r is no view (%s), frames, camera, object with a shape, or picture file. %s"
                             % (word, ", ".join(VIEWS), tail))
    return out


def _frames(sc):
    """Up to SHEET frames of the scene's range, evenly spread, the first and the last among them."""
    a, b = sc.frame_start, sc.frame_end
    n = min(SHEET, b - a + 1)
    return sorted({int(round(a + (b - a) * i / (n - 1.0))) for i in range(n)})


def _sheet_of(stage, subjects, framed, floor, side, path, res, samples):
    """The scene's frames beside each other in one picture, all from one camera that holds the whole movement. Played in
    `stage`, so the frame, the poses and unkeyed changes of the person's scene stay as they are."""
    from .ops_renderplus import _sheet                       # noqa: PLC0415
    frames, dg, boxes = _frames(stage), stage.view_layers[0].depsgraph, []
    for f in frames:
        stage.frame_set(f)
        boxes.append(_bounds(framed, dg))
    a = mathutils.Vector([min(lo[i] for lo, _hi in boxes) for i in range(3)])
    b = mathutils.Vector([max(hi[i] for _lo, hi in boxes) for i in range(3)])
    _to, right, up = _stands(None, *VIEWS[side])
    d = b - a
    wide, high = (sum(abs(d[k] * v[k]) for k in range(3)) for v in (right, up))
    share = min(max(max(wide, 1e-6) / max(high, 1e-6), 0.6), 1.7)
    cell = max(res // 2, 64)
    w, h = (cell, cell / share) if share >= 1.0 else (cell * share, cell)
    w, h = max(16, int(round(w))), max(16, int(round(h)))
    undo, cells, t0, cam, drawn = [], [], time.time(), None, {}
    try:
        cam = _camera(stage, a, b, side, w / float(h))
        _put(undo, stage, "camera", cam)
        if floor is not None:
            floor.location.z = a.z
            floor.hide_render = side == "bottom"
        _light_settings(stage, undo, w, h, samples)
        for i, f in enumerate(frames):
            stage.frame_set(f)
            one = "%s_f%d.png" % (path[:-4], i)
            drawn = _draw(stage, one, undo, samples, playing=True)
            cells.append({"file": one, "wroteFile": True})
        made = _sheet(cells, path, 4, 4)
    finally:
        drawcheck.put_back(undo)
        for c in cells:
            os.remove(c["file"])
        if cam is not None:
            data = cam.data
            remove_objects([cam])
            bpy.data.cameras.remove(data)
    return dict(drawn, file=path, width=made["width"], height=made["height"], frames=frames, columns=4,
                seconds=round(time.time() - t0, 1))


def _materials(objs):
    return list(dict.fromkeys(s.material for o in objs for s in o.material_slots if s.material is not None))


def _beside(sc, stage, cam, dg, framed, path, undo, size, samples, pair):
    """The model as a file viewer shows it and, on the right when `pair`, in the scene's own light from the same place."""
    from .ops_renderplus import _load, _pixels, _sheet       # noqa: PLC0415
    points = None

    def read(name):
        im = _load(name, "The picture was not read.")
        try:
            return points.drawn(_pixels(im)[..., :3])
        finally:
            bpy.data.images.remove(im)
    t0, out = time.time(), {"size": size}
    if not pair:
        out.update(_draw(stage, path, undo, samples, fast=True))
        return out
    cells = [{"file": "%s_%s.png" % (path[:-4], k), "wroteFile": True} for k in ("viewer", "scene")]
    try:
        out.update(_draw(stage, cells[0]["file"], undo, samples, fast=True))
        sc.collection.objects.link(cam)
        _put(undo, sc, "camera", cam)
        _light_settings(sc, undo, size[0], size[1], samples)
        _draw(sc, cells[1]["file"], undo, samples, fast=True)
        made = _sheet(cells, path, 2, 4)
        points = viewerlight.Points(sc, dg, cam, {o.name for o in framed}, frame=stage)
        far = viewerlight.far_apart(read(cells[1]["file"]), read(cells[0]["file"]))
    finally:
        for c in cells:
            if os.path.isfile(c["file"]):
                os.remove(c["file"])
    out.update(left="as a file viewer shows it", right="in the scene's own light", seconds=round(time.time() - t0, 1),
               size=(made["width"], made["height"]))
    if far:
        out["colorsDiffer"] = far
    return out


def picture_facts(path, sc=None):
    """What a rendered picture shows that a second look is spent on: {width, height}, and only where there is something to say
    burntOut {percent, on: [objects]}, nearBlackPercent, cutByFrame {object: sides}. The two with object names need `sc` and its
    camera as they were for the picture."""
    import numpy as np
    from .ops_renderplus import _load, _pixels               # noqa: PLC0415
    im = _load(path, "The picture was not read.")
    try:
        px = _pixels(im)[..., :3]
    finally:
        bpy.data.images.remove(im)
    h, w = px.shape[:2]
    out = {"width": w, "height": h}
    burnt, black = px.min(axis=2) >= 0.985, px.max(axis=2) < 0.04
    if float(black.mean()) > 0.3:
        out["nearBlackPercent"] = round(100.0 * float(black.mean()), 1)
    if float(burnt.mean()) > 0.003:
        out["burntOut"] = {"percent": round(100.0 * float(burnt.mean()), 1)}
    cam = sc.camera if sc is not None else None
    if cam is None or cam.type != "CAMERA" or cam.data.type != "PERSP":
        return out
    dg = sc.view_layers[0].depsgraph if sc != bpy.context.scene else bpy.context.evaluated_depsgraph_get()
    m = cam.matrix_world.normalized()
    corners = cam.data.view_frame(scene=sc)                  # top right, bottom right, bottom left, top left
    z = corners[0].z
    x0, x1 = min(c.x for c in corners), max(c.x for c in corners)
    y0, y1 = min(c.y for c in corners), max(c.y for c in corners)
    seen, lit, start = {}, {}, m.translation + (m.to_3x3() @ mathutils.Vector((0, 0, -1))) * cam.data.clip_start
    across, up = 48, 27
    for i in range(across):
        for j in range(up):
            u, v = (i + 0.5) / across, (j + 0.5) / up
            ray = m.to_3x3() @ mathutils.Vector((x0 + (x1 - x0) * u, y0 + (y1 - y0) * v, z))
            hit, _w, _n, _f, by, _m = sc.ray_cast(dg, start, ray.normalized(), distance=cam.data.clip_end)
            if not hit:
                continue
            seen[by.name] = seen.get(by.name, 0) + 1
            if "burntOut" in out:
                part = burnt[int(v * h):int((j + 1.0) / up * h) + 1, int(i / float(across) * w):int((i + 1.0) / across * w) + 1]
                lit[by.name] = lit.get(by.name, 0.0) + float(part.mean() if part.size else 0.0)
    if lit:
        out["burntOut"]["on"] = [n for n, s in sorted(lit.items(), key=lambda x: -x[1]) if s > 0.3][:4]
    turn, cut = m.inverted(), {}
    for name, cells in seen.items():
        ob = bpy.data.objects[name]
        lo, hi = _bounds([ob], dg)
        pts = [turn @ mathutils.Vector([(hi if k >> a & 1 else lo)[a] for a in range(3)]) for k in range(8)]
        if any(p.z > -cam.data.clip_start for p in pts):
            continue                                          # it reaches behind the camera: a room, not a thing in it
        us = [(p.x / p.z * z - x0) / (x1 - x0) for p in pts]
        vs = [(p.y / p.z * z - y0) / (y1 - y0) for p in pts]
        a, b, c, d = min(us), max(us), min(vs), max(vs)
        if b - a > 0.7 or d - c > 0.9:
            continue                                          # as large as the picture: a wall, a floor, a backdrop
        over = {"left": -a / (b - a or 1), "right": (b - 1) / (b - a or 1), "bottom": -c / (d - c or 1), "top": (d - 1) / (d - c or 1)}
        sides = [k for k, part in over.items() if part > 0.03]
        if sides:
            cut[name] = (cells, " and ".join(sides))
    if cut:
        out["cutByFrame"] = {n: s for n, (_c, s) in sorted(cut.items(), key=lambda x: -x[1][0])[:6]}
    boxes = _without_ground([bpy.data.objects[n] for n in seen], dg)
    points = viewerlight.Points(sc, dg, cam, {o.name for o in boxes})
    pale = viewerlight.paler_outside(points.base(), points.drawn(px))
    if pale:
        out["palerInAViewer"] = pale
    thin = [m_.name for m_, _w, _t in viewerlight.sheens(_materials(boxes))]
    if thin:
        out["sheenWeightLost"] = thin
    return out


SLOW_PICTURE = 30.0                   # seconds from which the reply says what would have made a picture quicker


def slow_reason(sc, seconds):
    """What made a Cycles picture of `sc` slow and can be changed without a worse picture, in one sentence; "" when nothing."""
    if seconds < SLOW_PICTURE or "CYCLES" not in sc.render.engine or not hasattr(sc, "cycles"):
        return ""
    c, what = sc.cycles, []
    limit, careful = getattr(c, "time_limit", 1.0), getattr(c, "denoising_prefilter", "FAST") == "ACCURATE"
    if limit and not careful:
        return ""                                            # photo() itself, or a script that already chose
    if c.use_denoising and c.samples > 24:
        what.append("%d samples where 16 and the denoiser look almost the same" % c.samples)
    if not limit:
        what.append("no time limit")
    if c.use_denoising and c.denoiser == "OPENIMAGEDENOISE" and careful:
        what.append("the denoiser at its slowest setting")
    return ("%s. photo('<file>.png', size=(%d, %d), seconds=20) draws the same scene in about half the time "
            "and puts your settings back; samples=64 for glass or a dim room" % (" and ".join(what), sc.render.resolution_x, sc.render.resolution_y))


class RenderWatch:
    """The still pictures a script renders and writes while it runs, for its reply. Measured (2026-12-27): 7 of 7 builds rendered
    in their own script and opened the file with a second call, though each had been told of look."""
    MOST = 3

    def __init__(self):
        self.files, self.count, self.folders, self.last, self.on = [], 0, set(), 0.0, None
        self.started, self.took, self.slow, self.start, self.on_start = None, {}, "", None, None

    def __enter__(self):
        self.began = time.time()

        def mif_render_started(_sc, *_args):
            self.started = time.time()

        def mif_render_written(sc, *_args):
            name = bpy.path.abspath(sc.render.filepath)
            if os.path.dirname(name) == _FOLDER:
                return                                        # a look the script asked for: it has its own place in the reply
            self.count += 1
            tries = [name, name + sc.render.file_extension, sc.render.frame_path(frame=sc.frame_current)]
            for p in tries:
                if p.lower().endswith(_PICTURES) and os.path.isfile(p) and os.path.getmtime(p) >= self.began - 2.0:
                    self.files = [f for f in self.files if f[0] != p] + [(p, sc.name)]
                    self.folders.add(os.path.dirname(p))
                    self.last = max(self.last, os.path.getmtime(p))
                    if self.started is not None:
                        self.took[p] = time.time() - self.started
                        self.slow = slow_reason(sc, self.took[p]) or self.slow
                    break
        self.start = mif_render_started
        self.handler = mif_render_written
        handlers = getattr(bpy.app, "handlers", None)          # the offline suites stand in a bpy without them
        if hasattr(handlers, "persistent"):
            self.handler = handlers.persistent(self.handler)
            self.on = handlers.render_write
            self.on.append(self.handler)
            self.start, self.on_start = handlers.persistent(self.start), handlers.render_init
            self.on_start.append(self.start)
        return self

    def __exit__(self, *exc):
        if self.on is not None and self.handler in self.on:
            self.on.remove(self.handler)
        if self.on_start is not None and self.start in self.on_start:
            self.on_start.remove(self.start)
        return False

    def _sheets(self):
        """What the script itself put together from its renders: pictures written beside them after the last one."""
        if self.count < 2:
            return []
        own, out = {p for p, _s in self.files}, []
        for folder in self.folders:
            try:
                for name in os.listdir(folder):
                    p = os.path.join(folder, name)
                    if p not in own and name.lower().endswith(_PICTURES) and os.path.getmtime(p) >= self.last:
                        out.append((os.path.getmtime(p), p))
            except OSError:
                pass
        return [p for _t, p in sorted(out)[-2:]]

    def report(self):
        """{rendered: [{file, width, ...}]} or {}; more than MOST (an animation, the cells of a sheet) are only counted."""
        kept = [(p, s) for p, s in self.files if os.path.isfile(p)]
        sheets = self._sheets()
        slow = {"slowPicture": self.slow} if self.slow else {}
        if sheets:
            return {"rendered": [{"file": p} for p in sheets], "renderedCount": self.count, **slow}
        if not kept:
            return {}
        if self.count > self.MOST:
            return {"renderedCount": self.count, **slow}
        rows = []
        for p, scene in kept:
            row = {"file": p, **({"seconds": round(self.took[p], 1)} if p in self.took else {})}
            try:
                row.update(picture_facts(p, bpy.data.scenes.get(scene) if (p, scene) == kept[-1] else None))
            except (MifOpError, RuntimeError, ValueError, ReferenceError, KeyError, ZeroDivisionError) as exc:
                row["note"] = "not read: %s" % str(exc)[:120]
            rows.append(row)
        return {"rendered": rows, **slow}


def op_look(params):
    """Pictures of the scene as it is now, framed and lit without touching it, in one call.

    params:
      show [str]          what to show, up to 4, default ["corner"]: corner, back_corner, front, back, right, left, top,
                          bottom (all of it from that side), an object's name (that object from the front corner, close, with
                          its neighbours), a spot {at: [x, y, z], across: metres the picture shows, from: a side or
                          [degrees round from the front, degrees up]}, camera or a camera's name (through it, in the scene's own light), frames (the
                          animation: up to 8 frames of the scene's range in one picture, "frames front" from another
                          side), viewer (the corner with light viewer), or a picture file (shown as it is)
      objects [names]     only these are drawn and framed - default every object that renders
      light (str)         studio (default: soft lights, a grey floor and a neutral sky of its own), scene (the scene's own
                          lights and world) or viewer (even light and a neutral tone curve, as a glTF file viewer shows the
                          model, and beside it, right, the same view in the scene's own light: a quick check of the colors
                          before an export). camera is always in the scene's own light
      resolution (int)    the longer side in pixels, default 768, 512 for viewer (64-2048)
      samples (int)       default 24 (12 where Cycles draws), 10 for frames, 8 for viewer (1-1024)
    Reply: pictures [{show, file, width, height, seconds, engine; with light viewer left and right say what stands where, and
    colorsDiffer [{material, off, inAViewer}] which colors change a lot}], notInFile and sheenWeightLost (light viewer: what a
    glTF export leaves out), size [x, y, z] in metres and lowest (z) of what was
    framed, triangles after modifiers, missingTextures when an image has no file, burntOut, nearBlackPercent and
    cutByFrame on a camera picture (white with no detail left, and what the frame cuts off), hiddenBy when something
    stands between the camera and a spot, changedWithoutKey: what
    was moved from its keys and not keyed (a render draws the keyed pose; the change is still there after). The scene's camera, lights, world and
    render settings are as they were; the pictures lie in the temp folder and are not a delivery (bl_render_still is).
    """
    if isinstance(params.get("show"), list) and "viewer" in params["show"]:
        return _with_viewer(params)
    reject_unknown(params, _KEYS, "look", notes={
        "filePath": "look keeps no file for you; render_still writes a picture you want to keep",
        "camera": "name the camera in show", "view": "name the view in show", "views": "name the views in show"})
    tail = "Nothing was drawn."
    sc = bpy.context.scene
    light = take(params, "light", default="studio", kind=str).lower()
    if light not in ("studio", "scene", "viewer"):
        raise MifOpError("light is studio, scene or viewer, got %r. %s" % (light, tail))
    res = take_int(params, "resolution", default=_VIEWER_SIZE if light == "viewer" else 768)
    samples = take_int(params, "samples", default=_VIEWER_SAMPLES if light == "viewer" else _SAMPLES)
    if not 64 <= res <= 2048 or not 1 <= samples <= 1024:
        raise MifOpError("resolution is 64 to 2048 and samples 1 to 1024, got %r and %r. %s" % (res, samples, tail))
    plan = _plan(params, sc)
    names = params.get("objects")
    if names is not None and (not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names)):
        raise MifOpError("objects is a list of object names, got %r. %s" % (names, tail))
    bpy.context.view_layer.update()
    seen = _render_visible_meshes(sc, _TYPES + ("EMPTY",))
    seen = [o for o in seen if o.type != "EMPTY" or o.instance_collection is not None]
    subjects = [get_object(n) for n in names] if names is not None else seen
    if any(k in ("view", "close", "frames", "spot") for k, _n in plan) and not subjects:
        raise MifOpError("there is nothing with a shape that renders, so there is nothing to look at. %s" % tail)
    dg = bpy.context.evaluated_depsgraph_get()
    os.makedirs(_FOLDER, exist_ok=True)
    _sweep()
    stamp = "look_%d_%d" % (os.getpid(), int(time.time() * 1000))
    out = {"pictures": []}
    if subjects:
        framed = _without_ground(subjects, dg) if names is None else subjects
        lo, hi = _bounds(framed, dg)
        if len(framed) < len(subjects):
            out["groundNotFramed"] = sorted({o.name for o in subjects} - {o.name for o in framed})
        out.update(size=[round(v, 4) for v in hi - lo], lowest=round(lo.z, 4))
        out["triangles"] = sum(len(m.loops) - 2 * len(m.polygons) for m in
                               (o.evaluated_get(dg).data for o in subjects if o.type == "MESH") if m is not None)
    lost = sorted({i.name for i in bpy.data.images if i.source == "FILE" and i.users and i.packed_file is None and i.filepath
                   and not os.path.isfile(bpy.path.abspath(i.filepath, library=i.library))})
    if lost:
        out["missingTextures"] = lost[:20]
    moving = sc.rigidbody_world is not None or any(m.type in _SIMULATED for o in subjects for m in o.modifiers)
    if moving and any(k == "frames" for k, _n in plan):
        raise MifOpError("frames plays the range in a scene of its own, which holds no simulation; bl_render_batch draws chosen "
                         "frames of a simulated scene into one sheet. %s" % tail)
    if light != "scene" and moving and any(k in ("view", "close", "spot") for k, _n in plan):
        light = "scene"
        out["note"] = "the scene holds a simulation, which only its own scene draws at this frame, so its own light is used"
    near = {n: _bounds([bpy.data.objects[n]], dg) for k, n in plan if k == "close"}
    images, worlds = set(bpy.data.images[:]), set(bpy.data.worlds[:])
    stage, made, floor, floor_mat, stage_undo = None, [], None, None, []
    pair = light == "viewer" and viewerlight.has_light(sc)
    keyed = _keyed_values(sc.objects)

    def set_stage():
        nonlocal stage, floor, floor_mat
        if stage is not None:
            return
        stage = bpy.data.scenes.new(_NAME)
        stage.render.engine = "CYCLES" if "CYCLES" in sc.render.engine else next(
            e for e in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT") if _takes(stage, e))
        if "CYCLES" in sc.render.engine:
            stage.cycles.device = sc.cycles.device
        stage.render.fps, stage.render.fps_base = sc.render.fps, sc.render.fps_base
        stage.frame_start, stage.frame_end = sc.frame_start, sc.frame_end
        stage.frame_set(sc.frame_current, subframe=sc.frame_subframe)
        for o in (framed if light == "viewer" else subjects):
            stage.collection.objects.link(o)
        if light == "viewer":
            viewerlight.sheen_as_written(_materials(framed), stage_undo)
            viewerlight.studio(stage, _NAME, made)
            return
        from .ops_world import bundled_world_hdri            # noqa: PLC0415
        hdri = bundled_world_hdri("studio")
        if hdri and os.path.isfile(hdri):
            stage.world = _ls_world(stage, hdri, 0.6, 0.0, (0.30, 0.30, 0.30), True)
        floor, floor_mat = _studio(stage, lo, hi, made)

    try:
        for i, (kind, name) in enumerate(plan):
            row = {"show": name if kind != "spot" else {"at": name[0], "across": name[1], "from": list(name[2])}}
            if kind == "file":
                out["pictures"].append(dict(row, file=name))
                continue
            path = os.path.join(_FOLDER, "%s_%d.png" % (stamp, i))
            if kind == "frames":
                set_stage()
                out["pictures"].append(dict(show="frames " + name, **_sheet_of(stage, subjects, framed, floor, name, path,
                                                                                res, params.get("samples") and samples
                                                                                or _SHEET_SAMPLES)))
                stage.frame_set(sc.frame_current, subframe=sc.frame_subframe)
                if floor is not None:
                    floor.location.z = lo.z
                continue
            undo, cam = [], None
            own = kind == "camera" or light == "scene"
            try:
                if kind == "camera":
                    r = sc.render
                    w, h = r.resolution_x * r.pixel_aspect_x, r.resolution_y * r.pixel_aspect_y
                    share = max(w, 1e-6) / max(h, 1e-6)
                elif kind == "spot":
                    share = 4.0 / 3.0
                else:
                    a, b = near[name] if kind == "close" else (lo, hi)
                    side = "corner" if kind == "close" else name
                    _to, right, up = _stands(None, *VIEWS[side])
                    d = b - a
                    wide, high = (sum(abs(d[k] * v[k]) for k in range(3)) for v in (right, up))
                    share = min(max(max(wide, 1e-6) / max(high, 1e-6), 0.6), 1.7)
                width, height = (res, res / share) if share >= 1.0 else (res * share, res)
                width, height = max(16, int(round(width))), max(16, int(round(height)))
                target = sc
                if not own:
                    set_stage()
                    target = stage
                    if floor is not None:
                        floor.hide_render = name[2][1] < 0.0 if kind == "spot" else name == "bottom"
                if kind == "spot":
                    cam = _spot_camera(target, *name)
                    aim = mathutils.Vector(name[0]) - cam.location
                    hit, where, _n, _i, by, _m = sc.ray_cast(dg, cam.location, aim.normalized(), distance=aim.length)
                    if hit and (where - cam.location).length < aim.length - name[1] / 4.0:
                        row["hiddenBy"] = by.name            # a wall in between, or the camera stands inside something
                    _put(undo, target, "camera", cam)
                elif kind != "camera":
                    cam = _camera(target, a, b, side, width / height)
                    _put(undo, target, "camera", cam)
                else:
                    _put(undo, target, "camera", bpy.data.objects[name])
                _light_settings(target, undo, width, height, samples)
                if light == "viewer" and not own:
                    got = _beside(sc, stage, cam, dg, framed, path, undo, (width, height), samples, pair)
                    width, height = got.pop("size")
                else:
                    got = _draw(target, path, undo, samples, usual=params.get("samples") is None)
                if kind == "camera":
                    row.update(picture_facts(path, target))
                out["pictures"].append(dict(row, **dict(got, file=path, width=width, height=height)))
            finally:
                drawcheck.put_back(undo)
                if cam is not None:
                    data = cam.data
                    remove_objects([cam])
                    bpy.data.cameras.remove(data)
    finally:
        drawcheck.put_back(stage_undo)
        if stage is not None:
            datas = [(o.data, o.type) for o in made]
            remove_objects(made)
            for data, kind in datas:
                (bpy.data.lights if kind == "LIGHT" else bpy.data.meshes).remove(data)
            if floor_mat is not None:
                bpy.data.materials.remove(floor_mat)
            bpy.data.scenes.remove(stage)
            for w in set(bpy.data.worlds[:]) - worlds:
                bpy.data.worlds.remove(w)
        for im in set(bpy.data.images[:]) - images:
            if im.type != "RENDER_RESULT" and im.users == 0:
                bpy.data.images.remove(im)
        unkeyed = _put_keyed_back(keyed)
        bpy.context.view_layer.update()
    if unkeyed:
        out["changedWithoutKey"] = unkeyed[:20]              # drawn at their keyed values, and as they were again now
    if light == "viewer":
        from .ops_io import _material_rows                     # noqa: PLC0415
        lost = _material_rows(".glb", framed) if subjects else []
        if lost:
            out["notInFile"] = [{k: r[k] for k in ("material", "why") if k in r} for r in lost[:6]]
        thin = [m.name for m, _w, _t in viewerlight.sheens(_materials(framed))] if subjects else []
        if thin:
            out["sheenWeightLost"] = thin
    return out


def _with_viewer(params):
    """'viewer' among the pictures of show: the corner in the viewer's light, the others as asked."""
    others = [s for s in params["show"] if s != "viewer"]
    if len(params["show"]) > MAX_SHOTS:
        _plan(params, bpy.context.scene)                       # refuses the number, in its own words
    if others:
        out = op_look(dict(params, show=others))
        extra = op_look({k: v for k, v in dict(params, show=["corner"], light="viewer").items() if k in ("show", "light", "objects")})
        for row in extra["pictures"]:
            out["pictures"].insert(params["show"].index("viewer"), row)
        return {**extra, **out}
    return op_look(dict(params, show=["corner"], light="viewer"))


def _takes(sc, engine):
    try:
        sc.render.engine = engine
        return True
    except TypeError:
        return False


OPS = {"look": op_look}
