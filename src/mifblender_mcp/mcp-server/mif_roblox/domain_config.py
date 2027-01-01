# Copyright 2026 Mifsopo. All Rights Reserved.
"""Roblox experience configs through Open Cloud.

Routes and models from Roblox's public reference, read 2026-12-26. They have not been measured on a live universe.
The draft is a changeset. A restore replaces that changeset and needs a separate publish to reach the experience.
"""
import json

from mif_roblox import domain_cloud2 as C
from mif_roblox import opencloud as OC

__all__ = ["rbx_config"]

ROOT = "/creator-configs-public-api/v1/configs/universes/%d/repositories/%s"
REPOSITORIES = ("InExperienceConfig", "RecommendationServicesConfig", "DataStoresConfig", "ExtendedServicesConfig",
                "LeaderboardsConfig", "ExperienceUserConfig", "JourneysConfig", "AntiCheatConfig", "DataCaptureConfig")
STRATEGIES = ("GradualRollout", "Immediate")
READ = ("universe", "read")
WRITE = ("universe", "write")


def _read(key, uid, path, draft=False):
    st, body = C._get(key, path)
    if st == 404 and isinstance(body, dict) and body.get("detail"):
        # These two GETs document absence, including the interval before a first publish becomes visible.
        return {"ok": True, "ran": True, "status": st, "notFound": True, "entries": {},
                "note": body["detail"]}
    if st != 200 or not isinstance(body, dict):
        return C._failed(st, body, uid, READ, "GET " + path)
    out = {"ok": True, "ran": True, "status": st, "entries": {}}
    fields = {"entries": dict, "conditionalRules": dict}
    if draft:
        fields["draftHash"] = str
    else:
        fields["metadata"] = dict
    for name, kind in fields.items():
        value = body.get(name)
        if value is None:
            continue
        if not isinstance(value, kind):
            return {"ok": False, "ran": True, "status": st,
                    "error": "%s did not read as %s. Read the repository again" % (
                        name, "text" if kind is str else "an object")}
        out[name] = value
    if "conditionalRules" in out:
        # Drop null optional fields, keeping null entries and individual rule deletions intact.
        rules = {n: v for n, v in out["conditionalRules"].items() if v is not None}
        if not isinstance(rules.get("rules", {}), dict) or not isinstance(rules.get("rulesOrder", []), list):
            return {"ok": False, "ran": True, "status": st,
                    "error": "expected a rules object and a rulesOrder list. Read the repository again"}
        out["conditionalRules"] = rules
    return out


def _revisions(key, uid, path, page_size, skip):
    rows, seen = [], set()
    while True:
        st, body = C._get(key, path, {"MaxPageSize": page_size, "Skip": skip + len(rows)})
        if st != 200 or not isinstance(body, dict):
            return C._failed(st, body, uid, READ, "GET " + path)
        page = body.get("revisions")
        if page is None:
            page = []
        if not isinstance(page, list) or not all(isinstance(r, dict) for r in page):
            return {"ok": False, "ran": True, "status": st,
                    "error": "the revisions list did not read. Check the repository and read revisions again"}
        if not page:
            break
        stamp = json.dumps(page, sort_keys=True)
        if stamp in seen:
            return {"ok": False, "ran": True, "revisions": rows, "truncated": True,
                    "error": "Roblox repeated a revisions page. Read revisions again with a different page_size"}
        seen.add(stamp)
        rows.extend(page)
        if len(page) < page_size:
            break
    out = {"ok": True, "ran": True, "revisions": rows, "count": len(rows), "skip": skip}
    if not rows:
        out["note"] = "no revisions were returned at this offset"
    return out


def _draft_values(draft):
    """Keep descriptions out of value comparisons. A null entry removes the published key."""
    values, descriptions = {}, {}
    for name, entry in draft["entries"].items():
        if isinstance(entry, dict) and ("value" in entry or "description" in entry):
            if entry.get("description") is not None:
                descriptions[name] = entry["description"]
            if "value" in entry:
                values[name] = entry["value"]
        else:
            values[name] = entry
    return values, descriptions


