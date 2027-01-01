"""The layer file behind paint_texture's layerFile: every layer of an object's maps in one JSON file, the maps made from it.

WHY (spec, "A paint layer file per object", 2026-12-27): layers were composited into the pixels and then gone, so a late change
meant painting everything again. Here the file is the source and the images are its result: list, change, hide, reorder, render.

WHAT IS KEPT WHERE
  <name>.json      maps, object, UV map, settings, the layers bottom first (as paint_texture takes them, folders included)
  <name>_pixels/   the pixels the layers need, each file named by its checksum: every map as it was BELOW the first layer, and
                   every picture a fill, a mask or a tip names. The images in the session can change or be gone, a render does
                   not depend on them
A CHANGED PICTURE IS NOT PAINTED OVER IN SILENCE. After a render the checksum of each map is noted. When a map or a source
picture is another one at the next render (baked again, painted by hand), the render is refused until changedGuides says which
counts: ACCEPT the new pixels, or KEEP the stored ones.
A STROKE WITHOUT A SEED GETS ONE, written into the file: otherwise its place in the list would decide and moving a layer would
repaint its neighbors.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import zipfile
import zlib

import bpy

from .ops_common import MifOpError, abs_output_path, check_output_path, set_data_colorspace, take, take_bool

FORMAT = "paint layers"
VERSION = 1
SETTINGS = ("object", "uvMap", "symmetry", "palette", "greenChannel", "heightRangeCm", "paddingPx")
_CHANGE_KEYS = {"ADD": ("layer", "to", "folder"), "SET": ("layer", "set"), "REMOVE": ("layer",), "MOVE": ("layer", "to", "folder"),
                "HIDE": ("layer",), "SHOW": ("layer",)}


# ------------------------------------------------------------------------------------------------------ pixels by checksum

def _digest(codes):
    h = hashlib.sha256(("%s %s " % (codes.dtype.str, codes.size)).encode())
    h.update(memoryview(codes.reshape(-1)).cast("B"))
    return h.hexdigest()


def _look(np, img):
    """The image's pixels as they are kept (bytes for an 8-bit image, float32 for any other) and their checksum."""
    flat = np.empty(img.size[0] * img.size[1] * 4, dtype=np.float32)
    img.pixels.foreach_get(flat)
    flat = flat.reshape(-1, 4)
    codes = flat if img.is_float else np.rint(np.clip(flat, 0.0, 1.0) * 255.0).astype(np.uint8)
    return codes, _digest(codes)


def _floats(np, e, codes):
    """Stored pixels as Blender hands them out: a byte is value / 255 in float32. Always an array of its own."""
    return codes.astype(np.float32) if e["float"] else codes.astype(np.float32) / np.float32(255.0)


def _entry(img, codes, sha):
    """What the file says of a picture. One of a single color needs no pixel file."""
    e = {"size": [int(img.size[0]), int(img.size[1])], "float": bool(img.is_float), "alpha": img.depth not in (24, 96),
         "colorspace": img.colorspace_settings.name, "sha256": sha}
    if len(codes) and bool((codes == codes[0]).all()):
        e["value"] = [v.item() for v in codes[0]]
    else:
        e["file"] = sha[:24] + ".npz"
    return e


def _store(np, folder, e, codes):
    path = os.path.join(folder, e["file"])
    if os.path.isfile(path):
        return
    os.makedirs(folder, exist_ok=True)
    with zipfile.ZipFile(path + ".tmp", "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        with z.open("pixels.npy", "w", force_zip64=True) as fh:
            np.lib.format.write_array(fh, codes, allow_pickle=False)
    os.replace(path + ".tmp", path)


def _load(np, folder, e, name, tail):
    """The stored pixels of a picture, checked against their checksum."""
    n = e["size"][0] * e["size"][1]
    if "value" in e:
        codes = np.empty((n, 4), dtype=np.float32 if e["float"] else np.uint8)
        codes[:] = e["value"]
        return codes
    path = os.path.join(folder, e["file"])
    try:
        with np.load(path, allow_pickle=False) as z:
            codes = z["pixels"]
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, zlib.error) as exc:
        raise MifOpError("the stored pixels of '%s' cannot be read from %s (%s) - put the file back beside the layer file. %s"
                         % (name, path, str(exc)[:120], tail))
    if codes.shape != (n, 4) or _digest(codes) != e["sha256"]:
        raise MifOpError("%s is not the file the layer file was written with (its checksum differs) - put the one for '%s' back. %s"
                         % (path, name, tail))
    return codes


