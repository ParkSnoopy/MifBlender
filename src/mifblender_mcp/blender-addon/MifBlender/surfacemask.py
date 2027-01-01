"""Masks read off the mesh for paint_texture's mask {sources: [...]}: edges, cavities, facing, height, distance and noise.

WHY (spec, "Mask sources in the paint layer file", 2026-12-27): wear sits where the shape says so. Everything here is measured on the
mesh in CENTIMETERS at each texel's own place, so a worn edge is as wide on a large part as on a small one, a mask crosses UV
borders, and no map has to be baked for it.

AN EDGE IS A BEND WITHIN A BALL. Around each texel lies a ball of radius widthCm; every mesh edge in it counts with its angle times
its length inside the ball, the middle of the ball weighing most and its rim nothing. On a square edge that gives 90 degrees, and
nearly so on the same edge rounded off in small steps that lie well inside the ball: a test for sharp edges would find nothing
there. Outward bends count up, inward ones down, so one number serves EDGE and CAVITY.
THE RIM HAS TO WEIGH NOTHING (FOUND 2026-12-27): in a ball that weighed the same all through, the bend fell to 0 in one step at its
rim, and every deep chip ended there, in a straight line along the edge.

No op lives here; ops_image parses and refuses. Positions are a Surface's (surfacebrush.py): cm from the mesh's lower corner.
"""
from __future__ import annotations

import math

TYPES = {"EDGE": ("widthCm", "bendDeg", "corner"), "CAVITY": ("widthCm", "bendDeg", "corner"), "FACING": ("direction", "angleDeg"),
         "HEIGHT": ("heightCm", "from"), "DISTANCE": ("object", "point", "distanceCm"), "NOISE": ("sizeCm", "octaves", "seed", "stretch"),
         "STROKES": ("strokes",)}
COMMON = ("type", "mode", "amount", "invert", "levels", "soft")
MODES = ("MULTIPLY", "ADD", "SUBTRACT", "BREAK")
BREAK_SOFT = 0.08            # how much of the mask's strength the rim of a broken mask takes, unless soft says it (a design choice)
NOISE_SPREAD = 0.12          # the standard deviation of noise() with several octaves, measured 2026-12-27
PIECES_MAX = 300000          # mesh edges or triangles one source walks through; each costs about 0.2 ms


def ramp(np, v, full, none):
    """1 at `full` and beyond it, 0 at `none` and beyond that, straight between; full may be the larger or the smaller one."""
    return np.clip((v - none) / (full - none), 0.0, 1.0)


def evened(np, v):
    """Noise with every value 0-1 about as frequent as any other and none at 0 or 1. What breaks a mask must not reach 1: there the mask
    would stand out to its very end, and that end is a straight line."""
    return 1.0 / (1.0 + np.exp((0.5 - v) * (1.7 / NOISE_SPREAD)))


def combine(np, into, v, mode, soft=BREAK_SOFT):
    if mode == "ADD":
        return np.maximum(into, v)
    if mode == "BREAK":
        # there where the mask is stronger than what v leaves standing: all of it at strength 1, half the area at a half, none at
        # 0. Multiplied instead, a soft mask would end in a straight line and its blobs in a gray veil
        return np.clip((into * (1.0 + soft) - (1.0 - v)) / soft, 0.0, 1.0)
    return into * ((1.0 - v) if mode == "SUBTRACT" else v)


def pieces(np, corners, tris):
    """Per triangle the number of the connected piece it belongs to; corners are numbered by place."""
    label = np.arange(int(corners.max()) + 1 if len(corners) else 0)
    while len(tris):
        low = label[tris].min(axis=1)
        after = label.copy()
        for k in range(3):
            np.minimum.at(after, tris[:, k], low)
        after = after[after]                              # jump to the label's own label, so long chains take few rounds
        if (after == label).all():
            break
        label = after
    return label[tris[:, 0]] if len(tris) else np.zeros(0, dtype=np.int64)


