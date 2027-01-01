# Copyright 2026 Mifsopo. All Rights Reserved.
"""label(...) in run_python: a sign or a printed label as one numpy picture, for texels.sample or an image.

WHY (2026-12-27): every measured build of a prop with a label drew it by hand: text objects, an orthographic camera, a scene of
their own and a render, about 1,500 characters, and one build painted letters out of pixel blocks. The words, their places and
their sizes are the design; the rest is the same each time:

    face = label(.09, .12, [dict(text='FIRE', at=(.045, .095), size=.012, align='center', color=(.6, .02, .02)),
                            dict(line=[(.01, .088), (.08, .088)], width=.0008),
                            dict(arrow=[(.02, .05), (.06, .05)], width=.004)], background=(.9, .9, .85))
    L = t.sample(face, u, v)                 # u, v 0 to 1 over the label
    color = t.mix(paint, L[:, :3], L[:, 3] * inside)

Lengths are the label's own, x to the right and y up from its lower left corner. Colors are linear, as everywhere in texels.
"""
import math

from .ops_common import MifOpError

SIZE_MAX = 4096
_SUB = 4                 # samples across a pixel for letters and filled shapes
_KINDS = {"text": ("at", "size", "align", "color", "font", "bold", "turn", "fit", "spacing", "opacity"),
          "line": ("width", "color", "opacity"), "arrow": ("width", "head", "color", "opacity"),
          "circle": ("radius", "width", "color", "opacity"), "box": ("width", "round", "color", "opacity"),
          "shape": ("color", "opacity")}


def _np():
    import numpy as np   # noqa: PLC0415 - Blender ships numpy
    return np


def _number(v, what, low=None):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or (low is not None and not v > low):
        raise MifOpError("label: %s is a number%s, got %r." % (what, "" if low is None else " above %g" % low, v))
    return float(v)


def _points(v, what, least=1):
    try:
        pts = [(float(p[0]), float(p[1])) for p in v if len(p) == 2]
        if len(pts) != len(v) or len(pts) < least or not all(math.isfinite(c) for p in pts for c in p):
            raise ValueError
    except (TypeError, ValueError, IndexError):
        raise MifOpError("label: %s is %s[x, y], got %r." % (what, "a list of %d or more " % least if least > 1 else "", v)) from None
    return pts


def _color(v, what):
    c = [v] * 3 if isinstance(v, (int, float)) and not isinstance(v, bool) else v
    try:
        c = [float(x) for x in c]
    except (TypeError, ValueError):
        c = []
    if len(c) not in (3, 4) or not all(math.isfinite(x) and x >= 0 for x in c):
        raise MifOpError("label: %s is (r, g, b), linear, 0 up, got %r." % (what, v))
    return c[:3]


def fill_triangles(np, tris, w, h):
    """How much of each pixel [h, w] the triangles [n, 3, 2] (in pixels, y up) cover, 0 to 1, by _SUB x _SUB samples."""
    out = np.zeros((h, w), np.float32)
    tris = np.asarray(tris, np.float64).reshape(-1, 3, 2)
    if not len(tris):
        return out
    x0, y0 = (max(0, int(math.floor(v))) for v in tris.min((0, 1)))
    x1, y1 = (min(lim, int(math.ceil(v))) for v, lim in zip(tris.max((0, 1)), (w, h)))
    if x1 <= x0 or y1 <= y0:
        return out
    hit = np.zeros(((y1 - y0) * _SUB, (x1 - x0) * _SUB), bool)
    T = (tris - (x0, y0)) * _SUB - .5                    # so that sample k stands at k
    for a, b, c in T:
        area = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        if abs(area) < 1e-12:
            continue
        i0, j0 = max(0, math.ceil(min(a[0], b[0], c[0]))), max(0, math.ceil(min(a[1], b[1], c[1])))
        i1 = min(hit.shape[1] - 1, math.floor(max(a[0], b[0], c[0])))
        j1 = min(hit.shape[0] - 1, math.floor(max(a[1], b[1], c[1])))
        if i1 < i0 or j1 < j0:
            continue
        x, y = np.arange(i0, i1 + 1)[None, :], np.arange(j0, j1 + 1)[:, None]
        inside = np.ones((j1 - j0 + 1, i1 - i0 + 1), bool)
        for p, q in ((a, b), (b, c), (c, a)):
            inside &= ((q[0] - p[0]) * (y - p[1]) - (q[1] - p[1]) * (x - p[0])) * area >= -1e-9 * abs(area)
        hit[j0:j1 + 1, i0:i1 + 1] |= inside
    out[y0:y1, x0:x1] = hit.reshape(y1 - y0, _SUB, x1 - x0, _SUB).mean((1, 3))
    return out


