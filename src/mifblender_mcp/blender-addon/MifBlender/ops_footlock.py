"""Feet that slide put back where they stood: the cure for what anim_foot_slide_report finds (2026-12-28).

WHAT THIS IS FOR. A clip retargeted onto other proportions keeps its joint angles, and longer or shorter legs then
carry the planted foot across the floor. The angles are right and the feet are wrong, so the hips are left alone and
each leg is solved again for the place its foot belongs.

HOW. The clip is stepped once and every leg read as it plays. A foot is DOWN while its ball is near its own lowest
height AND slow: height alone also takes the swing, where a walking foot passes a finger's breadth over the floor.
Over each stretch down, the ball's place is one point (the middle of where it was, so the least is moved), or, with a
source armature, the source's own path scaled by leg length. What is left is an offset per frame, eased in and out;
the leg is a triangle of two known sides, so hip and knee follow by the law of cosines IN THE PLANE THE KNEE ALREADY
BENDS IN, and the foot keeps its own turn. Heights are not touched.

FULL STRETCH. Near a straight leg the knee's angle changes without bound for a small move of the foot, which is the
snap in every simple foot lock. The reach therefore stops at 0.995 of the leg, or where the clip itself had it if
that was straighter; what is missing is reported as shortBy and the foot slides by that much.

DATA PATH. Evaluated pose matrices in armature space (constraints on the hips are in them) -> new thigh, calf and
foot matrices -> each bone's own rotation channel through Bone.convert_local_to_pose, which knows the inherit flags
-> keys on every frame of the range, for corrected legs only. The clip is then stepped again and measured.
"""
import math
import re

import bpy
from mathutils import Matrix, Quaternion, Vector

from .ops_anim2 import _armature_obj, _frames_param, _r
from .ops_common import (MifOpError, get_object, reject_unknown, require_editable, simulation_guard, take, take_bool, take_float,
                         take_int)

ANIM_FOOT_LOCK_PARAMS = ("object", "name", "legs", "source", "sourceLegs", "frameStart", "frameEnd", "contactHeight", "maxSpeed",
                         "ease", "travel", "tolerance", "newAction", "dryRun", "allowSimulation")
_LEG_KEYS = ("thigh", "calf", "foot", "ball")
REACH = 0.995           # design choice: how straight the solve may make a leg
_SKIP = re.compile(r"twist|roll|ik|ctrl|control|pole|target|helper|corrective", re.I)


def _auto_legs(obj, tail, what):
    """[{thigh, calf, foot, ball}] by name: a foot or ankle bone, the two bones above it, the toe or ball below it."""
    legs = []
    for b in obj.data.bones:
        if not re.search(r"foot|ankle", b.name, re.I) or _SKIP.search(b.name) or re.search(r"toe|ball", b.name, re.I):
            continue
        up = [p for p in b.parent_recursive if not re.search(r"twist|roll", p.name, re.I)]
        if len(up) < 3 or any(l["calf"] == b.parent.name for l in legs):
            continue                                       # a leg hangs from something: thigh, calf and the hips above
        if any(re.search(r"foot|ankle", p.name, re.I) for p in up[:2]):
            continue                                       # the foot under an ankle is the ball's side of the same leg
        ball = next((c.name for c in b.children_recursive if re.search(r"toe|ball|foot", c.name, re.I)
                     and not _SKIP.search(c.name)), None)
        legs.append({"thigh": up[1].name, "calf": up[0].name, "foot": b.name, "ball": ball})
    if not legs:
        raise MifOpError("no leg found by name in '%s' (a bone named foot or ankle with a calf, a thigh and the hips above it) - "
                         "pass %s [{thigh, calf, foot, ball}]. %s" % (obj.name, what, tail))
    return legs[:8]


