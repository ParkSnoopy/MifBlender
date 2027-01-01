# Copyright 2026 Mifsopo. All Rights Reserved.
"""Read published experience error details. The route and fields come from Roblox's reference, read 2026-12-26."""
import datetime
import re
import time
import urllib.parse

from mif_roblox import domain_cloud2 as C
from mif_roblox import opencloud as OC

__all__ = ["rbx_live_logs"]

SCOPE = ("universe.analytics", "read")
DETAILS = "/universe-performance-raqi/v1/events/logging/universe/%d/log-details"
TEXT_LIMIT = 4096
POLL_MIN = 1                  # Roblox allows 60 reads a minute per key owner
WINDOW_MAX = 3600
STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)")
IDENTITY = re.compile(
    r"""(\b(?:players?|users?)(?:[ _-]?(?:id|name))?\b)(["']?[\s.:=#/@('"\[]+)([\w-]+)"""
    r"""|(\bline\s*[:#]?\s*\d+\b)|(\d{6,})""", re.I)
ORDINARY = frozenset("not is was has had left joined found input data to in on from with for the and or nil does did "
                     "could can cannot already tried died count state object instance character".split())


def _mask(match):
    if match[4] or (match[2] and not match[2].strip(" ") and match[3] in ORDINARY):
        return match[0]
    return (match[1] or "") + (match[2] or "") + "<masked>"


def _row(raw, include_ids):
    row = {"id": raw.get("id"), "severity": raw.get("logSeverity"), "source": raw.get("logSource"),
           "os": raw.get("os"), "platform": raw.get("platform"), "firstSeenUtc": raw.get("firstSeenUtc"),
           "firstSeenPlaceVersion": raw.get("firstSeenPlaceVersion"), "masked": 0, "truncated": False}
    for name, field in (("message", "message"), ("stack", "stacktrace")):
        text = raw.get(field)
        if text is None:
            row[name] = None
            continue
        row[name + "Length"] = len(text)
        if not include_ids:
            # Count replacements before cutting so an id split by the cut cannot leak.
            def replace(match):
                masked = _mask(match)
                if masked != match[0]:
                    row["masked"] += 1
                return masked

            text = IDENTITY.sub(replace, text)
        if len(text) > TEXT_LIMIT:
            row["truncated"] = True
        row[name] = text[:TEXT_LIMIT]
    return row


def _read(key, universe_id, query, deadline=None):
    path = DETAILS % universe_id
    args = urllib.parse.urlencode({k: v for k, v in query.items() if v is not None}, doseq=True)
    st, body, _wait = OC._call("GET", path + ("?" + args if args else ""), key, tries=3,
                               retry_until=deadline, min_retry_delay=POLL_MIN)
    body = OC.redact(body, key)
    if st in (401, 403):
        # A refusal may echo the search text. Only the scope diagnosis belongs in the answer.
        return None, C.scope_refusal(st, {"message": "check the key's analytics access"}, universe_id,
                                     SCOPE, "GET " + path)
    if st != 200:
        why = ("Too many log reads. Wait a minute and try again." if st == 429 else
               "The log read did not finish. Try again later." if OC.outcome_unknown(st) else
               "Check the universe, filters and time window, then try again.")
        return None, {"ok": False, "ran": True, "status": st, "error": "GET %s answered %s. %s" % (path, st, why)}
    rows = body.get("values", []) if isinstance(body, dict) and "raw" not in body else None
    if rows is None and isinstance(body, dict) and "raw" not in body:
        rows = []  # a null list is an empty one
    if not isinstance(rows, list) or any(
            not isinstance(r, dict) or not isinstance(r.get("message"), str)
            or (r.get("id") is not None and not isinstance(r["id"], str))
            or (r.get("stacktrace") is not None and not isinstance(r["stacktrace"], str)) for r in rows):
        return None, {"ok": False, "ran": True, "status": st,
                      "error": "Roblox returned unexpected log details. Check the route's response fields."}
    return rows, None


def _identity(raw):
    # Compare the full message before masking or cutting. Never put the fallback text in an answer.
    if raw.get("id"):
        return "id", raw["id"]
    return "message", " ".join(re.sub(r"\d+", "", raw["message"]).split())


