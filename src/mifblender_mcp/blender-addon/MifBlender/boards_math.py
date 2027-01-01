# Copyright 2026 Mifsopo. All Rights Reserved.
"""The plane geometry of ops_boards: where boards lie along a curve and where a strap runs. No bpy, so it is tested without a Blender. Points are (x, y) in the plane the curve lies in; a path that turns left has its outside on the
right, so `side` is +1 when the outside is the right of the direction of travel and -1 when it is the left."""
import math


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _unit(v):
    n = math.hypot(v[0], v[1])
    return (v[0] / n, v[1] / n) if n > 1e-12 else (0.0, 0.0)


def pieces(pts, closed):
    """[(from, to)] of the path's straight pieces."""
    n = len(pts)
    return [(pts[i], pts[(i + 1) % n]) for i in range(n if closed else n - 1)]


def turn(a, b):
    """The signed angle from direction a to direction b, left positive."""
    return math.atan2(a[0] * b[1] - a[1] * b[0], a[0] * b[0] + a[1] * b[1])


def total_turn(pts, closed):
    dirs = [_unit(_sub(b, a)) for a, b in pieces(pts, closed)]
    return sum(turn(dirs[i], dirs[i + 1]) for i in range(len(dirs) - 1)) + (turn(dirs[-1], dirs[0]) if closed else 0.0)


def resample(pts, closed, count):
    """The corners of `count` pieces of equal length along the path: count points when it closes, else count + 1; and how far
    the path stands off those pieces at most."""
    segs = pieces(pts, closed)
    lens = [math.hypot(*_sub(b, a)) for a, b in segs]
    total = sum(lens)
    out, i, done = [], 0, 0.0
    for k in range(count if closed else count + 1):
        want = total * k / count
        while i < len(segs) - 1 and done + lens[i] < want - 1e-12:
            done += lens[i]
            i += 1
        t = min(1.0, max(0.0, (want - done) / max(lens[i], 1e-12)))
        a, b = segs[i]
        out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    off, at = 0.0, 0.0
    for (a, _b), ln in zip(segs, lens):
        k = min(count - 1, int(at / total * count + 1e-9))
        p, q = out[k], out[(k + 1) % len(out)]
        d = _unit(_sub(q, p))
        off = max(off, abs(d[0] * (a[1] - p[1]) - d[1] * (a[0] - p[0])))
        at += ln
    return out, off


def arc(radius, start, end, count):
    """The corners of `count` boards whose middles touch a circle of `radius` round the origin, start to end in radians."""
    half = (end - start) / count / 2.0
    r = radius / math.cos(half)
    closed = abs(end - start - 2.0 * math.pi) < 1e-9
    return [(r * math.cos(start + (end - start) * k / count), r * math.sin(start + (end - start) * k / count))
            for k in range(count if closed else count + 1)], closed


def staves(corners, closed, side):
    """Per board: {mid, dir, out, width, left, right}: the middle of its face on the path, the way across it, the way out, its whole
    width there, and the half turn at the joint behind it and the one ahead, positive where the outside opens."""
    segs = pieces(corners, closed)
    dirs = [_unit(_sub(b, a)) for a, b in segs]
    n, rows = len(segs), []
    for i, (a, b) in enumerate(segs):
        d = dirs[i]
        back = turn(dirs[i - 1], d) if closed or i else 0.0
        ahead = turn(d, dirs[(i + 1) % n]) if closed or i < n - 1 else 0.0
        rows.append({"mid": ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0), "dir": d, "out": (d[1] * side, -d[0] * side),
                     "width": math.hypot(*_sub(b, a)), "left": back * side / 2.0, "right": ahead * side / 2.0})
    return rows


def hull(points):
    """The convex hull, counterclockwise, without points on a straight side."""
    pts = sorted(set((round(x, 9), round(y, 9)) for x, y in points))
    if len(pts) < 3:
        return pts

    def half(row):
        out = []
        for p in row:
            while len(out) > 1 and (out[-1][0] - out[-2][0]) * (p[1] - out[-2][1]) - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0]) <= 1e-12:
                out.pop()
            out.append(p)
        return out[:-1]
    return half(pts) + half(pts[::-1])


