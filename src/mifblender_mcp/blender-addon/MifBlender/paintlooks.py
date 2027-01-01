"""Looks for paint_texture's look: layers without a place of their own, so they fit any object, every size in centimeters.

WHY (spec, "A paint layer file applied to another object", 2026-12-27): worn edges, dirt in corners and dust from above follow the
shape, not the object. A look is the layers of a layer file; one of these or any file of the user's own.

Colors are as an image stores them (what a color picker shows). Layers are named so that a change can find them: the first
one, "base", is the color to set first. Heights are negative where something is missing.
"""
from __future__ import annotations

import copy


def _noise(size, mode="MULTIPLY", **kw):
    return dict({"type": "NOISE", "sizeCm": size, "mode": mode}, **kw)


def _edge(width, lo, hi, **kw):
    return dict({"type": "EDGE", "widthCm": width, "bendDeg": [lo, hi]}, **kw)


def _cavity(width, lo, hi, **kw):
    return dict({"type": "CAVITY", "widthCm": width, "bendDeg": [lo, hi]}, **kw)


def _worn(width, lo, hi, corner, seed, slow=30):
    """An edge as use wears it: long stretches untouched, switched on and off by one slow noise, and the corners where three edges meet
    worn first."""
    return [_edge(width, lo, hi), _noise(slow, octaves=2, seed=seed, levels=[.5, .64]),
            _edge(corner, lo * .15 + 4, 17, corner=True, mode="ADD", amount=.62)]


def _dirt(width, seed, slow=22):
    """Dirt in an inner corner: darkest in the crease and thinner outward, gone in places, and more where three walls meet."""
    # the narrow ball first: a wide one also holds the edge beside the crease (a rib's top), and the two bends cancel
    return [_cavity(width * .55, 5, 45), _cavity(width * 1.3, 4, 60, mode="ADD", amount=.5), _noise(slow, octaves=3, seed=seed, levels=[.36, .62]),
            _cavity(width * 1.6, 4, 16, corner=True, mode="ADD"), _noise(width * 1.1, octaves=5, seed=seed + 1, levels=[.22, .58])]


def _dust(color, opacity):
    return {"name": "dust", "fill": {"color": color, "roughness": .9}, "opacity": opacity,
            "mask": {"sources": [{"type": "FACING", "angleDeg": [40, 80]}, _noise(5, octaves=5, seed=11, levels=[.2, .7])]}}


_FLAKE = {"octaves": 5, "seed": 21}           # primer and bare metal share it, so the primer is a rim around the metal

