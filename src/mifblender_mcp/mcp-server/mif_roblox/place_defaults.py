# Copyright 2026 Mifsopo. All Rights Reserved.
"""Which properties of a saved instance differ from a new one's: the default filter of rbx_place_manifest(changed_only).

THE VALUES. roblox_defaults.json, one row of defaults per class as Instance.new gives them, inherited members included.
Roblox's own Full-API-Dump.json carries a Default too, but only on the class that declares a member and never where that
class cannot be created, so nothing a Part inherits from BasePart is in it (read 2026-12-28, 0.751). The values are
rbx-dom's (github.com/rojo-rbx/rbx-dom, rbx_dom_lua/src/database.json, MIT, (c) The Rojo Developers: NOTICE.md), read out
of a Studio by its own generator. Made again with
    python tools/mcp-server/mif_roblox/place_defaults.py --database database.json

THE RULE. A property is left out only when its class has a default and both values were understood and are equal. An
unknown class, a property with no default (named in the answer's withoutDefault) or a value this module cannot read is
kept: the filter never hides what it could not judge. Numbers are compared as the 32-bit floats a file keeps.
"""
import base64
import json
import os

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "roblox_defaults.json")
LEAVE = ("UniqueId", "HistoryId", "Attributes", "Tags", "Archivable", "Name")      # never a property of a manifest row
_WEIGHTS = {n: 100 * (i + 1) for i, n in enumerate(("Thin", "ExtraLight", "Light", "Regular", "Medium", "SemiBold", "Bold",
                                                    "ExtraBold", "Heavy"))}
_BITS = {"X": 1, "Y": 2, "Z": 4, "Right": 1, "Top": 2, "Back": 4, "Left": 8, "Bottom": 16, "Front": 32}
_CFRAMES = ("CFrame", "CoordinateFrame", "OptionalCFrame", "OptionalCoordinateFrame")
_FILE_NAMES = {"DefinesCapabilities": "Sandboxed"}         # a file's name for a member analysis.SERIALIZED has no row for
_loaded = {}


def load(path=PATH):
    """{"studio", "classes": {class: {property: [type, value]}}}, read once."""
    if path not in _loaded:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        vals = doc["values"]
        _loaded[path] = {"studio": doc["studio"],
                         "classes": {c: {doc["names"][n]: vals[v] for n, v in zip(row[::2], row[1::2])}
                                     for c, row in doc["classes"].items()}}
    return _loaded[path]


def _leaves(v):
    """Every number and word in a value, in order: an XML value is [[tag, value], ...] or text, a binary one plain data."""
    if isinstance(v, dict):
        return [x for k in v for x in _leaves(v[k])]
    if isinstance(v, (list, tuple)):
        if v and all(isinstance(x, (list, tuple)) and len(x) == 2 and isinstance(x[0], str) for x in v):
            return [x for _tag, inner in v for x in _leaves(inner)]
        return [x for e in v for x in _leaves(e)]
    if isinstance(v, bool):
        return [float(v)]
    if isinstance(v, (int, float)):
        return [float(v)]
    out = []
    for w in str(v).split():
        try:
            out.append(float({"true": 1, "false": 0}.get(w.lower(), w)))
        except ValueError:
            out.append(w)
    return out


def _uri(v):
    if v is None or v == "None":
        return ""
    if isinstance(v, dict):
        return v.get("uri", v.get("Uri"))
    if isinstance(v, list):
        return "" if not v or v[0][0] == "null" else v[0][1] if v[0][0] in ("url", "uri") else None
    return v


def _font(v):
    if isinstance(v, list):
        v = {k.lower(): (_uri(x) if isinstance(x, list) else x) for k, x in v}
    w, s = v.get("weight"), v.get("style")
    return [v.get("family"), _WEIGHTS[w] if w in _WEIGHTS else int(w), {"Normal": 0, "Italic": 1}.get(s, s)]


def _from_file(t, kind, v):
    """A row's value of file type t as the comparable form of a default of type kind."""
    if kind in ("Content", "ContentId", "NetAssetRef"):
        return _uri(v)
    if kind in ("String", "BinaryString", "SharedString"):
        return json.dumps(v, sort_keys=True)
    if kind == "PhysicalProperties":
        return None if v is None or _leaves(v) == [0.0] else _leaves(v)
    if kind == "Font":
        return _font(v)
    if kind == "AssetContentMap":
        return v if isinstance(v, dict) and (v.get("entries") or v.get("bundleAssetId", "0") != "0") else None
    if t in _CFRAMES:
        if v is None or v == "":
            return None
        if isinstance(v, dict) and isinstance(v.get("rotation"), dict):
            from mif_roblox.place_manifest import rotation_of
            return _leaves(v["position"]) + rotation_of(v["rotation"]["rotationId"])
        return _leaves(v)
    if t == "Color3uint8" and not isinstance(v, list):
        n = int(v) & 0xFFFFFF
        return [float((n >> s) & 255) for s in (16, 8, 0)]
    return _leaves(v)