def _legs(obj, raw, tail, what="legs"):
    if raw is None:
        return _auto_legs(obj, tail, what)
    if not isinstance(raw, list) or not raw or any(not isinstance(l, dict) for l in raw):
        raise MifOpError("%s is a list of {thigh, calf, foot, ball (optional)}, not %r. %s" % (what, raw, tail))
    bones, out = obj.data.bones, []
    for l in raw:
        extra = sorted(set(l) - set(_LEG_KEYS))
        lack = [k for k in _LEG_KEYS[:3] if not isinstance(l.get(k), str)]
        if extra or lack:
            raise MifOpError("a leg is {thigh, calf, foot, ball (optional)}: %s%s. %s"
                             % ("missing " + ", ".join(lack) if lack else "", " unknown " + ", ".join(extra) if extra else "", tail))
        gone = [l[k] for k in _LEG_KEYS if l.get(k) is not None and bones.get(l[k]) is None]
        if gone:
            raise MifOpError("'%s' has no bone %s. %s" % (obj.name, ", ".join(map(repr, gone)), tail))
        if bones[l["calf"]] not in bones[l["foot"]].parent_recursive or bones[l["thigh"]] not in bones[l["calf"]].parent_recursive:
            raise MifOpError("in %r the foot must hang below the calf and the calf below the thigh. %s" % (l, tail))
        out.append({k: l.get(k) for k in _LEG_KEYS})
    return out


def _read(obj, legs, frames):
    """Per leg and frame, in armature space: the three bones' and their parents' pose matrices, and the ball's place."""
    out = [[] for _ in legs]
    sc = bpy.context.scene
    for fr in frames:
        sc.frame_set(fr)
        ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        pbs = ev.pose.bones
        for i, l in enumerate(legs):
            row = {}
            for k in ("thigh", "calf", "foot"):
                pb = pbs[l[k]]
                row[k] = pb.matrix.copy()
                row[k + "Up"] = pb.parent.matrix.copy() if pb.parent else None
            row["ball"] = (pbs[l["ball"]].head if l["ball"] else pbs[l["foot"]].tail).copy()
            row["world"] = ev.matrix_world.copy()
            row["at"] = row["world"] @ row["ball"]
            out[i].append(row)
    return out


def _leg_length(row):
    w = row["world"]
    h, k, a = (w @ row[n].to_translation() for n in ("thigh", "calf", "foot"))
    return (k - h).length + (a - k).length


def _spans(pts, height, speed, travel):
    """[(first, last)] sample indices where the ball is down: near its lowest height, and slow over the ground."""
    low = min(p.z for p in pts)
    n = len(pts)

    def v(i):                                               # the slower neighbour, so the first and last frame down still count
        s = [math.hypot(pts[b].x - pts[a].x - travel[0], pts[b].y - pts[a].y - travel[1])
             for a, b in ((i - 1, i), (i, i + 1)) if a >= 0 and b < n]
        return min(s) if s else 0.0
    on = [p.z - low <= height + 1e-9 and v(i) <= speed for i, p in enumerate(pts)]
    spans, i = [], 0
    while i < n:
        j = i
        while j < n and on[j]:
            j += 1
        if j - i >= 2:
            spans.append((i, j - 1))
        i = max(j, i + 1)
    return spans, [p.z - low <= height + 1e-9 for p in pts]


def _slide(pts, spans, travel, path=None):
    """Horizontal travel over the ground summed per span, against `path` (where the ball ought to be) when there is one."""
    out = []
    for a, b in spans:
        s = 0.0
        for i in range(a, b):
            dx, dy = pts[i + 1].x - pts[i].x - travel[0], pts[i + 1].y - pts[i].y - travel[1]
            if path is not None:
                dx, dy = dx - (path[i + 1].x - path[i].x), dy - (path[i + 1].y - path[i].y)
            s += math.hypot(dx, dy)
        out.append(s)
    return out


