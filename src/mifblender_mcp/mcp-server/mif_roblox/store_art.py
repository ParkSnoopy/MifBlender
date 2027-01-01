# Copyright 2026 Mifsopo. All Rights Reserved.
"""Localized experience art for rbx_store_art_check. Roblox Localization reference, experimental, 2026-12-26.

The icon POST has an empty answer. Only a new image id in that language's list shows a change.
There is no key-authenticated thumbnail list in the reference.
"""
import hashlib
import json
import re
import threading

from mif_roblox import domain_cloud2 as C
from mif_roblox import domain_store as S
from mif_roblox import opencloud as OC

SCOPE = ("legacy-universe", "manage")
ROOT = "/legacy-game-internationalization/v1/"
ICONS = ROOT + "game-icon/games/%d"
THUMBS = ROOT + "game-thumbnails/games/%d"
THUMB_STEP = ("A key cannot list thumbnails. In Creator Hub open the experience's Thumbnails page, reload it and "
              "check both the Experience Detail Page and Home Page lists for this language before sending again.")
ICON_STEP = "Use action list for this universe and check the language and image id before sending again."
_UPLOAD_LOCK = threading.Lock()  # Two calls in this bridge must not both pass the log check before either appends.


def _icons(key, universe_id):
    path = ICONS % universe_id
    st, body = C._get(key, path, tries=1)
    if st != 200:
        return C._failed(st, body, universe_id, SCOPE, "GET " + path)
    if not isinstance(body, dict) or (body.get("data") is not None and not isinstance(body["data"], list)):
        return {"ok": False, "ran": True, "status": st,
                "error": "the icon list had an unexpected shape. Check the icons in Creator Hub before uploading"}
    rows = body.get("data") or []
    if any(not isinstance(r, dict) for r in rows):
        return {"ok": False, "ran": True, "status": st,
                "error": "an icon row did not read. Check the icons in Creator Hub before uploading"}
    icons = [{k: r.get(k) for k in ("imageId", "imageUrl", "state", "languageCode")} for r in rows]
    out = {"ok": True, "ran": True, "status": st, "universeId": universe_id, "icons": icons, "count": len(icons),
           "listProvided": body.get("data") is not None}
    if not icons:
        out["note"] = "Roblox returned no icons. Check the language in Creator Hub"
    return out


def _new_icons(before, after, language):
    """An absent list or an unidentified old icon cannot prove that an id is new."""
    if not before.get("listProvided") or not after.get("listProvided"):
        return []
    old = set()
    for row in before["icons"]:
        code = row.get("languageCode")
        if not isinstance(code, str) or not code:
            return []
        if code.lower() == language.lower():
            if not isinstance(row.get("imageId"), str) or not row["imageId"].strip():
                return []
            old.add(row["imageId"])
    return [r for r in after["icons"] if isinstance(r.get("languageCode"), str)
            and r["languageCode"].lower() == language.lower() and isinstance(r.get("imageId"), str)
            and r["imageId"].strip() and r["imageId"] not in old]


def _post(key, out, body, ctype):
    path = out["request"]["path"]
    st, ans, _w = OC._call("POST", path, key, body, ctype, tries=1)
    ans = OC.redact(ans, key)
    unknown = OC.outcome_unknown(st) or st == 408
    out.update(ok=st == 200, ran=True, sent=True, status=st, outcomeUnknown=unknown)
    if out["action"] == "upload":
        if out["kind"] == "thumbnail" and st == 200:
            out["mediaAssetId"] = ans.get("mediaAssetId") if isinstance(ans, dict) else None
        # Record the POST before any read-back. Even an empty 200 or a lost reply must guard the next call.
        OC.log_upload(out["sha256"], out["kind"], out, route=OC.ART_ROUTE)
        if out.get("logWriteFailed"):
            out["logWarning"] = ("The upload log could not be written. Check Creator Hub and fix access to "
                                 "uploads.jsonl before restarting the bridge or repeating the upload")
    if unknown:
        out.update(error="POST %s has an unknown outcome (%s). It was not retried. %s" % (path, st, out["step"]),
                   steps=[out["step"]])
    elif st in (401, 403):
        out.update(C.scope_refusal(st, ans, out["universeId"], SCOPE, "POST " + path))
    elif st != 200:
        step = ("Wait for the rate limit to clear before trying again" if st == 429 else
                "Check the request and use a supported language other than the source language")
        out.update(error="POST %s answered %s: %s. %s" % (path, st, C._message(ans), step), steps=[step])
    else:
        out["accepted"] = True
    return out


def _upload(key, out, data, again):
    damaged = OC.log_damage()
    if damaged:
        return dict(out, **damaged)
    uid, language, kind = out["universeId"], out["languageCode"], out["kind"]
    if not again:
        for row in reversed(OC._rows()):
            if (row.get("route") == OC.ART_ROUTE and row.get("made") in ("yes", "unknown")
                    and row.get("sha256") == out["sha256"] and row.get("universeId") == uid
                    and row.get("kind") == kind and str(row.get("languageCode") or "").lower() == language.lower()):
                return dict(out, ok=False, ran=False, refusedRule="duplicate", prior=row,
                            error="This upload was already sent. %s Use again true only to repeat it deliberately"
                                  % out["step"])
    if kind == "icon":
        before = _icons(key, uid)
        if not before["ok"]:
            return dict(out, **before)
        out["before"] = before
    fmt = out["check"]["format"].lower()
    body, ctype = S._form({}, ("%s.%s" % (kind, fmt), "image/" + fmt, data))
    _post(key, out, body, ctype)
    if kind == "icon":
        after = _icons(key, uid)
        changed = _new_icons(before, after, language)
        out.update(readBack=after, newIcons=changed, verified=out["ok"] and len(changed) == 1)
        if out["ok"] and not out["verified"]:
            out.update(ok=False, error="Roblox accepted the icon but the list did not show one identifiable new "
                                       "image for %s. %s" % (language, ICON_STEP))
    return out


