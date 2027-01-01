# Copyright 2026 Mifsopo. All Rights Reserved.
"""texels(...) in run_python: a mesh's texture as numpy arrays with each texel's place on the surface, and the finished maps back.

WHY (2026-12-27): seven of seven measured builds of a textured prop in plain Python wrote the same machine by hand, 4,000 to 6,000
characters each time: walk the UV triangles to know where every texel lies on the mesh, value noise in space, a smooth step, wear
along the outward edges, height turned into a normal map, islands padded, three images packed and wired. What differs from prop to
prop is the paint in between, and that stays the script's:

    t = texels(['Chair', 'Cushion'], size=2048)
    worn = t.step(.35, .7, t.edge(.004) * .7 + t.noise(.01) * .5)
    t.finish('Chair', color=t.mix((.25, .1, .04), (.6, .4, .2), worn), rough=.4 + .3 * worn, height=-.0002 * worn)

Every value is one row per sample. A sample is a texel's centre under a UV triangle, so a texel that two stacked faces share is
there twice and the last one painted wins; finish() counts them. A texel on the edge between two faces is there twice too. Lengths are in scene units, as in the rest of a script.
The numbers come from surfacebrush.Surface and surfacemask, which paint_texture uses; those work in centimeters.
"""
import math
import os

import bpy

from .ops_common import MifOpError

_CM = 100.0
SIZE_MAX = 8192
_KNOCK_OF, _KNOCK_NEAR, _KNOCK_FAR, _KNOCK_BIG = 14, 0.3, 0.8, 1.3          # one knock per so many flakes; its reach in largest flakes, light to hard


def _np():
    import numpy as np   # noqa: PLC0415 - Blender ships numpy
    return np


def _objects(given):
    rows = [given] if isinstance(given, (str, bpy.types.Object)) else list(given or ())
    out = []
    for o in rows:
        ob = bpy.data.objects.get(o) if isinstance(o, str) else o
        if not isinstance(ob, bpy.types.Object) or ob.type != "MESH":
            raise MifOpError("texels: %r is not a mesh object in this file." % (o,))
        if not ob.data.polygons:
            raise MifOpError("texels: '%s' has no faces." % ob.name)
        if ob not in out:
            out.append(ob)
    if not out:
        raise MifOpError("texels: give a mesh object, its name, or a list of them that share one texture.")
    return out


def _loose_parts(np, verts, edges):
    """Per vertex the number of the connected piece it is in, 0 up, in the order the pieces first come."""
    lab = np.arange(verts)
    if len(edges):
        a, b = edges[:, 0], edges[:, 1]
        while True:
            low = np.minimum(lab[a], lab[b])
            new = lab.copy()
            np.minimum.at(new, lab[a], low)
            np.minimum.at(new, lab[b], low)
            while True:                                    # follow each label to its end
                far = new[new]
                if (far == new).all():
                    break
                new = far
            new = new[lab]
            if (new == lab).all():
                break
            lab = new
    return np.unique(lab, return_inverse=True)[1].reshape(-1)


