# Copyright 2026 Mifsopo. All Rights Reserved.
"""The Open Cloud part of rbx_localization. Routes from Roblox's reference, not yet measured on a live universe."""
import json
import re

from mif_roblox import domain_cloud as C
from mif_roblox import domain_cloud2 as C2
from mif_roblox import opencloud as OC

BASE = "/legacy-game-internationalization/v1/supported-languages/games/%d"
ROUTES = {"text": "automatic-translation-status", "images": "image-translation-status",
          "display": "universe-display-info-automatic-translation-settings"}
FIELDS = {"text": "isAutomaticTranslationEnabled", "images": "isImageTranslationEnabled",
          "display": "isUniverseDisplayInfoAutomaticTranslationEnabled"}
CODE = re.compile(r"[A-Za-z]{2,3}(?:-[A-Za-z]{4})?(?:-(?:[A-Za-z]{2}|[0-9]{3}))?")
REMOVE_WARNING = ("Removing a supported language may remove its translations. Roblox's reference does not say "
                  "whether they are kept.")


def _read(key, uid, display):
    """Rows by code and a failure, if any. An unread list cannot prove a language is absent."""
    path = BASE % uid + "/" + ROUTES["display" if display else "text"]
    st, body = C2._get(key, path)
    if st != 200:
        failure = C2._failed(st, body, uid, C.LANGUAGE_SCOPE, "GET " + path)
        # The other read can still have answered.
        failure["error"] = failure["error"].removesuffix(". Nothing was read")
        return {}, failure
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        return {}, {"ok": False, "ran": True, "status": st,
                    "error": "GET %s returned no data list. Read the language settings again" % path}
    rows, bad = {}, set()
    for item in data:
        code = item.get("languageCode") if isinstance(item, dict) else None
        if not isinstance(code, str) or not CODE.fullmatch(code):
            bad.add(None)
            continue
        name = code.lower()
        if name in rows or name in bad:
            # Two answers for the same switch cannot verify a change.
            rows.pop(name, None)
            bad.add(name)
            continue
        row = {"languageCode": code}
        if not display:
            typ = item.get("languageCodeType")
            row["languageCodeType"] = typ if typ in ("Language", "Locale") else None
            row["supported"] = True
        for kind in (("display",) if display else ("text", "images")):
            value = item.get(FIELDS[kind])
            row[kind] = value if isinstance(value, bool) else None
        rows[name] = row
    if bad:
        return rows, {"ok": False, "ran": True, "status": st,
                      "error": "GET %s returned missing, invalid or duplicate language codes. Check the list again" % path}
    return rows, None


def _list(key, uid):
    main, first = _read(key, uid, False)
    display, second = _read(key, uid, True)
    rows, unread = [], []
    for name in sorted(set(main) | set(display)):
        row = dict(display.get(name, {}), **main.get(name, {}))
        missing = [k for k in ("supported", "languageCodeType", "text", "images", "display")
                   if row.setdefault(k, None) is None]
        if missing:
            row["unread"] = missing
            unread.append("%s (%s)" % (row["languageCode"], ", ".join(missing)))
        rows.append(row)
    failures = {}
    if first:
        failures["supported, text and images"] = first
    if second:
        failures["display"] = second
    out = {"ok": bool(rows) and not unread and not failures, "ran": True, "universeId": uid,
           "languages": rows, "count": len(rows), "unread": unread}
    if failures:
        out["readErrors"] = failures
        for failure in failures.values():
            if failure.get("refusedRule") == "key-scope":
                out.update({k: v for k, v in failure.items() if k != "error"})
                break
        out["error"] = ". ".join("%s unread. %s" % (part, failure["error"]) for part, failure in failures.items())
    elif unread:
        out["error"] = "Some settings were unread. Check these fields again: " + ", ".join(unread)
    elif not rows:
        out["error"] = "No languages were returned. Check the universe and its supported languages"
    return out


def _value(rows, name, kind):
    if kind == "supported":
        return name in rows
    return rows.get(name, {}).get(kind)


