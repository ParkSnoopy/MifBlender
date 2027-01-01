# Copyright 2026 Mifsopo. All Rights Reserved.
"""Construct 3 projects on disk: a saved folder project (project.c3proj and its JSON
files) read and changed with no editor running, and a .c3p (the same tree, zipped) read. This is the only route to events:
the editor's SDK adds them and reads none back. Every write goes through mif_map2d.kit: journalled, read back, undoable.

The shapes were measured on 60 folder projects saved by editor releases r184 to r506 (2026-12-28): one format version, 1;
each listed name is a file at its lowercased path; files are UTF-8, tab-indented, CRLF, with no last newline, and
json.dumps writes all 108 event sheets and 60 project files back byte for byte. No function raises.
"""
import json
import os
import re
import secrets
import zipfile

from mif_map2d import kit

FORMAT = 1
SECTIONS = ("objectTypes", "families", "layouts", "eventSheets", "timelines", "flowcharts")
VAR_TYPES = ("number", "string", "boolean")
# event type -> (the keys it must be given, {the keys that are filled in when left out: value})
EVENTS = {
    "comment": (("text",), {}),
    "include": (("includeSheet",), {}),
    "variable": (("name", "type"), {"initialValue": None, "comment": "", "isStatic": False, "isConstant": False}),
    "group": (("title",), {"disabled": False, "description": "", "isActiveOnStart": True, "children": []}),
    "block": ((), {"conditions": [], "actions": []}),
    "function-block": (("functionName",), {
        "functionDescription": "", "functionCategory": "", "functionReturnType": "none", "functionCopyPicked": False,
        "functionIsAsync": False, "functionParameters": [], "conditions": [], "actions": []}),
}
EVENTS["custom-ace-block"] = (("aceType", "aceName", "objectClass"), EVENTS["function-block"][1])
OPTIONAL = {"comment": ("background-color", "text-color"), "block": ("children", "isOrBlock"), "group": (),
            "function-block": ("children", "bookmark"), "custom-ace-block": ("children",), "variable": (), "include": ()}
NO_SID = ("comment", "include")


def _fail(msg, **more):
    return dict({"ok": False, "ran": False, "error": msg}, **more)


class _Project:
    """The project's files by lowercased path, from a folder or a .c3p."""

    def __init__(self, path):
        if not isinstance(path, str) or not path.strip():
            raise ValueError("project is the folder that holds project.c3proj, or a .c3p file")
        path = os.path.abspath(path)
        if os.path.basename(path).lower() == "project.c3proj":
            path = os.path.dirname(path)
        self.path, self.zip = path, None
        if os.path.isfile(path):
            self.zip = zipfile.ZipFile(path)
            self.names = {n.lower(): n for n in self.zip.namelist()}
        elif not os.path.isfile(os.path.join(path, "project.c3proj")):
            raise ValueError("%s holds no project.c3proj: save the project as a folder in Construct (Menu > Project > Save "
                             "as > Save as project folder), or name a .c3p" % path)
        self.doc = self.json("project.c3proj")
        if self.doc.get("projectFormatVersion") != FORMAT:
            raise ValueError("project format version %r; this reads version %d" % (self.doc.get("projectFormatVersion"), FORMAT))

    def bytes(self, rel):
        if self.zip:
            real = self.names.get(rel.lower())
            if real is None:
                raise ValueError("the .c3p holds no %s" % rel)
            return self.zip.read(real)
        data = kit.read_bytes(os.path.join(self.path, *rel.split("/")))
        if data is None:
            raise ValueError("%s does not read in %s" % (rel, self.path))
        return data

    def json(self, rel):
        try:
            v = json.loads(self.bytes(rel).decode("utf-8-sig"))
        except ValueError as exc:
            raise ValueError("%s: %s" % (rel, exc))
        if not isinstance(v, dict):
            raise ValueError("%s is not a JSON object" % rel)
        return v

    def listed(self, section):
        """[(name, relative path)] of a section, folders included."""
        def walk(node, path):
            for n in node.get("items") or []:
                n = n if isinstance(n, str) else n.get("name", "")
                yield n, "/".join([section] + path + [n]).lower().replace(section.lower(), section, 1) + ".json"
            for s in node.get("subfolders") or []:
                yield from walk(s, path + [s.get("name", "")])
        return list(walk(self.doc.get(section) or {}, []))

    def rel(self, section, name):
        rows = self.listed(section)
        for n, rel in rows:
            if n.lower() == str(name).lower():
                return n, rel
        raise ValueError("no %s named %r; the project has %s" % (section, name, ", ".join(n for n, _ in rows[:40]) or "none"))


