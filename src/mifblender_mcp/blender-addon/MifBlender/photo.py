# Copyright 2026 Mifsopo. All Rights Reserved.
"""photo('final.png') in run_python: the finished picture in one line, with a limit on its time (2026-12-27).

THE GAP, read off fifteen measured builds. Each script wrote its own camera, lights and render settings, about 2,900 characters a
build, and waited 54 to 148 s for one 1280 x 960 picture at 20 to 64 samples; most made two or three. Blender's own defaults are
the slow ones (no time limit, the denoiser at its most careful), and no script changed them.

WHAT THE SCENE HAS IS USED: its camera, its lights, its world, its color settings. What it lacks stands there for the picture only:
a camera that holds everything in the frame, and look_studio's light and floor. Every setting is put back after.
"""
from __future__ import annotations

import os
import time

import bpy

from . import drawcheck, ops_look
from .ops_common import MifOpError, check_output_path, get_object, remove_objects

# 16, MEASURED 2026-12-27 against 192 samples, one chair at 1280 x 960 on eight threads: 16 samples 7.8 s and 47.7 dB, 32 samples
# 13.8 s and 49.5 dB, 64 samples 26 s and 50.8 dB. The first version drew until its time was up and was no faster than the scripts.
SAMPLES = 16
THRESHOLD = 0.02                       # noise at which a pixel is done
SKY_NODES = {"TEX_ENVIRONMENT", "TEX_SKY"}


def quick_denoise(sc, undo):
    """The denoiser of Cycles at its quick setting: the fast prefilter saves a third of a 16 sample picture and 1 dB. With
    that prefilter a lower denoising_quality changes nothing: BALANCED gave the same picture as HIGH in the same time (2026-12-28,
    three runs each on two scenes, 5.2.1 on the processor). A build without one of the settings keeps its own."""
    for attr, value in (("use_denoising", True), ("denoiser", "OPENIMAGEDENOISE"),
                        ("denoising_input_passes", "RGB_ALBEDO_NORMAL"), ("denoising_prefilter", "FAST"),
                        ("denoising_quality", "HIGH")):
        try:
            ops_look._put(undo, sc.cycles, attr, value)
        except TypeError:
            pass


def _lit(sc):
    """True when something in the scene lights it: a lamp, or a picture or sky as world. A glowing material does not count: a
    robot's eyes glow and light nothing."""
    if any(o.type == "LIGHT" and not o.hide_render for o in sc.objects):
        return True
    w = sc.world
    return w is not None and w.node_tree is not None and any(n.type in SKY_NODES for n in w.node_tree.nodes)


def _numbers(size, seconds, samples):
    if not isinstance(size, (list, tuple)) or len(size) != 2 or not all(
            isinstance(v, int) and not isinstance(v, bool) and 16 <= v <= 8192 for v in size):
        raise MifOpError("photo: size is (width, height) in pixels, 16 to 8192 each, got %r. Nothing was drawn." % (size,))
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 1 <= seconds <= 3600:
        raise MifOpError("photo: seconds is the most time the drawing may take, 1 to 3600, got %r. Nothing was drawn." % (seconds,))
    if samples is not None and (isinstance(samples, bool) or not isinstance(samples, int) or not 1 <= samples <= 65536):
        raise MifOpError("photo: samples is a whole number from 1 to 65536, got %r. Nothing was drawn." % (samples,))