def edge_bends(np, co, tris):
    """The mesh's bent edges: (starts, ends, angles in degrees, outward above 0, the normals of the two faces, the piece) and the
    piece of every triangle. Corners that share a place are one corner, so a
    mesh split along its seams or sharp edges bends there too; an open border does not bend."""
    size = float((co.max(axis=0) - co.min(axis=0)).max()) if len(co) else 0.0
    _u, weld = np.unique(np.round(co / max(1e-6 * size, 1e-9)).astype(np.int64), axis=0, return_inverse=True)
    t = weld.reshape(-1)[tris]
    piece = pieces(np, weld.reshape(-1), t)
    p = co[tris]
    nor = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    area = np.linalg.norm(nor, axis=1)
    whole = area > 1e-12 * max(size, 1e-9) ** 2
    t, p, nor, tris, own = t[whole], p[whole], nor[whole] / area[whole][:, None], tris[whole], piece[whole]
    a = np.concatenate([t[:, 0], t[:, 1], t[:, 2]])
    b = np.concatenate([t[:, 1], t[:, 2], t[:, 0]])
    va, vb = (np.concatenate([tris[:, k] for k in order]) for order in ((0, 1, 2), (1, 2, 0)))
    face = np.tile(np.arange(len(t)), 3)
    key = np.minimum(a, b).astype(np.int64) * (int(weld.max()) + 1 if len(weld) else 1) + np.maximum(a, b)
    order = np.argsort(key, kind="stable")
    key, face, va, vb = key[order], face[order], va[order], vb[order]
    _k, first, count = np.unique(key, return_index=True, return_counts=True)
    k = first[count == 2]                                        # two faces of one edge; three and more: open_angles
    f, g = face[k], face[k + 1]
    s, e = co[va[k]], co[vb[k]]
    turn = np.degrees(np.arctan2(np.linalg.norm(np.cross(nor[f], nor[g]), axis=1), (nor[f] * nor[g]).sum(axis=1)))
    # outward when the second face lies below the first one's plane
    below = ((p[g].mean(axis=1) - s) * nor[f]).sum(axis=1)
    bent = turn > 0.05
    out = [s[bent], e[bent], np.where(below[bent] < 0, turn[bent], -turn[bent]), np.stack([nor[f], nor[g]], axis=1)[bent], own[f][bent]]
    more = []
    for i, n in zip(first[count > 2], count[count > 2]):
        a, z, around = co[va[i]], co[vb[i]], face[i:i + n]
        more += [(a, z, angle, two, own[around[0]]) for angle, two in open_angles(np, a, z, p[around].mean(axis=1), nor[around])]
    if more:
        out = [np.concatenate([had, np.array(new)]) for had, new in zip(out, zip(*more))]
    return (out[0], out[1], out[2], out[3].astype(np.float32), out[4]), piece


def open_angles(np, a, z, middles, normals):
    """An edge from a to z that three or more faces share: [(bend in degrees, the normals of its two faces)], one per open angle.

    FOUND 2026-12-27 on a cabinet built of boxes that touch: four faces meet where the wall ends under the roof. Paired as they come in
    the list, the wall's top and the roof's underside made a crease of 180 degrees, and dirt lay on the smooth wall outside. So the faces are
    taken in their order around the edge; an open angle of 270 degrees is a bend of 90, one of 180 none, and faces that touch have none."""
    u = (z - a) / max(float(np.linalg.norm(z - a)), 1e-12)
    d = middles - a
    d = d - (d @ u)[:, None] * u
    d = d / np.maximum(np.linalg.norm(d, axis=1), 1e-12)[:, None]
    side = np.cross(u, d[0])
    turn = np.round(np.degrees(np.arctan2(d @ side, d @ d[0])) % 360.0, 1) % 360.0
    ahead = (normals * np.cross(u, d)).sum(axis=1) > 0           # looks the way the angle grows
    left, order = sorted(range(len(d)), key=lambda i: turn[i]), []
    alone = [i for i in left if (turn == turn[i]).sum() == 1]
    if not alone:
        return []                                                # nothing but faces that touch
    at = left.index(alone[0])
    left = left[at:] + left[:at]
    while left:                                                  # of two at one angle, first the one that fits the face before it
        same = [i for i in left if turn[i] == turn[left[0]]]
        pick = next((i for i in same if order and ahead[i] != ahead[order[-1]]), same[0])
        order.append(pick)
        left.remove(pick)
    out = []
    for i, j in zip(order, order[1:] + order[:1]):
        gap = float((turn[j] - turn[i]) % 360.0)
        if (not ahead[i] and ahead[j]) or gap < 0.5 or abs(gap - 180.0) <= 0.05:
            continue                                             # solid between them, touching, or flat
        out.append((gap - 180.0, np.stack([normals[i] if ahead[i] else normals[j], normals[j] if not ahead[j] else normals[i]])))
    return out