def _cover(np, far):
    """Coverage from the distance to a shape's border in pixels, negative inside."""
    return np.clip(.5 - far, 0.0, 1.0).astype(np.float32)


def _far_from_line(np, X, Y, pts):
    far = np.full(X.shape, np.inf)
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        ex, ey = bx - ax, by - ay
        s = np.clip(((X - ax) * ex + (Y - ay) * ey) / max(ex * ex + ey * ey, 1e-12), 0, 1)
        far = np.minimum(far, np.hypot(X - ax - s * ex, Y - ay - s * ey))
    return far


def _letters(row, what, scale, width, height):
    """A text's triangles in pixels: size is the height of a capital, at its baseline's left, middle or right."""
    from .ops_image import _text_tris   # noqa: PLC0415
    np = _np()
    body = row["text"]
    if not isinstance(body, str) or not body.strip():
        raise MifOpError("label: %s has no letters: %r." % (what, body))
    size = _number(row.get("size"), what + " size (the height of a capital letter)", 0)
    x, y = _points([row.get("at")], what + " at")[0]
    align = str(row.get("align", "left")).upper()
    if align not in ("LEFT", "CENTER", "RIGHT"):
        raise MifOpError("label: %s align is left, center or right, got %r." % (what, row["align"]))
    tail = "Nothing was drawn."
    capital = np.asarray(_text_tris("H", row.get("font"), tail)[0])[..., 1]
    tris = np.asarray(_text_tris(body, row.get("font"), tail, spacing=_number(row.get("spacing", 1.0), what + " spacing", 0),
                                 align=align, weight=.012 if row.get("bold") else 0.0)[0], np.float64)
    k = size / float(capital.max())
    wide = float(tris[..., 0].max() - tris[..., 0].min()) * k
    if row.get("fit") is not None:
        fit = _number(row["fit"], what + " fit (the widest it may be)", 0)
        k *= min(1.0, fit / wide)
    tris = tris * k
    if row.get("turn"):
        a = math.radians(_number(row["turn"], what + " turn (degrees)"))
        tris = tris @ np.array([[math.cos(a), math.sin(a)], [-math.sin(a), math.cos(a)]])
    tris = tris + (x, y)
    low, high = tris.min((0, 1)), tris.max((0, 1))
    over = {"left": -low[0], "bottom": -low[1], "right": high[0] - width, "top": high[1] - height}
    side = max(over, key=over.get)
    if over[side] * scale > 1.0:
        raise MifOpError("label: the text %r is %.4g wide and %.4g high and runs over the label's %s border by %.4g. Move it, make "
                         "size smaller, or give fit (the widest it may be). %s" % (
                             body, high[0] - low[0], high[1] - low[1], side, over[side], tail))
    return tris * scale