def photo(file, size=(1280, 960), seconds=20, view="corner", objects=None, samples=None):
    """Draws the scene into `file` and returns {file, width, height, seconds, engine, added}.

    size     (width, height) in pixels
    seconds  the most time Cycles draws; the denoiser comes on top
    view     only for a scene without a camera: a side as in look, or [degrees round from the front, degrees up]
    objects  only for a scene without a camera: names the frame is set to; default all that renders
    samples  the most a pixel gets, 16; glass, dim rooms and small bright lamps need 64 or more
    added    what stood there for the picture only: "camera", "studio light"
    """
    _numbers(size, seconds, samples)
    if not isinstance(file, (str, os.PathLike)) or not str(file).lower().endswith((".png", ".jpg", ".jpeg")):
        raise MifOpError("photo: file is a path that ends in .png or .jpg, got %r. Nothing was drawn." % (file,))
    path = os.path.abspath(bpy.path.abspath(str(file)))
    check_output_path(str(file), path, "drawn")
    if isinstance(view, (list, tuple)):
        angles = ops_look._spot({"at": [0, 0, 0], "across": 1, "from": list(view)}, "Nothing was drawn.")[2]
    elif view in ops_look.VIEWS:
        angles = ops_look.VIEWS[view]
    else:
        raise MifOpError("photo: view is one of %s, or [degrees round from the front, degrees up], got %r. Nothing was drawn."
                         % (", ".join(ops_look.VIEWS), view))
    sc = bpy.context.scene
    bpy.context.view_layer.update()
    seen = ops_look._render_visible_meshes(sc, ops_look._TYPES)
    if not seen:
        raise MifOpError("photo: nothing in the scene has a shape that renders. Nothing was drawn.")
    subjects = [get_object(n) for n in ([objects] if isinstance(objects, str) else objects)] if objects else seen
    os.makedirs(os.path.dirname(path), exist_ok=True)
    w, h = size
    undo, cam, studio, added, began = [], None, False, [], time.time()
    was = os.stat(path).st_mtime_ns if os.path.isfile(path) else None
    worlds, images = set(bpy.data.worlds[:]), set(bpy.data.images[:])
    try:
        with ops_look.KeptPose(sc):
            dg = bpy.context.evaluated_depsgraph_get()
            framed = subjects if objects else ops_look._without_ground(subjects, dg)
            if not _lit(sc):
                from .ops_lookdev import op_look_studio      # noqa: PLC0415
                op_look_studio({"subject": [o.name for o in framed], "camera": False, "floor": len(framed) == len(seen)})
                studio = True
                added.append("studio light")
            if sc.camera is None:
                lo, hi = ops_look._bounds(framed, bpy.context.evaluated_depsgraph_get())
                cam = ops_look._camera(sc, lo, hi, angles, w / float(h))
                ops_look._put(undo, sc, "camera", cam)
                added.append("camera")
            ops_look._light_settings(sc, undo, w, h, 64)
            if not path.lower().endswith(".png"):
                ops_look._put(undo, sc.render.image_settings, "file_format", "JPEG")
                ops_look._put(undo, sc.render.image_settings, "quality", 92)
            ops_look._put(undo, sc.render, "filepath", path)
            if drawcheck.draws(sc.render.engine) and drawcheck.can_draw() and drawcheck.software():
                drawcheck.use_cycles(sc, undo)               # EEVEE without a graphics card is slower than Cycles
            with drawcheck.engine(sc, tail="Nothing was drawn."):
                if "CYCLES" in sc.render.engine:
                    for attr, value in (("samples", samples or SAMPLES), ("use_adaptive_sampling", True),
                                        ("adaptive_threshold", THRESHOLD), ("time_limit", float(seconds))):
                        ops_look._put(undo, sc.cycles, attr, value)
                    quick_denoise(sc, undo)
                bpy.ops.render.render(write_still=True, scene=sc.name)
                engine = sc.render.engine
    finally:
        drawcheck.put_back(undo)
        if cam is not None:
            data = cam.data
            remove_objects([cam])
            bpy.data.cameras.remove(data)
        if studio:
            from .ops_lookdev import _ls_remove              # noqa: PLC0415
            _ls_remove(sc)
            for x in set(bpy.data.worlds[:]) - worlds:
                bpy.data.worlds.remove(x)
            for x in set(bpy.data.images[:]) - images:
                if x.type != "RENDER_RESULT" and x.users == 0:
                    bpy.data.images.remove(x)
        bpy.context.view_layer.update()
    if not os.path.isfile(path) or os.stat(path).st_mtime_ns == was:
        raise MifOpError("photo: the render wrote no file at %s. The scene is as it was." % path)
    return {"file": path, "width": w, "height": h, "seconds": round(time.time() - began, 1), "engine": engine, "added": added}
