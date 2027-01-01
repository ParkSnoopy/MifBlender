"""The bakes a script runs, timed for its reply (2026-12-28).

WHY. In nine measured builds a script that only bakes took 65 seconds a build and one that bakes and renders 69 more, and the reply
said nothing of it: every map was baked at full size and full samples from the first try, a normal map at 128 samples where one ray
a texel gives the same.

HOW. Blender's object_bake_* handlers fire for a bake started from the window only, not for bpy.ops.object.bake() in a script (looked
at on 4.2 and 5.2), so the operator itself is timed: for the length of the script `bpy.ops.object` is a submodule of the same kind
whose `bake` is this wrapper, and it is taken away again. It passes everything on and swallows nothing.
"""
import time

import bpy

LISTED = 6
TOLD_FROM = 1.0         # seconds of baking in all from which the reply lists them: below that nobody waits
SLOW_ALL = 30.0         # seconds in all from which a smaller first try is named
# what a ray does not have to be sent about for: read off the surface where it is hit. More samples only smooth the texel's border
_FLAT = {"NORMAL", "ROUGHNESS", "EMIT", "UV", "POSITION"}
_FLAT_SAMPLES = 8


def _images(ob):
    """The pictures a bake of `ob` writes: the active image node of each material, else what an active color attribute takes."""
    out = {}
    for slot in getattr(ob, "material_slots", ()):
        tree = slot.material.node_tree if slot.material else None
        node = tree.nodes.active if tree else None
        if node is not None and node.type == "TEX_IMAGE" and node.image is not None:
            out[node.image.name] = tuple(node.image.size)
    return out


class _Bake:
    def __init__(self, op, watch):
        self._op, self._watch = op, watch

    def __getattr__(self, name):                            # poll, get_rna_type, idname: the operator's own
        return getattr(self._op, name)

    def __repr__(self):
        return repr(self._op)

    def __call__(self, *args, **kw):
        t0 = time.time()
        got = self._op(*args, **kw)
        if "FINISHED" in got:
            try:
                self._watch.add(kw, time.time() - t0)
            except (AttributeError, ReferenceError, KeyError, TypeError, ValueError, RuntimeError):
                pass                                        # the bake is done; a row that cannot be read is left out
        return got


class BakeWatch:
    """with BakeWatch() as w: the script runs; w.report() is {} or {bakes, bakeSeconds, slowBake}."""

    def __init__(self):
        self.rows = []

    def __enter__(self):
        ops = bpy.ops
        self._on = not hasattr(ops, "__dict__") or "object" not in vars(ops)      # a script inside a script: the outer one watches
        if self._on:
            try:
                sub = ops.object
                sub.bake = _Bake(sub.bake, self)
                ops.object = sub
            except (AttributeError, TypeError):             # the offline suites stand in a bpy without operators
                self._on = False
        return self

    def __exit__(self, *exc):
        if self._on and "object" in vars(bpy.ops):
            del bpy.ops.object
        return False

    def add(self, kw, seconds):
        sc = bpy.context.scene
        kind = str(kw.get("type") or sc.cycles.bake_type)
        how = kw.get("pass_filter")
        color = kind in ("DIFFUSE", "GLOSSY", "TRANSMISSION") and (
            set(how) == {"COLOR"} if how else not (sc.render.bake.use_pass_direct or sc.render.bake.use_pass_indirect))
        pics = _images(bpy.context.view_layer.objects.active)
        self.rows.append({"map": kind + (" color" if color else ""), "seconds": round(seconds, 1), "samples": int(sc.cycles.samples),
                          "size": max(pics.values(), default=None, key=lambda s: s[0] * s[1]), "flat": color or kind in _FLAT})

    def report(self):
        total = sum(r["seconds"] for r in self.rows)
        if total < TOLD_FROM:
            return {}
        top = sorted(self.rows, key=lambda r: -r["seconds"])[:LISTED]
        out = {"bakes": [{k: (list(v) if k == "size" else v) for k, v in r.items() if k != "flat" and v is not None} for r in top],
               "bakeSeconds": round(total, 1)}
        if len(self.rows) > LISTED:
            out["bakesInAll"] = len(self.rows)
        say = []
        many = [r for r in self.rows if r["flat"] and r["samples"] > _FLAT_SAMPLES and r["seconds"] >= 0.5]
        if many:
            say.append("%s needs no light and was baked at %d samples: scene.cycles.samples = 1 before it gives the same map to the eye" % (
                " and ".join(sorted({r["map"] for r in many})), max(r["samples"] for r in many)))
        big = max((r["size"][0] for r in self.rows if r["size"]), default=0)
        if total >= SLOW_ALL and big >= 2048:
            say.append("while you still change things bake at %d, a sixteenth of the texels, and once at %d at the end" % (big // 4, big))
        if say:
            out["slowBake"] = "; ".join(say)
        return out