def label(width, height, items, size=1024, background=(1.0, 1.0, 1.0)):
    """One picture [rows, columns, 4], row 0 at the bottom, linear r, g, b and how opaque. size: pixels along the longer side."""
    np = _np()
    width, height = _number(width, "the width", 0), _number(height, "the height", 0)
    if isinstance(size, bool) or not isinstance(size, int) or not 16 <= size <= SIZE_MAX:
        raise MifOpError("label: size is 16 to %d pixels along the longer side, got %r." % (SIZE_MAX, size))
    if not isinstance(items, (list, tuple)) or not all(isinstance(r, dict) for r in items):
        raise MifOpError("label: items is a list of dicts, each with one of %s." % ", ".join(_KINDS))
    scale = size / max(width, height)
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    out = np.zeros((h, w, 4), np.float32)
    if background is not None:
        out[...] = _color(background, "background") + [1.0]
    X, Y = np.arange(w)[None, :] + .5, np.arange(h)[:, None] + .5
    X, Y = np.broadcast_to(X, (h, w)), np.broadcast_to(Y, (h, w))
    for i, row in enumerate(items):
        kinds = [k for k in _KINDS if k in row]
        if len(kinds) != 1:
            raise MifOpError("label: item %d has %s; each has one of %s." % (i, " and ".join(kinds) or "none", ", ".join(_KINDS)))
        kind, what = kinds[0], "item %d (%s)" % (i, kinds[0])
        extra = sorted(set(row) - {kind} - set(_KINDS[kind]))
        if extra:
            raise MifOpError("label: %s does not take %s; it takes %s." % (what, ", ".join(extra), ", ".join(_KINDS[kind])))
        if kind == "text":
            cover = fill_triangles(np, _letters(row, what, scale, width, height), w, h)
        elif kind == "shape":
            pts = np.asarray(_points(row["shape"], what, 3)) * scale
            cover = _inside(np, pts, w, h)
        elif kind == "circle":
            cx, cy = _points([row["circle"]], what + " center")[0]
            far = np.hypot(X - cx * scale, Y - cy * scale) - _number(row.get("radius"), what + " radius", 0) * scale
            cover = _cover(np, _ring(np, far, row, what, scale))
        elif kind == "box":
            try:
                x0, y0, x1, y1 = (_number(v, what) for v in row["box"])
            except (TypeError, ValueError):
                raise MifOpError("label: %s is [x0, y0, x1, y1], got %r." % (what, row["box"])) from None
            if not (x1 > x0 and y1 > y0):
                raise MifOpError("label: %s is [x0, y0, x1, y1] with x1 and y1 the larger ones, got %r." % (what, row["box"]))
            r = min(max(0.0, _number(row.get("round", 0.0), what + " round")), (x1 - x0) / 2, (y1 - y0) / 2)
            dx = np.abs(X - (x0 + x1) / 2 * scale) - ((x1 - x0) / 2 - r) * scale
            dy = np.abs(Y - (y0 + y1) / 2 * scale) - ((y1 - y0) / 2 - r) * scale
            far = np.hypot(np.maximum(dx, 0), np.maximum(dy, 0)) + np.minimum(np.maximum(dx, dy), 0) - r * scale
            cover = _cover(np, _ring(np, far, row, what, scale))
        else:
            pts = [(a * scale, b * scale) for a, b in _points(row[kind], what, 2)]
            thick = _number(row.get("width"), what + " width", 0) * scale
            if kind == "arrow":
                (ax, ay), (bx, by) = pts[-2:]
                long_ = math.hypot(bx - ax, by - ay)
                head = _number(row.get("head", 3.0 * thick / scale), what + " head (its length)", 0) * scale
                if head >= long_:
                    raise MifOpError("label: %s: the head is %.4g long and the last piece only %.4g; give a shorter head." % (
                        what, head / scale, long_ / scale))
                ux, uy = (bx - ax) / long_, (by - ay) / long_
                nx, ny = bx - ux * head, by - uy * head
                tip = np.array([(bx, by), (nx - uy * head * .6, ny + ux * head * .6), (nx + uy * head * .6, ny - ux * head * .6)])
                pts[-1] = (nx + ux * min(1.0, head / 2), ny + uy * min(1.0, head / 2))
            cover = _cover(np, _far_from_line(np, X, Y, pts) - thick / 2)
            if kind == "arrow":
                # the shaft ends flat where the head begins, not in a round cap through its tip
                past = (X - nx) * ux + (Y - ny) * uy
                cover = np.maximum(np.where(past > 1.0, 0, cover), _inside(np, tip, w, h))
        a = cover * min(1.0, max(0.0, _number(row.get("opacity", 1.0), what + " opacity")))
        rgb = np.array(_color(row.get("color", (0.0, 0.0, 0.0)), what + " color"), np.float32)
        left = out[..., 3] * (1 - a)
        both = a + left
        out[..., :3] = np.where(both[..., None] > 0, (rgb * a[..., None] + out[..., :3] * left[..., None])
                                / np.maximum(both, 1e-9)[..., None], out[..., :3])
        out[..., 3] = both
    if background is None and out[..., 3].max() > 0:
        # a clear pixel holds the mean color of what is drawn, so an edge read between two pixels
        # does not darken
        a = out[..., 3:4]
        out[..., :3] = np.where(a > 0, out[..., :3], (out[..., :3] * a).sum((0, 1)) / a.sum())
    return out


def _ring(np, far, row, what, scale):
    if row.get("width") is None:
        return far
    return np.abs(far) - _number(row["width"], what + " width", 0) * scale / 2


def _inside(np, pts, w, h):
    """Coverage of a closed outline [n, 2] in pixels, by the even-odd rule, _SUB x _SUB samples."""
    out = np.zeros((h, w), np.float32)
    x0, y0 = (max(0, int(math.floor(v))) for v in pts.min(0))
    x1, y1 = (min(lim, int(math.ceil(v))) for v, lim in zip(pts.max(0), (w, h)))
    if x1 <= x0 or y1 <= y0:
        return out
    x = (np.arange((x1 - x0) * _SUB) + .5) / _SUB + x0
    y = (np.arange((y1 - y0) * _SUB) + .5) / _SUB + y0
    odd = np.zeros((len(y), len(x)), bool)
    for (ax, ay), (bx, by) in zip(pts, np.roll(pts, -1, axis=0)):
        if ay == by:
            continue
        rows = (y >= min(ay, by)) & (y < max(ay, by))
        cut = ax + (y - ay) * (bx - ax) / (by - ay)
        odd ^= rows[:, None] & (x[None, :] < cut[:, None])
    out[y0:y1, x0:x1] = odd.reshape(y1 - y0, _SUB, x1 - x0, _SUB).mean((1, 3))
    return out