def _utc(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _result(base, rows, read):
    out = dict(base, ok=True, ran=True, rowsRead=read, masked=sum(r["masked"] for r in rows),
               textLimit=TEXT_LIMIT, truncated=any(r["truncated"] for r in rows), nothingRead=not read)
    if not read:
        out["note"] = "No error row was returned. This can also mean that no server ran."
    return out


def _watch(key, base, query, before, after, window_seconds, poll_seconds, stop_on_new, include_ids):
    uid = base["universeId"]
    # A fixed start lets the later read see errors arriving during the watch.
    if query["startTime"] is None:
        query["startTime"] = _utc(time.time() - window_seconds)
    fixed_end = query["endTime"]
    query["endTime"] = fixed_end or _utc(time.time())
    rows, err = _read(key, uid, dict(query, placeVersions=[before]))
    if err:
        return err
    old = {_identity(r): _row(r, include_ids) for r in rows}
    before_count = len(rows)
    later, reads, after_count = {}, 0, 0
    # Space even the initial pair of GETs. Polling starts with the first later-version read.
    time.sleep(POLL_MIN)
    deadline = time.monotonic() + window_seconds if poll_seconds else None
    while True:
        query["endTime"] = fixed_end or _utc(time.time())
        rows, err = _read(key, uid, dict(query, placeVersions=[after]), deadline)
        if err:
            if not reads:
                return dict(err, beforeRowsRead=before_count, afterRowsRead=after_count, afterReads=reads)
            break
        last_end = query["endTime"]
        reads += 1
        after_count += len(rows)
        for raw in rows:
            later[_identity(raw)] = _row(raw, include_ids)
        if deadline is None or (stop_on_new and later.keys() - old.keys()):
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(remaining, max(POLL_MIN, poll_seconds)))
        if time.monotonic() >= deadline:
            break
    new = [r for k, r in later.items() if k not in old]
    gone = [r for k, r in old.items() if k not in later]
    stayed = [r for k, r in later.items() if k in old]
    out = _result(base, new + gone + stayed, before_count + after_count)
    out.update(before=before, after=after, beforeRowsRead=before_count, afterRowsRead=after_count,
               afterReads=reads, new=new, gone=gone, stayed=stayed, startTime=query["startTime"],
               endTime=last_end, beforeNothingRead=not before_count, afterNothingRead=not after_count)
    if not before_count or not after_count:
        out["nothingRead"] = True
        out["note"] = ("No error row was returned for %s. This can also mean that no server ran. "
                       "The comparison only describes the rows returned." % (
                           "either version" if not before_count and not after_count else
                           "the earlier version" if not before_count else "the later version"))
    if err:
        out.update(err)
        out.update(ok=False, incomplete=True, goneNote="gone covers only the reads that succeeded.")
    return out