def _walk(events, depth=0):
    for e in events:
        yield e, depth
        yield from _walk(e.get("children") or [], depth + 1)


def _params(p):
    if isinstance(p, dict):
        return ", ".join("%s=%s" % (k, v if isinstance(v, str) else json.dumps(v)) for k, v in p.items())
    return ", ".join(v if isinstance(v, str) else json.dumps(v) for v in p or [])


def _ace(a):
    if a.get("type") == "comment":
        return "// %s" % a.get("text", "")
    if a.get("type") == "script":
        s = a.get("script")
        return "script: %s" % ("\n".join(s) if isinstance(s, list) else s)
    who = a.get("objectClass", "")
    if "callFunction" in a:
        out = "Functions: %s(%s)" % (a["callFunction"], _params(a.get("parameters")))
    elif "customAction" in a:
        out = "%s: %s(%s)" % (who, a["customAction"], _params(a.get("parameters")))
    else:
        out = "%s%s: %s(%s)" % (who, "." + a["behaviorType"] if a.get("behaviorType") else "", a.get("id"),
                                _params(a.get("parameters")))
    return ("not " if a.get("isInverted") else "") + out + (" [disabled]" if a.get("disabled") else "")


def _row(e, depth):
    kind = e.get("eventType")
    r = {"sid": e.get("sid"), "depth": depth, "type": kind}
    if kind == "comment":
        r["text"] = e.get("text")
    elif kind == "include":
        r["text"] = "include %s" % e.get("includeSheet")
    elif kind == "variable":
        r["text"] = "%s%s %s = %s" % ("constant " if e.get("isConstant") else "static " if e.get("isStatic") else "",
                                      e.get("type"), e.get("name"), e.get("initialValue"))
        if e.get("comment"):
            r["comment"] = e["comment"]
    elif kind == "group":
        r["text"] = "group %s%s" % (e.get("title"), "" if e.get("isActiveOnStart", True) else " (inactive on start)")
    else:
        if kind in ("function-block", "custom-ace-block"):
            r["text"] = "%s %s(%s)" % ("function" if kind == "function-block" else "%s %s:" % (e.get("aceType"), e.get("objectClass")),
                                       e.get("functionName") or e.get("aceName"),
                                       ", ".join(str(p.get("name")) for p in e.get("functionParameters") or []))
        r["if"] = [_ace(c) for c in e.get("conditions") or []]
        r["do"] = [_ace(a) for a in e.get("actions") or []]
        if e.get("isOrBlock"):
            r["any"] = True
    if e.get("disabled"):
        r["disabled"] = True
    return r