class Texels:
    """See the module's text. n samples; xy, uv, pos, local, normal, face, slot, part, obj are arrays of them."""

    def __init__(self, objects, size=2048, uv=None):
        from . import surfacebrush as SB   # noqa: PLC0415
        np = self._np = _np()
        dims = (size, size) if isinstance(size, (int, float)) else tuple(size)
        if len(dims) != 2 or not all(isinstance(d, (int, float)) and not isinstance(d, bool) and 1 <= d <= SIZE_MAX for d in dims):
            raise MifOpError("texels: size is a number of pixels or (width, height), each 1 to %d; got %r." % (SIZE_MAX, size))
        self.w, self.h = int(dims[0]), int(dims[1])
        self.size = self.w
        self.objects = _objects(objects)
        if bpy.context.mode == "EDIT_MESH":
            for ob in self.objects:
                if ob.mode == "EDIT":
                    ob.update_from_editmode()
        bpy.context.view_layer.update()
        self._S, self._uv, starts, piece = [], [], [0], 0
        cols = {k: [] for k in ("pos", "local", "normal", "face", "slot", "part", "obj", "uv", "tex")}
        self._w12 = []
        for k, ob in enumerate(self.objects):
            me = ob.data
            layer = me.uv_layers.get(uv) if uv else me.uv_layers.active
            if layer is None:
                raise MifOpError("texels: '%s' has %s. It has: %s. Unwrap it first, for example mif('uv_unwrap', object=%r)." % (
                    ob.name, "no UV map %r" % uv if uv else "no UV map", ", ".join(u.name for u in me.uv_layers) or "none", ob.name))
            S = SB.Surface(np, ob, layer.name, self.w, self.h, None, _CM)
            if not len(S.tex):
                raise MifOpError("texels: no texel of a %d x %d texture lies under a face of '%s': its UV map '%s' has no area." % (
                    self.w, self.h, ob.name, layer.name))
            S.bends, S.bent = None, {}
            self._S.append(S)
            self._uv.append(layer.name)
            starts.append(starts[-1] + len(S.tex))
            self._w12.append(self._weights(S))
            pos = ((S.P + S.origin.astype(np.float32)) / _CM).astype(np.float32)
            inv = np.array(ob.matrix_world.inverted_safe(), dtype=np.float32)
            poly = np.empty(len(me.loop_triangles), dtype=np.int32)
            me.loop_triangles.foreach_get("polygon_index", poly)
            slot = np.empty(len(me.polygons), dtype=np.int32)
            me.polygons.foreach_get("material_index", slot)
            edges = np.empty(len(me.edges) * 2, dtype=np.int32)
            me.edges.foreach_get("vertices", edges)
            part = _loose_parts(np, len(me.vertices), edges.reshape(-1, 2))
            cols["pos"].append(pos)
            cols["local"].append(pos @ inv[:3, :3].T + inv[:3, 3])
            cols["face"].append(poly[S.tri])
            cols["slot"].append(slot[poly[S.tri]])
            cols["part"].append(part[S.vids[S.tri, 0]] + piece)
            piece += int(part.max()) + 1
            cols["obj"].append(np.full(len(S.tex), k, dtype=np.int32))
            cols["uv"].append(np.stack([(S.tex % self.w + .5) / self.w, (S.tex // self.w + .5) / self.h], axis=1).astype(np.float32))
            cols["tex"].append(S.tex)
            from .ops_image import _paint_corner_normals   # noqa: PLC0415
            n = self._mix_corners(k, _paint_corner_normals(np, S, ob).astype(np.float32))
            cols["normal"].append(n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9))
        for k, v in cols.items():
            setattr(self, "_tex" if k == "tex" else k, np.concatenate(v))
        self._starts, self.n = starts, starts[-1]
        self.xy = np.stack([self._tex % self.w, self._tex // self.w], axis=1)

    def __repr__(self):
        return "<texels of %s: %d samples of %d x %d, %d parts>" % (
            ", ".join(o.name for o in self.objects), self.n, self.w, self.h, int(self.part.max()) + 1)

    # ------------------------------------------------------------------------------------------------ reading the mesh

    def _weights(self, S):
        """Per sample the weight of its triangle's second and third corner."""
        np = self._np
        c = S.corners
        e1, e2 = c[:, 1] - c[:, 0], c[:, 2] - c[:, 0]
        d11, d12, d22 = (e1 * e1).sum(1), (e1 * e2).sum(1), (e2 * e2).sum(1)
        det = np.maximum(d11 * d22 - d12 * d12, 1e-30)[:, None]
        out = []
        for g in ((e1 * d22[:, None] - e2 * d12[:, None]) / det, (e2 * d11[:, None] - e1 * d12[:, None]) / det):
            at0 = -(g * c[:, 0]).sum(1)
            m = g.astype(np.float32)[S.tri]
            out.append((m * S.P).sum(1) + at0.astype(np.float32)[S.tri])
        return out

    def _mix_corners(self, k, corner):
        """Values per triangle corner [triangles, 3, ...] at every sample of object k."""
        S, (a, b) = self._S[k], self._w12[k]
        c = corner[S.tri]
        if c.ndim == 3:
            a, b = a[:, None], b[:, None]
        return c[:, 0] + a * (c[:, 1] - c[:, 0]) + b * (c[:, 2] - c[:, 0])

    def attr(self, name):
        """A mesh attribute, a UV map or a color attribute the script wrote, at every sample; mixed between the corners unless it
        lives on faces or holds whole numbers."""
        np, out = self._np, []
        for k, ob in enumerate(self.objects):
            me, S = ob.data, self._S[k]
            a = me.attributes.get(name)
            if a is None:
                raise MifOpError("texels.attr: '%s' has no attribute %r. It has: %s." % (
                    ob.name, name, ", ".join(x.name for x in me.attributes if not x.name.startswith("."))))
            field, wide, whole = {"FLOAT": ("value", 1, False), "INT": ("value", 1, True), "INT8": ("value", 1, True),
                                  "BOOLEAN": ("value", 1, True), "FLOAT_VECTOR": ("vector", 3, False),
                                  "FLOAT2": ("vector", 2, False), "FLOAT_COLOR": ("color", 4, False),
                                  "BYTE_COLOR": ("color", 4, False)}.get(a.data_type, (None, 0, False))
            if field is None or a.domain not in ("POINT", "CORNER", "FACE"):
                raise MifOpError("texels.attr: %r on '%s' is %s on %s, which is not read." % (name, ob.name, a.data_type, a.domain))
            v = np.empty(len(a.data) * wide, dtype=bool if a.data_type == "BOOLEAN" else np.int32 if whole else np.float32)
            a.data.foreach_get(field, v)
            v = v.reshape(-1, wide) if wide > 1 else v
            if a.domain == "FACE":
                out.append(v[self.face[self._starts[k]:self._starts[k + 1]]])
                continue
            c = v[S.vids if a.domain == "POINT" else S.loops]
            out.append(c[S.tri, 0] if whole else self._mix_corners(k, c))
        return np.concatenate(out)

    def edge(self, width, angle=0):
        """0 to 1: how sharply the surface bends outward within `width`, 1 beside a square edge. Where paint wears off. A thin round
        post bends too, over its whole side: angle leaves out mesh edges that bend less (35 for a post of 12 sides)."""
        return self._bent(width, 1.0, angle)

    def cavity(self, width, angle=0):
        """0 to 1: how sharply the surface bends inward within `width`. Where dirt stays. Only bends of one mesh, not two that touch."""
        return self._bent(width, -1.0, angle)

    def _bent(self, width, sign, angle):
        from . import surfacemask as SM   # noqa: PLC0415
        np, out = self._np, []
        if not isinstance(width, (int, float)) or not width > 0:
            raise MifOpError("texels.edge and cavity take a width above 0 in scene units, got %r." % (width,))
        for S, ob in zip(self._S, self.objects):
            if S.bends is None:
                S.bends, S.piece = SM.edge_bends(np, S.co, S.vids)
            if len(S.bends[0]) > SM.PIECES_MAX:
                raise MifOpError("texels: '%s' has %d bent edges and %d is the most edge and cavity walk through." % (
                    ob.name, len(S.bends[0]), SM.PIECES_MAX))
            key = (width, float(angle))
            if key not in S.bent:
                keep = np.abs(S.bends[2]) >= angle
                S.bent[key] = SM.bend(np, S, *(v[keep] for v in S.bends), width * _CM)
            # beside a straight edge of 90 degrees the bend within the radius is 90 degrees at the edge and 0 at the radius
            out.append(np.clip(sign * S.bent[key] / 90.0, 0.0, 1.0))
        return np.concatenate(out).astype(np.float32)

    # ------------------------------------------------------------------------------------------------ patterns

    def _by_part(self, v, name):
        """(values, surface each sample stands for, part numbers there are) with v checked as one number per sample."""
        np = self._np
        v = np.asarray(v, dtype=np.float64)
        if v.shape != (self.n,) or not np.isfinite(v).all():
            raise MifOpError("texels.%s takes one number per sample, %d of them; got the shape %s%s." % (
                name, self.n, v.shape, "" if v.shape != (self.n,) else " with values that are not numbers"))
        return v, np.concatenate([S.tau[S.tri].astype(np.float64) ** 2 for S in self._S]), np.unique(self.part)

    def shares(self, mask, most=3):
        """How much of each connected part's surface a mask covers, in percent: {all, parts, least, most}, the parts with the least
        and the most as {part, object, at, size, pct}. One edge width that suits the large parts passes over the small ones: print
        this before finish."""
        np = self._np
        v, area, parts = self._by_part(mask, "shares")
        v = np.clip(v, 0.0, 1.0)
        n = int(parts.max()) + 1
        whole = np.bincount(self.part, area, n)
        pct = 100.0 * np.bincount(self.part, area * v, n) / np.maximum(whole, 1e-30)
        # a screw of a thousandth of the surface says nothing about evenness
        seen = sorted((int(i) for i in parts if whole[i] >= 1e-3 * whole.sum()), key=lambda i: pct[i])

        def row(i):
            on = self.part == i
            p = self.pos[on]
            lo, hi = p.min(axis=0), p.max(axis=0)
            return {"part": i, "object": self.objects[int(self.obj[on][0])].name, "pct": round(float(pct[i]), 1),
                    "at": [round(float(x), 3) for x in (lo + hi) / 2], "size": [round(float(x), 3) for x in hi - lo]}
        k = min(max(int(most), 1), 50)
        return {"all": round(100.0 * float((area * v).sum() / max(area.sum(), 1e-30)), 1), "parts": len(seen),
                "least": [row(i) for i in seen[:k]], "most": [row(i) for i in reversed(seen[max(k, len(seen) - k):])]}

    def even(self, wear, share=.1, soft=.15):
        """0 to 1, covering `share` of EVERY connected part where `wear` is highest there: t.edge(...) times a noise, say, so a small
        arm wears like a big body. soft widens the border. Where wear is 0 nothing is laid, so a part with wear on less than
        `share` of it gets that much: widen the edge, or add a little noise everywhere."""
        np = self._np
        v, area, parts = self._by_part(wear, "even")
        if not isinstance(share, (int, float)) or not 0 < share < 1 or not isinstance(soft, (int, float)) or not 0 <= soft <= 1:
            raise MifOpError("texels.even: share is above 0 and below 1, soft 0 to 1; got %r and %r." % (share, soft))
        out = np.zeros(self.n, dtype=np.float32)
        order = np.lexsort((-v, self.part))
        cuts = np.searchsorted(self.part[order], np.append(parts, parts[-1] + 1))
        for a, b in zip(cuts[:-1], cuts[1:]):
            i = order[a:b]
            top = float(v[i[0]])
            if not top > 0:
                continue
            x, w = v[i], area[i] / max(float(area[i].sum()), 1e-30)
            lo, hi, m = 0.0, 2.0 * top, None                   # the level at which the soft mask covers just that much of the part
            for _ in range(18):
                at = .5 * (lo + hi)
                half = max(.5 * soft * at, 1e-9 * top)
                m = np.clip((x - at) / (2 * half) + .5, 0.0, 1.0) * (x > 0)
                lo, hi = (at, hi) if float((m * w).sum()) > share else (lo, at)
            out[i] = m
        return out

    def noise(self, size, octaves=4, seed=0, stretch=(1, 1, 1), at=None):
        """0 to 1, blobs `size` across, finer ones on top; made in space, so it runs on over a UV border. stretch makes the blobs
        longer along x, y, z (wood grain: (1, 1, 12)); at: other places [n, 3] than pos, such as t.local."""
        from . import surfacemask as SM   # noqa: PLC0415
        np = self._np
        if not isinstance(size, (int, float)) or not size > 0:
            raise MifOpError("texels.noise takes the size of its blobs in scene units, above 0; got %r." % (size,))
        return SM.noise(np, self._places(at), float(size), int(octaves), seed, tuple(stretch))

    def grain(self, ring=.006, along=None, seed=0):
        """0 to 1, bare wood: year rings `ring` apart, dark (1) at each one's end, and fine fibers. It runs along every connected part's own
        longest way, so splayed legs, rungs and boards are right in one call; along=(1, 0, 0) for all where that is wrong, as on a
        square seat. Sides show long arches, ends show rings. wood = t.mix((.55, .36, .20), (.27, .15, .07), t.grain())"""
        np = self._np
        if isinstance(ring, bool) or not isinstance(ring, (int, float)) or not ring > 0:
            raise MifOpError("texels.grain takes the distance of its rings in scene units, above 0; got %r." % (ring,))
        parts = int(self.part.max()) + 1
        area = np.concatenate([S.tau[S.tri].astype(np.float64) ** 2 for S in self._S])
        total = np.maximum(np.bincount(self.part, area, parts), 1e-30)
        p = self.pos.astype(np.float64)
        mid = np.stack([np.bincount(self.part, area * p[:, k], parts) / total for k in range(3)], 1)
        d = p - mid[self.part]
        if along is None:
            spread = np.stack([np.stack([np.bincount(self.part, area * d[:, i] * d[:, j], parts) / total for j in range(3)], 1)
                               for i in range(3)], 1)
            axis = np.linalg.eigh(spread)[1][:, :, 2]             # the way a part reaches farthest
        else:
            axis = np.asarray(along, dtype=np.float64)
            if axis.shape != (3,) or not np.linalg.norm(axis) > 0:
                raise MifOpError("texels.grain: along is a direction (x, y, z) in the scene, not (0, 0, 0); got %r." % (along,))
            axis = np.repeat((axis / np.linalg.norm(axis))[None], parts, 0)
        helper = np.where(np.abs(axis[:, 2:3]) < .9, np.array([[0.0, 0.0, 1.0]]), np.array([[1.0, 0.0, 0.0]]))
        one = np.cross(axis, helper)
        one /= np.linalg.norm(one, axis=1, keepdims=True)
        two = np.cross(axis, one)
        x, y, z = ((d * b[self.part]).sum(1) for b in (one, two, axis))
        # every part is cut from another place of the tree: the pith lies outside it, to a side of its own
        rng = np.random.default_rng(seed)
        turn, away, where = rng.random(parts) * 2 * np.pi, (6 + 8 * rng.random(parts)) * ring, rng.random(parts) * 50
        q = np.stack([x, y, z / 14.0 + where[self.part]], 1).astype(np.float32)      # the fibers' space, short along the wood
        bend = self.noise(ring * 5, 2, seed, at=q) - .5
        far = np.hypot(x + (np.cos(turn) * away)[self.part], y + (np.sin(turn) * away)[self.part]) / ring + 1.6 * bend
        years = np.concatenate([[0.0], np.cumsum(1.0 / rng.uniform(.55, 2.2, 512))])  # good years and lean ones: no two rings alike
        far = np.interp(np.abs(far) % 512.0, np.arange(513.0), years)
        rings = far - np.floor(far)
        rings = rings ** 2.5 * (1.0 - self.step(.93, 1.0, rings))                    # slowly darker, then a sudden end
        fibers = self.noise(max(ring * .12, 1e-6), 1, seed + 1, at=np.stack([q[:, 0], q[:, 1], q[:, 2] * .5], 1))
        return np.clip(.75 * rings + .5 * (fibers - .28), 0.0, 1.0).astype(np.float32)

    def cells(self, size, seed=0, at=None):
        """(distance, edge, id): one point in every cube of `size`; how far the nearest is, how near the border to the next one is
        (0 on it), both in sizes, and a random 0 to 1 per cell. Hammer dents, scales, crackle, pebbles."""
        np = self._np
        if not isinstance(size, (int, float)) or not size > 0:
            raise MifOpError("texels.cells takes a size in scene units, above 0; got %r." % (size,))
        q = self._places(at) / np.float32(size)
        i = np.floor(q).astype(np.int64)
        f = (q - i).astype(np.float32)
        rng = np.random.default_rng(seed)
        table, mix = rng.random((4096, 3)).astype(np.float32), rng.permutation(4096)
        one = np.full(len(q), 9.0, dtype=np.float32)
        two, who = one.copy(), np.zeros(len(q), dtype=np.int64)
        for x in (-1, 0, 1):
            hx = mix[(i[:, 0] + x) & 4095]
            for y in (-1, 0, 1):
                hy = mix[(hx + i[:, 1] + y) & 4095]
                for z in (-1, 0, 1):
                    k = mix[(hy + i[:, 2] + z) & 4095]
                    d = np.sqrt(((table[k] + np.array([x, y, z], np.float32) - f) ** 2).sum(1))
                    near = d < one
                    two = np.where(near, one, np.minimum(two, d))
                    who = np.where(near, k, who)
                    one = np.where(near, d, one)
        return one, two - one, table[mix[who], 0]

    # SCRATCHES AND CHIPS ARE MARKS, NOT A THRESHOLD OVER NOISE (2026-12-27). Blind judges of 24 measured builds wrote "worm-like" and
    # "curly" scratches on two of three extinguishers and "blotchy", "camouflage-like" wear on most chairs and robots: every one of
    # those scripts cut a soft noise at a level, whose borders are round, and scratches were its contour lines. The two tips are
    # paint_texture's own (surfacebrush), laid by the thousand where `where` says.

    def scratches(self, count, length=(.004, .04), width=.0003, where=None, along=None, spread=20, seed=0):
        """One array, 0 to 1 per sample: `count` straight scratches with thin ends, laid on the surface and over its edges. length and width: a number or
        (least, most), short ones more often; where: an array 0 to 1, how likely one starts there (t.edge(.01) + .05); along: a
        direction most of them follow, give or take `spread` degrees, such as (0, 0, 1) for a thing that is pushed into a shelf."""
        return self._marks("SCRATCH", count, width, where, seed, length=length, along=along, spread=spread)

    def chips(self, count, size=(.001, .006), where=None, seed=0, grow=1.0, clump=0.8):
        """One array, 0 to 1 per sample: `count` flakes of lost paint with broken, angular borders. size: how far one is across, a number or (least, most),
        small ones more often; where: an array 0 to 1, how likely one is there: t.edge(.003) keeps them on the rims. The same call with
        grow=1.3 gives the same flakes larger, for the primer round the bare metal. clump: the share that lies in knocks, small flakes
        round a large one with whole paint between; 0 strews them evenly, which looks like confetti."""
        if not isinstance(grow, (int, float)) or not 0.1 <= grow <= 10:
            raise MifOpError("texels.chips: grow is 0.1 to 10, 1 for the flakes as they are; got %r." % (grow,))
        if isinstance(clump, bool) or not isinstance(clump, (int, float)) or not 0 <= clump <= 1:
            raise MifOpError("texels.chips: clump is 0, strewn evenly, to 1, all in knocks; got %r." % (clump,))
        return self._marks("CHIP", count, size, where, seed, grow=float(grow), clump=float(clump))

    def _marks(self, tip, count, across, where, seed, length=None, along=None, spread=0.0, grow=1.0, clump=0.0):
        from . import surfacebrush as SB   # noqa: PLC0415
        np, name = self._np, "texels.scratches" if tip == "SCRATCH" else "texels.chips"
        if isinstance(count, bool) or not isinstance(count, (int, np.integer)) or not 1 <= count <= 20000:
            raise MifOpError("%s takes how many, a whole number from 1 to 20000; got %r." % (name, count))

        def span(v, what):
            lo_hi = (v, v) if isinstance(v, (int, float)) else tuple(v) if isinstance(v, (list, tuple)) else ()
            if len(lo_hi) != 2 or not all(isinstance(x, (int, float)) and x > 0 for x in lo_hi) or lo_hi[0] > lo_hi[1]:
                raise MifOpError("%s: %s is a number above 0 in scene units, or (least, most); got %r." % (name, what, v))
            return lo_hi
        wide = span(across, "size" if tip == "CHIP" else "width")
        long = span(length, "length") if length is not None else None
        if along is not None:
            along = np.asarray(along, dtype=np.float64)
            if along.shape != (3,) or not np.linalg.norm(along) > 0:
                raise MifOpError("%s: along is a direction (x, y, z) in the scene, not (0, 0, 0)." % name)
        # a sample counts by the surface it stands for, so a part with a larger share of the texture gets no more marks
        area = np.concatenate([S.tau[S.tri].astype(np.float64) ** 2 for S in self._S])
        if where is not None:
            w = np.asarray(where, dtype=np.float64)
            if w.shape not in ((), (self.n,)) or not np.isfinite(w).all():
                raise MifOpError("%s: where is one number per sample, %d of them; got the shape %s%s." % (
                    name, self.n, w.shape, "" if w.shape != (self.n,) else " with values that are not numbers"))
            area = area * np.clip(w, 0.0, None)
        sums = np.cumsum(area)
        if not sums[-1] > 0:
            raise MifOpError("%s: `where` is 0 on every sample, so there is no place for one." % name)
        rng = np.random.default_rng(seed)
        lattice, u = rng.random((64, 64)), rng.random((count, 5))
        seeds = rng.integers(0, 2 ** 31, count)
        at = np.minimum(np.searchsorted(sums, u[:, 0] * sums[-1], side="right"), self.n - 1)
        if clump and count > 2:
            self._knocks(rng, sums, at, u, wide[1], clump)
        out = np.zeros(self.n, dtype=np.float32)
        for k, S in enumerate(self._S):
            a, b = self._starts[k], self._starts[k + 1]
            marks = []
            for i in np.nonzero((at >= a) & (at < b))[0]:
                # small ones more often: the size is spread evenly by its ratio, and the square leans that to the small end
                size = [lo * (hi / lo) ** (float(u[i, j]) ** 1.6) * _CM for (lo, hi), j in ((wide, 1), (long or (1, 1), 2))]
                j = int(at[i]) - a
                n = S.N[S.tri[j]].astype(np.float64)
                turn = 360.0 * float(u[i, 3])
                if along is not None:
                    up = SB._up(np, n)                       # plan_stroke turns from across the slope, up x n
                    x, f = np.cross(up, n), SB._flat(np, along, n)
                    if f is not None:
                        turn = math.degrees(math.atan2(float(f @ np.cross(n, x)), float(f @ x))) + spread * (2.0 * float(u[i, 3]) - 1.0)
                radius = 0.5 * size[0] * grow
                st = {"tip": tip, "radius": radius, "depth": radius, "depthAuto": True, "wrapAngle": 80.0, "falloff": "SMOOTH",
                      "strength": 0.45 + 0.55 * float(u[i, 4]) if tip == "SCRATCH" else 1.0, "lattice": lattice, "spacing": None,
                      "spacingVariation": 0.0, "sizeVariation": 0.0, "strengthVariation": 0.0, "scatter": 0.0, "align": "NONE",
                      "rotation": turn, "rotationVariation": 0.0, "length": size[1] if long else None}
                if tip == "CHIP":                            # a flake goes round the rim it broke from
                    st.update(depth=radius, wrapAngle=120.0)
                try:
                    marks += SB.plan_stroke(np, S, st, np.random.default_rng(int(seeds[i])), [S.P[j].astype(np.float64)])[0]
                except SB.OffSurface:
                    continue
            if marks:
                mask, deep = np.zeros(self.w * self.h, np.float32), np.zeros(self.w * self.h, np.float32)
                SB.paint_marks(np, S, marks, mask, deep)
                out[a:b] = mask[S.tex]
        return np.clip(out, 0.0, 1.0)

    def _knocks(self, rng, sums, at, u, largest, clump):
        """Moves the share `clump` of the marks round some of the others, in place. PAINT BREAKS WHERE SOMETHING HIT IT (2026-12-28):
        marks laid one by one lay evenly over the whole part, and every judge of nine models called them confetti."""
        np, count = self._np, len(at)
        children = np.arange(count - int(round(clump * count)), count)
        knocks = min(max(1, count // _KNOCK_OF), 240)
        children = children[children >= knocks]                 # the first ones are the knocks themselves
        if not len(children):
            return
        # the places a flake may go, already by surface and `where`: near enough to each other to choose a neighbor from
        pool = np.minimum(np.searchsorted(sums, rng.random(min(200000, 50 * self.n)) * sums[-1], side="right"), self.n - 1)
        places, facing = self.pos[pool].astype(np.float64), self.normal[pool]
        hard = rng.random(knocks) ** 3 + 0.03                   # a few hard knocks, many light ones
        whose = np.minimum(np.searchsorted(np.cumsum(hard) / hard.sum(), rng.random(len(children))), knocks - 1)
        pick = rng.random(len(children))
        for k in np.unique(whose):
            reach = largest * (_KNOCK_NEAR + _KNOCK_FAR * hard[k])
            near = np.exp(-((places - self.pos[at[k]]) ** 2).sum(1) / (2.0 * reach * reach)) * (facing @ self.normal[at[k]] > -0.2)
            sum_near, mine = np.cumsum(near), whose == k
            if sum_near[-1] > 0:
                at[children[mine]] = pool[np.minimum(np.searchsorted(sum_near, pick[mine] * sum_near[-1]), len(pool) - 1)]
                # near the middle the flakes are large and run into one torn patch, farther out they are crumbs
                far = np.sqrt(((self.pos[at[children[mine]]] - self.pos[at[k]]) ** 2).sum(1)) / reach
                u[children[mine], 1] = np.clip(_KNOCK_BIG * np.exp(-0.8 * far) * (0.55 + 0.45 * u[children[mine], 1]), 0.0, 1.0)
        u[:knocks, 1] = np.maximum(u[:knocks, 1], np.minimum(1.0, 0.45 + hard))     # the large flake is the knock's own

    def _places(self, at):
        np = self._np
        p = self.pos if at is None else np.asarray(at, dtype=np.float32)
        if p.ndim != 2 or p.shape[1] not in (2, 3):
            raise MifOpError("texels: `at` is an array of places, [n, 3] or [n, 2]; got the shape %s." % (p.shape,))
        return p if p.shape[1] == 3 else np.concatenate([p, np.zeros((len(p), 1), np.float32)], axis=1)

    def step(self, a, b, v):
        """0 at a, 1 at b, eased between; a may be the larger one."""
        x = self._np.clip((v - a) / (b - a), 0.0, 1.0)
        return x * x * (3.0 - 2.0 * x)

    def mix(self, a, b, m):
        """a where m is 0, b where it is 1; colors (one, or one per sample) or numbers."""
        np = self._np
        a, b, m = (np.asarray(x, dtype=np.float32) for x in (a, b, m))
        if (a.ndim and a.shape[-1] in (3, 4) and a.shape != m.shape) or (b.ndim and b.shape[-1] in (3, 4) and b.shape != m.shape):
            m = m[..., None]
        return a + (b - a) * m

    def sample(self, image, u=None, v=None):
        """An image (a datablock or its name, or an array [h, w, channels], row 0 at the bottom) read at u, v, 0 to 1 over the picture
        and smoothed between its pixels: a label laid where the script wants it. Without u, v at the samples' own UVs: a bake.
        An image comes linear when it is a color picture, as Blender renders it. Past the border the border goes on."""
        np = self._np
        if isinstance(image, str):
            name, image = image, bpy.data.images.get(image)
            if image is None:
                raise MifOpError("texels.sample: there is no image %r in this file." % name)
        if isinstance(image, bpy.types.Image):
            if not image.size[0]:
                raise MifOpError("texels.sample: the image '%s' has no pixels." % image.name)
            a = np.empty(image.size[0] * image.size[1] * image.channels, dtype=np.float32)
            image.pixels.foreach_get(a)
            a = a.reshape(image.size[1], image.size[0], image.channels)
            if image.colorspace_settings.name == "sRGB" and not image.is_float:
                a = a.copy()
                a[..., :3] = _linear(np, a[..., :3])
        else:
            a = np.asarray(image, dtype=np.float32)
            a = a[..., None] if a.ndim == 2 else a
        h, w = a.shape[:2]
        x = np.clip(np.asarray(self.uv[:, 0] if u is None else u, dtype=np.float32) * w - .5, 0, w - 1)
        y = np.clip(np.asarray(self.uv[:, 1] if v is None else v, dtype=np.float32) * h - .5, 0, h - 1)
        i, j = np.minimum(x.astype(np.int64), max(w - 2, 0)), np.minimum(y.astype(np.int64), max(h - 2, 0))
        fx, fy = (x - i)[:, None], (y - j)[:, None]
        i1, j1 = np.minimum(i + 1, w - 1), np.minimum(j + 1, h - 1)
        out = (a[j, i] * (1 - fx) + a[j, i1] * fx) * (1 - fy) + (a[j1, i] * (1 - fx) + a[j1, i1] * fx) * fy
        return out[:, 0] if out.shape[1] == 1 else out

    # ------------------------------------------------------------------------------------------------ the maps back

    def finish(self, name, color, rough=.5, metal=0.0, height=None, alpha=None, occlusion=None, pad=8, folder=None):
        """Write <name>_BaseColor, <name>_ORM (occlusion, roughness, metallic) and, with a height, <name>_Normal, pad the islands, pack
        the images and wire them into every material the objects use; an object without one gets the material `name`.
        color is linear, like a Principled input; height is in scene units, up is out. Gives what was made."""
        np = self._np
        full = {k: self._column(k, v, wide) for k, v, wide in (
            ("color", color, 3), ("rough", rough, 1), ("metal", metal, 1), ("height", height, 1), ("alpha", alpha, 1),
            ("occlusion", occlusion, 1)) if v is not None}
        w, h, tex = self.w, self.h, self._tex
        if not isinstance(pad, int) or not 0 <= pad <= 256:
            raise MifOpError("texels.finish: pad is 0 to 256 pixels, got %r." % (pad,))
        covered = np.zeros(w * h, dtype=bool)
        covered[tex] = True
        to = frm = np.zeros(0, dtype=np.int64)
        S0 = self._S[0]
        own = S0.covered
        S0.covered = covered                              # the pads grow round all the objects' islands together
        try:
            if pad:
                to, frm = S0.pads(pad)
        finally:
            S0.covered = own

        def picture(rows, empty):
            a = np.empty((w * h, 4), dtype=np.float32)
            a[:] = empty
            a[tex, :rows.shape[1]] = rows
            a[to] = a[frm]
            return a
        c = full["color"]
        base = np.concatenate([_srgb(np, np.clip(c, 0.0, 1.0)), full["alpha"] if "alpha" in full else np.ones((self.n, 1), np.float32)], axis=1)
        mean = tuple(float(x) for x in base[:, :3].mean(0))
        orm = np.concatenate([np.clip(full[k], 0.0, 1.0) if k in full else np.ones((self.n, 1), np.float32)
                              for k in ("occlusion", "rough", "metal")], axis=1)
        images = {"baseColor": self._image(name + "_BaseColor", picture(np.clip(base, 0, 1), mean + (1.0,)), "sRGB", folder),
                  "orm": self._image(name + "_ORM", picture(orm, (1.0, .5, 0.0, 1.0)), "Non-Color", folder)}
        out = {"covered": round(100.0 * float(covered.mean()), 1), "texels": [w, h]}
        if "height" in full:
            rows, steep = self._normals(full["height"][:, 0])
            images["normal"] = self._image(name + "_Normal", picture(rows, (.5, .5, 1.0, 1.0)), "Non-Color", folder)
            out["steepest"] = steep
        see_through = set()
        if "alpha" in full:
            low = full["alpha"][:, 0] < .996
            for k, ob in enumerate(self.objects):
                see_through |= {(ob.name, int(s)) for s in np.unique(self.slot[low & (self.obj == k)])}
        done = {}
        for k, ob in enumerate(self.objects):
            me = ob.data
            if not any(me.materials):
                mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
                if len(me.materials):
                    me.materials[0] = mat
                else:
                    me.materials.append(mat)
            for s in sorted({min(int(x), len(me.materials) - 1) for x in np.unique(self.slot[self.obj == k])}):
                mat = me.materials[s]
                if mat is None:
                    mat = me.materials[s] = bpy.data.materials.get(name) or bpy.data.materials.new(name)
                clear = (ob.name, s) in see_through
                if clear or mat.name not in done:
                    _wire(mat, images, self._uv[k], clear or done.get(mat.name, False))
                    done[mat.name] = clear
        out.update(images=[i.name for i in images.values()], materials=sorted(done), seeThrough=sorted(m for m, c in done.items() if c))
        twice = sum(len(S.stacked) for S in self._S)
        between = int((np.bincount(np.concatenate([np.unique(S.tex) for S in self._S]), minlength=w * h) > 1).sum()) if len(self._S) > 1 else 0
        if twice or between:
            out["sharedTexels"] = {"withinAnObject": int(twice), "betweenObjects": between}
        if len(self.objects) > 1 and between:
            out["warning"] = "%d texels lie under faces of more than one object: pack their UVs together, mif('uv_pack', objects=%r)." % (
                between, [o.name for o in self.objects])
        return out

    def _column(self, what, v, wide):
        np = self._np
        a = np.asarray(v, dtype=np.float32)
        if a.ndim == 0:
            a = np.full((1, 1), float(a), np.float32)
        elif a.ndim == 1:
            a = a[:, None] if len(a) == self.n else a[None] if len(a) in (3, 4) and wide == 3 else a[None, None]
        if a.ndim != 2 or a.shape[0] not in (1, self.n) or (a.shape[1] not in ((1, 3, 4) if wide == 3 else (1,))):
            raise MifOpError("texels.finish: %s has the shape %s; it takes %s, or one row for each of the %d samples. NOTHING was written." % (
                what, np.shape(v), "a color" if wide == 3 else "a number", self.n))
        a = np.repeat(a[:, :3], wide, axis=1) if a.shape[1] < wide else a[:, :wide]
        if not np.isfinite(a).all():
            raise MifOpError("texels.finish: %s holds values that are not numbers (nan or infinite). NOTHING was written." % what)
        return np.broadcast_to(a, (self.n, wide))

    def _normals(self, height):
        """Tangent space normals 0 to 1 per sample from a height in scene units, green up; the steepest 1 percent's angle."""
        from . import surfacebrush as SB   # noqa: PLC0415
        np = self._np
        rows = np.zeros((self.n, 3), dtype=np.float32)
        rows[:, 2] = 1.0
        flat = np.zeros(self.w * self.h, dtype=np.float32)
        lookup = np.empty((self.w * self.h, 2), dtype=np.float32)
        for k, S in enumerate(self._S):
            a, b = self._starts[k], self._starts[k + 1]
            flat[S.tex] = height[a:b] * _CM
            i, red, green = SB.slopes(np, S, flat, S.tex)
            lookup[i, 0], lookup[i, 1] = red, green
            rows[a:b, :2] = -lookup[S.tex]
        length = np.sqrt((rows * rows).sum(1))
        steep = float(np.degrees(np.arccos(np.clip(np.percentile(1.0 / length, 1), 0, 1))))
        return rows / length[:, None] * .5 + .5, round(steep, 1)

    def _image(self, name, rgba, space, folder):
        im = bpy.data.images.get(name)
        if im is not None and (tuple(im.size) != (self.w, self.h) or not im.get("texels")):
            im.name = name + ".old"                      # another size, or a picture this did not make: it is left as it is
            im = None
        if im is None:
            im = bpy.data.images.new(name, self.w, self.h, alpha=True)
            im["texels"] = True
        im.colorspace_settings.name = space
        im.alpha_mode = "CHANNEL_PACKED"
        im.pixels.foreach_set(rgba.ravel())
        im.update()
        im.file_format = "PNG"
        # PACKED WHILE IT IS DIRTY, THEN WRITTEN (2026-12-27): saved first, the image counts as clean, and pack() then keeps the
        # picture packed before. A script that painted twice into a folder exported its first paint; the file beside it was right.
        im.pack()
        if folder:
            folder = bpy.path.abspath(str(folder))
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, name + ".png")
            with open(path, "wb") as fh:
                fh.write(im.packed_file.data)
            im.filepath_raw = path
        return im


def _srgb(np, x):
    return np.where(x <= .0031308, 12.92 * x, 1.055 * np.power(np.maximum(x, 1e-9), 1 / 2.4) - .055).astype(np.float32)


def _linear(np, x):
    return np.where(x <= .04045, x / 12.92, np.power((np.maximum(x, 0.0) + .055) / 1.055, 2.4)).astype(np.float32)


def _wire(mat, images, uv_name, see_through):
    """The maps into the material's Principled, in place of whatever fed those inputs. Its other settings stay."""
    if not mat.use_nodes:
        mat.use_nodes = True
    tree = mat.node_tree
    for n in [n for n in tree.nodes if n.label.startswith("Texels")]:
        tree.nodes.remove(n)
    out = tree.get_output_node("ALL") or tree.nodes.new("ShaderNodeOutputMaterial")
    bsdf = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
        tree.links.new(bsdf.outputs[0], out.inputs["Surface"])
    elif not out.inputs["Surface"].is_linked:
        tree.links.new(bsdf.outputs[0], out.inputs["Surface"])
    x, y = bsdf.location

    def node(kind, label, dx, dy):
        n = tree.nodes.new(kind)
        n.label, n.location = "Texels " + label, (x + dx, y + dy)
        return n
    uv = node("ShaderNodeUVMap", "UV", -1100, -200)
    uv.uv_map = uv_name
    tex = {}
    for k, (what, im) in enumerate(images.items()):
        n = tex[what] = node("ShaderNodeTexImage", what, -850, 200 - 300 * k)
        n.image = im
        tree.links.new(uv.outputs[0], n.inputs[0])
    tree.links.new(tex["baseColor"].outputs["Color"], bsdf.inputs["Base Color"])
    split = node("ShaderNodeSeparateColor", "channels", -500, -100)
    tree.links.new(tex["orm"].outputs["Color"], split.inputs[0])
    tree.links.new(split.outputs[1], bsdf.inputs["Roughness"])
    tree.links.new(split.outputs[2], bsdf.inputs["Metallic"])
    if "normal" in tex:
        nm = node("ShaderNodeNormalMap", "normal", -300, -400)
        nm.uv_map = uv_name
        tree.links.new(tex["normal"].outputs["Color"], nm.inputs["Color"])
        tree.links.new(nm.outputs[0], bsdf.inputs["Normal"])
    if see_through:
        tree.links.new(tex["baseColor"].outputs["Alpha"], bsdf.inputs["Alpha"])
        if hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "BLENDED"
        else:
            mat.blend_method = "BLEND"


def texels(objects, size=2048, uv=None):
    """texels(object, name or list, size=2048, uv=None): each texel's place on the mesh, and .finish(...) for the maps."""
    return Texels(objects, size, uv)
