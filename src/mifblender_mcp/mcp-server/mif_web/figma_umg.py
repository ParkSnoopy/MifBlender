# Copyright 2026 Mifsopo. All Rights Reserved.
"""Build a mapped Figma frame as an Unreal Widget Blueprint through the bridge's own widget endpoints.

A frame is a Border (its fill, stroke, corners and padding) round a canvas or a box. A box lays its children out by the
size they ask for, so a child of one sits in a SizeBox of its Figma size. Everything goes in one batch: Unreal checks every
call before the first runs, makes one undo step and compiles once.
"""
import os
import re

from mif_web.figma_godot import _clean

UNREAL = None                                    # server._post, handed in by server._load_web
_PANEL = {"HORIZONTAL": "HorizontalBox", "VERTICAL": "VerticalBox", "NONE": "CanvasPanel"}
_ROOT = "CanvasPanel_0"                          # the root create_blueprint gives a Widget Blueprint
_ASSET = re.compile(r"/Game(/[A-Za-z0-9_]+)+")


def linear(color):
    """#rrggbb[aa] as Slate's linear (R=..,G=..,B=..,A=..). A Figma color is sRGB and FLinearColor is not."""
    parts = [int(color[i:i + 2], 16) / 255 for i in range(1, len(color), 2)]
    rgb = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts[:3]]
    return "(R=%.6f,G=%.6f,B=%.6f,A=%.6f)" % (*rgb, parts[3] if len(parts) == 4 else 1)


def _brush(n):
    """A Slate brush as export text: nothing, or a rounded box with its stroke."""
    if not n["color"] and not n["border"]:
        return "(DrawAs=NoDrawType)"
    border = n["border"] or {"color": "#00000000", "widths": [0]}
    corners = "(X=%g,Y=%g,Z=%g,W=%g)" % tuple(n["radii"])      # Figma's order is Slate's: TL, TR, BR, BL
    return ("(DrawAs=RoundedBox,TintColor=(SpecifiedColor=%s),OutlineSettings=(CornerRadii=%s,Color=(SpecifiedColor=%s),"
            "Width=%g,RoundingType=FixedRadius))" % (linear(n["color"] or "#00000000"), corners, linear(border["color"]),
                                                     border["widths"][0]))