def info(project):
    try:
        p = _Project(project)
        types = []
        for name, rel in p.listed("objectTypes"):
            t = p.json(rel)
            types.append({"name": name, "plugin": t.get("plugin-id"),
                          "behaviors": [b.get("name") for b in t.get("behaviorTypes") or []],
                          "variables": [v.get("name") for v in t.get("instanceVariables") or []]})
        layouts = []
        for name, rel in p.listed("layouts"):
            y = p.json(rel)
            count = [0]

            def layer(v):
                count[0] += len(v.get("instances") or [])
                return {"name": v.get("name"), **({"subLayers": [layer(s) for s in v["subLayers"]]} if v.get("subLayers") else {})}
            layers = [layer(v) for v in y.get("layers") or []]
            layouts.append({"name": name, "eventSheet": y.get("eventSheet"), "width": y.get("width"), "height": y.get("height"),
                            "layers": layers, "instances": count[0]})
        sheets = []
        for name, rel in p.listed("eventSheets"):
            ev = [e for e, _d in _walk(p.json(rel).get("events") or [])]
            sheets.append({"name": name, "events": len(ev), "functions": [e["functionName"] for e in ev if e.get("functionName")],
                           "includes": [e.get("includeSheet") for e in ev if e.get("eventType") == "include"]})
        d = p.doc
        out = {"ok": True, "project": p.path, "form": "c3p" if p.zip else "folder", "name": d.get("name"),
               "savedWithRelease": d.get("savedWithRelease"), "viewport": [d.get("viewportWidth"), d.get("viewportHeight")],
               "firstLayout": d.get("firstLayout"), "objectTypes": types,
               "families": [{"name": n, "members": p.json(r).get("members")} for n, r in p.listed("families")],
               "layouts": layouts, "eventSheets": sheets,
               "addons": [{"type": a.get("type"), "id": a.get("id"), "author": a.get("author")} for a in d.get("usedAddons") or []]}
        if not p.zip:
            out["mode"], out["modeReason"] = kit.write_mode(p.path)
        return out
    except (OSError, ValueError, KeyError, TypeError, AttributeError, zipfile.BadZipFile) as exc:
        return _fail("the project does not read: %s" % exc)


def events_read(project, sheet=None, find=None, sid=None, offset=0, limit=100, raw=False):
    if not isinstance(offset, int) or offset < 0 or not isinstance(limit, int) or not 1 <= limit <= 2000:
        return _fail("offset is 0 or more and limit is 1 to 2000")
    try:
        p = _Project(project)
        sheets = p.listed("eventSheets")
        if sheet is not None:
            sheets = [p.rel("eventSheets", sheet)]
        if not sheets:
            return _fail("the project has no event sheet")
        rows, scanned = [], 0
        for name, rel in sheets:
            for n, (e, depth) in enumerate(_walk(p.json(rel).get("events") or [])):
                scanned += 1
                if sid is not None and e.get("sid") != sid:
                    continue
                r = dict({"sheet": name, "n": n + 1}, **_row(e, depth))
                if find and str(find).lower() not in json.dumps(r, ensure_ascii=False).lower():
                    continue
                if raw:
                    r["event"] = e
                rows.append(r)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, zipfile.BadZipFile) as exc:
        return _fail("the events do not read: %s" % exc)
    out = {"ok": True, "sheets": [n for n, _r in sheets], "eventsScanned": scanned, "matched": len(rows),
           "events": rows[offset:offset + limit]}
    if sid is not None and not rows:
        return _fail("no event with sid %s in %s" % (sid, ", ".join(out["sheets"])))
    if offset + limit < len(rows):
        out["nextOffset"] = offset + limit
    return out


def _dump(doc, like=b"\r\n"):
    text = json.dumps(doc, indent="\t", ensure_ascii=False)
    return (text.replace("\n", "\r\n") if b"\r\n" in like else text).encode("utf-8")


class _Known:
    """What the project already holds, which new events are checked against."""

    def __init__(self, p):
        self.sids, self.functions, self.used, self.globals = set(), {}, {}, set()
        self.types = {"System": None, p.doc.get("functionsName") or "Functions": None}
        for section in ("objectTypes", "families"):
            for name, rel in p.listed(section):
                t = p.json(rel)
                self.types[name] = {b.get("name") for b in t.get("behaviorTypes") or []}
                self._sids(t)
        for name, rel in p.listed("families"):                # a member has its family's behaviors
            f = p.json(rel)
            for m in f.get("members") or []:
                if self.types.get(m) is not None:
                    self.types[m] |= self.types[name]
        for _n, rel in p.listed("layouts"):
            self._sids(p.json(rel))
        self._sids(p.doc)
        self.sheets = {n for n, _r in p.listed("eventSheets")}
        for _n, rel in p.listed("eventSheets"):
            doc = p.json(rel)
            self._sids(doc)
            self.learn(doc.get("events") or [])
            self.globals |= {e.get("name", "").lower() for e in doc.get("events") or [] if e.get("eventType") == "variable"}

    def _sids(self, v):
        if isinstance(v, dict):
            if isinstance(v.get("sid"), int):
                self.sids.add(v["sid"])
            for x in v.values():
                self._sids(x)
        elif isinstance(v, list):
            for x in v:
                self._sids(x)

    def learn(self, events):
        for e, _d in _walk(events):
            if e.get("eventType") == "function-block":
                self.functions[e.get("functionName")] = len(e.get("functionParameters") or [])
            for part in ("conditions", "actions"):
                for a in e.get(part) or []:
                    if a.get("id"):
                        self.used.setdefault((part, a["id"], bool(a.get("behaviorType"))), set()).add(
                            tuple(sorted(a.get("parameters") or {})))

    def sid(self):
        while True:
            n = 10 ** 14 + secrets.randbelow(9 * 10 ** 14)
            if n not in self.sids:
                self.sids.add(n)
                return n