def _change(key, uid, change, confirm, dry_run, allow_remove):
    code, kind, want = change["language_code"], change["kind"], change["enabled"]
    name = code.lower()
    rows, failure = _read(key, uid, kind == "display")
    if failure:
        return dict(failure, universeId=uid, sent=False, unread=[kind])
    before = _value(rows, name, kind)
    row = rows.get(name, {})
    code = row.get("languageCode", code)
    out = {"universeId": uid, "languageCode": code, "kind": kind, "before": before, "after": want,
           "ran": True, "sent": False}
    if before is None:
        return dict(out, ok=False, unread=[kind],
                    error="The %s setting for %s was unread. Check the supported languages before changing it"
                          % (kind, code))
    if before is want:
        return dict(out, ok=True, changed=False, verified=True, note="The fresh read already matches. Nothing was sent")

    path = BASE % uid
    if kind == "supported":
        if not want:
            out["warning"] = REMOVE_WARNING
            if not allow_remove:
                return dict(out, ok=False, refusedRule="allow-remove",
                            error=REMOVE_WARNING + " Pass allow_remove true to request removal")
            typ = row.get("languageCodeType")
            if typ is None:
                return dict(out, ok=False, unread=["languageCodeType"],
                            error="The language code type was unread. Read it again before removing the language")
        else:
            typ = change.get("code_type", "Language")
        body = [{"languageCode": code, "languageCodeType": typ, "delete": not want}]
    else:
        path += "/languages/%s/%s" % (C2._q(code), ROUTES[kind])
        body = want
    out["request"] = {"method": "PATCH", "path": path, "body": body}
    stop, out = C2._gate(C.LANGUAGE_SCOPE, uid, None, confirm, dry_run, out, "this language change")
    if stop is not None:
        target = stop.get("writeTarget")
        if isinstance(target, dict):
            target["error"] = "Add universe %d to the write-target list in %s before sending" % (
                uid, target["targetsFile"])
            if stop.get("refusedRule") == "write-target":
                stop["error"] = target["error"]
        return stop

    st, ans, _w = OC._call("PATCH", path, key, json.dumps(body).encode("utf-8"), "application/json", tries=1)
    out.update(sent=True, status=st, verified=False)
    back, failure = _read(key, uid, kind == "display")
    now = None if failure else _value(back, name, kind)
    out["readBack"] = now
    if failure:
        out["readError"] = failure
    if now is None:
        out["unread"] = [kind]
        result = "The %s read-back was unread. Read the settings again before retrying" % kind
    elif now is not want:
        result = "The %s read-back differs for %s. Expected %s and read %s. Check the setting before retrying" % (
            kind, code, want, now)
    else:
        result = "The fresh read matches the requested setting"
    if OC.outcome_unknown(st):
        return dict(out, ok=False, outcomeUnknown=True, matches=now is want,
                    error="PATCH answered %s and was sent once. %s" % (st or "nothing", result))
    if not 200 <= st < 300:
        refusal = C2._failed(st, OC.redact(ans, key), uid, C.LANGUAGE_SCOPE, "PATCH " + path)
        refusal["error"] = refusal["error"].removesuffix(". Nothing was read") + ". " + result
        return dict(out, **refusal)
    if now is not want:
        if failure and failure.get("refusedRule") == "key-scope":
            out.update(refusedRule="key-scope", steps=failure["steps"])
        return dict(out, ok=False, error=result)
    return dict(out, ok=True, changed=True, verified=True)


def languages(universe_id, change, confirm, dry_run, allow_remove):
    if not C2._pos_int(universe_id):
        return C2._no("give universe_id as a positive whole number")
    if not all(isinstance(v, bool) for v in (confirm, dry_run, allow_remove)):
        return C2._no("confirm, dry_run and allow_remove must be true or false")
    if change is None:
        if confirm or not dry_run or allow_remove:
            return C2._no("omit write options to read languages, or give one change")
    else:
        if not isinstance(change, dict) or set(change) - {"language_code", "kind", "enabled", "code_type"}:
            return C2._no("give one change with language_code, kind, enabled and optional code_type for an addition")
        code, kind, want = change.get("language_code"), change.get("kind"), change.get("enabled")
        if not isinstance(code, str) or not CODE.fullmatch(code):
            return C2._no("give one language_code such as fr, pt-BR or zh-Hans")
        if kind not in ("text", "images", "display", "supported") or not isinstance(want, bool):
            return C2._no("give kind text, images, display or supported and enabled true or false")
        if "code_type" in change and (kind != "supported" or not want
                                      or change["code_type"] not in ("Language", "Locale")):
            return C2._no("use code_type Language or Locale only when adding a supported language")
        if allow_remove and (kind != "supported" or want):
            return C2._no("use allow_remove only with kind supported and enabled false")
    key, err = OC.read_key()
    if err:
        return err
    try:
        if change is not None and key in change["language_code"]:
            return C2._no("give a language code without key material")
        out = (_list(key, universe_id) if change is None else
               _change(key, universe_id, change, confirm, dry_run, allow_remove))
        # The shared gate's default step names a place permission. This scope is broader.
        for item in [out, out.get("scope"), out.get("readError"), *out.get("readErrors", {}).values()]:
            if isinstance(item, dict) and item.get("refusedRule") == "key-scope":
                item["steps"] = [C.LANGUAGE_STEP + " (universe %d)" % universe_id]
        return OC.redact(out, key)
    except Exception as exc:  # noqa: BLE001 - the Studio wrapper would include the exception text unredacted
        return {"ok": False, "error": "Read the language settings again before retrying. %s" % OC.exc_text(exc, key)}