def simplify(pts, tol):
    """A closed outline without the points that stand less than tol off the line between their neighbors, the smallest first."""
    pts = list(pts)
    while len(pts) > 3:
        n = len(pts)
        rows = []
        for i in range(n):
            a, p, b = pts[i - 1], pts[i], pts[(i + 1) % n]
            d = _unit(_sub(b, a))
            rows.append((abs(d[0] * (p[1] - a[1]) - d[1] * (p[0] - a[0])), i))
        off, i = min(rows)
        if off >= tol:
            break
        pts.pop(i)
    return pts


def open_side(pts, away, cos_limit):
    """A counterclockwise outline without the sides that look along `away`, as an open path from one end of the gap round to the
    other; None when no side looks that way, or all do, or they are not next to each other."""
    away = _unit(away)
    segs = pieces(pts, True)
    n = len(segs)
    gone = []
    for a, b in segs:
        d = _unit(_sub(b, a))
        gone.append(d[1] * away[0] - d[0] * away[1] > cos_limit)
    first = [i for i in range(n) if not gone[i] and gone[i - 1]]
    if len(first) != 1:
        return None
    out = [pts[first[0]]]
    i = first[0]
    while not gone[i]:
        out.append(pts[(i + 1) % n])
        i = (i + 1) % n
    return out


def outset(pts, closed, side):
    """Per point the vector that carries it out by 1 on every side it joins: a mitre. The largest turn, in radians, with it."""
    segs = pieces(pts, closed)
    dirs = [_unit(_sub(b, a)) for a, b in segs]
    out, worst = [], 0.0
    for i in range(len(pts)):
        a = dirs[i - 1] if closed or i else dirs[0]
        b = dirs[i % len(dirs)] if closed or i < len(dirs) else dirs[-1]
        worst = max(worst, abs(turn(a, b)))
        na, nb = (a[1] * side, -a[0] * side), (b[1] * side, -b[0] * side)
        k = 1.0 / max(1e-6, 1.0 + na[0] * nb[0] + na[1] * nb[1])
        out.append(((na[0] + nb[0]) * k, (na[1] + nb[1]) * k))
    return out, worst


def corners_of(pts, closed, sharp):
    """The points where the path turns more than `sharp` radians, by index."""
    dirs = [_unit(_sub(b, a)) for a, b in pieces(pts, closed)]
    return [i for i in range(len(dirs)) if (closed or i) and abs(turn(dirs[i - 1], dirs[i])) > sharp]


def runs(pts, closed, sharp):
    """The path cut at those corners: [open paths]; a closed path with none is one run that ends where it began."""
    segs = pieces(pts, closed)
    n = len(segs)
    cuts = corners_of(pts, closed, sharp)
    if not closed:
        cuts = [0] + cuts
    elif not cuts:
        return [list(pts) + [pts[0]]]
    out = []
    for j, c in enumerate(cuts):
        stop = cuts[j + 1] if j + 1 < len(cuts) else (cuts[0] + n if closed else n)
        out.append([segs[i % n][0] for i in range(c, stop)] + [segs[(stop - 1) % n][1]])
    return out


def trimmed(pts, margin):
    """An open path shortened by margin at both ends; None when that leaves nothing."""
    total = sum(math.hypot(*_sub(b, a)) for a, b in pieces(pts, False))
    if total <= 2.0 * margin:
        return None
    for _ in range(2):
        left = margin
        while math.hypot(*_sub(pts[1], pts[0])) <= left:
            left -= math.hypot(*_sub(pts[1], pts[0]))
            pts = pts[1:]
        d = _unit(_sub(pts[1], pts[0]))
        pts = ([(pts[0][0] + d[0] * left, pts[0][1] + d[1] * left)] + list(pts[1:]))[::-1]
    return pts


def length(pts):
    return sum(math.hypot(*_sub(b, a)) for a, b in pieces(pts, False))
