"""A reply written without saying the same thing twice (2026-12-28, spec "Extend MifBridge tool responses: compact by default").

Every reply stays in the conversation and is read again on every later request. Six repeats were most of the big ones, measured on
7,885 replies out of real sessions: a batch whose rows all carry the same settings and the same warning, a list of element numbers
that only counts up, an "after" that says all of "before" again, and a 32-bit float printed with the 17 digits of a 64-bit one. Each is written shorter here and NOTHING IS LEFT
OUT - restore() gives the original back, and the test checks that it does:

  rows      {"results": [{"file": "a", X}, {"file": "b", X}, ...]}  ->  {"results": [{"file": "a"}, ...], "resultsEveryRow": {X}}
  partly    {"size": {"x": 1, "unit": "cm"}} in every row, x differing  ->  the row keeps {"x": 1}, EveryRow says {"unit": "cm"}
  spelled   {"path": "/G/Bin", "asset": "/G/Bin.Bin"} in every row      ->  {"path": "/G/Bin"}, EveryRow says "{path}.{path.name}"
  counting  [5014, 5015, ... 5273]                                  ->  "5014..5273"
  one       {"made": [{X, "path": "a"}]} in every row, X the same     ->  the row keeps [{"path": "a"}], EveryRow says [{X}]
  after     {"before": {A, B}, "after": {A, C}}                     ->  {"before": {A, B}, "after": {C}, "afterRest": "as before"}
  floats    0.30000001192092896                                     ->  0.3        (only when both are the same 32-bit float)

`ok` and `error` always stay in their row, and a failed row stands whole: EveryRow speaks for the rows without an error. Pure Python, no imports from the server.
"""
import re
import struct

EVERY = "EveryRow"
KEEP_IN_ROW = frozenset({"ok", "error", "name", "path", "object", "index"})
MIN_ROWS, MIN_SAVED, MIN_RUN = 3, 240, 12
REST = "as before"
_RUN = re.compile(r"^(-?\d+)\.\.(-?\d+)$")
_SPELLED = re.compile(r"\{(\w+)(\.name)?\}")          # {path} is the row's own path, {path.name} its last part without extension