def run(action, universe_id, kind, file, language_code, confirm, dry_run, allow_ids, again,
        thumbnail_id, alt_text, media_asset_ids):
    if action not in ("list", "upload", "alt_text", "order"):
        return S._no("action is check, list, upload, alt_text or order")
    if not S._pos_int(universe_id):
        return S._no("give universe_id as a positive whole number")
    if not all(isinstance(v, bool) for v in (confirm, dry_run, again)):
        return S._no("confirm, dry_run and again are true or false")
    if action != "upload" and (file is not None or again):
        return S._no("file and again are for upload")
    if action != "alt_text" and (thumbnail_id is not None or alt_text is not None):
        return S._no("give thumbnail_id and alt_text in a separate alt_text call")
    if action != "order" and media_asset_ids is not None:
        return S._no("give media_asset_ids in a separate order call")
    if action == "list" and kind == "thumbnail":
        return S._no(THUMB_STEP, refusedRule="no-thumbnail-list", universeId=universe_id)
    if action == "list" and kind not in (None, "icon"):
        return S._no("list reads icons. Omit kind or give icon")
    if action == "upload" and (kind not in ("icon", "thumbnail") or not isinstance(file, str) or not file):
        return S._no("upload needs kind icon or thumbnail and file, the path of one image")
    if action in ("alt_text", "order") and kind not in (None, "thumbnail"):
        return S._no("alt_text and order are for thumbnails. Omit kind or give thumbnail")
    if action != "list" and not (isinstance(language_code, str)
                                 and re.fullmatch(r"[A-Za-z]+(?:-[A-Za-z0-9]+)*", language_code)):
        return S._no("give one localized language_code, for example fr. These routes cannot update source art")
    if action == "alt_text" and not (S._pos_int(thumbnail_id) and isinstance(alt_text, str) and alt_text.strip()):
        return S._no("give a positive thumbnail_id and non-empty alt_text")
    if action == "order" and not (isinstance(media_asset_ids, list) and media_asset_ids
                                  and all(S._pos_int(i) for i in media_asset_ids)
                                  and len(set(media_asset_ids)) == len(media_asset_ids)):
        return S._no("give media_asset_ids as a non-empty list of distinct positive ids in the desired order")
    key, err = OC.read_key()
    if err:
        return err
    try:
        if action == "list":
            result = _icons(key, universe_id)
            result["thumbnailStep"] = THUMB_STEP
            return OC.redact(result, key)
        kind = kind or "thumbnail"
        path = (ICONS if kind == "icon" else THUMBS) % universe_id + "/language-codes/" + C._q(language_code)
        if key in path or (alt_text and key in alt_text):
            return S._no("remove the API key from the language code or alt text before trying again")
        request = {"method": "POST", "path": path}
        out = {"action": action, "universeId": universe_id, "languageCode": language_code, "kind": kind,
               "sent": False, "request": request, "step": ICON_STEP if kind == "icon" else THUMB_STEP}
        if action == "upload":
            if kind == "thumbnail":
                request["path"] += "/image"
            request.update(contentType="multipart/form-data", field="Files")
            try:
                with open(file, "rb") as fh:
                    data = fh.read()
            except (OSError, ValueError) as exc:
                return S._no("the image did not open. Check the file path and permissions: %s" % OC.exc_text(exc, key))
            check = S._check_image(file, S.ICON_SIZE if kind == "icon" else S.THUMB_SIZE, kind, data)
            out.update(file=file, sha256=hashlib.sha256(data).hexdigest(), size=len(data), check=check)
            if not check["ok"]:
                return OC.redact(dict(out, ok=False, ran=False, refusedRule="art-check",
                                      error="Fix the image before uploading: " + "; ".join(check["problems"])), key)
        else:
            request["contentType"] = "application/json"
            if action == "alt_text":
                request["path"] += "/alt-text"
                request["body"] = {"thumbnailId": thumbnail_id, "altText": alt_text}
            else:
                request["path"] += "/images/order"
                request["body"] = {"mediaAssetIds": media_asset_ids}
        stop, out = C._gate(SCOPE, universe_id, allow_ids, confirm, dry_run, out, "store art " + action)
        if stop is not None:
            return OC.redact(stop, key)
        if action == "upload":
            with _UPLOAD_LOCK:
                result = _upload(key, out, data, again)
        else:
            result = _post(key, out, json.dumps(request["body"]).encode("utf-8"), request["contentType"])
        return OC.redact(result, key)
    except Exception as exc:  # noqa: BLE001 - a transport or file error must never disclose the key
        return {"ok": False, "ran": None, "error": "Store art call failed: %s. Check Creator Hub before trying again"
                % OC.exc_text(exc, key)}