def _make_ace(a, part, known, where, problems, unseen):
    def bad(msg):
        problems.append("%s: %s" % (where, msg))
        return a
    if not isinstance(a, dict):
        return bad("each entry is an object")
    if a.get("type") in ("comment", "script"):
        if part == "conditions":
            return bad("a %s goes in actions" % a["type"])
        key = "text" if a["type"] == "comment" else "script"
        if set(a) - {"type", key, "language"} or key not in a:
            return bad("a %s holds type and %s" % (a["type"], key))
        return a
    if "sid" in a:
        return bad("sid is given out here; leave it out")
    kinds = [k for k in ("id", "callFunction", "customAction") if k in a]
    if len(kinds) != 1 or (kinds[0] != "id" and part == "conditions"):
        return bad("name one of id%s" % (", callFunction or customAction" if part == "actions" else ""))
    extra = set(a) - {"id", "callFunction", "customAction", "customActionObjectClass", "objectClass", "behaviorType",
                      "parameters", "isInverted", "disabled"}
    if extra:
        return bad("unknown key %s" % ", ".join(sorted(extra)))
    if kinds[0] == "callFunction":
        n, args = known.functions.get(a["callFunction"]), a.get("parameters") or []
        if n is None:
            return bad("no function named %r; the project has %s" % (a["callFunction"], ", ".join(sorted(map(str, known.functions))) or "none"))
        if not isinstance(args, list) or len(args) != n:
            return bad("%s takes %d parameters, as a list" % (a["callFunction"], n))
    else:
        cls = a.get("objectClass")
        if cls not in known.types:
            return bad("no object type or family named %r (System and Functions are the built-in ones)" % (cls,))
        if a.get("behaviorType") and a["behaviorType"] not in (known.types[cls] or ()):
            return bad("%s has no behavior named %r; it has %s" % (cls, a["behaviorType"], ", ".join(sorted(known.types[cls] or ())) or "none"))
        if kinds[0] == "id":
            if not isinstance(a.get("parameters", {}), dict):
                return bad("parameters is {name: value}")
            seen = known.used.get((part, a["id"], bool(a.get("behaviorType"))))
            mine = tuple(sorted(a.get("parameters") or {}))
            if seen is None:
                unseen.add("%s %s" % (part[:-1], a["id"]))
            elif mine not in seen:
                return bad("%s takes %s in this project, not %s" % (a["id"], " or ".join(
                    "(" + ", ".join(s) + ")" for s in sorted(seen)), "(" + ", ".join(mine) + ")"))
    out = {k: a[k] for k in ("id", "callFunction", "customAction", "objectClass", "customActionObjectClass") if k in a}
    out["sid"] = known.sid()
    out.update({k: a[k] for k in ("behaviorType", "parameters", "isInverted", "disabled") if k in a and a[k] not in (None, False)})
    return out