def _fill(np, img, e, codes):
    img.pixels.foreach_set(_floats(np, e, codes).ravel())
    img.update()


def _make_image(np, name, e, codes):
    img = bpy.data.images.new(name, e["size"][0], e["size"][1], alpha=bool(e.get("alpha", True)), float_buffer=e["float"])
    img.use_fake_user = True
    if e["colorspace"] == "Non-Color":
        set_data_colorspace(img.colorspace_settings)
    else:
        try:
            img.colorspace_settings.name = e["colorspace"]
        except TypeError:                                # a color space this build does not have: the default one stays
            pass
    _fill(np, img, e, codes)
    return img


# ---------------------------------------------------------------------------------------------------------- the layers

def walk(layers, folders=()):
    """(layer, the folders around it) for every layer and folder, bottom first."""
    for lay in layers if isinstance(layers, list) else ():
        if isinstance(lay, dict):
            yield lay, folders
            if "layers" in lay:
                yield from walk(lay["layers"], folders + (lay,))


def _strokes(lay):
    """Every stroke of a layer's or a folder's mask, those among its sources included."""
    mask = lay.get("mask") if isinstance(lay.get("mask"), dict) else {}
    parts = [mask] + [q for q in (mask.get("sources") if isinstance(mask.get("sources"), list) else ()) if isinstance(q, dict)]
    return [st for q in parts if isinstance(q.get("strokes"), list) for st in q["strokes"] if isinstance(st, dict)]


def _find(layers, name, tail, folder=False):
    """(the list it is in, its place, the layer) by name."""
    for lst in [layers] + [lay["layers"] for lay, _f in walk(layers) if isinstance(lay.get("layers"), list)]:
        for i, lay in enumerate(lst):
            if isinstance(lay, dict) and lay.get("name") == name and (not folder or isinstance(lay.get("layers"), list)):
                return lst, i, lay
    have = [str(lay.get("name")) for lay, _f in walk(layers) if not folder or "layers" in lay]
    raise MifOpError("the layer file has no %s named %r. It has: %s. %s"
                     % ("folder" if folder else "layer", name, ", ".join(have) or "(none)", tail))


def _settle(layers, tail):
    """Every layer a name of its own, every stroke on the surface a seed of its own."""
    seen = set()
    rows = [lay for lay, _f in walk(layers)]
    for lay in rows:
        name = lay.get("name")
        if name is None:
            continue
        if not isinstance(name, str) or not name:
            raise MifOpError("a layer's name is text, got %r. %s" % (name, tail))
        if name in seen:
            raise MifOpError("two layers are named '%s' and a layer file finds a layer by its name - name them apart. %s" % (name, tail))
        seen.add(name)
    for lay in rows:
        if lay.get("name") is None:
            kind, k = "folder" if "layers" in lay else "layer", 1
            while "%s %d" % (kind, k) in seen:
                k += 1
            lay["name"] = "%s %d" % (kind, k)
            seen.add(lay["name"])
        for j, st in enumerate(_strokes(lay)):
            if "radiusCm" in st and st.get("seed") is None:
                st["seed"] = zlib.crc32(("%s/%d" % (lay["name"], j)).encode("utf-8")) & 0x7FFFFFFF


def _place(lst, to, where, tail):
    if to is None:
        return len(lst)
    if isinstance(to, bool) or not isinstance(to, int) or not 0 <= to <= len(lst):
        raise MifOpError("%s.to takes a place 0 (the bottom) to %d (the top), got %r. %s" % (where, len(lst), to, tail))
    return to