def bend(np, S, starts, ends, angles, normals, own, r, corner=0):
    """Per sample the bend in degrees within r of it. corner 1 or -1: only what bends a second way, of the outward or the inward bends.

    Only bends the texel's own side has: one of the edge's two faces looks its way, by 83 degrees or less. The far rim of a thin sheet and
    a shelf behind a wall lie within r too, and wear on them does not show through (FOUND 2026-12-27 on a sheet door).
    And only bends of the connected piece the texel is on: a hinge or a slat laid on a sheet has edges of its own.

    WHY corner (measured 2026-12-27 on a folded sheet door): two or three edges side by side within r add up to more degrees than the
    corner of a cube, so the sum cannot tell a corner. Each bend is laid down along its edge's direction, sum of bend * u u^T; edges
    side by side leave one direction there, a corner three. (l1 l2 + l1 l3 + l2 l3) / (l1 + l2 + l3) of that matrix is 0 along any
    straight edge; at the corner of a cube it is 22.5, from the two edges the texel's face has there.
    A raised plate bends out and back in along the same direction and cancels, at a part's edge too, so its corners are not the part's."""
    out = np.zeros((len(S.tex), 6) if corner else len(S.tex), dtype=np.float32)
    for a, b, ang, two, mine in zip(starts, ends, angles, normals, own):
        key = S.cells(a, b, r)
        if not len(key):
            continue
        i = S.runs(S.table[key], S.table[key + 1] - S.table[key])
        i = i[S.piece[S.tri[i]] == mine]
        d = b - a
        length = float(np.sqrt(d.dot(d)))
        if length < 1e-9:
            continue
        x, y, z = (np.take(S.P, i, axis=0) - a.astype(np.float32)).T
        u = (d / length).astype(np.float32)
        t = x * u[0] + y * u[1] + z * u[2]
        half2 = r * r - np.maximum(x * x + y * y + z * z - t * t, 0.0)
        hit = np.nonzero(half2 > 0)[0]
        t, half = t[hit], np.sqrt(half2[hit])
        # the weight 1 - (distance / r)^2 along the edge's part in the ball, summed: h^2 t - t^3 / 3 between its ends, 4/3 r^3 at most
        lo, hi, h2 = np.clip(-t, -half, half), np.clip(length - t, -half, half), half * half
        N = S.N[S.tri[i[hit]]]
        seen = np.clip(8.0 * np.maximum(N @ two[0], N @ two[1]), 0.0, 1.0)
        got = (seen * ang * 0.75 / r ** 3 * ((h2 * hi - hi ** 3 / 3.0) - (h2 * lo - lo ** 3 / 3.0))).astype(np.float32)
        if corner:
            out[i[hit]] += (got * corner)[:, None] * np.array([u[0] * u[0], u[1] * u[1], u[2] * u[2], u[0] * u[1], u[0] * u[2], u[1] * u[2]])
        else:
            out[i[hit]] += got
    if not corner:
        return out
    xx, yy, zz, xy, xz, yz = out.T
    whole = xx + yy + zz
    return np.where(whole > 1.0, np.maximum(xx * yy + xx * zz + yy * zz - xy * xy - xz * xz - yz * yz, 0.0) / np.maximum(whole, 1.0), 0.0)