def _on_the_spot(rows, pts, spans, length, fps):
    """The velocity [x, y] a second of the ground under a walk on the spot, else None: every stretch down is a long straight glide
    while the hips stay where they are. Feet that slide under hips that travel, or that creep a little, are not that."""
    vs = []
    for a, b in spans:
        net = pts[b] - pts[a]
        way = math.hypot(net.x, net.y)
        hip = rows[b]["world"] @ rows[b]["thigh"].to_translation() - rows[a]["world"] @ rows[a]["thigh"].to_translation()
        path = sum(math.hypot(pts[i + 1].x - pts[i].x, pts[i + 1].y - pts[i].y) for i in range(a, b))
        if way < 0.12 * length or way < 0.9 * path or math.hypot(hip.x, hip.y) > 0.3 * way:
            return None
        vs.append((net.x / (b - a) * fps, net.y / (b - a) * fps))
    return [sum(v[k] for v in vs) / len(vs) for k in (0, 1)] if vs else None


def _ease(t):
    return t * t * (3.0 - 2.0 * t)


def _offsets(pts, spans, slides, tol, ease, travel, path, loops):
    """Where the ball has to go, per sample, as a horizontal world offset: whole over a stretch down, eased around it."""
    n = len(pts)
    off, fixed = [Vector((0.0, 0.0)) for _ in range(n)], []
    want = {}
    groups, seen = [], set()
    if loops and len(spans) > 1 and spans[0][0] == 0 and spans[-1][1] == n - 1:
        # a loop's foot that is down over the wrap is ONE stretch: both halves need the same offset at the seam
        jump = pts[n - 1] - pts[0] - ((path[n - 1] - path[0]) if path else Vector((0.0, 0.0, 0.0)))
        first = spans[-1][0]                                # the last frame and the first are one moment, so m is the same
        groups.append([(i, i - first, Vector((0, 0, 0))) for i in range(first, n)]
                      + [(i, n - 1 - first + i, jump) for i in range(0, spans[0][1] + 1)])
        seen = {0, len(spans) - 1}
        joined = slides[0] + slides[-1]
    for k, (a, b) in enumerate(spans):
        if k not in seen:
            groups.append([(i, i - a, Vector((0, 0, 0))) for i in range(a, b + 1)])
    for g in groups:
        both = seen and g is groups[0]
        k = None if both else next(q for q, s in enumerate(spans) if s[0] == g[0][0])
        if (joined if both else slides[k]) <= tol:
            continue
        fixed += sorted(seen) if both else [k]
        # the ball's place with the ground's travel and the source's own path taken out: one point if it stood still
        still = [Vector((pts[i].x + sh.x - travel[0] * m - (path[i].x if path else 0.0),
                         pts[i].y + sh.y - travel[1] * m - (path[i].y if path else 0.0))) for i, m, sh in g]
        mid = sum(still, Vector((0.0, 0.0))) / len(still)
        for (i, _m, _sh), p in zip(g, still):
            want[i] = mid - p
    down = sorted(want)
    for i in range(n):
        if i in want:
            off[i] = want[i]
            continue
        if not down:
            break
        lo = max((d for d in down if d < i), default=None)
        hi = min((d for d in down if d > i), default=None)
        if loops:                                           # what lies past an end is the other end of the loop
            lo = lo if lo is not None else down[-1] - (n - 1)
            hi = hi if hi is not None else down[0] + (n - 1)
        for d in (lo, hi):
            if d is not None and abs(i - d) <= ease:
                gap = (hi - lo) if (lo is not None and hi is not None) else 10 ** 9
                reach = min(ease + 1, gap)                  # two stretches close together share the gap between them
                at = next(q for q in (d, d + n - 1, d - n + 1) if q in want)      # past an end: the same moment in the loop
                off[i] += want[at] * _ease(max(0.0, 1.0 - abs(i - d) / reach))
    return off, sorted(set(fixed))


def _turn(a, b):
    return a.rotation_difference(b) if a.length > 1e-12 and b.length > 1e-12 else Quaternion()


def _about(q, p):
    return Matrix.Translation(p) @ q.to_matrix().to_4x4() @ Matrix.Translation(-p)