def change_layers(layers, changes, tail):
    """The changes, one after another, on a copy of the layers."""
    layers = copy.deepcopy(layers)
    if not isinstance(changes, list) or not changes:
        raise MifOpError("changes takes a list [{do: %s, layer, ...}], got %r. %s" % (" | ".join(_CHANGE_KEYS), changes, tail))
    for i, ch in enumerate(changes):
        where = "changes[%d]" % i
        do = str(ch.get("do")).upper() if isinstance(ch, dict) else None
        if do not in _CHANGE_KEYS:
            raise MifOpError("%s takes {do: %s, layer, ...}, got %r. %s" % (where, " | ".join(_CHANGE_KEYS), ch, tail))
        bad = sorted(set(ch) - {"do"} - set(_CHANGE_KEYS[do]))
        if bad or ch.get("layer") is None:
            raise MifOpError("%s: %s takes %s%s. %s" % (where, do, ", ".join(_CHANGE_KEYS[do]),
                                                        ", not " + ", ".join(bad) if bad else "; layer is missing", tail))
        if do in ("ADD", "MOVE"):
            if do == "ADD":
                if not isinstance(ch["layer"], dict):
                    raise MifOpError("%s.layer is the new layer {fill, mask, ...} or folder {name, layers, mask}, got %r. %s"
                                     % (where, ch["layer"], tail))
                lay, home = copy.deepcopy(ch["layer"]), layers
            else:
                if ch.get("to") is None and "folder" not in ch:
                    raise MifOpError("%s: MOVE takes to (0 is the bottom), folder (null is the top level), or both. %s" % (where, tail))
                home, k, lay = _find(layers, ch["layer"], tail)
                if ch.get("folder") is not None and any(f.get("name") == ch["folder"] for f, _x in walk([lay])):
                    raise MifOpError("%s: folder '%s' cannot go into itself. %s" % (where, ch["layer"], tail))
                del home[k]
                if "folder" in ch:
                    home = layers
            if ch.get("folder") is not None:
                home = _find(layers, ch["folder"], tail, folder=True)[2]["layers"]
            home.insert(_place(home, ch.get("to"), where, tail), lay)
        else:
            lst, k, lay = _find(layers, ch["layer"], tail)
            if do == "REMOVE":
                del lst[k]
            elif do == "HIDE":
                lay["hidden"] = True
            elif do == "SHOW":
                lay.pop("hidden", None)
            else:
                new = ch.get("set")
                if not isinstance(new, dict) or not new or "layers" in new or new.get("name", "") is None:
                    raise MifOpError("%s.set takes the keys to change {fill, mask, opacity, blend, name, ...}; null takes one away, but "
                                     "not the name, and a folder's layers go in and out with MOVE. Got %r. %s" % (where, new, tail))
                for key, val in new.items():
                    if val is None:
                        lay.pop(key, None)
                    else:
                        lay[key] = copy.deepcopy(val)
        _settle(layers, tail)
    return layers


def listing(layers):
    """One row per layer and folder, bottom first."""
    rows = []
    for lay, folders in walk(layers):
        row = {"name": lay.get("name"), "hidden": bool(lay.get("hidden")), "opacity": lay.get("opacity", 1.0)}
        if folders:
            row["folder"] = folders[-1].get("name")
            row["hiddenByFolder"] = any(f.get("hidden") for f in folders)
        mask = lay.get("mask")
        row["mask"] = kind = next(iter(mask), None) if isinstance(mask, dict) else None
        if _strokes(lay):
            row["strokes"] = len(_strokes(lay))
        if kind == "sources" and isinstance(mask["sources"], list):
            row["sources"] = [str(q.get("type")).upper() for q in mask["sources"] if isinstance(q, dict)]
        if "layers" in lay:
            row["layers"] = len(lay["layers"]) if isinstance(lay["layers"], list) else 0
        else:
            row["fill"] = lay.get("fill")
            row["blend"] = str(lay.get("blend", "MIX")).upper()
        rows.append(row)
    return rows


def _pictures(layers):
    """The names of the images the layers read."""
    out = []
    for lay, _f in walk(layers):
        fill, mask = lay.get("fill"), lay.get("mask")
        out += [d["image"] for d in [fill, mask] + [st.get("tip") for st in _strokes(lay)] if isinstance(d, dict) and isinstance(d.get("image"), str)]
    return list(dict.fromkeys(out))


# ------------------------------------------------------------------------------------------------------------- the file

def _read_file(path, tail):
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as exc:
        raise MifOpError("%s cannot be read as a layer file (%s). %s" % (path, str(exc)[:160], tail))
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise MifOpError("%s is not a layer file (its format is not '%s'). %s" % (path, FORMAT, tail))
    if doc.get("version") != VERSION:
        raise MifOpError("%s is a layer file of version %r and this add-on reads version %d. %s"
                         % (path, doc.get("version"), VERSION, tail))
    for key, kind in (("maps", dict), ("canvases", dict), ("sources", dict), ("layers", list), ("settings", dict)):
        if not isinstance(doc.get(key), kind):
            raise MifOpError("%s is damaged: '%s' is missing or of the wrong kind. %s" % (path, key, tail))
    return doc


def _write_file(path, doc):
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    os.replace(path + ".tmp", path)