def facing(np, S, corner_normals, direction):
    """Per sample the angle in degrees between the shaded normal (smooth where the mesh is smooth) and direction."""
    up = np.asarray(direction, dtype=np.float64)
    up = up / np.linalg.norm(up)
    c = corner_normals @ up                                      # [triangles, 3]
    e1, e2 = S.corners[:, 1] - S.corners[:, 0], S.corners[:, 2] - S.corners[:, 0]
    d11, d12, d22 = (e1 * e1).sum(axis=1), (e1 * e2).sum(axis=1), (e2 * e2).sum(axis=1)
    det = np.maximum(d11 * d22 - d12 * d12, 1e-30)
    g1, g2 = (e1 * d22[:, None] - e2 * d12[:, None]) / det[:, None], (e2 * d11[:, None] - e1 * d12[:, None]) / det[:, None]
    # c0 + w1 (c1 - c0) + w2 (c2 - c0), the weights w read off the place: one plane per triangle
    slope = g1 * (c[:, 1] - c[:, 0])[:, None] + g2 * (c[:, 2] - c[:, 0])[:, None]
    at0 = c[:, 0] - (slope * S.corners[:, 0]).sum(axis=1)
    m = slope.astype(np.float32)[S.tri]
    v = m[:, 0] * S.P[:, 0] + m[:, 1] * S.P[:, 1] + m[:, 2] * S.P[:, 2] + at0.astype(np.float32)[S.tri]
    return np.degrees(np.arccos(np.clip(v, -1.0, 1.0)))


def distance(np, S, tris, far):
    """Per sample the distance to the nearest of the triangles [n, 3, 3], exact up to `far`, infinite past it."""
    best = np.full(len(S.tex), np.inf, dtype=np.float32)
    for tri in tris:
        mid = tri.mean(axis=0)
        i = S.near(mid, float(np.linalg.norm(tri - mid, axis=1).max()) + far)
        if not len(i):
            continue
        p = S.P[i].astype(np.float64)
        d2 = np.full(len(i), np.inf)
        n = np.cross(tri[1] - tri[0], tri[2] - tri[0])
        nn = float(n @ n)
        over = np.full(len(i), nn > 1e-24)
        for k in range(3):
            a, b = tri[k], tri[(k + 1) % 3]
            e = b - a
            rel = p - a
            ee = float(e @ e)
            t = np.clip((rel @ e) / ee, 0.0, 1.0) if ee > 0 else np.zeros(len(i))
            d2 = np.minimum(d2, ((rel - t[:, None] * e) ** 2).sum(axis=1))
            over &= rel @ np.cross(n, e) >= 0                    # on the inner side of every edge: the plane is nearest
        if over.any():
            d2[over] = ((p[over] - tri[0]) @ n) ** 2 / nn
        best[i] = np.minimum(best[i], np.sqrt(d2))
    return best


def noise(np, places, size, octaves, seed, stretch=(1.0, 1.0, 1.0)):
    """Value noise 0-1 at the places [n, 3] in space, `size` cm from one blob to the next, each octave twice as fine and half as strong. It is a
    function of the place, so it runs on over a UV border. Each octave's lattice is turned another way, or straight parts, which
    mostly lie along the axes, would show its squares. stretch makes the blobs longer along the scene's axes: grain, brushed streaks, threads."""
    rng = np.random.default_rng(seed)
    out = np.zeros(len(places), dtype=np.float32)
    amp, total = 1.0, 0.0
    for _o in range(octaves):
        table, shift = rng.random(4096).astype(np.float32), rng.random(3) * 1000.0
        mix = rng.permutation(4096)
        turn = np.linalg.qr(rng.normal(size=(3, 3)))[0] / size / np.asarray(stretch)
        q = [places[:, 0] * np.float32(t[0]) + places[:, 1] * np.float32(t[1]) + places[:, 2] * np.float32(t[2]) + np.float32(d)
             for t, d in zip(turn, shift)]
        c = [np.floor(v) for v in q]
        f = [v - w for v, w in zip(q, c)]
        f = [t * t * (3.0 - 2.0 * t) for t in f]
        c = [w.astype(np.int64) for w in c]
        hx = [mix[(c[0] + i) & 4095] for i in (0, 1)]
        for i in (0, 1):
            for j in (0, 1):
                hxy = mix[(hx[i] + c[1] + j) & 4095]
                w = (f[0] if i else 1.0 - f[0]) * (f[1] if j else 1.0 - f[1])
                for k in (0, 1):
                    out += amp * w * (f[2] if k else 1.0 - f[2]) * table[mix[(hxy + c[2] + k) & 4095]]
        total += amp
        amp, size = amp * 0.5, size * 0.5
    return out / total