def _apply(before, changes):
    after = dict(before)
    for name, value in changes.items():
        if value is None:
            after.pop(name, None)
        else:
            after[name] = value
    return after


def _same(a, b):
    # JSON booleans are different from 0 and 1, including inside a list or object.
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(v, b[k]) for k, v in a.items())
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return isinstance(a, bool) == isinstance(b, bool) and a == b


def _preview(before, changes):
    rows, unchanged = {}, []
    for name, value in changes.items():
        rows[name] = {"before": before.get(name), "after": value}
        if (name not in before if value is None else name in before and _same(before[name], value)):
            unchanged.append(name)
    return rows, unchanged


def _rules_after(published, delta):
    rules = published.get("conditionalRules", {})
    return {"rules": _apply(rules.get("rules", {}), delta.get("rules", {})),
            "rulesOrder": delta.get("rulesOrder", rules.get("rulesOrder", []))}


def _empty_draft(draft):
    rules = draft.get("conditionalRules", {})
    return not (draft["entries"] or rules.get("rules") or rules.get("rulesOrder"))


def _check_write(action, got, answer, published, expected, descriptions, rules):
    if not got.get("ok"):
        return False
    if action == "discard":
        return got.get("notFound") is True or _empty_draft(got)
    if action == "publish":
        if got.get("notFound"):
            return False
        entries = got["entries"]
        if descriptions:
            if not all(isinstance(v, dict) for v in entries.values()):
                return False
            if not all(n in entries and entries[n].get("description") == d for n, d in descriptions.items()):
                return False
            entries = {n: v["value"] for n, v in entries.items() if "value" in v}
        if not _same(entries, expected):
            return False
        if rules and not _same(_rules_after(got, {}), _rules_after(published, rules)):
            return False
        version = answer.get("configVersion")
        metadata = got.get("metadata") or {}
        return version is None or metadata.get("configVersion") in (None, version)
    returned = answer.get("draftHash")
    if action == "restore":
        # The restore route returns a draft hash, not a published version or a snapshot.
        return isinstance(returned, str) and bool(returned) and got.get("draftHash") == returned
    if returned is not None and got.get("draftHash") != returned:
        return False
    values, _descriptions = _draft_values(got)
    return _same(_apply(published["entries"], values), expected)


def _write(key, uid, path, out, published, expected, descriptions, rules):
    req, action = out["request"], out["action"]
    data = json.dumps(req["body"], allow_nan=False).encode("utf-8") if "body" in req else None
    st, answer, _w = OC._call(req["method"], req["path"], key, data, "application/json" if data else None,
                              timeout=60, tries=1)
    answer = OC.redact(answer, key)
    out.update(ran=True, sent=True, status=st, answer=answer, verified=False)
    reply = answer if isinstance(answer, dict) else {}
    read_action = "read" if action == "publish" else "draft"
    target = path + ("/full" if descriptions else "") if action == "publish" else path + "/draft"
    got = _read(key, uid, target, draft=action != "publish")
    out["readBack"] = got
    if OC.outcome_unknown(st):
        return dict(out, ok=False, outcomeUnknown=True,
                    error="the %s was sent once and answered %s. Its outcome is unknown. Use rbx_config action %s "
                          "before deciding whether to send another write" % (action, st or "nothing", read_action))
    if st != 200:
        failure = C._failed(st, answer, uid, WRITE, req["method"] + " " + req["path"])
        detail = str(reply.get("detail") or C._message(answer))
        old_hash = req.get("body", {}).get("draftHash")
        if old_hash and (st in (409, 412) or st == 400 and (
                "hash" in detail.lower() or got.get("ok") and got.get("draftHash") != old_hash)):
            failure.update(refusedRule="stale-draft",
                           error="Roblox refused the draft hash. The draft changed. Read action draft and preview "
                                 "the change again before confirming it")
        out.update(failure)
        return out
    if not got.get("ok"):
        return dict(out, ok=False, outcomeUnknown=True, refusedRule=got.get("refusedRule"),
                    error="Roblox accepted the %s but its read-back failed. Use action %s before another write. %s"
                          % (action, read_action, got.get("error")))
    if action == "restore":
        out.update(staged=True, published=False,
                   note="restore replaces the draft. Review it with action draft and publish separately to apply it")
    good = _check_write(action, got, reply, published, expected, descriptions, rules)
    if good:
        return dict(out, ok=True, verified=True)
    if action == "publish":
        version = reply.get("configVersion")
        seen = (got.get("metadata") or {}).get("configVersion")
        if (req["body"].get("deploymentStrategy") == "GradualRollout" or got.get("notFound")
                or C._whole(version) and C._whole(seen) and seen < version):
            return dict(out, ok=False, pending=True,
                        error="Roblox accepted the publish but the new config is not visible yet. Use action read "
                              "again after rollout and check the version and values before another publish")
    return dict(out, ok=False, error="the %s read-back did not match the request. Inspect readBack and use action %s "
                                    "before another write" % (action, read_action))


