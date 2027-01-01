"""The numbers behind paint_texture's surface strokes: paint placed on a mesh in centimeters, found in its texture.

WHY (spec, "Extend bl_paint_texture: strokes on the surface, in centimeters", 2026-12-27): a stroke in UV stops at an island
border and its width depends on the layout. Here a stroke lies on the surface. Every texel a UV triangle covers knows its
place on the mesh, and a mark takes the texels near it in space, whatever islands they are in.

No op lives here. ops_image.op_paint_texture parses, refuses, composites and replies; this module
  * lists the texels with their place on the mesh and sorts them into cells (Surface),
  * lays a stroke's points onto the mesh and turns it into marks (plan_stroke),
  * gives each texel near a mark its strength and its depth profile (paint_marks),
  * turns painted height into normals laid over a baked map (slopes, tilt_normals).

LENGTHS ARE CENTIMETERS in here, positions are relative to the mesh's lower corner (float32 keeps 0.0001 cm on 10 m).

CELLS ARE AN INTEGER TABLE. table[key] .. table[key + 1] is the run of samples in a cell. Asking np.searchsorted with a
Python integer on an int32 array casts the whole array for every question, 100 times slower at 4096 (measured 2026-12-27).

THE BUILT-IN TIPS ARE FORMULAS, NOT PICTURES: evaluated at each texel from the mark's own random numbers, so an edge is as
sharp as the texture allows at any size and no two marks of a stroke are alike.
"""
from __future__ import annotations

import math

SWEPT = ("SCRATCH", "BRISTLE", "DRIP")          # one mark along a path; ROUND is too, unless it has a spacing
STAMPED = ("SPONGE", "CHIP", "SPATTER", "IMAGE")
TIPS = ("ROUND",) + SWEPT + STAMPED
SPACING = {"ROUND": 0.5, "SPONGE": 0.7, "CHIP": 3.0, "SPATTER": 1.2, "IMAGE": 0.5}   # x radius, when none is given
LENGTH = {"SCRATCH": 30.0, "BRISTLE": 8.0, "DRIP": 12.0}                             # x radius, one mark of its own
MARKS_MAX = 100000
_CELL_TEXELS = 16                               # a cell is about this many texels wide
_TABLE_MAX = 1 << 24


class OffSurface(Exception):
    """A stroke's point that is not on the mesh: (point index, distance in cm, limit in cm)."""


def _dot(a, v):
    """a [n, 3] times v, written out. numpy hands a long `a @ v` to a threaded matrix library, whose rounding may depend on how
    the work was split; one seed has to give one picture on every machine."""
    x, y, z = (a.dtype.type(c) for c in v)
    return a[:, 0] * x + a[:, 1] * y + a[:, 2] * z


def moved(np, pts, mw):
    """pts [n, 3] through the 4 x 4 matrix mw, by _dot for the same reason."""
    return np.stack([_dot(pts, mw[k, :3]) + mw[k, 3] for k in range(3)], axis=1)


def _len(np, v):
    """The length of one vector: what np.linalg.norm works out, bit for bit, without its overhead."""
    return float(np.sqrt(v.dot(v)))


# ------------------------------------------------------------------------------------------------- texels on the mesh

