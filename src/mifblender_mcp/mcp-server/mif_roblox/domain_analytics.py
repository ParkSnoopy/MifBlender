# Copyright 2026 Mifsopo. All Rights Reserved.
"""Read-only experience analytics through Roblox Open Cloud.

Routes and response fields come from Roblox's reference, read 2026-12-26. No live universe has been measured.
Metric and dimension names belong to Roblox. The reference gives no enumeration or discovery route for their names.
"""
import datetime
import json
import math
import re
import statistics
import time

from mif_roblox import domain_cloud as C
from mif_roblox import domain_cloud2 as C2
from mif_roblox import domain_store as S
from mif_roblox import opencloud as OC

__all__ = ["rbx_analytics_query"]

QUERY = "/analytics-query-api/v1/universes/%d/"
BENCHMARKS = "/analytics-benchmark/v1/universes/%d/benchmarks"
GUIDE = "https://create.roblox.com/docs/cloud/guides/analytics"
GRANULARITIES = ("OneMinute", "HalfHour", "OneHour", "OneDay", "OneWeek", "OneMonth", "None")
OPERATIONS = ("In", "NotIn", "GreaterThan", "GreaterThanOrEqual", "LessThan", "LessThanOrEqual", "Match")
POLL_SECONDS = 30
POLL_GAP = 2
DATE = re.compile(r"\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?(?:Z|[+-]\d\d:[0-5]\d)?)?")


def _utc(value):
    if not isinstance(value, str) or not DATE.fullmatch(value):
        raise ValueError
    stamp = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=datetime.timezone.utc)
    return stamp.astimezone(datetime.timezone.utc)


def _range(start, end, label, benchmark=False):
    try:
        a, b = _utc(start), _utc(end)
    except (ValueError, OverflowError):
        return None, C2._no("give %sstart and %send as YYYY-MM-DD or ISO times such as 2026-01-01T12:00:00Z"
                            % (label, label))
    if b < a:
        return None, C2._no("%send is before %sstart in UTC. Check the dates and offsets" % (label, label))
    if benchmark and b - a > datetime.timedelta(days=400):
        return None, C2._no("benchmarks needs end at most 400 days after start")
    return {"startTime": a.isoformat().replace("+00:00", "Z"),
            "endTime": b.isoformat().replace("+00:00", "Z")}, None


