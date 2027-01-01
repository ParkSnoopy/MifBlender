# Copyright 2026 Mifsopo. All Rights Reserved.
"""Read a flag from a ModuleScript's literal return table without running Luau."""
import math
import re

from mif_roblox import luau_syntax
from mif_roblox import save_audit as SA


def _quoted(source, token):
    """Read the original spelling. The audit tokenizer drops backslashes, so its text alone can change a key."""
    if token.q not in ("'", '"'):
        raise ValueError("line %d: expected a single- or double-quoted string" % token.line)
    if source[token.end - 1] != token.q:
        raise ValueError("line %d: the quoted string could not be read whole" % token.line)
    raw = source[token.pos + 1:token.end - 1]
    escapes = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v",
               "\\": "\\", "'": "'", '"': '"', "\n": "\n"}

    def decode(m):
        code = m.group(1)
        if code in escapes:
            return escapes[code].encode()
        if code.startswith("z"):
            return b""
        if code.startswith("x") and len(code) == 3:
            return bytes([int(code[1:], 16)])
        if code.startswith("u{"):
            return chr(int(code[2:-1], 16)).encode()
        if code.isdigit():
            return bytes([int(code)])
        raise ValueError("unknown escape")

    try:
        parts, at = [], 0
        for m in re.finditer(r"\\(x[0-9a-fA-F]{2}|u\{[0-9a-fA-F]+\}|[0-9]{1,3}|z[ \t\r\n\f\v]*|.)", raw, re.S):
            parts.extend((raw[at:m.start()].encode(), decode(m)))
            at = m.end()
        return (b"".join(parts) + raw[at:].encode()).decode()
    except (ValueError, OverflowError) as exc:
        raise ValueError("line %d: invalid escape or text in a quoted string" % token.line) from exc


def read(source, keypath):
    """A return table or a local table returned unchanged. Parse the whole module before trusting any field."""
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    err = luau_syntax.lex_check(source)
    if err:
        raise ValueError("line %d: %s" % (err["line"], err["message"]))
    tokens = SA.tokenize(source)
    tokens.append(SA.Tok("end", "end of source", source.count("\n") + 1))
    i = 0

    def fail(why, token=None):
        t = token or tokens[i]
        raise ValueError("line %d: %s" % (t.line, why))

    def accept(word):
        nonlocal i
        if tokens[i].kind != "str" and tokens[i].text == word:
            i += 1
            return True
        return False

    def need(word):
        if not accept(word):
            fail("expected %s, found %s" % (word, describe()))

    def describe():
        t = tokens[i]
        if t.kind == "str":
            return "an interpolated string" if t.q == "`" else "a string"
        if t.text == "...":
            return "a spread (...)"
        if t.text == "if":
            return "a condition (if)"
        if t.kind == "name":
            if t.text == "setmetatable":
                return "a metatable call (setmetatable)"
            if tokens[i + 1].text == "(":
                return "a call to %s" % t.text
            return "a variable (%s)" % t.text
        return t.text

    def literal():
        nonlocal i
        t = tokens[i]
        if accept("{"):
            fields = {}
            while not accept("}"):
                key = tokens[i]
                if accept("["):
                    if tokens[i].kind != "str":
                        fail("a computed key cannot be read, found %s" % describe())
                    name = _quoted(source, tokens[i])
                    i += 1
                    need("]")
                elif key.kind == "name":
                    name = key.text
                    i += 1
                else:
                    fail("expected a named table field, found %s" % describe())
                need("=")
                if name in fields:
                    fail("duplicate key %s in the table" % name, key)
                fields[name] = (tokens[i], literal())
                if accept("}"):
                    break
                if not (accept(",") or accept(";")):
                    fail("expected a field separator or }, found %s after the value" % describe())
            return fields
        if accept("true"):
            return True
        if accept("false"):
            return False
        if accept("nil"):
            return None
        if t.kind == "str":
            value = _quoted(source, t)
            i += 1
            return value
        negative = accept("-")
        if tokens[i].kind == "num":
            number = tokens[i].text
            i += 1
            try:
                if number.lower().startswith(("0x", "0b")):
                    value = float(int(number, 0))
                else:
                    value = float(number)
            except (ValueError, OverflowError):
                fail("invalid or out-of-range number", t)
            if not math.isfinite(value):
                fail("the number is not finite", t)
            return -value if negative else value
        fail("expected a literal value, found %s" % describe())

    local = None
    if accept("local"):
        if tokens[i].kind != "name":
            fail("expected the name of a local table")
        local = tokens[i].text
        i += 1
        need("=")
    else:
        need("return")
    start = tokens[i]
    if start.kind != "op" or start.text != "{":
        fail("expected a table constructor, found %s" % describe())
    value = literal()
    accept(";")
    if local is not None:
        if not accept("return"):
            fail("a later assignment or statement can change %s before its return, found %s" % (local, describe()))
        if tokens[i].kind != "name" or tokens[i].text != local:
            fail("expected return %s unchanged, found %s" % (local, describe()))
        i += 1
        accept(";")
    if tokens[i].kind != "end":
        fail("an expression or statement follows the return, found %s" % describe())

    for key in keypath.split("."):
        if not isinstance(value, dict):
            fail("the value before %s is not a table" % key, start)
        if not key or key not in value:
            fail("no such key in the returned table: %s" % keypath, start)
        start, value = value[key]
    if isinstance(value, dict):
        fail("%s is a table, expected a literal flag" % keypath, start)
    return value