@C._cloud_tool
def rbx_live_logs(action: str, universe_id: int, message_hash_ids: list = None, keyword: str = None,
                  place_id: int = None, place_versions: list = None, first_seen_place_version: int = None,
                  start_time: str = None, end_time: str = None, before: int = None, after: int = None,
                  window_seconds: int = 300, poll_seconds: int = None, stop_on_new: bool = False,
                  include_ids: bool = False, allow_ids: list = None) -> dict:
    """Roblox Open Cloud: read live error logs for a published experience and watch for new errors after a place
    publish. Read only with the person's own key, universe.analytics:read and universe_id on the write-target
    list or in allow_ids (a list of ids for this call). action errors accepts message_hash_ids (a list of
    strings of 1-200 characters), keyword (1-1000 characters), place_id, place_versions (a list of positive
    whole numbers), first_seen_place_version (inclusive minimum), start_time and end_time (ISO 8601 with a
    timezone, omitted times default on Roblox). action watch takes two distinct place versions before and after
    instead of place_versions. Give both times for a fixed window or omit both for a recent window that grows
    during polling. window_seconds (1-3600, default 300) sets the recent lookback and the polling duration. Omit
    poll_seconds for one comparison or give a positive whole number of seconds between later reads, at least one
    second. stop_on_new true stops at the first new message. include_ids true shows player names and ids in
    messages and stacks. Otherwise masked counts replacements of player or user labels' values and long digit
    runs. Masking is a text rule and can miss a name.

    Rows carry id, message, severity, source, os, platform, stack, firstSeenUtc and firstSeenPlaceVersion
    (available with a place filter). messageLength and stackLength give full lengths before masking, textLimit
    is 4096 characters per text and truncated reports a cut. rowsRead counts returned rows including repeated
    reads. The route supplies no occurrence counts or rates. Watch compares all messages observed for the later
    version with the earlier read by hash id, falling back to the full message without numbers. new, gone and
    stayed describe these observations. If a poll fails after a successful comparison, ok is false and
    incomplete is true. The answer keeps the comparison and the failed read's status and error. gone covers only
    successful reads. nothingRead means no error row was returned for at least one version, which can also mean
    that no server ran. The route comes from Roblox's reference and has not been measured on a live universe.
    Game server listing, individual server logs and client session logs are still owed.

    Examples: rbx_live_logs('errors', 10, place_id=20, place_versions=[5], keyword='startup').
    rbx_live_logs('watch', 10, place_id=20, before=4, after=5, window_seconds=60, poll_seconds=5,
    stop_on_new=True)."""
    if action not in ("errors", "watch"):
        return C._no("Choose action errors or watch.")
    if not C._pos_int(universe_id) or (place_id is not None and not C._pos_int(place_id)):
        return C._no("Give a positive whole universe_id and, if supplied, a positive whole place_id.")
    if not isinstance(include_ids, bool) or not isinstance(stop_on_new, bool):
        return C._no("Set include_ids and stop_on_new to true or false.")
    if keyword is not None and not C._name_ok(keyword, 1000):
        return C._no("Give keyword as 1-1000 characters without leading or trailing spaces.")
    if message_hash_ids is not None and not (
            isinstance(message_hash_ids, list) and message_hash_ids and
            all(C._name_ok(v) for v in message_hash_ids)):
        return C._no("Give message_hash_ids as a nonempty list of strings of 1-200 characters.")
    if place_versions is not None and not (
            isinstance(place_versions, list) and place_versions and all(C._pos_int(v) for v in place_versions)):
        return C._no("Give place_versions as a nonempty list of positive whole numbers.")
    if first_seen_place_version is not None and not (
            C._whole(first_seen_place_version) and first_seen_place_version >= 0):
        return C._no("Give first_seen_place_version as a whole number of zero or more.")
    for name, value in (("start_time", start_time), ("end_time", end_time)):
        if value is not None and (not isinstance(value, str) or not STAMP.fullmatch(value)
                                  or OC._iso_seconds(value) is None):
            return C._no("Give %s with a valid date, time and timezone, such as 2026-12-26T12:00:00Z." % name)
    if start_time and end_time and OC._iso_seconds(start_time) >= OC._iso_seconds(end_time):
        return C._no("Give a start_time earlier than end_time.")
    if not C._pos_int(window_seconds) or window_seconds > WINDOW_MAX:
        return C._no("Give window_seconds as a whole number from 1 to %d." % WINDOW_MAX)
    if action == "watch":
        if not C._pos_int(before) or not C._pos_int(after) or before == after or place_versions is not None:
            return C._no("For watch give two different positive place versions, before and after. Omit place_versions.")
        if bool(start_time) != bool(end_time):
            return C._no("For watch give both start_time and end_time, or omit both for the recent window.")
        if poll_seconds is not None and not C._pos_int(poll_seconds):
            return C._no("Give poll_seconds as a positive whole number or omit it to read each version once.")
    elif before is not None or after is not None or poll_seconds is not None or stop_on_new or window_seconds != 300:
        return C._no("Use action watch for before, after, window_seconds, poll_seconds and stop_on_new.")
    key, err = OC.read_key()
    if err:
        return err
    query = {"messageHashIds": message_hash_ids, "keyword": keyword, "placeId": place_id,
             "placeVersions": place_versions, "firstSeenPlaceVersion": first_seen_place_version,
             "startTime": start_time, "endTime": end_time}
    if any(key in str(v) for v in [universe_id, place_id, before, after, first_seen_place_version,
                                   start_time, end_time, keyword] + (message_hash_ids or []) + (place_versions or [])
           if v is not None):
        return C._no("Remove the key from the filters. Nothing was sent.", refusedRule="key-in-request")
    stop, base = C._gate(SCOPE, universe_id, allow_ids, False, False,
                         {"universeId": universe_id, "action": action}, "log details", read_only=True)
    if stop:
        return OC.redact(stop, key)
    if action == "watch":
        out = _watch(key, base, query, before, after, window_seconds, poll_seconds, stop_on_new, include_ids)
    else:
        raw, err = _read(key, universe_id, query)
        if err:
            return OC.redact(err, key)
        rows = [_row(r, include_ids) for r in raw]
        out = dict(_result(base, rows, len(rows)), rows=rows)
    return OC.redact(out, key)