def _size(v):
    if isinstance(v, str):
        return len(v) + 2
    if isinstance(v, dict):
        return 2 + sum(len(k) + 4 + _size(x) for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return 2 + sum(1 + _size(x) for x in v)
    return len(repr(v))


def _same(a, b):
    """Equal in value AND in type, all the way down: 1, 1.0 and true are three answers."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(map(_same, a, b))
    return a == b


def short_float(x):
    """The shortest text of the same 32-bit float, when x is exactly one; x itself otherwise."""
    if x != x or x in (float("inf"), float("-inf")) or len(repr(x)) < 11:
        return x
    try:
        raw = struct.pack("<f", x)
    except OverflowError:
        return x
    if struct.unpack("<f", raw)[0] != x:
        return x
    for digits in range(6, 10):
        y = float("%.*g" % (digits, x))
        if struct.pack("<f", y) == raw:
            return y
    return x


def numbers(v, schema):
    """An argument with each "5014..5273" written out, when its parameter takes a list of something other than text."""
    kinds = [schema or {}] + list((schema or {}).get("anyOf") or ()) + list((schema or {}).get("oneOf") or ())
    lists = [k for k in kinds if k.get("type") == "array"]
    if not lists or any((k.get("items") or {}).get("type") == "string" for k in lists):
        return v
    if isinstance(v, str):
        got = restore(v)
        return got if isinstance(got, list) else v
    if any(isinstance(x, str) and _RUN.match(x) for x in v):
        return [y for x in v for y in (restore(x) if isinstance(restore(x), list) and isinstance(x, str) else [x])]
    return v


def _failed(row):
    return bool(row.get("error")) or row.get("ok") is False


def _name(path):
    return re.split(r"[\\/]", path)[-1].split(".")[0]


def _texts(v, change):
    """v with change(text) for every text in it that is not a field name."""
    if isinstance(v, str):
        return change(v)
    if isinstance(v, dict):
        return {k: _texts(x, change) for k, x in v.items()}
    return [_texts(x, change) for x in v] if isinstance(v, list) else v


def _spells(v):
    """Whether v holds a text that already looks like {path}: such a field is never moved."""
    found = []
    _texts(v, lambda s: found.append(1) if _SPELLED.search(s) else None)
    return bool(found)


def _fill(v, row):
    def one(m):
        base = row.get(m.group(1))
        return m.group(0) if not isinstance(base, str) else _name(base) if m.group(2) else base
    return _texts(v, lambda s: _SPELLED.sub(one, s))


def _shared(rows):
    """What every row says the same: a whole field, or the part of a nested one."""
    out = {}
    for f, s in rows[0].items():
        if f in KEEP_IN_ROW or not all(f in r for r in rows) or _spells(s):
            continue
        if all(_same(r[f], s) for r in rows[1:]):
            out[f] = s
        elif all(isinstance(r[f], dict) for r in rows):
            part = _shared([r[f] for r in rows])
            if part:
                out[f] = part
        elif all(_one(r[f]) for r in rows):          # the one asset each file made: its settings are the row's settings
            part = _shared([r[f][0] for r in rows])
            if part:
                out[f] = [part]
    return out


def _one(v):
    return isinstance(v, list) and len(v) == 1 and isinstance(v[0], dict) and not _failed(v[0])


def _without(row, shared):
    out = {}
    for f, s in row.items():
        if f not in shared:
            out[f] = s
        elif not _same(s, shared[f]):
            out[f] = [_without(s[0], shared[f][0])] if isinstance(s, list) else _without(s, shared[f])
    return out


def _merge(row, shared):
    out = dict(row)
    for f, s in shared.items():
        mine = row.get(f)
        if isinstance(mine, dict) and isinstance(s, dict):
            out[f] = _merge(mine, s)
        elif _one(mine) and _one(s):
            out[f] = [_merge(mine[0], s[0])]
        else:
            out[f] = mine if f in row else s
    return out


def _spelled(rows):
    """{field: "{path}.{path.name}"} for the fields every row spells out of one other field, the base that saves most."""
    best, most = {}, 0
    for base, b in rows[0].items():
        if not isinstance(b, str) or not all(isinstance(r.get(base), str) and len(_name(r[base])) >= 3 for r in rows):
            continue
        found = {}
        for f, s in rows[0].items():
            if f == base or f in KEEP_IN_ROW or not all(f in r and not _spells(r[f]) for r in rows):
                continue
            pattern = None
            for r in rows:
                whole, name = r[base], _name(r[base])
                got = _texts(r[f], lambda t: t.replace(whole, "\0").replace(name, "{%s.name}" % base).replace("\0", "{%s}" % base))
                if (pattern is not None and not _same(got, pattern)) or not _spells(got) or not _same(_fill(got, r), r[f]):
                    break
                pattern = got
            else:
                found[f] = pattern
        saved = sum(sum(_size(r[f]) + len(f) + 4 for r in rows) - _size(p) - len(f) - 4 for f, p in found.items())
        if saved > most:
            best, most = found, saved
    return best


def compact(v):
    if isinstance(v, float):
        return short_float(v)
    if isinstance(v, list):
        if len(v) >= MIN_RUN and all(type(x) is int for x in v) and all(b - a == 1 for a, b in zip(v, v[1:])):
            return "%d..%d" % (v[0], v[-1])
        return [compact(x) for x in v]
    if not isinstance(v, dict):
        return v
    out = {}
    for k, x in v.items():
        x = out[k] = compact(x)
        if not (isinstance(x, list) and len(x) >= MIN_ROWS and all(isinstance(r, dict) for r in x)) or k + EVERY in v:
            continue
        good = [r for r in x if not _failed(r)]
        if len(good) < MIN_ROWS:
            continue
        shared = _shared(good)
        spelled = _spelled([_without(r, shared) for r in good])
        rows = [r if _failed(r) else {f: s for f, s in _without(r, shared).items() if f not in spelled} for r in x]
        shared = _merge(spelled, shared)           # a nested field can be shared in part and spelled in the rest
        if shared and sum(map(_size, x)) - sum(map(_size, rows)) - _size(shared) >= MIN_SAVED:
            out[k], out[k + EVERY] = rows, shared
    # AFTER SAYS WHAT CHANGED. Only when every field of before is still there, so a field missing from after is one that stayed
    was, now = out.get("before"), out.get("after")
    if isinstance(was, dict) and isinstance(now, dict) and "afterRest" not in v and was.keys() <= now.keys():
        changed = {f: s for f, s in now.items() if f not in was or not _same(s, was[f])}
        if _size(now) - _size(changed) >= MIN_SAVED:
            out["after"], out["afterRest"] = changed, REST
    return out


def restore(v):
    """compact()'s answer written out again (the floats stay short: they are the same 32-bit numbers)."""
    if isinstance(v, str):
        m = _RUN.match(v)
        return list(range(int(m.group(1)), int(m.group(2)) + 1)) if m and int(m.group(2)) - int(m.group(1)) >= MIN_RUN - 1 else v
    if isinstance(v, list):
        return [restore(x) for x in v]
    if not isinstance(v, dict):
        return v
    out = {}
    if v.get("afterRest") == REST and isinstance(v.get("before"), dict) and isinstance(v.get("after"), dict):
        v = {k: dict(v["before"], **x) if k == "after" else x for k, x in v.items() if k != "afterRest"}
    for k, x in v.items():
        base = k[:-len(EVERY)] if k.endswith(EVERY) else None
        if base and isinstance(v.get(base), list) and isinstance(x, dict):
            continue
        shared = v.get(k + EVERY)
        if isinstance(x, list) and isinstance(shared, dict):
            x = [r if _failed(r) else _merge(r, _fill(shared, r)) for r in x]
        out[k] = restore(x)
    return out