class Surface:
    """Each texel centre a UV triangle covers, with its place on the mesh. A texel under two stacked triangles is listed
    once for each, so mirrored halves are both found.

    tex, tri, P     per sample: texel (row * w + column), triangle, position
    N, tau, slope   per triangle: normal, a texel's size on the surface, and (a, b, c) that turn the height's change per texel
                    into slopes along the normal map's red and green axes: red = a * du, green = b * du + c * dv
    """

    def __init__(self, np, obj, uv_name, w, h, tiles, cm):
        from mathutils.bvhtree import BVHTree   # noqa: PLC0415
        me = obj.data
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        loops = np.empty(nt * 3, dtype=np.int32)
        me.loop_triangles.foreach_get("loops", loops)
        vids = np.empty(nt * 3, dtype=np.int32)
        me.loop_triangles.foreach_get("vertices", vids)
        co = np.empty(len(me.vertices) * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        uvs = np.empty(len(me.loops) * 2, dtype=np.float32)
        me.uv_layers[uv_name].data.foreach_get("uv", uvs)
        mw = np.array(obj.matrix_world, dtype=np.float64)
        co = moved(np, co.reshape(-1, 3).astype(np.float64), mw) * cm
        self.np, self.w, self.h = np, w, h
        self.origin = co.min(axis=0) if len(co) else np.zeros(3)
        self.extent = float((co.max(axis=0) - self.origin).max()) if len(co) else 0.0
        co -= self.origin
        vids = vids.reshape(-1, 3)
        if np.linalg.det(mw[:3, :3]) < 0:            # a mirrored object: keep each normal pointing out
            vids, loops = vids[:, ::-1], loops.reshape(-1, 3)[:, ::-1]
        self.bvh = BVHTree.FromPolygons(co.tolist(), vids.tolist(), all_triangles=True) if nt else None
        tp = co[vids]                                                        # [n, 3, 3] cm
        self.corners, self.loops, self.vids, self.co = tp, loops.reshape(-1, 3), vids, co
        tu = uvs.reshape(-1, 2)[loops.reshape(-1, 3)].astype(np.float64)     # [n, 3, 2]
        cross = np.cross(tp[:, 1] - tp[:, 0], tp[:, 2] - tp[:, 0])
        area = np.linalg.norm(cross, axis=1)
        self.N = (cross / np.maximum(area, 1e-30)[:, None]).astype(np.float32)
        off = np.floor(tu.mean(axis=1))              # as the face masks do: every tile lands in the image's 0-1 square
        tt = (tu - off[:, None, :]) * [w, h]
        d1, d2 = tt[:, 1] - tt[:, 0], tt[:, 2] - tt[:, 0]
        det = d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]
        good = (np.abs(det) > 1e-9) & (area > 1e-14)
        if tiles is not None:
            good &= np.isin(1001 + off[:, 0].astype(int) + 10 * off[:, 1].astype(int), tiles)
        sdet = np.where(np.abs(det) > 1e-9, det, 1.0)
        self.tau = np.sqrt(area / np.abs(sdet)).astype(np.float32)
        # the surface's step per texel to the right (Tu) and up (Tv), and the normal map's axes along them: red along Tu, green
        # square to it on the side Tv is on, which is right for a mirrored island too
        e1, e2 = tp[:, 1] - tp[:, 0], tp[:, 2] - tp[:, 0]
        t_u = (e1 * d2[:, 1:2] - e2 * d1[:, 1:2]) / sdet[:, None]
        t_v = (e2 * d1[:, 0:1] - e1 * d2[:, 0:1]) / sdet[:, None]
        lu = np.maximum(np.linalg.norm(t_u, axis=1), 1e-12)
        red = t_u / lu[:, None]
        v_red = (t_v * red).sum(axis=1)
        v_green = np.maximum(np.linalg.norm(t_v - red * v_red[:, None], axis=1), 1e-12)
        self.slope = np.stack([1.0 / lu, -v_red / (lu * v_green), 1.0 / v_green], axis=1).astype(np.float32)
        self._raster(tt, tp, t_u, t_v, np.nonzero(good)[0])
        self._cells()
        self._stacked()

    def _raster(self, tt, tp, t_u, t_v, ids):
        """The samples, row by row: where a triangle's three edges cross a row of texel centres is a division each, and what lies
        between is inside without a test. The cost is the texels covered, whatever the number of triangles."""
        np, w, h = self.np, self.w, self.h
        tex, tri, pos = [], [], []
        y0 = np.maximum(np.ceil(tt[ids, :, 1].min(axis=1) - 0.5 - 1e-6), 0).astype(np.int64)
        y1 = np.minimum(np.floor(tt[ids, :, 1].max(axis=1) - 0.5 + 1e-6), h - 1).astype(np.int64)
        some = y1 >= y0
        ids, y0, n = ids[some], y0[some], (y1 - y0 + 1)[some]
        wind = np.sign((tt[ids, 1, 0] - tt[ids, 0, 0]) * (tt[ids, 2, 1] - tt[ids, 0, 1])
                       - (tt[ids, 1, 1] - tt[ids, 0, 1]) * (tt[ids, 2, 0] - tt[ids, 0, 0]))
        ends = np.cumsum(n)
        at = 0
        while at < len(ids):
            to = max(at + 1, int(np.searchsorted(ends, (ends[at - 1] if at else 0) + (1 << 20), side="right")))
            k = np.repeat(np.arange(at, to), n[at:to])
            first = np.cumsum(n[at:to]) - n[at:to]
            y = y0[k] + np.arange(len(k)) - first[k - at]
            t, turn = ids[k], wind[k]
            lo, hi = np.full(len(k), -0.5), np.full(len(k), w - 0.5)
            for e in range(3):                          # inside is on the left of each edge, counterclockwise: a * x + b >= 0
                p, q = tt[t, e], tt[t, (e + 1) % 3]
                a = -(q[:, 1] - p[:, 1]) * turn
                b = ((q[:, 0] - p[:, 0]) * (y + 0.5 - p[:, 1]) + (q[:, 1] - p[:, 1]) * p[:, 0]) * turn
                level = np.abs(a) < 1e-12
                x = -b / np.where(level, 1.0, a) - 0.5
                lo = np.where((a > 0) & ~level, np.maximum(lo, x), lo)
                hi = np.where((a < 0) & ~level, np.minimum(hi, x), hi)
                hi = np.where(level & (b < -1e-6), -1.0, hi)
            lo, hi = np.ceil(lo - 1e-6).astype(np.int64), np.floor(hi + 1e-6).astype(np.int64)
            lo, hi = np.maximum(lo, 0), np.minimum(hi, w - 1)
            m = np.maximum(hi - lo + 1, 0)
            row = np.repeat(np.arange(len(k)), m)
            x = lo[row] + np.arange(len(row)) - (np.cumsum(m) - m)[row]
            t, y = t[row], y[row]
            tex.append((y * w + x).astype(np.int32))
            tri.append(t.astype(np.int32))
            dx, dy = x + 0.5 - tt[t, 0, 0], y + 0.5 - tt[t, 0, 1]
            pos.append(np.stack([tp[t, 0, c] + dx * t_u[t, c] + dy * t_v[t, c] for c in range(3)], axis=1).astype(np.float32))
            at = to
        self.tex = np.concatenate(tex) if tex else np.zeros(0, dtype=np.int32)
        self.tri = np.concatenate(tri) if tri else np.zeros(0, dtype=np.int32)
        self.P = np.concatenate(pos) if pos else np.zeros((0, 3), dtype=np.float32)

    def _cells(self):
        np = self.np
        if not len(self.tex):
            return
        size = np.maximum(self.P.max(axis=0), 1e-6)
        c = max(float(np.median(self.tau[self.tri[::max(1, len(self.tri) // 65536)]])) * _CELL_TEXELS, 1e-6)
        while True:
            dim = (size / c).astype(np.int64) + 1
            if int(dim.prod()) <= _TABLE_MAX:
                break
            c *= 1.25
        self.cell, self.dim = c, dim
        k = np.minimum((np.maximum(self.P, 0.0) / c).astype(np.int32), (dim - 1).astype(np.int32))
        key = (k[:, 0] * int(dim[1]) + k[:, 1]) * int(dim[2]) + k[:, 2]
        order = np.argsort(key, kind="stable")
        self.table = np.concatenate([[0], np.cumsum(np.bincount(key, minlength=int(dim.prod())))])
        self.tex, self.tri, self.P = self.tex[order], self.tri[order], self.P[order]
        # how far past a mark's rim a texel's centre may lie and still be partly under it; a face stretched to a few giant
        # texels must not make every mark search the whole mesh
        tau = self.tau[self.tri[::max(1, len(self.tri) // 65536)]]
        self.tau_max = float(min(tau.max() * 1.5, 8.0 * np.median(tau)))

    def _stacked(self):
        """Which texels hold two places of the mesh (stacked or mirrored islands), and whether any texel is listed twice."""
        np = self.np
        count = np.bincount(self.tex, minlength=self.w * self.h)
        self.covered = count > 0
        twice = np.nonzero(count[self.tex] > 1)[0]
        self.repeats = bool(len(twice))
        self.stacked = np.zeros(0, dtype=np.int32)
        if not len(twice):
            return
        twice = twice[np.argsort(self.tex[twice], kind="stable")]
        t = self.tex[twice]
        head = np.concatenate([[True], t[1:] != t[:-1]])
        first = twice[np.maximum.accumulate(np.where(head, np.arange(len(t)), 0))]
        far = np.linalg.norm(self.P[twice] - self.P[first], axis=1) > 2.0 * self.tau[self.tri[twice]]
        turned = (self.N[self.tri[twice]] * self.N[self.tri[first]]).sum(axis=1) < 0.5
        self.stacked = np.unique(t[far | turned])      # a texel on an edge two triangles share is one place, not two

    # .............................................................................................. finding texels

    def runs(self, start, n):
        """The numbers start[k] .. start[k] + n[k] - 1 of every run, one after another. Every n is above 0."""
        np = self.np
        if not len(n):
            return np.zeros(0, dtype=np.int64)
        ends = np.cumsum(n)
        return np.repeat(start - (ends - n), n) + np.arange(int(ends[-1]))

    def cells(self, a, b, reach):
        """The cells within `reach` of the segment a-b that hold samples, in ascending order."""
        np, c, dim = self.np, self.cell, self.dim
        length = float(np.linalg.norm(b - a))
        pieces = max(1, int(math.ceil(length / max(6.0 * c, 2.0 * reach))))
        slack = (reach + 0.8661 * c) ** 2
        keys = []
        for i in range(pieces):
            p, q = a + (b - a) * (i / pieces), a + (b - a) * ((i + 1) / pieces)
            lo = np.maximum(np.floor((np.minimum(p, q) - reach) / c), 0).astype(np.int64)
            hi = np.minimum(np.floor((np.maximum(p, q) + reach) / c), dim - 1).astype(np.int64)
            if (hi < lo).any():
                continue
            gx, gy, gz = (np.arange(lo[k], hi[k] + 1) for k in range(3))
            cx, cy, cz = (g * c + 0.5 * c for g in (gx, gy, gz))
            d = q - p
            dd = float(d @ d)
            rx, ry, rz = cx[:, None, None] - p[0], cy[None, :, None] - p[1], cz[None, None, :] - p[2]
            t = np.clip((rx * d[0] + ry * d[1] + rz * d[2]) / dd, 0.0, 1.0) if dd > 0 else 0.0
            far = (rx - t * d[0]) ** 2 + (ry - t * d[1]) ** 2 + (rz - t * d[2]) ** 2
            key = (gx[:, None, None] * dim[1] + gy[None, :, None]) * dim[2] + gz[None, None, :]
            keys.append(key[far <= slack])
        if not keys:
            return np.zeros(0, dtype=np.int64)
        key = keys[0] if len(keys) == 1 else np.unique(np.concatenate(keys))
        return key[self.table[key + 1] > self.table[key]]

    def near(self, a, reach):
        """The samples in every cell within `reach` of the point a (a superset of the samples that are)."""
        key = self.cells(a, a, reach)
        return self.runs(self.table[key], self.table[key + 1] - self.table[key])

    def pads(self, px):
        """(texel, the covered texel it copies) for every empty texel within px of an island. The border is walked
        outward from its own texels, so the cost is the border's length, not the image's size."""
        np, w, h = self.np, self.w, self.h
        full = self.covered.copy()
        grid = full.reshape(h, w)
        edge = np.zeros((h, w), dtype=bool)
        edge[:, 1:] |= ~grid[:, :-1]
        edge[:, :-1] |= ~grid[:, 1:]
        edge[1:] |= ~grid[:-1]
        edge[:-1] |= ~grid[1:]
        front = np.nonzero((edge & grid).ravel())[0]
        src = front
        to, frm = [], []
        for _ in range(px):
            new, new_src = [], []
            for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                x, y = front % w + dx, front // w + dy
                ok = (x >= 0) & (x < w) & (y >= 0) & (y < h)
                nb = y[ok] * w + x[ok]
                free = ~full[nb]
                nb = nb[free]
                full[nb] = True
                new.append(nb)
                new_src.append(src[ok][free])
            front, src = np.concatenate(new), np.concatenate(new_src)
            if not len(front):
                break
            to.append(front)
            frm.append(src)
        none = np.zeros(0, dtype=np.int64)
        return (np.concatenate(to), np.concatenate(frm)) if to else (none, none)

    # ................................................................................................ on the mesh

    def snap(self, p, facing=None):
        """(place on the mesh, its normal, distance) nearest to p. With `facing`, a side turned away from it (the back of a
        thin wall, nearer to a chord than the front) is passed over for the side that faces it."""
        np = self.np
        loc, nor, _i, dist = self.bvh.find_nearest(p.tolist())
        if loc is None:
            return None
        loc, nor = np.array(loc), np.array(nor)
        if facing is None or float(nor @ facing) > 0.05:
            return loc, nor, float(dist)
        return self.under(p, facing)

    def under(self, p, facing):
        """The place straight above or below p, along `facing`, on a side that faces it: the nearest one of them, or None."""
        np = self.np
        best = None
        reach = self.extent * 2.0 + 1.0
        at, left = p + facing * reach * 0.5, reach
        for _ in range(32):
            hit = self.bvh.ray_cast(at.tolist(), (-facing).tolist(), left)
            if hit[0] is None:
                break
            q, n = np.array(hit[0]), np.array(hit[1])
            d = _len(np, q - p)
            if float(n @ facing) > 0.05 and (best is None or d < best[2]):
                best = (q, n, d)
            left -= _len(np, q - at) + 1e-4
            at = q - facing * 1e-4
            if left <= 0:
                break
        return best


def _unit(np, v):
    n = _len(np, v)
    return v / n if n > 1e-12 else None


def _flat(np, v, n):
    """v laid into the plane square to n, at length 1; None when v stands on it."""
    f = v - n * float(v @ n)
    size = _len(np, f)
    return f / size if size > 1e-3 * max(_len(np, v), 1e-12) else None


def _up(np, n):
    """Up along the surface; on a level surface, world Y."""
    u = _flat(np, np.array([0.0, 0.0, 1.0]), n)
    return u if u is not None else _flat(np, np.array([0.0, 1.0, 0.0]), n)


# ------------------------------------------------------------------------------------------------- strokes to marks

def lay_path(np, S, pts, nors, radius):
    """Points on the mesh along the legs pts[i] to pts[i + 1]: a list of runs [(point, normal), ...], broken where a leg leaves
    the mesh. A leg is halved where the mesh bends under it, so a flat panel costs a few looks and a corner gets as many as the
    radius needs."""
    runs, run = [], []

    def add(q):
        if not run or _len(np, q[0] - run[-1][0]) > 1e-5:
            run.append(q)

    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        length = _len(np, b - a)
        if length < 1e-9:
            continue
        side = 0.25 * radius + 0.002 * length

        def look(t):
            facing = _unit(np, nors[i] * (1.0 - t) + nors[i + 1] * t)
            p = a + (b - a) * t
            # straight down first: over a pressed rib the nearest place is on the rib's wall, off to the side
            hit = S.under(p, facing) if facing is not None and float(nors[i] @ nors[i + 1]) > -0.2 else None
            if hit is not None:
                return hit[0], hit[1]
            got = S.snap(p, facing)
            if got is None:
                return None
            loc, nor, _d = got
            off = loc - p
            # over the mesh, the nearest place lies straight below or above; beside it, sideways: the leg left the mesh
            if _len(np, off - nor * float(off @ nor)) > side:
                return None
            return loc, nor

        n = 16
        ts = [k / n for k in range(n + 1)]
        got = [look(t) for t in ts]
        got[0] = got[0] or (pts[i], nors[i])
        got[-1] = got[-1] or (pts[i + 1], nors[i + 1])

        def between(t0, q0, t1, q1, depth):
            if depth == 0 or (q0 is None and q1 is None):
                return []
            tm = 0.5 * (t0 + t1)
            if q0 is not None and q1 is not None:
                chord = _len(np, q1[0] - q0[0])
                if chord <= 0.25 * radius:
                    return []
                qm = look(tm)
                if qm is not None and float(q0[1] @ q1[1]) > 0.985 and float(q0[1] @ qm[1]) > 0.985:
                    bow = _len(np, qm[0] - 0.5 * (q0[0] + q1[0]))
                    if bow <= 0.1 * radius:
                        return []
            else:
                if (t1 - t0) * length <= 0.25 * radius:
                    return []
                qm = look(tm)
            return between(t0, q0, tm, qm, depth - 1) + [qm] + between(tm, qm, t1, q1, depth - 1)

        for k in range(n):
            for q in [got[k]] + between(ts[k], got[k], ts[k + 1], got[k + 1], 9):
                if q is None:
                    if len(run) > 1:
                        runs.append(run)
                    run = []
                else:
                    add(q)
        if got[-1] is not None:
            add(got[-1])
    if len(run) > 1:
        runs.append(run)
    return runs


def _straighten(np, run, tol):
    """The run with the points a straight piece explains taken out: (points [k, 3], normals [k, 3])."""
    P = np.array([q[0] for q in run])
    N = np.array([q[1] for q in run])
    keep, i = [0], 0
    while i < len(P) - 1:
        j, step = i + 1, 1
        while j + step < len(P):                      # as far as the chord stays within tol, in growing steps
            k = j + step
            d = P[k] - P[i]
            ll = float(d @ d)
            r = P[i + 1:k] - P[i]
            t = np.clip(_dot(r, d) / ll, 0.0, 1.0) if ll > 0 else np.zeros(len(r))
            if ll <= 0 or float(np.linalg.norm(r - t[:, None] * d, axis=1).max()) > tol or float(_dot(N[i:k + 1], N[i]).min()) < 0.996:
                if step == 1:
                    break
                step = 1
                continue
            j, step = k, step * 2
        keep.append(j)
        i = j
    return P[keep], N[keep]


def _along(np, runs, spacing, vary, rng):
    """Places every `spacing` along the runs: [(point, normal, direction)]. vary 0-1 makes each step longer or shorter by up to
    that share, the mean staying `spacing`: marks at one even distance read as a printed row."""
    out = []
    for run in runs:
        P = np.array([q[0] for q in run])
        seg = np.linalg.norm(P[1:] - P[:-1], axis=1)
        s = np.concatenate([[0.0], np.cumsum(seg)])
        stops = np.arange(0.0, float(s[-1]) + 1e-6 * max(spacing, 1.0), spacing)
        if vary > 0:
            steps = spacing * (1.0 + vary * (2.0 * rng.random(3 * len(stops) + 8) - 1.0))
            stops = np.cumsum(steps) - 0.5 * spacing
            stops = stops[(stops >= 0.0) & (stops <= s[-1])]
        for at in stops:
            k = int(np.clip(np.searchsorted(s, at, side="right") - 1, 0, len(seg) - 1))
            t = min(1.0, float((at - s[k]) / max(seg[k], 1e-12)))
            n = run[k][1] if t < 0.5 else run[k + 1][1]
            out.append((P[k] + (P[k + 1] - P[k]) * t, n, _unit(np, P[k + 1] - P[k])))
    return out


def plan_stroke(np, S, st, rng, pts):
    """A stroke as marks. pts: the points in this module's space. Returns (marks, facts)."""
    tip, r = st["tip"], st["radius"]
    limit = max(r, 0.02 * S.extent, 0.1)
    places, nors, worst = [], [], 0.0
    for i, p in enumerate(pts):
        got = S.snap(p)
        if got is None or got[2] > limit:
            raise OffSurface(i, got[2] if got else float("inf"), limit)
        places.append(got[0])
        nors.append(got[1])
        worst = max(worst, got[2])
    facts = {"snapCm": worst, "off": 0, "length": 0.0, "stamps": 0, "gaps": []}
    swept = tip in SWEPT or tip == "ROUND"
    runs = lay_path(np, S, places, nors, r) if len(places) > 1 else []
    facts["length"] = float(sum(_len(np, q[1][0] - q[0][0]) for run in runs for q in zip(run, run[1:])))
    reach, cosw = st["depth"], math.cos(math.radians(st["wrapAngle"]))
    base = {"tip": tip, "falloff": st["falloff"], "depth": reach, "cosw": cosw, "image": st.get("image")}

    def sweep(run, radius, strength):
        P, N = _straighten(np, run, 0.1 * radius)
        return dict(base, kind="path", P=P, N=N, radius=radius, strength=strength, seed=rng.random(8), lattice=st["lattice"],
                    depth=min(reach, max(0.5 * radius, 1e-6)) if st["depthAuto"] else reach)

    if swept and st["spacing"] is None and runs:
        return [sweep(run, r, st["strength"]) for run in runs], facts

    if runs:
        spacing = st["spacing"] or SPACING[tip] * r
        if facts["length"] / spacing > MARKS_MAX:
            facts["stamps"] = int(facts["length"] / spacing)
            return [], facts
        spots = _along(np, runs, spacing, st["spacingVariation"], rng)
        gap = [float(np.linalg.norm(b[0] - a[0])) for a, b in zip(spots, spots[1:])]
        facts["gaps"] = [g for g in gap if g <= 2.5 * spacing]          # a jump between two runs is no spacing
    else:
        spots = [(places[0], nors[0], None)]
    marks = []
    down = tip == "DRIP"
    for p, n, along in spots:
        # every mark draws the same count of numbers whatever is switched on, so one parameter does not reshuffle the rest
        u = rng.random(6)
        seed = rng.random(8)
        radius = r * (1.0 - st["sizeVariation"] * u[0])
        strength = st["strength"] * (1.0 - st["strengthVariation"] * u[1])
        if st["scatter"] > 0:
            ty = _up(np, n)
            q = p + (np.cross(ty, n) * math.cos(2 * math.pi * u[2]) + ty * math.sin(2 * math.pi * u[2])) \
                * st["scatter"] * math.sqrt(u[3])
            got = S.snap(q, n)
            off = None if got is None else got[0] - q
            if got is None or float(np.linalg.norm(off - got[1] * float(off @ got[1]))) > 0.25 * radius + 0.05 * st["scatter"]:
                facts["off"] += 1
                continue
            p, n = got[0], got[1]
        up = _up(np, n)
        x = _flat(np, along, n) if along is not None and st["align"] == "PATH" else None
        if x is None:
            x = -up if down else np.cross(up, n)
        turn = math.radians(st["rotation"] + st["rotationVariation"] * (2.0 * u[4] - 1.0))
        y = np.cross(n, x)
        x, y = x * math.cos(turn) + y * math.sin(turn), y * math.cos(turn) - x * math.sin(turn)
        facts["stamps"] += 1
        if tip in SWEPT:                               # a mark with a length of its own, straight along x
            length = (st["length"] or LENGTH[tip] * r) * (radius / r)
            a, b = (p, p + x * length) if down else (p - x * length * 0.5, p + x * length * 0.5)
            for run in lay_path(np, S, [a, p, b] if not down else [a, b], [n, n, n], radius):
                marks.append(dict(sweep(run, radius, strength), seed=seed))
        else:
            marks.append(dict(base, kind="stamp", C=p, n=n, x=x, y=y, radius=radius, strength=strength, seed=seed,
                              lattice=st["lattice"]))
    return marks, facts


# ------------------------------------------------------------------------------------------------------------- the tips

def _smooth(t):
    return t * t * (3.0 - 2.0 * t)


def _noise1(np, L, x, row):
    """Value noise 0-1 along x, from one row of the lattice."""
    i = np.floor(x)
    f = _smooth(x - i)
    i = i.astype(np.int64)
    r = L[int(row * 1e6) % L.shape[0]]
    n = len(r)
    return r[i % n] * (1.0 - f) + r[(i + 1) % n] * f


def _noise2(np, L, x, y):
    i, j = np.floor(x), np.floor(y)
    f, g = _smooth(x - i), _smooth(y - j)
    i, j = i.astype(np.int64), j.astype(np.int64)
    h, w = L.shape
    i0, i1, j0, j1 = i % w, (i + 1) % w, (j % h), ((j + 1) % h)
    return ((L[j0, i0] * (1 - f) + L[j0, i1] * f) * (1 - g) + (L[j1, i0] * (1 - f) + L[j1, i1] * f) * g)


def _band(np, d, half, px):
    """How much of a texel px wide, centred at d, a band of half-width `half` about 0 covers: exact for a straight edge, so a
    line thinner than a texel is faint and not lost."""
    return np.clip(np.minimum(d + 0.5 * px, half) - np.maximum(d - 0.5 * px, -half), 0.0, None) / px


def _falloff(np, kind, d, px):
    """The round tip at d (0 the middle, 1 the rim)."""
    if kind == "CONSTANT":
        return _band(np, d, 1.0, px)
    # a tip smaller than its texel is spread over the texel and as much fainter
    wide = np.maximum(1.0, 0.75 * px)
    e = np.clip(d / wide, 0.0, 1.0)
    return ((1.0 - e) if kind == "LINEAR" else (1.0 - e * e) ** 2) / wide


def _tip_path(np, m, s, d, over, length, px):
    """(strength, depth profile) of a swept tip. All in radii: s along, d across (signed), over past an end, px the texel."""
    L, u, tip = m["lattice"], m["seed"], m["tip"]
    if tip == "ROUND":
        f = _falloff(np, m["falloff"], np.hypot(d, over), px)
        return f, f
    o = [float(v) * 1000.0 for v in u]
    if tip == "SCRATCH":
        ends = min(0.35 * length, 16.0)
        taper = np.clip(np.minimum(s, length - s) / max(ends, 1e-6), 0.0, 1.0)
        press = _noise1(np, L, s / 11.0 + o[0], u[1])
        half = 0.72 * (0.35 + 0.65 * press) * (0.7 + 0.3 * _noise1(np, L, s / 2.3 + o[2], u[3])) * (0.2 + 0.8 * np.sqrt(taper))
        e = d - 0.28 * (2.0 * _noise1(np, L, s / 40.0 + o[4], u[5]) - 1.0)
        skip = np.clip((_noise1(np, L, s / 9.0 + o[6], u[7]) - 0.08) / 0.34, 0.0, 1.0)
        c = _band(np, e, half, px) * (over <= 0.5 * px) * (0.25 + 0.75 * skip) * (0.65 + 0.35 * press)
        return c, c * (1.0 - 0.7 * np.clip(np.abs(e) / np.maximum(half, 0.5 * px), 0.0, 1.0) ** 2)
    if tip == "BRISTLE":
        fibre = 0.6 * _noise2(np, L, s / 16.0 + o[0], d * 9.0 + o[1]) + 0.4 * _noise2(np, L, s / 6.0 + o[2], d * 21.0 + o[3])
        late = _noise1(np, L, d * 14.0 + o[4], u[5]) * min(1.5, 0.3 * length)
        dry = 0.22 + 0.24 * np.clip(s / max(length, 1e-6), 0.0, 1.0)
        rim = np.abs(d) + 0.14 * _noise1(np, L, s / 4.0 + np.sign(d) * 31.0 + o[6], u[7])
        c = np.clip((fibre - dry) / 0.2, 0.0, 1.0) * np.clip((1.0 - rim) / 0.12, 0.0, 1.0)
        c = c * np.clip((np.minimum(s, length - s) - late) / 0.3 + 0.5, 0.0, 1.0) * (over <= 0.0)
        return c, c * (0.4 + 0.6 * fibre)
    # DRIP: a head, a thinner run, a bead at the end
    head = np.exp(-np.clip(s, 0.0, None) / 1.6)
    bead = np.exp(-((s - (length - 0.62)) / 0.75) ** 2)
    half = 0.34 + 0.08 * _noise1(np, L, s / 3.0 + o[0], u[1]) + 0.55 * head + 0.26 * bead
    e = d - 0.18 * (2.0 * _noise1(np, L, s / 9.0 + o[2], u[3]) - 1.0) * (1.0 - head)
    q = np.hypot(e, over)
    c = _band(np, q, half, px)
    return c, c * (1.0 - 0.6 * np.clip(q / half, 0.0, 1.0) ** 2)


def _tip_stamp(np, m, x, y, px):
    """(strength, depth profile) of a stamped tip at x, y (radii, in the mark's own axes)."""
    L, u, tip = m["lattice"], m["seed"], m["tip"]
    rho = np.hypot(x, y)
    if tip == "ROUND":
        f = _falloff(np, m["falloff"], rho, px)
        return f, f
    o = [float(v) * 1000.0 for v in u]
    if tip == "CHIP":
        # flaked paint breaks along short straight cracks: a few half planes, each edge ragged at two finer scales
        k = 5 + int(u[0] * 4)
        ang = 2.0 * math.pi * (np.arange(k) + 0.8 * np.array([L[(int(o[1]) + i) % L.shape[0], 3] for i in range(k)])) / k
        far = 0.3 + 0.55 * np.array([L[(int(o[2]) + 7 * i) % L.shape[0], 11] for i in range(k)])
        thin = 1.0 + 1.1 * float(u[7]) ** 2                       # some are long and narrow
        out = np.max(np.cos(ang)[:, None] * x + np.sin(ang)[:, None] * (y * thin) - far[:, None], axis=0)
        out = np.maximum(out, rho - 0.84)
        out = out + 0.22 * (_noise2(np, L, x * 3.1 + o[3], y * 3.1 + o[4]) - 0.5) \
            + 0.10 * (_noise2(np, L, x * 9.7 + o[5], y * 9.7 + o[6]) - 0.5)
        c = np.clip(0.5 - out / px, 0.0, 1.0) * (rho <= 1.0)
        return c, c
    if tip == "SPONGE":
        # each scale turned against the last and pushed about by a broad one, so the noise's square lattice does not show
        bx, by = (_noise2(np, L, x * 2.7 + o[k], y * 2.7 + o[k + 1]) - 0.5 for k in (5, 6))
        p, q = 0.80 * x - 0.60 * y + 0.35 * bx, 0.60 * x + 0.80 * y + 0.35 * by
        v = 0.5 * _noise2(np, L, x * 4.3 + o[0] + 1.2 * by, y * 4.3 + o[1] + 1.2 * bx) \
            + 0.32 * _noise2(np, L, p * 9.1 + o[2], q * 9.1 + o[3]) \
            + 0.18 * _noise2(np, L, (p - q) * 14.7 + o[4], (p + q) * 14.7 + o[7])
        rag = rho + 0.35 * (_noise2(np, L, x * 2.1 + o[4], y * 2.1 + o[5]) - 0.5)
        c = np.clip((v - (0.40 + 0.40 * np.clip(rag, 0.0, 1.0) ** 3)) / 0.10, 0.0, 1.0) * np.clip((1.0 - rho) / 0.15, 0.0, 1.0)
        return c, c * v
    if tip == "SPATTER":
        # one drop to a square of a turned grid, wholly inside its square, at three sizes: a texel asks one drop per size
        c = np.zeros_like(x)
        for g, (size, share) in enumerate(((0.62, 0.45), (0.27, 0.5), (0.11, 0.45))):
            a = 2.0 * math.pi * float(u[g]) + g
            gx = (x * math.cos(a) + y * math.sin(a)) / size + o[3]
            gy = (y * math.cos(a) - x * math.sin(a)) / size + o[4]
            i, j = np.floor(gx), np.floor(gy)
            ii, jj = i.astype(np.int64), j.astype(np.int64)
            h, w = L.shape

            def pick(p, q):
                return L[(jj * p + ii * 3 + q) % h, (ii * p + jj * 5 + q * 7) % w]
            big = 0.10 + 0.32 * pick(7, 1 + g) ** 2
            cx, cy = 0.5 + (0.5 - big) * (2 * pick(11, 5 + g) - 1), 0.5 + (0.5 - big) * (2 * pick(13, 9 + g) - 1)
            # the drop's own distance from the middle decides, so a drop is there whole or not at all
            mx, my = i + cx - o[3], j + cy - o[4]
            there = (pick(17, 13 + g) < share) & (np.hypot(mx, my) * size + big * size < 1.0)
            c = np.maximum(c, np.where(there, _band(np, np.hypot(gx - i - cx, gy - j - cy) * size, big * size, px), 0.0))
        return c, c
    # IMAGE: the tip's picture over the square of side 2, read from the reduction that fits the texel
    lv = m["image"]
    n0 = max(lv[0].shape)
    step = float(np.median(px)) * n0 / 2.0
    a = lv[min(len(lv) - 1, max(0, int(round(math.log2(max(step, 1.0))))))]
    h, w = a.shape
    inside = (np.abs(x) <= 1.0) & (np.abs(y) <= 1.0)
    fx, fy = np.clip((x + 1.0) * 0.5 * w - 0.5, 0, w - 1), np.clip((y + 1.0) * 0.5 * h - 0.5, 0, h - 1)
    i, j = np.minimum(fx.astype(np.int64), max(w - 2, 0)), np.minimum(fy.astype(np.int64), max(h - 2, 0))
    i1, j1 = np.minimum(i + 1, w - 1), np.minimum(j + 1, h - 1)
    tx, ty = fx - i, fy - j
    c = ((a[j, i] * (1 - tx) + a[j, i1] * tx) * (1 - ty) + (a[j1, i] * (1 - tx) + a[j1, i1] * tx) * ty) * inside
    return c, c


def tip_levels(np, rgba):
    """A tip picture as strength (luminance x alpha), halved again and again, for tips drawn smaller than their picture."""
    a = ((0.2126 * rgba[..., 0] + 0.7152 * rgba[..., 1] + 0.0722 * rgba[..., 2]) * rgba[..., 3]).astype(np.float32)
    out = [np.clip(a, 0.0, 1.0)]
    while min(out[-1].shape) >= 4:
        b = out[-1]
        b = b[:b.shape[0] // 2 * 2, :b.shape[1] // 2 * 2]
        out.append(0.25 * (b[0::2, 0::2] + b[1::2, 0::2] + b[0::2, 1::2] + b[1::2, 1::2]))
    return out


# ------------------------------------------------------------------------------------------------------ marks to texels

def _raise_to(np, S, field, tex, v):
    """field[tex] = the larger of the two. A texel listed twice (stacked islands) gets its largest value: written last."""
    if S.repeats:
        o = np.argsort(v, kind="stable")
        tex, v = tex[o], v[o]
    field[tex] = np.maximum(field[tex], v)


def _path_texels(np, S, m):
    """(samples, s, d, over, length) of the texels a path mark can reach, each taken by the piece of the path nearest to it."""
    P, N, r = m["P"], m["N"], m["radius"]
    pieces = len(P) - 1
    last = pieces - 1
    keys = [S.cells(P[k], P[k + 1], r * 1.05 + S.tau_max) for k in range(pieces)]
    # the pieces' cells overlap: their samples are fetched once, and a piece picks its own out of that short list
    key = np.unique(np.concatenate(keys)) if last else keys[0]
    if not len(key):
        return None
    start = S.table[key]
    n = S.table[key + 1] - start
    at = np.cumsum(n) - n
    every = S.runs(start, n)
    X, Y, Z = np.take(S.P, every, axis=0).T.copy()
    f32 = np.float32
    if last:
        best, owner = np.full(len(every), np.inf, dtype=f32), np.zeros(len(every), dtype=np.int32)
    got, s0 = [], 0.0
    far = f32((r + S.tau_max) ** 2)
    for k in range(pieces):
        a, b = P[k], P[k + 1]
        d = b - a
        length = _len(np, d)
        t = d / length
        nor = _unit(np, N[k] + N[k + 1])
        nor = N[k] if nor is None else nor
        if len(keys[k]):
            # the distance first: it drops most of them before the triangles are looked up
            (ax, ay, az), (tx, ty, tz), (nx, ny, nz) = a.astype(f32), t.astype(f32), nor.astype(f32)
            if last:
                c = np.searchsorted(key, keys[k])
                j = S.runs(at[c], n[c])
                x, y, z = X[j] - ax, Y[j] - ay, Z[j] - az
            else:
                j = None
                x, y, z = X - ax, Y - ay, Z - az
            raw = x * tx + y * ty + z * tz
            near = np.clip(raw, f32(0.0), f32(length))
            x, y, z = x - near * tx, y - near * ty, z - near * tz
            far2 = x * x + y * y + z * z
            ok = np.nonzero(far2 <= far)[0]
            j = ok if j is None else j[ok]
            raw, near, x, y, z, dist = raw[ok], near[ok], x[ok], y[ok], z[ok], np.sqrt(far2[ok])
            tri = S.tri[every[j]]
            tau = S.tau[tri]
            ok = np.nonzero((dist <= r + tau) & (np.abs(x * nx + y * ny + z * nz) <= m["depth"] + tau)
                            & (_dot(S.N[tri], nor.astype(f32)) >= m["cosw"]))[0]
            j, raw, near, x, y, z, dist = j[ok], raw[ok], near[ok], x[ok], y[ok], z[ok], dist[ok]
            over = np.zeros_like(raw)
            if k == 0:
                over = np.maximum(over, -raw)
            if k == last:
                over = np.maximum(over, raw - f32(length))
            sx, sy, sz = np.cross(nor, t).astype(f32)
            across = np.sqrt(np.maximum(dist * dist - over * over, f32(0.0)))
            across = np.where(x * sx + y * sy + z * sz < 0, -across, across)
            if last:
                won = np.nonzero(dist < best[j])[0]
                best[j[won]] = dist[won]
                owner[j[won]] = k
            got.append((k, j, f32(s0) + near, across, over))
        s0 += length
    if last:
        out = []
        for k, *cols in got:
            mine = np.nonzero(owner[cols[0]] == k)[0]
            out.append([c[mine] for c in cols])
        j, s, d, over = (np.concatenate(c) for c in zip(*out))
    else:
        j, s, d, over = got[0][1:]
    return every[j], s, d, over, s0


def _mark_texels(np, S, m):
    """One mark worked out, nothing written: (texels, strength, depth profile, a texel's size there), or None when it reaches no
    texel. texels is None when it reaches some and colors none."""
    r = m["radius"]
    if m["kind"] == "path":
        got = _path_texels(np, S, m)
        if got is None or not len(got[0]):
            return None
        i, s, d, over, length = got
        tau = S.tau[S.tri[i]]
        c, p = _tip_path(np, m, s / r, d / r, over / r, length / r, tau / r)
    else:
        reach = r * (1.4143 if m["tip"] == "IMAGE" else 1.0)
        i = S.near(m["C"], reach + S.tau_max)
        if len(i):
            tri = S.tri[i]
            n = m["n"]
            rel = S.P[i] - m["C"].astype(np.float32)
            far2 = rel[:, 0] ** 2 + rel[:, 1] ** 2 + rel[:, 2] ** 2
            ok = (_dot(S.N[tri], n) >= m["cosw"]) & (np.abs(_dot(rel, n)) <= m["depth"] + S.tau[tri]) & (far2 <= (reach + S.tau[tri]) ** 2)
            i, rel, far2 = i[ok], rel[ok], far2[ok]
        if not len(i):
            return None
        x, y = _dot(rel, m["x"]), _dot(rel, m["y"])
        # around a bend the mark keeps its size: the distance is the one in space, the direction the one along the surface
        grow = np.sqrt(far2 / np.maximum(x * x + y * y, 1e-12))
        tau = S.tau[S.tri[i]]
        c, p = _tip_stamp(np, m, x * grow / r, y * grow / r, tau / r)
    t = float(np.median(tau))
    hit = np.nonzero(c > 1e-4)[0]
    if not len(hit):
        return None, None, None, t
    return S.tex[i[hit]], (c[hit] * m["strength"]).astype(np.float32), (p[hit] * m["strength"]).astype(np.float32), t


def paint_marks(np, S, marks, mask, profile):
    """Every mark painted into the flat fields mask and profile, the strongest mark winning. Returns (touched texel lists,
    marks that reached no texel, texel sizes in cm at the marks, radii below a texel).

    WHAT A MARK COSTS IS ITS TEXELS: 500 marks of 3 cm radius at 4096 on a 1 m ball take 6 to 8 s as stamps (3,000 texels each) and
    15 to 23 s swept (19,000 to 62,000 each, up to 90 cm long). Six threads side by side doubled the processor time and won
    nothing on a busy machine, so there are none (2026-12-27)."""
    touched, empty, taus, thin = [], 0, [], 0
    for m in marks:
        got = _mark_texels(np, S, m)
        if got is None:
            empty += 1
            continue
        tex, c, p, t = got
        taus.append(t)
        thin += 2.0 * m["radius"] < 1.5 * t
        if tex is None:
            empty += 1
            continue
        _raise_to(np, S, mask, tex, c)
        _raise_to(np, S, profile, tex, p)
        touched.append(tex)
    return touched, empty, taus, thin


# --------------------------------------------------------------------------------------------------- height to normals

def slopes(np, S, delta, touched):
    """(texels, slope along red, slope along green) of the painted height `delta` (flat, cm): central differences between
    neighbours on the same piece of surface, in the tangent axes of each texel's own triangle."""
    w, h = S.w, S.h
    flag = np.zeros(w * h, dtype=bool)
    flag[touched] = True
    g = flag.reshape(h, w)
    f = g.copy()
    f[:, 1:] |= g[:, :-1]
    f[:, :-1] |= g[:, 1:]
    f[1:] |= g[:-1]
    f[:-1] |= g[1:]
    i = np.nonzero(f.ravel() & S.covered)[0]
    where = np.full(w * h, -1, dtype=np.int32)
    where[S.tex] = np.arange(len(S.tex), dtype=np.int32)
    me = where[i]
    tri = S.tri[me]
    here = delta[i]
    x, y = i % w, i // w

    def side(ok, step):
        """The height change to a neighbour, 0 where the neighbour is another piece of surface."""
        out = np.zeros(len(i), dtype=np.float32)
        k = np.nonzero(ok)[0]
        nb = i[k] + step
        s = where[nb]
        on = s >= 0
        k, nb, s = k[on], nb[on], s[on]
        same = np.linalg.norm(S.P[s] - S.P[me[k]], axis=1) < 4.0 * S.tau[tri[k]]
        out[k[same]] = delta[nb[same]] - here[k[same]]
        seen = np.zeros(len(i), dtype=np.float32)
        seen[k[same]] = 1.0
        return out, seen
    r, rs = side(x < w - 1, 1)
    l, ls = side(x > 0, -1)
    t, ts = side(y < h - 1, w)
    b, bs = side(y > 0, -w)
    du = (r - l) / np.maximum(rs + ls, 1.0)
    dv = (t - b) / np.maximum(ts + bs, 1.0)
    a = S.slope[tri]
    return i, a[:, 0] * du, a[:, 1] * du + a[:, 2] * dv


def tilt_normals(np, rgb, red, green, directx):
    """Normal map values (0-1, [n, 3]) with slopes added: the baked slope and the painted one add up, so a second call on the
    same map carries on from the first."""
    n = rgb.astype(np.float64) * 2.0 - 1.0
    if directx:
        n[:, 1] *= -1.0
    ok = n[:, 2] > 0.02                               # a texel no bake wrote, or one that points into the surface: left alone
    z = np.where(ok, n[:, 2], 1.0)
    v = np.stack([n[:, 0] / z - red, n[:, 1] / z - green, np.ones(len(n))], axis=1)
    v /= np.linalg.norm(v, axis=1)[:, None]
    if directx:
        v[:, 1] *= -1.0
    return np.where(ok[:, None], v * 0.5 + 0.5, rgb).astype(np.float32)