def _solve(row, move):
    """The leg's three new pose matrices with the ankle moved by `move` (armature space), and how far it fell short."""
    h, k, a = (row[n].to_translation() for n in ("thigh", "calf", "foot"))
    l1, l2 = (k - h).length, (a - k).length
    line, goal = a - h, a + move - h
    d0, d = line.length, goal.length
    most = max(REACH * (l1 + l2), d0)
    least = min(max(abs(l1 - l2) * 1.005, 1e-6), d0)
    want = d
    d = min(max(d, least), most)
    short = abs(want - d)
    goal = goal.normalized() * d
    swing = _turn(line, goal)
    side = (k - h) - line * ((k - h).dot(line) / max(line.length_squared, 1e-18))
    if side.length < 1e-5 * (l1 + l2):
        # a leg drawn quite straight has no plane of its own: the knee goes the way the foot points
        toe = row["ball"] - a
        side = toe - line * (toe.dot(line) / max(line.length_squared, 1e-18))
    side = (swing @ side).normalized()
    along = (l1 * l1 - l2 * l2 + d * d) / (2.0 * d)
    k2 = h + goal.normalized() * along + side * math.sqrt(max(l1 * l1 - along * along, 0.0))
    a2 = h + goal
    q1 = _turn(swing @ (k - h), k2 - h) @ swing
    q2 = _turn(q1 @ (a - k), a2 - k2) @ q1
    # rigid moves, so a twist bone between two of them rides along with the one above it
    m1 = _about(q1, h)
    m2 = Matrix.Translation(k2) @ q2.to_matrix().to_4x4() @ Matrix.Translation(-k)
    m3 = Matrix.Translation(a2 - a)
    return {"thigh": m1 @ row["thigh"], "calf": m2 @ row["calf"], "foot": m3 @ row["foot"]}, (m1, m2), short


def _between(obj, low, top):
    """The bones from `low`'s parent up to `top`, `top` left out."""
    out = []
    for b in obj.data.bones[low].parent_recursive:
        if b.name == top:
            return out
        out.append(b.name)
    return out


def _local(bone, pose, up):
    if up is None:
        return bone.convert_local_to_pose(pose, bone.matrix_local, invert=True)
    return bone.convert_local_to_pose(pose, bone.matrix_local, parent_matrix=up, parent_matrix_local=bone.parent.matrix_local,
                                      invert=True)