LOOKS = {
    "PAINTED_STEEL": [
        {"name": "base", "fill": {"color": [.27, .37, .40], "roughness": .40, "metallic": 0}},
        {"name": "uneven sheen", "fill": {"roughness": .58}, "opacity": .5, "mask": {"sources": [_noise(9, octaves=5, seed=1)]}},
        {"name": "dirt in corners", "fill": {"color": [.17, .155, .135], "roughness": .85}, "opacity": .55,
         "mask": {"sources": [*_dirt(2.2, 51)]}},
        {"name": "primer", "fill": {"color": [.55, .53, .49], "roughness": .65, "metallic": 0, "heightCm": -.006},
         "mask": {"sources": [*_worn(1.25, 0, 100, 3.2, 31), _noise(1.6, "BREAK", **_FLAKE)]}},
        {"name": "bare metal", "fill": {"color": [.60, .59, .57], "roughness": .34, "metallic": 1, "heightCm": -.014},
         "mask": {"sources": [*_worn(1.25, 9, 109, 3.2, 31), _noise(1.6, "BREAK", **_FLAKE)]}},
        {"name": "rust", "fill": {"color": [.36, .20, .11], "roughness": .9, "metallic": 0}, "opacity": .85,
         "mask": {"sources": [*_worn(1.25, 9, 109, 3.2, 31), _noise(1.6, "BREAK", **_FLAKE), _noise(1.1, octaves=5, seed=5, levels=[.52, .62])]}},
        _dust([.47, .43, .37], .35)],
    "CHROME": [
        {"name": "base", "fill": {"color": [.80, .80, .81], "roughness": .06, "metallic": 1}},
        {"name": "haze", "fill": {"roughness": .22}, "opacity": .6, "mask": {"sources": [_noise(7, octaves=6, seed=2, levels=[.4, .75])]}},
        {"name": "pitting", "fill": {"color": [.30, .20, .14], "roughness": .8, "metallic": .1, "heightCm": -.004}, "opacity": .85,
         "mask": {"sources": [_noise(8, octaves=3, seed=4, levels=[.5, .7]), _noise(.35, octaves=2, seed=6, levels=[.72, .80])]}},
        {"name": "dirt in corners", "fill": {"color": [.13, .115, .10], "roughness": .85, "metallic": 0}, "opacity": .5,
         "mask": {"sources": [*_dirt(.7, 53)]}}],
    "WORN_WOOD": [
        {"name": "base", "fill": {"color": [.50, .37, .25], "roughness": .62, "metallic": 0}},
        {"name": "tone", "fill": {"color": [.36, .245, .155]}, "opacity": .55, "mask": {"sources": [
            _noise(5, octaves=3, seed=1, stretch=[10, 1, 1], levels=[.3, .7])]}},
        {"name": "grain", "fill": {"color": [.22, .14, .085], "roughness": .75, "heightCm": -.012}, "opacity": .75, "mask": {"sources": [
            _noise(.55, octaves=3, seed=2, stretch=[30, 1, 1], levels=[.52, .74])]}},
        {"name": "dirt in corners", "fill": {"color": [.15, .11, .08], "roughness": .85}, "opacity": .6,
         "mask": {"sources": [*_dirt(2.4, 55)]}},
        # wood has no coat that chips: a used corner is rounder, and its fibers are polished pale or gray with hands, along the grain
        {"name": "rounded edges", "fill": {"roughness": .48, "heightCm": -.07}, "mask": {"sources": _worn(2.2, 5, 110, 6, 32)}},
        {"name": "pale fibers", "fill": {"color": [.63, .50, .36]}, "opacity": .6,
         "mask": {"sources": [*_worn(3, 3, 80, 8, 32), _noise(.8, octaves=4, seed=8, stretch=[22, 1, 1], levels=[.40, .66])]}},
        {"name": "handled corners", "fill": {"color": [.26, .18, .12]}, "opacity": .55,
         "mask": {"sources": [_edge(9, 78, 150), _noise(1.2, octaves=4, seed=9, stretch=[16, 1, 1], levels=[.42, .70])]}},
        _dust([.52, .47, .40], .25)],
    "RUBBER": [
        {"name": "base", "fill": {"color": [.15, .15, .155], "roughness": .72, "metallic": 0}},
        {"name": "bloom", "fill": {"color": [.25, .245, .24], "roughness": .85}, "opacity": .5,
         "mask": {"sources": [_noise(6, octaves=6, seed=1, levels=[.35, .75])]}},
        {"name": "scuffed edges", "fill": {"color": [.30, .295, .29], "roughness": .9, "heightCm": -.01}, "opacity": .7,
         "mask": {"sources": [*_worn(1, 0, 100, 3.6, 37, 25), _noise(.7, "BREAK", octaves=5, seed=2)]}},
        {"name": "dirt in corners", "fill": {"color": [.10, .09, .08], "roughness": .95}, "opacity": .6,
         "mask": {"sources": [*_dirt(1.8, 57)]}},
        _dust([.45, .41, .35], .35)],
    "CONCRETE": [
        {"name": "base", "fill": {"color": [.57, .555, .53], "roughness": .9, "metallic": 0}},
        {"name": "blotches", "fill": {"color": [.47, .46, .44]}, "opacity": .5,
         "mask": {"sources": [_noise(22, octaves=8, seed=1, levels=[.25, .8])]}},
        {"name": "sand", "fill": {"color": [.66, .645, .62], "heightCm": .01}, "opacity": .5,
         "mask": {"sources": [_noise(.3, octaves=2, seed=2, levels=[.5, .75])]}},
        {"name": "pores", "fill": {"color": [.30, .29, .275], "heightCm": -.08}, "opacity": .85,
         "mask": {"sources": [_noise(9, octaves=2, seed=5, levels=[.3, .6]), _noise(.8, octaves=2, seed=4, levels=[.76, .80])]}},
        {"name": "broken edges", "fill": {"color": [.68, .66, .63], "roughness": .95, "heightCm": -.12},
         "mask": {"sources": [*_worn(2.1, 12, 130, 7, 34, 35), _noise(3, "BREAK", octaves=6, seed=6)]}},
        {"name": "damp foot", "fill": {"color": [.37, .36, .335], "roughness": .75}, "opacity": .6,
         "mask": {"sources": [{"type": "HEIGHT", "heightCm": [0, 18]}, _noise(10, octaves=7, seed=7, levels=[.15, .7])]}}],
    "CLOTH": [
        {"name": "base", "fill": {"color": [.31, .35, .40], "roughness": .92, "metallic": 0}},
        {"name": "threads along", "fill": {"color": [.41, .45, .50], "heightCm": .012}, "opacity": .55,
         "mask": {"sources": [_noise(.14, octaves=1, seed=1, stretch=[14, 1, 14], levels=[.4, .7])]}},
        {"name": "threads across", "fill": {"color": [.22, .25, .29], "heightCm": -.012}, "opacity": .55,
         "mask": {"sources": [_noise(.14, octaves=1, seed=2, stretch=[1, 14, 1], levels=[.4, .7])]}},
        {"name": "faded edges", "fill": {"color": [.52, .55, .58]}, "opacity": .6,
         "mask": {"sources": [*_worn(2, 0, 110, 4.2, 35, 25), _noise(.8, octaves=5, seed=3, levels=[.25, .7])]}},
        {"name": "soil", "fill": {"color": [.25, .22, .18]}, "opacity": .4,
         "mask": {"sources": [_noise(14, octaves=6, seed=4, levels=[.45, .75])]}}],
}

