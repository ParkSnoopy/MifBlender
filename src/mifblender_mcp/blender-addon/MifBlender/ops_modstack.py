"""The modifier stack measured - what each modifier adds and how long it takes to evaluate (2026-11-29).

WHAT THIS IS FOR. list_modifiers says what is stacked and add_modifier / set_modifier / apply_modifier edit it; none
said which modifier makes a mesh heavy or slow. A Subdivision Surface at level 3 under an Array multiplies; a Boolean
with the EXACT solver can take most of a frame's evaluation. modifier_cost evaluates the stack one modifier at a time
and replies the counts after each and the time each step took.

HOW, AND WHY ON A COPY. The object is copied with its own mesh and its own modifier stack (2026-12-28: with the mesh shared,
tagging the copy made Blender evaluate the user's whole stack again at every step - 3.8 s for a base of 3,968 triangles),
the copy linked to the scene, every one of the copy's modifiers turned off in the viewport, then turned back on one at
a time from the top, the copy re-evaluated (update_tag DATA, depsgraph update) after each. The user's object, its
modifiers' toggles and its mesh are never written; the copy is removed in a finally.

UNITS AND SOURCES. Counts are exact, read off the evaluated mesh (vertices, edges, faces, loop triangles). Times are
wall-clock milliseconds on this machine (time.perf_counter round the depsgraph update), the median of `repeat` runs:
compare them within one reply, not across machines. A simulation modifier (cloth, soft body, fluid, dynamic paint) is
measured on the copy's own empty cache at the current frame - the cost of one simulated step is not that, and its row
says so.

A TIME BUDGET (2026-12-28). Nothing can stop Blender inside one modifier, and every step evaluates the stack above it again:
a Subdivision, a voxel Remesh and a node group held Blender for 362 s while its caller had given up at 180. So before each
step its time is foretold - the stack as measured so far plus the time Blender itself noted for this modifier when it last
evaluated the object (Modifier.execution_time, on the evaluated object) - and a step that would pass budgetSeconds is not
started. Its row carries Blender's own figure instead.

DATA PATH. obj -> obj.copy() and its mesh copied, linked to scene.collection -> modifiers' show_viewport toggled on the copy ->
evaluated_depsgraph_get().update(), and one read of the mesh -> copy.evaluated_get(dg).to_mesh() counted -> to_mesh_clear -> the copy removed.
"""
from __future__ import annotations

import statistics
import time

import bpy

from .ops_common import MifOpError, get_object, reject_unknown, take, take_bool, take_float, take_int
from .ops_common import own_layers, remove_objects

_TAIL = "NOTHING was measured."
_SIM_TYPES = ("CLOTH", "SOFT_BODY", "FLUID", "DYNAMIC_PAINT", "COLLISION", "PARTICLE_SYSTEM", "OCEAN")

MODIFIER_COST_PARAMS = ("object", "name", "repeat", "includeHidden", "budgetSeconds")


def _last_times(obj):
    """{modifier name: the milliseconds Blender noted when it last evaluated it on this object}, read off the evaluated object;
    a modifier it has not run (off in the viewport) is left out."""
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    out = {}
    for m in ev.modifiers:
        seconds = getattr(m, "execution_time", 0.0) or 0.0
        if seconds > 0.0:
            out[m.name] = seconds * 1000.0
    return out


def _evaluate(tmp, repeat, until):
    """(counts of the copy's evaluated mesh, the median milliseconds of up to `repeat` depsgraph updates, how many ran: another
    one starts only while it would end before `until`). Read only on the user's data: the copy is the only thing tagged."""
    times = []
    dg = bpy.context.evaluated_depsgraph_get()
    for _ in range(repeat):
        if times and time.perf_counter() + max(times) / 1000.0 > until:
            break
        tmp.update_tag(refresh={"DATA"})
        t0 = time.perf_counter()
        dg.update()
        # a Subdivision at the end of the stack runs only when its mesh is read (performance_profile has the figures):
        # without the read, level 4 on a ball timed at 0 ms for 575,328 new triangles
        len(tmp.evaluated_get(dg).data.vertices)
        times.append((time.perf_counter() - t0) * 1000.0)
    ev = tmp.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        me.calc_loop_triangles()
        counts = {"vertices": len(me.vertices), "edges": len(me.edges), "faces": len(me.polygons),
                  "triangles": len(me.loop_triangles)}
    finally:
        ev.to_mesh_clear()
    return counts, statistics.median(times), len(times)