def plan(layers, asset):
    """(the batch's ops, {widget: {class, parent, index}}, [{destPath, sourcePath}])."""
    ops, expected, textures, children, used = [], {}, [], {}, {_ROOT.lower()}

    def add(cls, label, parent):
        name, i = _clean(label, cls), 2
        base = name
        while name.lower() in used:              # one tree, one namespace, and an FName ignores case
            name, i = "%s_%d" % (base, i), i + 1
        used.add(name.lower())
        index = children[parent] = children.get(parent, -1) + 1
        ops.append({"op": "add_tree_widget", "widgetClass": cls, "name": name, "parentName": parent})
        expected[name] = {"class": cls, "parent": parent, "index": index}
        return name

    def put(widget, **values):
        ops.extend({"op": "set_property", "widgetName": widget, "propertyPath": k, "value": v} for k, v in values.items())

    def slot(widget, **values):
        ops.append(dict({"op": "set_widget_slot", "widgetName": widget}, **values))

    inside = []                                  # per layer: (the panel its children go into, the layer)
    for n in layers:
        parent, owner = (_ROOT, None) if n["parent"] is None else inside[n["parent"]]
        w, h = n["size"]
        place = {"position": n["position"], "size": [w, h], "autoSize": False}
        if owner and owner["layout"] != "NONE":
            across = owner["layout"] == "HORIZONTAL"
            between = owner["main"] == "SPACE_BETWEEN"
            if n["order"] and between:
                slot(add("Spacer", n["name"] + "_Space", parent), size="fill")
            gap = owner["gap"] if n["order"] and not between else 0
            place = {"size": "auto", "padding": [gap if across else 0, 0 if across else gap, 0, 0]}
            place["vAlign" if across else "hAlign"] = {
                "MIN": "Top" if across else "Left", "CENTER": "Center", "MAX": "Bottom" if across else "Right"}[owner["cross"]]
            parent = add("SizeBox", n["name"] + "_Size", parent)
            put(parent, WidthOverride=w, HeightOverride=h)
            slot(parent, **place)
            place = {"padding": 0, "hAlign": "Fill", "vAlign": "Fill"}
        if n["kind"] == "FRAME":
            outer = add("Border", n["name"], parent)
            slot(outer, **place)
            put(outer, Background=_brush(n))
            if n["clip"]:
                put(outer, Clipping="ClipToBounds")
            box = add(_PANEL[n["layout"]], n["name"] + "_Items", outer)
            main, cross, across = n.get("main", "MIN"), "Fill", n["layout"] == "HORIZONTAL"
            if n["layout"] == "NONE" or main == "SPACE_BETWEEN":
                main = "Fill"
            else:                                # a box has no main-axis alignment: the box itself moves in its border
                main = {"MIN": "Left" if across else "Top", "CENTER": "Center", "MAX": "Right" if across else "Bottom"}[main]
            slot(box, padding=n.get("padding", 0), **({"hAlign": main, "vAlign": cross} if across else
                                                      {"hAlign": cross, "vAlign": main}))
            inside.append((box, n))
            continue
        inside.append((None, n))
        if n["kind"] == "TEXT":
            hold = add("SizeBox", n["name"] + "_Box", parent)
            slot(hold, **place)
            text = add("TextBlock", n["name"], hold)
            slot(text, padding=0, hAlign="Fill", vAlign=n["vertical"].title())
            face = {"normal": "Regular", "bold": "Bold", "italic": "Italic", "bolditalic": "Bold Italic"}[n["fontStyle"]]
            # Slate sizes are points at 96 DPI (SlateFontInfo.h), so a pixel is three quarters of one
            put(text, Text=n["text"], Font='(Size=%g,TypefaceFontName="%s")' % (n["fontSize"] * 0.75, face),
                ColorAndOpacity="(SpecifiedColor=%s)" % linear(n["color"]), Justification=n["horizontal"].title(),
                AutoWrapText=True)
        elif "image" in n:
            tex = "%s/T_%s_%d" % (asset.rsplit("/", 1)[0], _clean(n["name"], "Image"), len(textures) + 1)
            textures.append({"destPath": tex, "sourcePath": n["image"]})
            crop = add("ScaleBox", n["name"] + "_Fit", parent)
            slot(crop, **place)
            put(crop, Stretch="ScaleToFit" if n["fit"] else "ScaleToFill", Clipping="ClipToBounds")
            pic = add("Image", n["name"], crop)
            ops.append({"op": "set_widget_brush", "widgetName": pic, "resource": tex, "texture": len(textures) - 1})
        else:
            pic = add("Image", n["name"], parent)
            slot(pic, **place)
            put(pic, Brush=_brush(n))
    return ops, expected, textures


def _rows(reply, ops):
    """(a batch's rows, None) or (None, what to answer): a refused or cut reply is never read as a result."""
    rows = reply.get("results")
    if reply.get("error") or not reply.get("ok") or not isinstance(rows, list) or len(rows) != len(ops):
        bad = [dict(r, op=ops[i]) for i, r in enumerate(rows or []) if i < len(ops) and isinstance(r, dict) and r.get("error")]
        return None, {"ok": False, "refused": bad[:5], "reply": None if bad else reply,
                      "error": reply.get("error") or "Unreal did not answer every call of the batch."}
    return rows, None