# what belongs to one object and not to a look
_PLACED = {"strokes": "strokes", "faces": "faces", "vertexGroup": "a vertex group", "uvBox": "a UV box", "text": "text", "image": "a picture"}


def _lift(layers, left):
    """The layers that fit another object. left takes {layer, why} for each part that does not."""
    out = []
    for lay in layers:
        lay = copy.deepcopy(lay)
        name, mask = lay.get("name"), lay.get("mask") if isinstance(lay.get("mask"), dict) else {}
        why = next((_PLACED[k] for k in mask if k in _PLACED), None)
        if why is None and isinstance(lay.get("fill"), dict) and "image" in lay["fill"]:
            why = "a picture"
        parts = mask.get("sources") if isinstance(mask.get("sources"), list) else []
        if why is None and parts:
            if parts[0].get("type", "").upper() in ("STROKES", "DISTANCE"):
                why = "strokes" if parts[0]["type"].upper() == "STROKES" else "a distance to one place"
            else:
                stay = [p for p in parts if p.get("type", "").upper() not in ("STROKES", "DISTANCE")]
                if len(stay) < len(parts):
                    left.append({"layer": name, "why": "strokes or a distance to one place among its sources; the layer itself stays"})
                mask["sources"] = stay
        if why is not None:
            left.append({"layer": name, "why": "%s: it belongs to the object it was made on" % why})
            continue
        if isinstance(lay.get("layers"), list):
            lay["layers"] = _lift(lay["layers"], left)
        lay.pop("tiles", None)
        out.append(lay)
    return out


def look_layers(name, read, refuse):
    """(layers, palette, what was left out) of a built-in look or of a layer file. read(path) gives the file's content."""
    left = []
    if name.lower().endswith(".json"):
        doc = read(name)
        layers, palette = _lift(doc["layers"], left), doc["settings"].get("palette")
        if not layers:
            refuse("look %s holds no layer that fits another object: %s" % (name, "; ".join("%s (%s)" % (r["layer"], r["why"]) for r in left)))
        return layers, palette, left
    if name.upper() not in LOOKS:
        refuse("look takes %s, or the path of a layer file (.json), got %r" % (", ".join(LOOKS), name))
    return copy.deepcopy(LOOKS[name.upper()]), None, left