def _from_default(kind, v):
    if kind in ("Content", "ContentId", "NetAssetRef"):
        return _uri(v)
    if kind == "String":
        return json.dumps(v)
    if kind in ("BinaryString", "SharedString"):
        from mif_roblox.place_manifest import _small, _text
        raw = base64.b64decode(v)
        return [json.dumps(_small(*pair), sort_keys=True) for pair in (_text(raw), ("bytes", raw))]
    if kind in ("PhysicalProperties", "AssetContentMap") or v is None:
        return None
    if kind == "Font":
        return _font(v)
    if kind in ("Axes", "Faces"):
        return [float(sum(_BITS[n] for n in v))]
    if kind == "ColorSequence":
        return [x for k in v["keypoints"] for x in [k["time"]] + k["color"] + [0.0]]
    return _leaves(v)


def _same(a, b):
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, float) and isinstance(b, float):
        return a == b or abs(a - b) <= 2e-7 * max(abs(a), abs(b)) + 1e-9
    return a == b


def is_default(cls, name, pv, table):
    """True when the property equals a new cls's, False when it differs, None when there is no default to compare."""
    from mif_roblox.analysis import SERIALIZED
    if pv.get("t") == "Ref":
        return pv.get("v") is None                     # a new instance points at nothing
    props = table["classes"].get(cls) or {}
    want = props.get(name) or props.get(SERIALIZED.get(name) or _FILE_NAMES.get(name, name))
    if want is None:
        return None
    kind, value = want
    if kind == "MaterialColors":
        return None
    try:
        got, base = _from_file(pv.get("t"), kind, pv.get("v")), _from_default(kind, value)
    except (TypeError, ValueError, KeyError, IndexError):
        return None
    if kind in ("BinaryString", "SharedString"):
        return got in base
    return _same(got, base)


def changed_only(rows, table=None):
    """(rows with every property equal to its class's default left out and hashed again, {leftOut, withoutDefault})."""
    from mif_roblox.place_manifest import row_sha
    table = table or load()
    out, dropped, unknown = [], 0, {}
    for r in rows:
        keep = {}
        for name, pv in r["properties"].items():
            v = is_default(r["className"], name, pv, table)
            if v:
                dropped += 1
                continue
            if v is None:
                key = "%s.%s" % (r["className"], name)
                unknown[key] = unknown.get(key, 0) + 1
            keep[name] = pv
        row = dict(r, properties=keep)
        row["sha256"] = row_sha(row)
        out.append(row)
    return out, {"leftOut": dropped, "withoutDefault": dict(sorted(unknown.items()))}


def make(database, out=PATH):
    """roblox_defaults.json from rbx-dom's database.json."""
    with open(database, encoding="utf-8") as fh:
        db = json.load(fh)
    names, values, index, classes = [], [], {}, {}
    for cls in sorted(db["Classes"]):
        row = []
        for name, typed in sorted((db["Classes"][cls].get("DefaultProperties") or {}).items()):
            if name in LEAVE:
                continue
            (kind, value), = typed.items()
            key = json.dumps([kind, value], sort_keys=True)
            if key not in index:
                index[key] = len(values)
                values.append([kind, value])
            if name not in names:
                names.append(name)
            row += [names.index(name), index[key]]
        if row:
            classes[cls] = row
    if len(classes) < 100:
        raise SystemExit("%s holds defaults for %d classes: not rbx-dom's database" % (database, len(classes)))
    doc = {"studio": ".".join(map(str, db["Version"])), "from": "rbx-dom rbx_dom_lua/src/database.json, MIT, see NOTICE.md",
           "names": names, "values": values, "classes": classes}
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, separators=(",", ":"))
        fh.write("\n")
    return len(classes), sum(len(r) // 2 for r in classes.values()), os.path.getsize(out)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="write roblox_defaults.json from rbx-dom's database.json")
    ap.add_argument("--database", required=True)
    print("%d classes, %d defaults, %d bytes" % make(ap.parse_args().database))