def _make(events, known, where, problems, unseen):
    out = []
    for i, e in enumerate(events if isinstance(events, list) else []):
        at = "%s[%d]" % (where, i)
        kind = e.get("eventType") if isinstance(e, dict) else None
        if kind not in EVENTS:
            problems.append("%s.eventType is one of %s, not %r" % (at, ", ".join(EVENTS), kind))
            continue
        need, fill = EVENTS[kind]
        missing = [k for k in need if not isinstance(e.get(k), str) or (k != "text" and not e[k])]
        extra = set(e) - {"eventType"} - set(need) - set(fill) - set(OPTIONAL[kind])
        if missing or extra:
            problems.append("%s: a %s %s" % (at, kind, "needs %s" % ", ".join(missing) if missing else "takes no %s%s" % (
                ", ".join(sorted(extra)), " (sids are given out here)" if "sid" in extra else "")))
            continue
        new = dict({"eventType": kind}, **{k: e[k] for k in need})
        new.update({k: e.get(k, v) for k, v in fill.items() if k != "children"})
        if kind == "variable":
            if e["type"] not in VAR_TYPES:
                problems.append("%s.type is one of %s" % (at, ", ".join(VAR_TYPES)))
            if not re.match(r"^\w+$", e["name"]):
                problems.append("%s.name %r: letters, digits and _ only" % (at, e["name"]))
            v = new["initialValue"]
            v = {"number": "0", "string": "", "boolean": "false"}.get(e["type"]) if v is None else v
            new["initialValue"] = ("true" if v else "false") if isinstance(v, bool) else str(v)
            if e["type"] == "boolean" and new["initialValue"] not in ("true", "false"):
                problems.append("%s.initialValue is true or false" % at)
        if kind == "custom-ace-block" and e["objectClass"] not in known.types:
            problems.append("%s: no object type or family named %r" % (at, e["objectClass"]))
        if kind == "include" and e["includeSheet"] not in known.sheets:
            problems.append("%s: no event sheet named %r" % (at, e["includeSheet"]))
        for part in ("conditions", "actions"):
            if part in new:
                if not isinstance(new[part], list):
                    problems.append("%s.%s is a list" % (at, part))
                    new[part] = []
                new[part] = [_make_ace(a, part, known, "%s.%s[%d]" % (at, part, k), problems, unseen) for k, a in enumerate(new[part])]
        if kind not in NO_SID:
            new["sid"] = known.sid()
        for k in OPTIONAL[kind]:
            if k != "children" and k in e:
                new[k] = e[k]
        if kind == "group" or e.get("children"):
            if not isinstance(e.get("children", []), list):
                problems.append("%s.children is a list" % at)
            new["children"] = _make(e.get("children") or [], known, at + ".children", problems, unseen)
        out.append(new)
    return out


def _find(events, sid):
    """(list that holds the event, its place) or None."""
    for i, e in enumerate(events):
        if e.get("sid") == sid:
            return events, i
        hit = _find(e.get("children") or [], sid)
        if hit:
            return hit
    return None


