# Copyright 2026 Mifsopo. All Rights Reserved.
"""Roblox place version history and the local copies kept by rbx_place_publish.

The experimental history, contributors and notes routes come from Roblox's reference, read 2026-12-26.
Their response shapes have not been measured on a live universe.
"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from mif_roblox import daemon as D
from mif_roblox import domain_cloud2 as C2
from mif_roblox import opencloud as OC
from mif_roblox import tools as T

HISTORY = "/place-version-history-api/v1/%d/"
READ_SCOPE = ("universe.place", "read")
NOTE_SCOPE = ("universe.place", "write")
KEEP = 20
MAX_PAGES = 10
VERSION_FIELDS = ("version", "title", "description", "saveType", "isPublished", "publishStatus", "hasNotes",
                  "createdTime", "createdBy")


def _folder(place_id):
    root = Path(D.home()).resolve()
    folder = root / "places" / str(place_id) / "published"
    if folder.resolve() != folder:
        raise ValueError("the published folder or a parent is a link. Use a real folder under the bridge home")
    return folder


def _records(folder, place_id):
    """Only a numbered directory with its own matching record can supply a rollback or be pruned."""
    rows = []
    if not folder.exists():
        return rows
    for directory in folder.iterdir():
        if not re.fullmatch(r"[1-9][0-9]*", directory.name) or not directory.is_dir():
            continue
        record = directory / "record.json"
        try:
            if directory.resolve() != directory or record.is_symlink() or not record.is_file():
                continue
            with record.open(encoding="utf-8") as f:
                row = json.load(f)
            if not isinstance(row, dict):
                continue
            version = row.get("version")
            if not C2._pos_int(version) or str(version) != directory.name:
                continue
            if not C2._pos_int(row.get("placeId")) or row["placeId"] != place_id:
                continue
            if not C2._pos_int(row.get("universeId")) or not C2._whole(row.get("bytes")) or row["bytes"] < 0:
                continue
            if not isinstance(row.get("message"), str) or not isinstance(row.get("time"), str):
                continue
            if not isinstance(row.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]):
                continue
            if row.get("file") not in ("%d.rbxl" % version, "%d.rbxlx" % version):
                continue
            path = directory / row["file"]
            if path.is_symlink() or not path.is_file() or path.stat().st_size != row["bytes"]:
                continue
            rows.append({k: row[k] for k in ("version", "file", "sha256", "bytes", "time", "message",
                                             "universeId", "placeId")})
        except (OSError, ValueError, RuntimeError):
            # An unreadable or damaged record never gives permission to remove a file.
            continue
    return sorted(rows, key=lambda r: r["version"], reverse=True)


def _path(folder, row):
    return folder / str(row["version"]) / row["file"]


def rollback_refusal(version, versions, why):
    return C2._no("cannot roll back to version %d: %s. Kept versions: %s. Choose an intact copy with "
                  "rbx_place_versions action kept, or supply the original saved file" % (
                      version, why, ", ".join(map(str, versions)) or "none"),
                  refusedRule="rollback-copy", rollbackVersion=version, keptVersions=versions)


def rollback_source(place_id, version):
    versions = []
    try:
        folder = _folder(place_id)
        rows = _records(folder, place_id)
        versions = [r["version"] for r in rows]
        row = next((r for r in rows if r["version"] == version), None)
        if row is None:
            return rollback_refusal(version, versions, "the copy or its record is missing or changed")
        path = _path(folder, row)
        if OC.file_sha256(path) != row["sha256"]:
            return rollback_refusal(version, versions, "the copy's sha256 differs from its record")
        return dict(row, ok=True, path=str(path), keptVersions=versions)
    except (OSError, ValueError, RuntimeError) as exc:
        return rollback_refusal(version, versions, OC.exc_text(exc))


def _keep(folder, row, data):
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / str(row["version"])
    if os.path.lexists(destination):
        raise FileExistsError("version %d already has a directory. Its contents were left alone" % row["version"])
    # Rename the pair together. A concurrent keeper cannot replace a nonempty version directory.
    with tempfile.TemporaryDirectory(dir=folder, prefix=".keeping-") as tmp:
        stage = Path(tmp)
        with (stage / row["file"]).open("xb") as f:
            f.write(data)
        with (stage / "record.json").open("x", encoding="utf-8") as f:
            json.dump(row, f, sort_keys=True)
        os.rename(stage, destination)
    with (destination / "record.json").open(encoding="utf-8") as f:
        if json.load(f) != row:
            raise ValueError("the saved record did not read back unchanged")
    if OC.file_sha256(_path(folder, row)) != row["sha256"]:
        raise ValueError("the kept file did not read back with the published sha256")


def _prune(folder, place_id, deleted):
    for row in _records(folder, place_id)[KEEP:]:
        path = _path(folder, row)
        if path.resolve() != path or OC.file_sha256(path) != row["sha256"]:
            raise ValueError("kept version %d has changed. Inspect it before removing it" % row["version"])
        record = path.parent / "record.json"
        if record.is_symlink():
            raise ValueError("the record for version %d is a link. Inspect it before removing it" % row["version"])
        path.unlink()
        deleted.append(str(path))
        record.unlink()
        deleted.append(str(record))
        # A directory holding anything else belongs to the person too.
        if not any(path.parent.iterdir()):
            path.parent.rmdir()


def _write_note(key, universe_id, version, path, body):
    st, answer, _w = OC._call("POST", path, key, json.dumps(body).encode("utf-8"), "application/json", tries=1)
    answer = OC.redact(answer, key)
    if st in (401, 403):
        refusal = C2.scope_refusal(st, answer, universe_id, NOTE_SCOPE, "POST " + path)
        refusal["error"] = "Roblox refused the version note (%s). Check universe.place:write for universe %d" % (
            st, universe_id)
        return refusal
    if st != 200:
        return {"ok": False, "status": st, "outcomeUnknown": OC.outcome_unknown(st),
                "error": "the version note answered %s: %s" % (st, C2._message(answer))}
    if not isinstance(answer, dict):
        return {"ok": False, "status": st, "error": "the note response was not a JSON object"}
    saved = answer.get("placeVersion")
    if saved is None:
        return {"ok": True, "status": st, "verified": False}
    expected = dict(body, version=str(version))
    if not isinstance(saved, dict) or saved.get("hasNotes") is False or any(
            saved.get(k) is not None and saved[k] != v for k, v in expected.items()):
        return {"ok": False, "status": st, "verified": False,
                "error": "the returned version or note differs from the request"}
    return {"ok": True, "status": st, "verified": all(saved.get(k) == v for k, v in expected.items())}


def after_publish(out, key, data, message):
    """The publish already landed. Neither follow-up can change its verdict or send the file again."""
    version, place_id, uid = out["versionNumber"], out["placeId"], out["universeId"]
    digest = hashlib.sha256(data).hexdigest()
    out.update(sha256=digest, warnings=[], deleted=[])
    row = {"version": version, "placeId": place_id, "universeId": uid, "bytes": len(data), "sha256": digest,
           "time": datetime.datetime.now(datetime.timezone.utc).isoformat(), "message": message,
           "file": "%d%s" % (version, os.path.splitext(out["file"])[1].lower())}
    copy = out["copy"] = {"ok": False, "record": row}
    try:
        folder = _folder(place_id)
        copy["path"] = str(_path(folder, row))
        _keep(folder, row, data)
        copy.update(ok=True, verified=True)
        _prune(folder, place_id, out["deleted"])
    except Exception as exc:  # noqa: BLE001 - a disk failure must not invite another publish
        why = OC.exc_text(exc, key)
        if copy["ok"]:
            copy["pruneError"] = why
            step = "inspect the published folder and remove only older copies matching their records"
        else:
            copy["error"] = why
            step = ("check space and permissions, then restore the original file matching sha256 and record.json "
                    "from copy.record under places/%d/published/%d without replacing another copy" % (place_id, version))
        out["warnings"].append("version %d was published. %s. %s. Do not publish again" % (version, why, step))

    path = HISTORY % place_id + "version/%d/notes" % version
    body = {"title": "Version %d" % version,
            "description": (message + "\n" if message else "") + "sha256: " + digest}
    try:
        note = _write_note(key, uid, version, path, body)
    except Exception as exc:  # noqa: BLE001 - the note may have landed even when its reply was lost
        note = {"ok": False, "outcomeUnknown": True, "error": OC.exc_text(exc, key)}
    out["versionNote"] = dict(note, path=path, body=body)
    if not note["ok"]:
        out["warnings"].append("version %d was published. %s. Check its history, then repeat only POST %s with "
                               "versionNote.body if the note is missing. Do not publish again" % (
                                   version, note["error"], path))


def _pages(action, universe_id, place_id, page_size, max_pages, cursor, key):
    path = HISTORY % place_id + action
    field = "placeVersions" if action == "history" else "contributors"
    rows, seen = [], set()
    cut, reason = False, None
    for page in range(1, max_pages + 1):
        if cursor:
            seen.add(cursor)
        st, body = C2._get(key, path, {"pageSize": page_size, "cursor": cursor})
        if st in (401, 403):
            return C2.scope_refusal(st, body, universe_id, READ_SCOPE, "GET " + path)
        if st != 200 or not isinstance(body, dict):
            return C2._no("GET %s answered %s: %s. Check the place id and retry the read" % (
                path, st, C2._message(body)), ran=True, status=st)
        items = body.get(field)
        if items is None:
            items = []
        if not isinstance(items, list):
            return C2._no("GET %s returned an unreadable %s list. Check the experimental route" % (path, field),
                          ran=True)
        for item in items:
            if action == "history":
                if not isinstance(item, dict):
                    return C2._no("a history entry was not an object. Check the experimental route", ran=True)
                row = {k: item.get(k) for k in VERSION_FIELDS}
                row["contributors"] = item.get("contributors") if item.get("contributors") is not None else []
                rows.append(row)
            else:
                if not C2._whole(item):
                    return C2._no("a contributor id was not a whole number. Check the experimental route", ran=True)
                rows.append(item)
        cursor = body.get("nextCursor")
        if body.get("hasMore") is False:
            cursor = None
            break
        if not cursor:
            if body.get("hasMore") is True:
                cut, reason = True, "Roblox reported more pages without a cursor. Retry the read"
            break
        if not isinstance(cursor, str) or cursor in seen or "<redacted key>" in cursor:
            cut, reason, cursor = True, "Roblox returned an unusable or repeated cursor. Retry the read", None
            break
        if page == max_pages:
            cut, reason = True, "reached max_pages. Continue with nextCursor as cursor"
    out = {"ok": True, "ran": True, "action": action, "universeId": universe_id, "placeId": place_id,
           "pages": page, "count": len(rows), "cut": cut, "nextCursor": cursor,
           "versions" if action == "history" else "contributors": rows}
    if reason:
        out["cutReason"] = reason
    return out


@T._reports
def rbx_place_versions(action: str, universe_id: int, place_id: int, page_size: int = 50,
                       max_pages: int = MAX_PAGES, cursor: str = None) -> dict:
    """Roblox Open Cloud lists place version history with notes, contributors, or local copies kept for rollback.
    Use action history or contributors for place_id in universe_id with universe.place:read. The bridge takes
    page_size 1-100 and max_pages 1-10. When cut, read cutReason and continue with nextCursor as cursor if available.
    Action kept lists local records newest first without a request or a required key. rbx_place_publish checks the
    copy's sha256 before rollback. The experimental cloud routes come from Roblox's reference and have not been
    measured on a live universe."""
    if action not in ("history", "contributors", "kept"):
        return C2._no("choose action history, contributors or kept")
    if not C2._pos_int(universe_id) or not C2._pos_int(place_id):
        return C2._no("supply universe_id and place_id as positive whole numbers")
    if not C2._pos_int(page_size) or page_size > 100 or not C2._pos_int(max_pages) or max_pages > MAX_PAGES:
        return C2._no("use page_size from 1 to 100 and max_pages from 1 to 10")
    if cursor is not None and (not isinstance(cursor, str) or not cursor):
        return C2._no("pass the previous nextCursor as a nonempty string, or omit cursor")
    key, err = OC.read_key()
    try:
        if action == "kept":
            folder = _folder(place_id)
            rows = [dict(r, path=str(_path(folder, r))) for r in _records(folder, place_id)
                    if r["universeId"] == universe_id]
            return OC.redact({"ok": True, "ran": True, "action": action, "universeId": universe_id,
                              "placeId": place_id, "folder": str(folder), "count": len(rows), "kept": rows}, key)
        if err:
            return err
        if cursor and key in cursor:
            return C2._no("the cursor holds the key's text. Omit it and start the read again",
                          refusedRule="key-in-request")
        return OC.redact(_pages(action, universe_id, place_id, page_size, max_pages, cursor, key), key)
    except Exception as exc:  # noqa: BLE001 - no exception text leaves with the key in it
        return C2._no("could not list %s: %s. Check the place and retry the read" % (action, OC.exc_text(exc, key)))


__all__ = ["rbx_place_versions"]
T._join_late(__all__, globals())