def _read_back(asset, ops, rows, expected):
    """The tree, every property and every slot, read again after the compile."""
    tree = UNREAL("list_tree_widgets", blueprintId=asset)
    if tree.get("error"):
        return {"ok": False, "error": tree["error"]}
    found = {w.get("name"): w for w in tree.get("widgets") or []}
    differences = [{"widget": k, "field": "tree", "expected": want,
                    "found": {f: (found.get(k) or {}).get(g) for f, g in (("class", "classShort"), ("parent", "parent"), ("index", "index"))}}
                   for k, want in expected.items()
                   if [(found.get(k) or {}).get(g) for g in ("classShort", "parent", "index")] != [want["class"], want["parent"], want["index"]]]
    extra = sorted(set(found) - set(expected) - {_ROOT})
    reads, wants = [], []
    for op, row in zip(ops, rows):
        if op["op"] == "set_property":
            reads.append({"op": "get_property", "widgetName": op["widgetName"], "propertyPath": op["propertyPath"]})
            wants.append(("value", row.get("valueAfter")))
        elif op["op"] == "set_widget_slot":
            reads.append({"op": "set_widget_slot", "widgetName": op["widgetName"]})
            wants.append(("before", row.get("after")))
        elif op["op"] == "set_widget_brush":
            reads.append({"op": "set_widget_brush", "widgetName": op["widgetName"]})
            wants.append(("brush", row.get("brush")))
    got, bad = _rows(UNREAL("batch", ops=reads, blueprintId=asset, compileAtEnd=False), reads)
    if bad:
        return dict(bad, differences=differences)
    for read, (key, want), row in zip(reads, wants, got):
        if want is None or row.get(key) != want:
            differences.append({"widget": read["widgetName"], "field": read.get("propertyPath", "slot" if key == "before" else key),
                                "expected": want, "found": row.get(key)})
    return {"ok": bool(found) and not differences and not extra, "expected": len(expected), "found": len(found) - (_ROOT in found),
            "valuesRead": len(reads), "differences": differences[:20], "unexpected": extra}


def write(out, layers, tokens, scene, overwrite):
    asset = scene or "/Game/_Mif/WBP_" + _clean(layers[0]["name"], "Frame")
    if not _ASSET.fullmatch(asset):
        return dict(out, ok=False, error="For Unreal give scene as a new asset path, for example /Game/_Mif/WBP_Card.")
    if overwrite:
        return dict(out, ok=False, error="Unreal replaces no Widget Blueprint here. Give scene a new asset path and leave overwrite off.")
    for section in tokens.values():
        out["tokensNotMapped"] += [{"name": k, "reason": "UMG widgets use resolved property values"} for k in section["FigmaTokens"]]
    ops, expected, textures = plan(layers, asset)
    out["asset"] = asset
    out["note"] += " Fonts are Roboto. Nothing is saved: save_blueprint keeps it."
    shown = [{k: v for k, v in op.items() if k != "texture"} for op in ops]
    if out["dryRun"]:
        return dict(out, plan=shown, textures=textures, expected=len(expected))
    if UNREAL is None:
        return dict(out, ok=False, error="This server has no Unreal connection.")
    out["written"] = []
    made = UNREAL("create_blueprint", path=asset, blueprintType="WidgetBlueprint")
    if made.get("error") or not made.get("ok"):
        return dict(out, ok=False, step="create_blueprint", error=made.get("error") or "Unreal made no Widget Blueprint.")
    out["written"].append(asset)
    paths = []
    for t in textures:
        got = UNREAL("import_texture", destPath=t["destPath"], sourcePath=os.path.abspath(t["sourcePath"]), srgb=True,
                     lodGroup="TEXTUREGROUP_UI", save=False)
        if got.get("error") or not got.get("texturePath"):
            return dict(out, ok=False, step="import_texture", error=got.get("error") or "Unreal imported no texture.")
        out["written"].append(got["texturePath"])
        paths.append((got["texturePath"], [got.get("decodedWidth"), got.get("decodedHeight")]))
    for op, clean in zip(ops, shown):
        if "texture" in op:
            clean["resource"], size = paths[op["texture"]]
            if all(size):
                clean["imageSize"] = size        # what a ScaleBox scales by
    built = UNREAL("batch", ops=shown, blueprintId=asset, compileAtEnd=True)
    rows, bad = _rows(built, shown)
    if bad:
        return dict(out, step="batch", **bad)
    out["compile"] = built.get("compile")
    out["readBack"] = back = _read_back(asset, shown, rows, expected)
    if not back["ok"]:
        return dict(out, ok=False, step="readBack", error=back.get("error") or "The widget differs from the plan. Inspect readBack.")
    return out