def events_write(project, sheet, events=None, under=None, after=None, remove=None, create=False, dry_run=False):
    events, remove = events or [], remove or []
    if not isinstance(events, list) or not isinstance(remove, list) or not (events or remove or create):
        return _fail("events is a list of events and remove a list of sids; give at least one")
    if under is not None and after is not None:
        return _fail("give under (last in that group or block) or after (right behind that event), not both")
    if not isinstance(sheet, str) or not re.match(r"^[^\\/:*?\"<>|\x00-\x1f]{1,100}$", sheet) or sheet.strip(". ") != sheet:
        return _fail("sheet %r is not an event sheet's name" % (sheet,))
    try:
        p = _Project(project)
        if p.zip:
            return _fail("a .c3p is read only here: save the project as a folder in Construct to write to it")
        pin = kit.Pin("construct", "MIF_CONSTRUCT_PROJECT")
        pin.root = p.path
        known = _Known(p)
        files = {}
        if create:
            if any(sheet.lower() == n.lower() for n in known.sheets):
                return _fail("the project already has an event sheet named %s" % sheet)
            if kit.write_mode(p.path)[0] == "scratch" and not sheet.startswith("mif_"):
                return _fail("scratch mode makes only sheets named mif_...; a person writes {\"writeMode\": \"full\"} to %s in "
                             "the project folder to allow others. Nothing was written" % kit.MODE_FILE, refusedRule="scratch")
            rel = "eventSheets/%s.json" % sheet.lower()
            doc, like = {"name": sheet, "events": [], "sid": known.sid()}, b"\r\n"
            known.sheets.add(sheet)
            project_bytes = p.bytes("project.c3proj")
            if _dump(p.doc, project_bytes) != project_bytes:
                return _fail("project.c3proj would not be written back unchanged, so it is left alone")
            p.doc.setdefault("eventSheets", {"items": [], "subfolders": []})["items"].append(sheet)
            files[os.path.join(p.path, "project.c3proj")] = _dump(p.doc, project_bytes)
        else:
            sheet, rel = p.rel("eventSheets", sheet)
            like = p.bytes(rel)
            doc = p.json(rel)
            if _dump(doc, like) != like:
                return _fail("%s would not be written back unchanged, so it is left alone" % rel)
        full = os.path.join(p.path, *rel.split("/"))
        refused = kit.may_write(pin, full, creating=create)
        if refused:
            return refused
        for s in remove:
            hit = _find(doc["events"], s)
            if not hit:
                return _fail("no event with sid %s in %s; nothing was written" % (s, sheet))
            del hit[0][hit[1]]
        problems, unseen = [], set()
        if remove:                                            # what was taken out no longer holds its name
            old, known.functions, known.globals = known.functions, {}, set()
            for n, r in p.listed("eventSheets"):
                rest = doc["events"] if n == sheet else p.json(r).get("events") or []
                known.functions.update({e.get("functionName"): old.get(e.get("functionName"), 0) for e, _d in _walk(rest)
                                        if e.get("eventType") == "function-block"})
                known.globals |= {e.get("name", "").lower() for e in rest if e.get("eventType") == "variable"}
        names = {n.lower() for n in known.functions if n}
        fresh = [e for e, _d in _walk([e for e in events if isinstance(e, dict)]) if e.get("eventType") == "function-block"]
        for e in fresh:
            n = str(e.get("functionName"))
            if n.lower() in names:
                problems.append("a function named %s is already in the project" % n)
            names.add(n.lower())
            known.functions[n] = len(e.get("functionParameters") or [])       # the call's own events may call it
        if under is None and (after is None or any(e.get("sid") == after for e in doc["events"])):
            for e in events:
                if isinstance(e, dict) and e.get("eventType") == "variable" and str(e.get("name")).lower() in known.globals:
                    problems.append("a global variable named %s is already in the project" % e.get("name"))
        new = _make(events, known, "events", problems, unseen)
        if problems:
            return _fail("%s. Nothing was written" % problems[0], problems=problems[:50])
        target, at = doc["events"], len(doc["events"])
        if under is not None or after is not None:
            hit = _find(doc["events"], under if under is not None else after)
            if not hit:
                return _fail("no event with sid %s in %s; nothing was written" % (under if under is not None else after, sheet))
            if after is not None:
                target, at = hit[0], hit[1] + 1
            else:
                e = hit[0][hit[1]]
                if e.get("eventType") in ("variable", "comment", "include"):
                    return _fail("a %s holds no events under it" % e.get("eventType"))
                target = e.setdefault("children", [])
                at = len(target)
        target[at:at] = new
        files[full] = _dump(doc, like)
        rows = [_row(e, d) for e, d in _walk(new)]
        out = {"ok": True, "sheet": sheet, "path": rel, "added": len(rows), "removed": len(remove), "events": rows[:200]}
        if unseen:
            out["unseenIds"] = sorted(unseen)
            out["unseenNote"] = ("no event of this project uses these ids, so they and their parameters are not checked: "
                                 "Construct refuses the whole project when an id or a parameter does not exist")
        if dry_run:
            return dict(out, dryRun=True)
        res = kit.commit(pin, "construct_events_write", files, "%s: %d added, %d removed" % (sheet, len(rows), len(remove)))
        if not res.get("ok"):
            return res
        return dict(res, **out, note="reopen the project in Construct to see it; an editor that has it open does not reread "
                                     "the files, and its next save writes over them")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, zipfile.BadZipFile) as exc:
        return _fail("nothing was written: %s" % exc)


def undo(project):
    try:
        p = _Project(project)
        if p.zip:
            return _fail("a .c3p is never written, so there is nothing to undo")
        pin = kit.Pin("construct", "MIF_CONSTRUCT_PROJECT")
        pin.root = p.path
        return kit.undo_last(pin)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        return _fail(str(exc))