def _name(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _names(values):
    return isinstance(values, list) and bool(values) and all(_name(v) for v in values)


def _filters_ok(filters, benchmark):
    if not isinstance(filters, list):
        return False
    for f in filters:
        if not isinstance(f, dict) or not _name(f.get("dimension")):
            return False
        if benchmark:
            if set(f) != {"dimension", "value"} or not isinstance(f["value"], str):
                return False
        elif (set(f) - {"dimension", "operation", "values"} or f.get("operation") not in OPERATIONS
              or not isinstance(f.get("values", []), list)
              or not all(isinstance(v, str) for v in f.get("values", []))):
            return False
    return True


def _unread(status=200):
    return {"ok": False, "ran": True, "status": status,
            "error": "Roblox returned an unreadable analytics result. Check the route in %s and retry" % GUIDE}


def _present(obj):
    # Optional fields can be null. Keep false and zero so a wrong type still fails its check.
    return {k: v for k, v in obj.items() if v is not None}


def _result(action, body):
    benchmark = action == "benchmarks"
    if benchmark:
        if not any(k in body for k in ("result", "availableTypes", "objective")):
            return _unread()
        body = _present(body)
        if (not isinstance(body.get("availableTypes", []), list)
                or not all(isinstance(v, str) for v in body.get("availableTypes", []))
                or not isinstance(body.get("objective", ""), str)):
            return _unread()
        result = body.get("result", {})
    else:
        result = _present(body).get("response", body if "values" in body else None)
    if not isinstance(result, dict):
        return _unread()
    rows = _present(result).get("values", [])
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return _unread()
    rows = [_present(row) for row in rows]
    out = {"ok": True, "ran": True}
    if action == "values":
        for row in rows:
            if (not _name(row.get("dimension"))
                    or not isinstance(row.get("values", []), list)
                    or not all(isinstance(v, dict) and isinstance(v.get("value"), str)
                               for v in row.get("values", []))):
                return _unread()
        count = sum(len(row.get("values", [])) for row in rows)
        out.update(values=rows, count=count, noData=count == 0)
    else:
        count = 0
        statuses = {}
        for row in rows:
            groups = row.get("breakdownValue" if benchmark else "breakdowns", [])
            if (not isinstance(groups, list)
                    or not all(isinstance(g, dict) and isinstance(g.get("dimension"), str)
                               and isinstance(g.get("value"), str) for g in groups)
                    or not isinstance(row.get("dataPoints", []), list)):
                return _unread()
            points = row.get("dataPoints", [])
            for p in points:
                if (not isinstance(p, dict) or not _name(p.get("time"))
                        or type(p.get("value")) not in (int, float) or not math.isfinite(p["value"])):
                    return _unread()
                status = p.get("status")
                if status is not None:
                    if not _name(status):
                        return _unread()
                    if status != "Valid":
                        statuses[status] = statuses.get(status, 0) + 1
            count += len(points)
            if not points:
                row.update(noData=True, note="Roblox returned no data points for this series")
        out.update(series=rows, pointCount=count, noData=count == 0)
        if statuses:
            out["nonValidByStatus"] = statuses
        if benchmark:
            out.update({k: body[k] for k in ("availableTypes", "objective") if k in body})
    if out["noData"]:
        out["note"] = "Roblox returned no data for this range. Check the dates, filters and available traffic"
    return out


def _read(key, universe_id, action, request, operation_id=None):
    route = "dimension-values" if action == "values" else "metrics"
    base = QUERY % universe_id
    path = BENCHMARKS % universe_id if action == "benchmarks" else base + route
    polls = 0
    if operation_id is None:
        # Both POST routes and the benchmark POST only read, so a lost reply can be retried safely.
        status, body, _w = OC._call("POST", path, key, json.dumps(request).encode("utf-8"), "application/json",
                                    timeout=30, tries=2, idempotent=True)
    else:
        status, body = 202, {}
    deadline = time.monotonic() + POLL_SECONDS
    while True:
        body = OC.redact(body, key)
        error = body.get("error") if isinstance(body, dict) else None
        if status in (200, 202):
            if (not isinstance(body, dict) or (error is not None and not isinstance(error, dict))
                    or (body.get("path") is not None and not isinstance(body["path"], str))
                    or (body.get("done") is not None and not isinstance(body["done"], bool))):
                return _unread(status)
        if status not in (200, 202) or error is not None:
            out = C2._failed(status, error if error is not None else body, universe_id, C.SCOPE_ANALYTICS,
                             ("GET " if polls else "POST ") + path)
            if status not in (401, 403):
                if OC.outcome_unknown(status) or status == 429:
                    out["error"] += ". Retry this read later"
                else:
                    out["error"] += ". Check metric and dimension names in Roblox's Analytics guide at " + GUIDE
            break
        if status == 200 and body.get("done") is not False:
            out = _result(action, body)
            break
        if action == "benchmarks":
            return _unread(status)
        if operation_id is None:
            resource = body.get("path")
            if not _name(resource):
                return _unread(status)
            # Only the last segment is an id. Never follow a server-supplied URL with the key.
            operation_id = resource.rsplit("/", 1)[-1]
            if not _name(operation_id) or operation_id in (".", "..") or "<redacted key>" in operation_id:
                return _unread(status)
        path = base + "operations/" + route + "/" + C2._q(operation_id)
        if polls >= POLL_SECONDS // POLL_GAP or deadline - time.monotonic() <= POLL_GAP:
            out = {"ok": False, "ran": True, "pending": True, "status": status,
                   "error": "Roblox is still preparing this result. Read the operation again with resume"}
            break
        if polls or request is not None:
            time.sleep(POLL_GAP)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            continue
        polls += 1
        status, body, _w = OC._call("GET", path, key, timeout=min(15, remaining), tries=1)
    out.update(polls=polls)
    if operation_id is not None:
        out["operationId"] = operation_id
        if out.get("pending") or OC.outcome_unknown(status) or status == 429:
            out["resume"] = {"action": action, "universe_id": universe_id, "operation_id": operation_id}
    return out


def _compare(key, universe_id, metrics, ranges, options):
    rows, failed = [], []
    not_run = None
    for i, metric in enumerate(metrics):
        sides = []
        for dates in ranges:
            result = _read(key, universe_id, "query", dict(options, metric=metric, **dates))
            if not result["ok"]:
                break
            points = [p["value"] for row in result["series"] for p in row.get("dataPoints", [])]
            side = dict(dates, mean=statistics.mean(points) if points else None, pointCount=len(points),
                        noData=not points)
            if result.get("nonValidByStatus"):
                counts = result["nonValidByStatus"]
                side.update(nonValidByStatus=counts,
                            note="The mean includes %s. Check these points before interpreting a change."
                                 % ", ".join("%s (%d)" % item for item in sorted(counts.items())))
            sides.append(side)
        if not result["ok"]:
            row = dict(result, metric=metric, **dates)
            if sides:
                row["first"] = sides[0]
            rows.append(row)
            failed.append(metric)
            # A refused key or a rate limit applies to the remaining requests too.
            if result["status"] in (401, 403, 429):
                not_run = metrics[i + 1:]
                break
            continue
        first, second = sides
        a, b = first["mean"], second["mean"]
        change = b - a if a is not None and b is not None else None
        row = {"metric": metric, "first": first, "second": second, "change": change,
               "percentChange": 100 * change / a if change is not None and a != 0 else None,
               "noData": change is None}
        if change is None:
            row["note"] = "No data in at least one range. A change needs points in both ranges"
        elif a == 0:
            row["note"] = "The first mean is zero, so percentage change is undefined"
        rows.append(row)
    out = {"ok": not failed, "ran": True, "comparisons": rows,
           "aggregation": "Arithmetic mean of the returned points in each range. Missing points are left out"}
    if failed:
        out["error"] = "Could not compare %s. Check the errors in those comparison rows" % ", ".join(failed)
        if not_run is not None:
            out.update(notRun=not_run, status=result["status"])
            for k in ("refusedRule", "scope", "keyHolds", "coversUniverse", "steps"):
                if k in result:
                    out[k] = result[k]
        return out
    out["noData"] = all(r["noData"] for r in rows)
    if out["noData"]:
        out["note"] = "No metric had data in both ranges. Check the dates and filters"
    return out


@C2._cloud_tool
def rbx_analytics_query(action: str, universe_id: int, metric: str = None, start: str = None, end: str = None,
                        granularity: str = None, breakdown: list = None, filters: list = None, dimensions: list = None,
                        metrics: list = None, compare_start: str = None, compare_end: str = None, limit: int = None,
                        benchmark_type: str = None, percentiles: list = None, benchmark_variant_id: str = None,
                        operation_id: str = None) -> dict:
    """Roblox Open Cloud reads experience analytics, daily users, retention, time series metrics, dimension values and benchmark percentiles, and compares two date ranges.
    The routes come from Roblox's reference and have not been measured on a live universe. Read only with the person's own key and universe.analytics:read over universe_id.
    For action query give metric, start and end, optional granularity (default OneDay), breakdown (dimension names), filters and a positive limit. Dates are YYYY-MM-DD or ISO times, sent in UTC. A day starts at midnight. An omitted offset means UTC. The end is exclusive except for benchmarks.
    Action values reads dimensions (a list of names) for the same metric and dates. Query and values filters are objects with dimension, operation and optional values (strings).
    Action benchmarks reads daily percentiles (up to ten integers from 0 to 100), with optional benchmark_type, benchmark_variant_id (l7_average) and filters of dimension and value. The inclusive end is at most 400 days after start.
    Action compare takes metrics (a list) or one metric, start and end, then compare_start and compare_end. Each range gives its arithmetic mean and point count. Change is second minus first. Percentage change is null for a zero first mean or missing data.
    Roblox supplies the names and values. Check metric and dimension names at https://create.roblox.com/docs/cloud/guides/analytics. Empty series answer noData true. A zero is kept and gaps stay empty.
    Points with a status other than Valid count toward the mean and are tallied in nonValidByStatus.
    A pending query or values read answers operationId and resume. Pass operation_id with the same action and universe_id to read it again."""
    if action not in ("query", "values", "benchmarks", "compare"):
        return C2._no("action is query, values, benchmarks or compare")
    if not C2._pos_int(universe_id):
        return C2._no("give universe_id as a positive whole number")
    benchmark = action == "benchmarks"
    options = {}
    if operation_id is not None:
        if action not in ("query", "values") or not _name(operation_id) or operation_id in (".", ".."):
            return C2._no("give the operation_id from a pending query or values read with its original action")
        if any(v is not None for v in (metric, start, end, granularity, breakdown, filters, dimensions, metrics,
                                       compare_start, compare_end, limit, benchmark_type, percentiles,
                                       benchmark_variant_id)):
            return C2._no("to resume, give just action, universe_id and operation_id from the pending answer")
    else:
        if action == "compare":
            if metric is not None and metrics is not None:
                return C2._no("give metrics or one metric for compare")
            metrics = [metric] if metrics is None else metrics
            if not _names(metrics):
                return C2._no("give one or more metric names in metrics. See " + GUIDE)
        elif not _name(metric):
            return C2._no("give metric as Roblox names it in " + GUIDE)
        elif any(v is not None for v in (metrics, compare_start, compare_end)):
            return C2._no("use action compare for metrics, compare_start and compare_end")
        dates, err = _range(start, end, "", benchmark)
        if err:
            return err
        if action == "compare":
            other, err = _range(compare_start, compare_end, "compare_")
            if err:
                return err
        if filters is not None:
            if not _filters_ok(filters, benchmark):
                return C2._no("give filters as a list of {dimension, value} for benchmarks" if benchmark else
                              "give filters as a list of {dimension, operation, values}. Use a list of strings for "
                              "values and an operation from " + ", ".join(OPERATIONS))
            options["filter"] = filters
        if breakdown is not None:
            if action != "query" or not _names(breakdown):
                return C2._no("give breakdown as a list of dimension names for action query")
            options["breakdown"] = breakdown
        if dimensions is not None:
            if action != "values" or not _names(dimensions):
                return C2._no("give dimensions as a list of dimension names for action values")
            options["dimensions"] = dimensions
        if benchmark:
            if granularity is not None or limit is not None:
                return C2._no("benchmarks are daily. Omit granularity and limit")
            if benchmark_type is not None:
                if not _name(benchmark_type):
                    return C2._no("give benchmark_type as a Roblox benchmark type or omit it")
                options["benchmarkType"] = benchmark_type
            if benchmark_variant_id is not None:
                if benchmark_variant_id != "l7_average":
                    return C2._no("use l7_average for benchmark_variant_id or omit it")
                options["benchmarkVariantId"] = benchmark_variant_id
            if percentiles is not None:
                if (not isinstance(percentiles, list) or not 1 <= len(percentiles) <= 10
                        or not all(C2._whole(p) and 0 <= p <= 100 for p in percentiles)):
                    return C2._no("give 1-10 percentiles, each a whole number from 0 to 100")
                options["percentiles"] = percentiles
        else:
            if any(v is not None for v in (benchmark_type, percentiles, benchmark_variant_id)):
                return C2._no("use action benchmarks for benchmark_type, percentiles and benchmark_variant_id")
            if granularity is not None and granularity not in GRANULARITIES:
                return C2._no("choose granularity from " + ", ".join(GRANULARITIES))
            if granularity is not None or action != "values":
                options["granularity"] = granularity or "OneDay"
            if limit is not None:
                if not C2._pos_int(limit):
                    return C2._no("give a positive whole number for limit or omit it")
                options["limit"] = limit

    key, err = OC.read_key()
    if err:
        return err
    supplied = [metric, metrics, options, operation_id]
    if OC.redact(supplied, key) != supplied:
        return C2._no("remove the key's text from the analytics arguments", refusedRule="key-in-request")
    # These POSTs only read. Use the scope check shared with the write gate without requiring a write target or Studio.
    info = OC.introspect()
    if not info.get("ok"):
        return OC.redact(C2._no("check the key with rbx_cloud_key_check. %s" % info.get("error"),
                                status=info.get("status")), key)
    if not info.get("enabled") or info.get("expired"):
        return C2._no("enable or renew the key in Creator Hub and run rbx_cloud_key_check", refusedRule="key-scope")
    scope = S.scope_check(C.SCOPE_ANALYTICS, universe_id, info)
    if not scope["ok"]:
        return OC.redact(C2._no("the key needs %s over universe %d. Check its access in Creator Hub"
                                % (scope["scope"], universe_id), scope=scope["scope"], refusedRule="key-scope",
                                keyHolds=scope["holds"], coversUniverse=scope["covers"], universeId=universe_id,
                                steps=[C.STEP % C.SCOPE_ANALYTICS]), key)
    if operation_id is not None:
        out = _read(key, universe_id, action, None, operation_id)
    elif action == "compare":
        out = _compare(key, universe_id, metrics, (dates, other), options)
    else:
        out = _read(key, universe_id, action, dict(options, metric=metric, **dates))
        out.update(metric=metric, **dates)
    out.update(action=action, universeId=universe_id)
    return OC.redact(out, key)