def _new_doc(params, maps_of, wired, tail):
    """A file's content from a call with layers: (doc, the maps' image names)."""
    if any(params.get(k) is not None for k in ("image", "input", "base")):
        raise MifOpError("a layer file belongs to maps (or to material, for the images wired into it) - leave out image, input and "
                         "base. %s" % tail)
    if not isinstance(params["layers"], list):
        raise MifOpError("layers takes a list [{fill, mask, ...}], bottom first, got %r. %s" % (params["layers"], tail))
    name = take(params, "material", default=None, kind=str)
    if (name is None) == (params.get("maps") is None):
        raise MifOpError("a layer file needs its maps - pass maps {color, roughness, ...}, or material for the images wired into it. %s"
                         % tail)
    if name is None:
        maps = copy.deepcopy(params["maps"])
    else:
        mat = bpy.data.materials.get(name)
        if mat is None:
            raise MifOpError("no material named '%s'. %s" % (name, tail))
        maps = {role: {"image": i.name, "channel": c} if c and role not in ("color", "normal") else i.name
                for role, (i, c) in wired(mat, tail).items()}
        if not maps:
            raise MifOpError("no Image Texture feeds material '%s' - pass maps. %s" % (name, tail))
    held = maps_of({"maps": maps}, tail)
    doc = {"format": FORMAT, "version": VERSION, "maps": maps, "canvases": {}, "sources": {},
           "settings": {k: copy.deepcopy(params[k]) for k in SETTINGS if params.get(k) is not None},
           "layers": copy.deepcopy(params["layers"])}
    _settle(doc["layers"], tail)
    return doc, list(dict.fromkeys(img.name for img, _c in held.values()))


