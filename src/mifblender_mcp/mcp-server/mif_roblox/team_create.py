# Copyright 2026 Mifsopo. All Rights Reserved.
"""Team Create in the publish preflight and the script collaboration guard. GET only.

Roblox's reference lists separate scopes for the setting and presence. The presence route has no response model
in the reference read on 2026-12-26. A successful HTTP status alone cannot establish a member count.
"""

from mif_roblox import opencloud as OC

SETTING_SCOPE = ("legacy-team-collaboration", "manage")
MEMBERS_SCOPE = ("universe.team-create", "read")
SETTING = "/legacy-develop/v1/universes/%d/teamcreate"
MEMBERS = "/teamcreate/v1/MultiGetUniversesActiveSessionMembers?ids=%d"
CHOICE = ("Reading the setting needs legacy-team-collaboration:manage. This also allows switching Team Create on "
          "and off, so only the person decides whether to grant it.")
MANUAL = "The person checks File > Collaborate is off and closes any open edit session for this place."


def _get(key, universe_id, route, scope):
    from mif_roblox import domain_cloud2 as C
    path = route % universe_id
    status, body, _waited = OC._call("GET", path, key, timeout=10, tries=1)
    if status == 200:
        return OC.redact(body, key), None
    if status in (401, 403):
        # Introspection would send a POST. A refusal alone cannot tell us which universes the key covers.
        refusal = C.scope_refusal(status, body, universe_id, scope, "GET " + path, introspect=False)
        return None, refusal["error"]
    if status == 429:
        return None, "Roblox rate limited GET %s (429). Wait before running the check again" % path
    if OC.outcome_unknown(status):
        return None, "GET %s gave no usable reply (%s). Try the check again later" % (path, status or "no reply")
    return None, "GET %s answered %s. Check the universe and the key's permissions" % (path, status)


def _members(key, universe_id):
    """Return counts by place id and no error, or None and why the counts could not be established."""
    _body, error = _get(key, universe_id, MEMBERS, MEMBERS_SCOPE)
    if error:
        return None, error
    # The reference gives no fields for this reply. An empty or partial reply cannot prove that nobody has this
    # place open. Keep the body private until its place and member fields have been established.
    return None, ("Roblox answered the active session request, but its member and place fields have not been "
                  "verified. Check the open sessions in Studio")


def check(universe_id, place_id):
    """The teamCreateOff row, shared by the preflight and the guard. An unread check always asks the person."""
    from mif_roblox import domain_cloud2 as C
    read = {"state": "unread"}

    def ask(why):
        return {"status": "ask", "read": read, "why": "%s. %s" % (why, CHOICE), "step": MANUAL}

    if not C._pos_int(universe_id) or not C._pos_int(place_id):
        return ask("Give a published place_id so its universe and place can be checked")
    read.update(universeId=universe_id, placeId=place_id)
    try:
        key, error = OC.read_key()
        if error:
            return ask(error["error"])
        body, error = _get(key, universe_id, SETTING, SETTING_SCOPE)
        if error:
            return ask(error)
        enabled = body.get("isEnabled") if isinstance(body, dict) else None
        if not isinstance(enabled, bool):
            return ask("The Team Create setting did not answer true or false")
        read["state"] = "on" if enabled else "off"
        if not enabled:
            return {"status": "pass", "read": read}
        counts, error = _members(key, universe_id)
        if error:
            return ask("Team Create is on. The active session members are unread. %s" % error)
        here = counts.get(place_id, 0)
        elsewhere = sum(n for pid, n in counts.items() if pid != place_id)
        read.update(memberCount=here, otherPlaceMemberCount=elsewhere)
        why = "Team Create is on. %d member(s) have this place open" % here
        if elsewhere:
            why += ". %d member(s) have other places in this universe open" % elsewhere
        return {"status": "fail", "read": read, "why": why,
                "step": "Save edits and close this place's edit sessions. The person switches Team Create off in "
                        "File > Collaborate, then runs the preflight again."}
    except Exception:  # noqa: BLE001 - a damaged reply must neither expose its contents nor fail the script guard
        return ask("The Team Create read did not finish. Run the check again")