def op_anim_foot_lock(params):
    """Put feet that slide back where they stood, and solve hip and knee for it - the cure for anim_foot_slide_report's
    findings, above all after a retarget onto longer or shorter legs.

    params:
      object (str)          the armature, playing the action that is corrected
      legs [{thigh, calf, foot, ball}]  bone names; ball (the toe bone, its root is what stands) may be left out: the foot
                            bone's tip. Default: found by name
      source (str)          the armature the clip came from, playing it on the same frames: when its feet are down and the
                            path they take, scaled by leg length, then lead. sourceLegs in the order of legs (default by name)
      frameStart / frameEnd default the scene's range
      contactHeight (float) how far above its own lowest point the ball counts as down (default 2 percent of the leg)
      maxSpeed (float)      units a second over the ground: faster is a step, not a slide (default 0.7 leg lengths)
      travel [x, y]         units a second the GROUND moves under a clip that walks on the spot, e.g. [0, 1.4]: its planted
                            foot has to go with it. Left out, such a clip is recognized and not touched
      ease (int)            frames the correction fades in and out around a stretch down (default 4)
      tolerance (float)     a stretch that slides less is left alone (default 0.5 percent of the leg)
      newAction (str)       write into a copy of the action under this name and play that; default the action itself
      dryRun (bool)         measure and say what would change, write nothing
      allowSimulation (bool)
    Only the rotation of thigh, calf and foot is keyed, on every frame of the range, and only on legs that slid. The
    foot's height and its turn stay. With source, hips that do not travel as the source's do are refused. A knee never
    gets straighter than 0.995 of the leg: what is missing is shortBy.
    Refused: no action, NLA strips playing, constraints on a leg bone (bake the clip first), an action another object plays
    too (use newAction). Reply: legs [{foot, legLength, spans [{frameStart, frameEnd, slideBefore, slideAfter, moved,
    shortBy}]}], written, keyedFrames, action, looped; a clip with nothing to mend says so and is not touched.
    """
    tail = "NOTHING was changed."
    reject_unknown(params, ANIM_FOOT_LOCK_PARAMS, "anim_foot_lock")
    obj = _armature_obj(take(params, "object", "name", required=True, kind=str), tail)
    dry = take_bool(params, "dryRun", default=False)
    ad = obj.animation_data
    act = ad.action if ad else None
    if act is None:
        raise MifOpError("'%s' plays no action (bl_assign_action). %s" % (obj.name, tail))
    if ad.use_nla and any(not t.mute and any(not s.mute for s in t.strips) for t in ad.nla_tracks):
        raise MifOpError("'%s' also plays NLA strips, so a key would not be what is seen - mute them or bake the clip to one "
                         "action. %s" % (obj.name, tail))
    new_name = take(params, "newAction", kind=str)
    if new_name is not None and (not new_name or len(new_name) > 63 or bpy.data.actions.get(new_name) is not None):
        raise MifOpError("newAction is a name of 1-63 characters no action has, not %r. %s" % (new_name, tail))
    if not dry and new_name is None:
        require_editable(act, "key")
        others = [o.name for o in bpy.data.objects if o is not obj and o.animation_data and o.animation_data.action is act]
        if others:
            raise MifOpError("action '%s' is also played by %s - give newAction. %s" % (act.name, ", ".join(others[:5]), tail))
    legs = _legs(obj, params.get("legs"), tail)
    held = sorted({b for l in legs for b in [l["thigh"], l["calf"], l["foot"]] + _between(obj, l["foot"], l["calf"])
                   + _between(obj, l["calf"], l["thigh"])
                   if any(not c.mute and c.influence > 0 for c in obj.pose.bones[b].constraints)})
    if held:
        raise MifOpError("%s carr%s constraints, which would overrule the keys - bake the clip first (bl_bake_action with visual "
                         "keying, constraints cleared), then run this. %s" % (", ".join(held), "ies" if len(held) == 1 else "y", tail))
    src, src_legs = take(params, "source", kind=str), None
    if src is None and params.get("sourceLegs") is not None:
        raise MifOpError("sourceLegs goes with source. %s" % tail)
    if src is not None:
        src = _armature_obj(src, tail)
        if src is obj:
            raise MifOpError("source is the armature the clip came from, not '%s' itself. %s" % (obj.name, tail))
        src_legs = _legs(src, params.get("sourceLegs"), tail, "sourceLegs")
        if len(src_legs) != len(legs):
            raise MifOpError("%d legs on '%s' and %d on the source '%s' - pass legs and sourceLegs in one order. %s"
                             % (len(legs), obj.name, len(src_legs), src.name, tail))
    lo, hi = _frames_param(params, tail)
    if hi - lo < 2:
        raise MifOpError("three frames or more are needed, not %d-%d. %s" % (lo, hi, tail))
    ease = take_int(params, "ease", default=4)
    if not 0 <= ease <= 100:
        raise MifOpError("ease is 0-100 frames, not %d. %s" % (ease, tail))
    sc = bpy.context.scene
    fps = float(sc.render.fps) / float(sc.render.fps_base or 1.0)
    trav = params.get("travel") or [0.0, 0.0]
    if not isinstance(trav, (list, tuple)) or len(trav) != 2 or any(isinstance(x, bool) or not isinstance(x, (int, float))
                                                                    or not math.isfinite(x) for x in trav):
        raise MifOpError("travel is [x, y] in units a second, not %r. %s" % (params.get("travel"), tail))
    if src is not None and any(trav):
        raise MifOpError("travel is not used with source: the source's feet already say where they go. %s" % tail)
    step = [x / fps for x in trav]
    given = {k: take_float(params, k, default=None) for k in ("contactHeight", "maxSpeed", "tolerance")}
    for k, v in given.items():
        if v is not None and not (math.isfinite(v) and v > 0):
            raise MifOpError("%s is above 0, not %r. %s" % (k, v, tail))
    frames = list(range(lo, hi + 1))
    sim = simulation_guard(params, frames + [sc.frame_current], "anim_foot_lock")
    was = sc.frame_current
    try:
        tracks = _read(obj, legs, frames)
        src_tracks = _read(src, src_legs, frames) if src is not None else None
    finally:
        sc.frame_set(was)

    if src_tracks is not None:
        # feet nailed to a path the hips do not take would pull the legs out behind the figure: that is not a slide to mend
        def way(rows):
            a, b = (r["world"] @ r["thigh"].to_translation() for r in (rows[0], rows[-1]))
            return Vector((b.x - a.x, b.y - a.y))
        length = _leg_length(tracks[0][0])
        asked, got = way(src_tracks[0]) * (length / _leg_length(src_tracks[0][0])), way(tracks[0])
        if (asked - got).length > 0.5 * length:
            raise MifOpError("the hips of '%s' travel %.3g units over the clip and those of '%s', scaled, %.3g: the travel was lost or "
                             "changed on the way, so the feet cannot stand where the source's do. Retarget with rootBone (the hips) and "
                             "sourceRoot first; for a clip meant to stay on the spot leave source out and give travel. %s"
                             % (obj.name, got.length, src.name, asked.length, tail))
    out = {"object": obj.name, "action": act.name, "frames": [lo, hi], "legs": [], "looped": False, "written": False}
    plans, standing = [], []
    for i, l in enumerate(legs):
        rows = tracks[i]
        pts = [r["at"] for r in rows]
        length = _leg_length(rows[0])
        height = given["contactHeight"] or 0.02 * length
        speed = (given["maxSpeed"] or 0.7 * length) / fps
        tol = given["tolerance"] or 0.005 * length
        # a loop: the last frame shows the leg as the first does, the armature's own travel left out
        loops = max((rows[0][k].to_translation() - rows[-1][k].to_translation()
                     - (rows[0]["thigh"].to_translation() - rows[-1]["thigh"].to_translation())).length
                    for k in ("calf", "foot")) < 0.005 * length
        path = None
        if src_tracks is not None:
            sl = _leg_length(src_tracks[i][0])
            scale = length / sl
            path = [r["at"] * scale for r in src_tracks[i]]
            spans, low = _spans(path, height, speed, (0.0, 0.0))
        else:
            spans, low = _spans(pts, height, speed, step)
        slides = _slide(pts, spans, step, path)
        if src_tracks is None and params.get("travel") is None:
            v = _on_the_spot(rows, pts, spans, length, fps)
            if v is not None:
                spans, slides = [], []
                standing.append((l["foot"], Vector((v[0], v[1], 0.0))))
        off, fixed = _offsets(pts, spans, slides, tol, ease, step, path, loops)
        fast = [(pts[q + 1] - pts[q]) * fps for q in range(len(pts) - 1) if low[q] and low[q + 1]]
        if not spans and fast and not any(s[0] == l["foot"] for s in standing):
            standing.append((l["foot"], sum(fast, Vector()) / len(fast)))
        out["legs"].append({"foot": l["foot"], "ball": l["ball"], "legLength": _r(length), "framesDown": sum(b - a + 1 for a, b in spans),
                            "spans": [{"frameStart": frames[a], "frameEnd": frames[b], "slideBefore": _r(s)}
                                      for (a, b), s in zip(spans, slides)]})
        out["looped"] = out["looped"] or bool(fixed and loops)
        plans.append({"spans": spans, "fixed": fixed, "off": off, "path": path})
    if not any(p["fixed"] for p in plans):
        out.update(sim)
        if standing and not any(p["spans"] for p in plans):
            v = sum((s[1] for s in standing), Vector()) / len(standing)
            out["note"] = ("no foot stands still: near the ground they move at [%.3g, %.3g] units a second. A clip that walks on the spot "
                           "needs travel with that number ([0, 0] holds the feet where they are all the same); a run without a planted foot needs "
                           "nothing" % (v.x, v.y))
        else:
            out["note"] = "no planted foot slides more than the tolerance, so nothing was written"
        return out

    keys = [{} for _ in legs]
    for i, (l, p) in enumerate(zip(legs, plans)):
        if not p["fixed"]:
            continue
        shorts, moved = [0.0] * len(frames), [0.0] * len(frames)
        for f, row in enumerate(tracks[i]):
            w = row["world"]
            move = w.to_3x3().inverted() @ Vector((p["off"][f].x, p["off"][f].y, 0.0))
            new, (m1, m2), short = _solve(row, move)
            shorts[f], moved[f] = short * w.to_scale().x, p["off"][f].length
            ups = {"thigh": row["thighUp"],
                   "calf": m1 @ row["calfUp"], "foot": m2 @ row["footUp"]}
            keys[i][f] = {k: _local(obj.data.bones[l[k]], new[k], ups[k]) for k in ("thigh", "calf", "foot")}
        for k, (a, b) in enumerate(p["spans"]):
            sp = out["legs"][i]["spans"][k]
            sp["moved"] = _r(max(moved[a:b + 1])) if k in p["fixed"] else 0.0
            if max(shorts[a:b + 1]) > 1e-4 * out["legs"][i]["legLength"] and k in p["fixed"]:
                sp["shortBy"] = _r(max(shorts[a:b + 1]))
    if dry:
        out["dryRun"] = True
        out["note"] = "nothing written: moved is how far each planted foot would be put back at most, shortBy what a leg cannot reach"
        out.update(sim)
        return out

    if new_name is not None:
        slot = getattr(ad, "action_slot", None)
        ident = slot.identifier if slot is not None else None
        act = act.copy()
        act.name = new_name
        act.use_fake_user = True
        ad.action = act
        if ident is not None:
            ad.action_slot = next(s for s in act.slots if s.identifier == ident)
    keyed = 0
    try:
        for i, l in enumerate(legs):
            for k in ("thigh", "calf", "foot") if keys[i] else ():
                pb = obj.pose.bones[l[k]]
                mode, prev = pb.rotation_mode, None
                prop = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}.get(mode, "rotation_euler")
                for f, fr in enumerate(frames):
                    m = keys[i][f][k].to_3x3().normalized()
                    if mode in ("QUATERNION", "AXIS_ANGLE"):
                        q = m.to_quaternion()
                        if prev is not None and prev.dot(q) < 0:
                            q.negate()                      # the short way round between two keys
                        prev = q
                        if mode == "QUATERNION":
                            pb.rotation_quaternion = q
                        else:
                            axis, angle = q.to_axis_angle()
                            pb.rotation_axis_angle = (angle, *axis)
                    else:
                        prev = m.to_euler(mode, prev) if prev is not None else m.to_euler(mode)
                        pb.rotation_euler = prev
                    if pb.keyframe_insert(prop, frame=fr):
                        keyed += 1
        sc.frame_set(lo)
        after = _read(obj, legs, frames)
    finally:
        sc.frame_set(was)
    for i, p in enumerate(plans):
        done = _slide([r["at"] for r in after[i]], p["spans"], step, p["path"])
        for sp, s in zip(out["legs"][i]["spans"], done):
            sp["slideAfter"] = _r(s)
    out.update(sim)
    short = [(l["foot"], s["frameStart"], s["frameEnd"], s["shortBy"]) for l in out["legs"] for s in l["spans"] if s.get("shortBy")]
    if short:
        f = max(short, key=lambda t: t[3])
        out["note"] = ("%s cannot reach its place over frames %d-%d by %.3g units with the leg at full stretch: lower the hips there, or "
                       "shorten the step" % f)
    out.update({"written": keyed > 0, "action": act.name, "keyedFrames": len(frames), "keys": keyed,
                "frameRestored": sc.frame_current == was})
    return out


OPS = {"anim_foot_lock": op_anim_foot_lock}