def op_modifier_cost(params):
    """What each modifier on a mesh object's stack adds and costs: the stack evaluated one modifier at a time from the
    top, on a copy, with the counts after each step and the time each step took. Read only.

    params:
      object (str)          required, a mesh object with at least one modifier
      repeat (int)          evaluations timed per step, 1-20, default 3 (the median is replied)
      includeHidden (bool)  also measure modifiers turned off in the viewport, as if on (default false: they are
                            listed, measured false, and add nothing - which is what the viewport and an export with
                            viewport settings get)
      budgetSeconds (float) how long the measuring may take, 1-3600, default 30. A step that would pass it is not started: its
                            row is measured false with lastEvaluationMs, the time Blender noted when it last evaluated that
                            modifier, and stoppedForTime names the first of them. One step always runs to its end, so a stack whose first
                            evaluation is unknown can still pass the budget by that one step
    Reply: base (the mesh before any modifier), steps (per modifier in stack order: name, type, showViewport,
    measured, the counts after it, addedVertices / addedFaces / addedTriangles against the step before, stackMs (the
    stack down to it), ms (that less the stack above it) and shareOfTime), final, totalMs, heaviest (the step with the most ms), largestGrowth (the most added triangles), and
    timingNote. Counts are exact; times are wall-clock milliseconds on this machine.
    """
    reject_unknown(params, MODIFIER_COST_PARAMS, "modifier_cost")
    obj = get_object(take(params, "object", "name", required=True, kind=str))
    if obj.type != "MESH":
        raise MifOpError("'%s' is a %s; modifier_cost measures a mesh object's stack by its evaluated mesh. %s"
                         % (obj.name, obj.type, _TAIL))
    if obj.mode != "OBJECT":
        raise MifOpError("'%s' is in %s mode - the stack evaluates edit-mode data differently. Leave it first. %s"
                         % (obj.name, obj.mode, _TAIL))
    repeat = take_int(params, "repeat", default=3)
    if not 1 <= repeat <= 20:
        raise MifOpError("repeat must be 1-20, got %d. %s" % (repeat, _TAIL))
    include_hidden = take_bool(params, "includeHidden", default=False)
    budget = take_float(params, "budgetSeconds", default=30.0)
    if not 1.0 <= budget <= 3600.0:
        raise MifOpError("budgetSeconds must be 1-3600, got %g. %s" % (budget, _TAIL))
    if not len(obj.modifiers):
        raise MifOpError("'%s' has no modifiers, so there is no stack to measure. %s" % (obj.name, _TAIL))
    shown = [bool(m.show_viewport) for m in obj.modifiers]
    began = time.perf_counter()
    until = began + budget
    last = _last_times(obj)
    stopped = None
    tmp = obj.copy()
    own_mesh = tmp.data = own_layers(obj.data.copy())
    bpy.context.scene.collection.objects.link(tmp)
    try:
        mods = list(tmp.modifiers)
        for m in mods:
            m.show_viewport = False
        prev, base_ms, _ran = _evaluate(tmp, repeat, until)
        base = dict(prev)
        prev_ms = base_ms
        steps = []
        for i, m in enumerate(mods):
            row = {"index": i, "modifier": m.name, "type": m.type, "showViewport": shown[i]}
            if not (shown[i] or include_hidden):
                row.update(measured=False, note="off in the viewport - adds nothing; includeHidden measures it")
                steps.append(row)
                continue
            known = last.get(m.name)
            if stopped is None and time.perf_counter() + (prev_ms + (known or 0.0)) / 1000.0 > until:
                stopped = m.name
            if stopped is not None:
                row.update(measured=False, lastEvaluationMs=None if known is None else round(known, 3),
                           note="not measured: this step would pass budgetSeconds" if stopped == m.name
                           else "not measured: the budget ended at '%s', above it" % stopped)
                steps.append(row)
                continue
            m.show_viewport = True
            counts, ms, ran = _evaluate(tmp, repeat, until)
            if ran < repeat:
                row["evaluations"] = ran
            row.update(measured=True, after=counts,
                       addedVertices=counts["vertices"] - prev["vertices"],
                       addedFaces=counts["faces"] - prev["faces"],
                       addedTriangles=counts["triangles"] - prev["triangles"],
                       ms=round(max(0.0, ms - prev_ms), 3), stackMs=round(ms, 3))
            if m.type in _SIM_TYPES:
                row["simulationNote"] = ("measured on the copy's own empty cache at the current frame; one simulated "
                                         "step costs more")
            steps.append(row)
            prev, prev_ms = counts, ms
    finally:
        remove_objects([tmp])
        if own_mesh.users == 0:
            bpy.data.meshes.remove(own_mesh)
    measured = [s for s in steps if s.get("measured")]
    total = sum(s["ms"] for s in measured)
    for s in measured:
        s["shareOfTime"] = round(s["ms"] / total, 4) if total > 0 else None
    out = {"object": obj.name, "modifierCount": len(steps), "measuredCount": len(measured), "repeat": repeat,
           "includeHidden": include_hidden, "base": base, "steps": steps, "final": prev,
           "budgetSeconds": budget, "elapsedSeconds": round(time.perf_counter() - began, 2), "stoppedForTime": stopped,
           "totalMs": round(total, 3), "baseMs": round(base_ms, 3),
           "timingNote": ("wall-clock milliseconds on this machine, the median of %d evaluation(s) of the stack down to "
                          "each step (stackMs), less the stack before it (ms); compare steps within this reply" % repeat)}
    if measured:
        h = max(measured, key=lambda s: (s["ms"], -s["index"]))
        g = max(measured, key=lambda s: (s["addedTriangles"], -s["index"]))
        out["heaviest"] = {"modifier": h["modifier"], "ms": h["ms"]}
        out["largestGrowth"] = {"modifier": g["modifier"], "addedTriangles": g["addedTriangles"]}
    else:
        out["heaviest"] = None
        out["largestGrowth"] = None
        if stopped is None:
            out["note"] = "every modifier is off in the viewport; includeHidden true measures them"
    if stopped is not None:
        out["warning"] = ("the measuring stopped before '%s' to stay within %g s, so final, totalMs, heaviest and largestGrowth cover the "
                          "steps above it only. Blender's last evaluation of the whole stack took %.1f s; a larger budgetSeconds measures "
                          "the rest and holds Blender for about that long per step"
                          % (stopped, budget, sum(last.values()) / 1000.0))
    return out


OPS = {
    "modifier_cost": op_modifier_cost,
}