def _config(key, action, uid, repository, full, values, remove, revision_id, message, deployment_strategy,
            page_size, skip, confirm, dry_run, allow_ids):
    path = ROOT % (uid, repository)
    out = {"action": action, "universeId": uid, "repository": repository}
    if action == "read":
        return dict(out, **_read(key, uid, path + ("/full" if full else "")))
    if action == "revisions":
        return dict(out, **_revisions(key, uid, path + "/revisions", page_size, skip))
    published, expected, descriptions, rules = {}, {}, {}, {}
    if action in ("change", "publish"):
        published = _read(key, uid, path)
        if not published["ok"]:
            return dict(out, **published)
    draft = _read(key, uid, path + "/draft", draft=True)
    if action == "draft" or not draft["ok"]:
        return dict(out, **draft)
    digest = draft.get("draftHash")
    missing = draft.get("notFound", False) or (digest is None and _empty_draft(draft))
    if action in ("discard", "publish") and missing:
        return dict(out, **C._no("there is no draft to %s. Use action change to stage values first" % action,
                                 refusedRule="empty-draft", sent=False))
    if action != "restore" and not missing and not (isinstance(digest, str) and digest):
        return dict(out, **C._no("the existing draft returned no draftHash. Read action draft again before writing",
                                 refusedRule="missing-draft-hash", sent=False))
    body = {} if missing else {"draftHash": digest}
    if action == "restore":
        out["replacesDraft"] = not missing
        out["restore"] = "clears the current draft and stages this revision. Review the draft and publish separately"
        req = {"method": "POST", "path": path + "/revisions/" + C._q(revision_id) + "/restore"}
    elif action == "discard":
        out["draft"] = draft
        req = {"method": "DELETE", "path": path + "/draft", "body": body}
    else:
        staged, details = _draft_values(draft)
        before = published["entries"]
        if action == "change":
            before = _apply(before, staged)
            changes = dict(values)
            changes.update(dict.fromkeys(remove))
        else:
            changes, descriptions = staged, details
            rules = draft.get("conditionalRules", {})
            if descriptions:
                out["descriptions"] = descriptions
            if rules:
                out["conditionalRules"] = rules
        rows, unchanged = _preview(before, changes)
        out.update(changes=rows, unchanged=unchanged)
        expected = _apply(before, changes)
        if action == "change":
            patch = {n: v for n, v in changes.items() if n not in unchanged}
            if not patch:
                return dict(out, ok=True, ran=True, dryRun=dry_run or not confirm, sent=False,
                            note="every requested key already has that value in the draft or published config")
            body["entries"] = patch
            req = {"method": "PATCH", "path": path + "/draft", "body": body}
        else:
            if len(changes) == len(unchanged) and not descriptions and not rules.get("rules") and "rulesOrder" not in rules:
                return dict(out, **C._no("the draft has no changes to publish. Use action change to stage values first",
                                         refusedRule="empty-draft", sent=False))
            if message is not None:
                body["message"] = message
            if deployment_strategy is not None:
                body["deploymentStrategy"] = deployment_strategy
            req = {"method": "POST", "path": path + "/publish", "body": body}
    out["request"] = req
    stop, out = C._gate(WRITE, uid, allow_ids, confirm, dry_run, out, "this experience config " + action)
    if stop is not None:
        return stop
    return _write(key, uid, path, out, published, expected, descriptions, rules)