def paint_file(params, paint, maps_of, wired):
    """paint_texture with layerFile. paint(call, start, only_check) is the painting itself, maps_of and wired its readers."""
    tail = "NOTHING was painted and the layer file is as it was."
    raw = take(params, "layerFile", required=True, kind=str)
    path = abs_output_path(raw)
    if not path.lower().endswith(".json"):
        raise MifOpError("layerFile takes the path of a .json file, got %r. %s" % (raw, tail))
    check_output_path(raw, path)
    render = take_bool(params, "render", default=True)
    overwrite = take_bool(params, "overwrite", default=False)
    answer = take(params, "changedGuides", default=None, kind=str)
    if answer is not None:
        answer = str(answer).upper()
        if answer not in ("ACCEPT", "KEEP"):
            raise MifOpError("changedGuides takes ACCEPT (the new pixels are the ones to paint on) or KEEP (the stored ones are), got %r. "
                             "%s" % (params["changedGuides"], tail))
    folder = os.path.splitext(path)[0] + "_pixels"
    left_out = None
    if params.get("look") is not None:
        if params.get("layers") is not None or params.get("changes") is not None:
            raise MifOpError("look brings the layers of a new file - leave out layers and changes; changes can follow in the next call. %s"
                             % tail)
        from .paintlooks import look_layers   # noqa: PLC0415

        def refuse(why):
            raise MifOpError("%s. %s" % (why, tail))
        found, palette, left_out = look_layers(take(params, "look", kind=str), lambda p: _read_file(abs_output_path(p), tail), refuse)
        params = dict(params, layers=found)
        if palette and params.get("palette") is None:
            params["palette"] = palette
    making, changing = params.get("layers") is not None, params.get("changes") is not None
    known = {}
    if making:
        if changing:
            raise MifOpError("layers makes the file, changes changes one that is there - one of them. %s" % tail)
        if os.path.exists(path):
            if not overwrite:
                raise MifOpError("%s exists. changes changes its layers; overwrite true replaces them all with these. %s" % (path, tail))
            known = _read_file(path, tail)
        doc, names = _new_doc(params, maps_of, wired, tail)
    else:
        if not os.path.isfile(path):
            raise MifOpError("there is no layer file %s - pass layers (and maps or material, object) to make it. %s" % (path, tail))
        given = [k for k in SETTINGS + ("maps", "material", "image", "input", "base", "overwrite") if params.get(k) is not None]
        if given:
            raise MifOpError("the layer file holds its own settings - leave out %s, or make the file again with layers and overwrite. %s"
                             % (", ".join(given), tail))
        doc = known = _read_file(path, tail)
        if changing:
            doc = dict(known, layers=change_layers(known["layers"], params["changes"], tail))
        names = list(known["canvases"])
    only_list = not making and not changing and not render

    import numpy as np   # noqa: PLC0415
    keep, before, start, differs, made, put_back, r = {}, {}, {}, [], [], [], {}

    def stored(e, name):
        return keep[e["sha256"]][1] if e["sha256"] in keep else _load(np, folder, e, name, tail)

    def fits(img, e):
        if list(img.size) != e["size"] or bool(img.is_float) != e["float"]:
            raise MifOpError("'%s' has another size or depth than the stored pixels, so they cannot go into it - ACCEPT it, or give it "
                             "another name and the stored one is made again. %s" % (img.name, tail))

    try:
        # the maps: what is in the session against what the last render left there
        canvases, was_canvas, was_source = {}, known.get("canvases", {}), known.get("sources", {})
        for name in names:
            img, was = bpy.data.images.get(name), copy.deepcopy(was_canvas.get(name))
            canvases[name] = was
            if img is None:
                if not only_list:
                    made.append(_make_image(np, name, was["base"], stored(was["base"], name)))
                continue
            codes, sha = _look(np, img)
            before[name] = codes
            if was is not None and sha != (was["rendered"] or was["base"]["sha256"]):
                differs.append(name)
                if answer == "KEEP":
                    fits(img, was["base"])
            if was is None or (name in differs and answer == "ACCEPT"):
                canvases[name] = {"base": _entry(img, codes, sha), "rendered": None}
                keep[sha] = (canvases[name]["base"], codes)
        # the pictures the layers read
        sources = {}
        for name in _pictures(doc["layers"]):
            if name in names:
                raise MifOpError("the layers read '%s', which is one of the maps they paint - copy it to an image of its own first. %s"
                                 % (name, tail))
            img, e = bpy.data.images.get(name), was_source.get(name)
            if img is None:
                if e is None:
                    raise MifOpError("no image named '%s' for a layer to read. %s" % (name, tail))
                if not only_list:
                    made.append(_make_image(np, name, e, stored(e, name)))
            else:
                codes, sha = _look(np, img)
                if e is not None and sha != e["sha256"]:
                    differs.append(name)
                    if answer == "KEEP" and not only_list:
                        fits(img, e)
                        old = stored(e, name)
                        put_back.append((img, _entry(img, codes, sha), codes))
                        _fill(np, img, e, old)
                if e is None or (name in differs and answer == "ACCEPT"):
                    e = _entry(img, codes, sha)
                    keep[sha] = (e, codes)
            sources[name] = e
        doc = dict(doc, canvases=canvases, sources=sources)
        if differs and render and answer is None:
            raise MifOpError("%s changed since the layer file last saw %s (baked again, or painted by hand). changedGuides ACCEPT takes "
                             "the pixels as they are now as what lies below the first layer (or as the picture a layer reads), KEEP "
                             "paints on the stored ones and the change is lost. %s"
                             % (", ".join("'%s'" % n for n in differs), "it" if len(differs) == 1 else "them", tail))
        if not only_list:
            if render:
                start = {name: _floats(np, canvases[name]["base"], stored(canvases[name]["base"], name)) for name in names}
            r = paint(dict(doc["settings"], maps=doc["maps"], layers=doc["layers"]), start if render else None, not render)
            if r.get("uvMap"):
                doc["settings"] = dict(doc["settings"], uvMap=r["uvMap"])    # another UV map may be the active one later
    except Exception:
        for img in made:
            bpy.data.images.remove(img)
        for img, e, codes in put_back:
            _fill(np, img, e, codes)
        raise
    start.clear()
    moved = {}
    if render:
        for name in names:
            codes, sha = _look(np, bpy.data.images[name])
            canvases[name]["rendered"] = sha
            if name in before and before[name].shape == codes.shape:
                moved[name] = int((before[name] != codes).any(axis=1).sum())
    if not only_list:
        doc["stale"] = not render
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            for e, codes in keep.values():
                if "file" in e:
                    _store(np, folder, e, codes)
            _write_file(path, doc)
        except OSError as exc:
            raise MifOpError("the layer file could not be written to %s (%s). %s"
                             % (path, str(exc)[:160], "The maps in the session ARE painted; the file is as it was." if render else tail))
    out = dict(r, layerFile=path, fileLayers=listing(doc["layers"]), rendered=render, stale=bool(doc.get("stale")),
               maps=r.get("maps") or doc["maps"])
    if render:
        out["changedFromBeforePx"] = moved
    if differs:
        out["changedGuides"] = {"images": differs, "used": answer}
    if left_out is not None:
        out["lookLeftOut"] = left_out
    if made:
        out["imagesMade"] = [i.name for i in made]
    out["note"] = ("the maps are painted in memory, save_image writes each; the layer file is written" if render else
                   "nothing was painted" + ("" if only_list else "; the layer file is written and its maps are behind it (stale)"))
    return out