@C._cloud_tool
def rbx_config(action: str, universe_id: int, repository: str = "InExperienceConfig", full: bool = False,
               values: dict = None, remove: list = None, revision_id: str = None, message: str = None,
               deployment_strategy: str = None, page_size: int = 50, skip: int = 0, confirm: bool = False,
               dry_run: bool = True, allow_ids: list = None) -> dict:
    "Roblox Open Cloud: read experience config values and metadata, change or discard a draft, publish it, list revisions and restore a revision. The routes come from Roblox's reference and have not been measured on a live universe. universe_id is the experience. Free reads with universe:read are action read (full true includes metadata), draft and revisions (page_size per request, skip initial revisions). repository defaults to InExperienceConfig, the only writable repository. change previews values by key and remove as a list of keys against the published config and draft. Unchanged keys are left out of the PATCH. discard deletes the draft. publish previews the draft and takes optional message and deployment_strategy (GradualRollout or Immediate). restore takes revision_id, clears the current draft and stages the revert for a separate publish. All writes default to dry_run true and need confirm true, dry_run false, full mode, universe:write and the universe on the write-target list or in allow_ids. Each write is sent once and read back. If outcomeUnknown is true, read the draft or published config before another write."
    if action not in ("read", "draft", "change", "discard", "publish", "revisions", "restore"):
        return C._no("action is read, draft, change, discard, publish, revisions or restore")
    if not C._pos_int(universe_id):
        return C._no("universe_id is the experience's universe id, a positive whole number")
    if repository not in REPOSITORIES:
        return C._no("repository is one of " + ", ".join(REPOSITORIES))
    if repository != "InExperienceConfig" and action not in ("read", "draft", "revisions"):
        return C._no("this repository is read only here. Use InExperienceConfig for writes",
                     refusedRule="read-only", sent=False)
    if not all(isinstance(v, bool) for v in (full, confirm, dry_run)):
        return C._no("full, confirm and dry_run are true or false")
    if action == "revisions" and not (C._pos_int(page_size) and C._whole(skip) and skip >= 0):
        return C._no("page_size is a positive whole number and skip is a whole number from zero")
    if action == "restore" and not (isinstance(revision_id, str) and revision_id.strip()
                                    and revision_id not in (".", "..")):
        return C._no("restore needs revision_id from action revisions")
    if message is not None and not isinstance(message, str):
        return C._no("message is text for the publish")
    if deployment_strategy is not None and deployment_strategy not in STRATEGIES:
        return C._no("deployment_strategy is GradualRollout or Immediate, or omit it")
    values = {} if values is None else values
    remove = [] if remove is None else remove
    if not isinstance(values, dict) or not isinstance(remove, list):
        return C._no("values is an object of key to value and remove is a list of keys")
    if action == "change":
        if not values and not remove:
            return C._no("change needs values or keys in remove")
        if not all(isinstance(n, str) and n for n in list(values) + remove):
            return C._no("give each config key as non-empty text")
        if any(v is None for v in values.values()) or set(values).intersection(remove):
            return C._no("put each deletion in remove alone. Give a non-null value for each key in values")
        try:
            json.dumps(values, allow_nan=False)
        except (TypeError, ValueError):
            return C._no("give JSON values with finite numbers")
    key, err = OC.read_key()
    if err:
        return err
    args = [values, remove, revision_id, message]
    if OC.redact(args, key) != args:
        return C._no("a parameter holds the Open Cloud key. Remove it from the request",
                     refusedRule="key-in-request", sent=False)
    return OC.redact(_config(key, action, universe_id, repository, full, values, remove, revision_id, message,
                             deployment_strategy, page_size, skip, confirm, dry_run, allow_ids), key)
