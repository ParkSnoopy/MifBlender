# Copyright 2026 Mifsopo. All Rights Reserved.
"""rbx_play_probe own_studio: the same probe, run in a hidden Studio of its own on a copy of the saved place.

A probe holds the Studio it runs in: the plugin's loop is one thread, so that Studio answers nothing else for the whole
test. Here a helper process (this file, started with a free port as MIF_ROBLOX_PORT) launches a second Studio on a marked
copy of the saved file, runs the probe there under the machine's play lock as every probe does, and closes that Studio by
its pid. The edit Studio never enters play.

What runs is the FILE, so an edit that is not saved is not tested: writes of this bridge after the last save refuse the
call, and the answer says that a person's own unsaved edits cannot be seen from here.

    parent  run(T, wanted, given)         picks the file and the port, waits, checks that nothing is left
    helper  python -m mif_roblox.own_studio   reads {place, wait, probe} on stdin, writes the answer to the file it is named
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

PORTS = range(8760, 8790)
LAUNCH_WAIT = 180
SPARE = 90                    # seconds beyond the launch, the lock and the probe: closing the Studio and writing the answer
FULL = ("clients", "players", "camera", "frame_times", "client_windows", "plan")    # a client probe writes outside scratch
FULL_KINDS = ("screenshot", "members", "budget", "fire", "prompt")
NOT_HERE = ("restart", "collect", "withhold_args", "stop_leftover")


def _no(why, **kw):
    return dict({"ok": False, "ran": False, "refusedRule": "own-studio", "error": why}, **kw)


def free_port(skip=()):
    """A port nothing listens on, tried by binding it. None when all are taken."""
    for port in PORTS:
        if port in skip:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    return None


def source(T, L, wanted):
    """(the file to copy, a refusal, what is known of its age). wanted true takes the connected Studio's own file."""
    if isinstance(wanted, str):
        if not os.path.isfile(wanted) or not wanted.lower().endswith((".rbxl", ".rbxlx")):
            return None, _no("own_studio is true, or the path of an existing .rbxl or .rbxlx file"), None
        return wanted, None, {"from": "the path given"}
    pid = T._own_studio_pid()
    if not pid:
        return None, _no("no Studio is connected, so which file to copy is not known: give own_studio the file's path"), None
    saved = T._saved_state(pid)
    writes = (saved.get("bridgeWritesSince") or {}).get("count")
    path = saved.get("savedPath")
    if not path:
        path = next((r.get("place") for r in L.ours(T.PORT) if r.get("pid") == pid), None)
    if not path or not os.path.isfile(path):
        return None, _no("the connected Studio's place has no file on this machine that is known here: save it (rbx_place_"
                         "save), or give own_studio the file's path", saved=saved), None
    if writes != 0:
        return None, _no("%s writes were made after the last save, and own_studio runs the saved file: save first "
                         "(rbx_place_save), or give own_studio the file's path to test it as it is"
                         % ("an unknown number of" if writes is None else writes), saved=saved, place=path), None
    return path, None, {"from": "the connected Studio's file", "lastSavedAt": saved.get("lastSavedAt"),
                        "note": "a person's own unsaved edits are not in the file, and cannot be seen from here"}


def _command():
    return [sys.executable, "-m", "mif_roblox.own_studio"]


def run(T, wanted, given):
    """The probe's answer with ownStudio beside it. given is rbx_play_probe's own arguments, without own_studio."""
    from mif_roblox import launch as L
    if wanted is not True and not isinstance(wanted, str):
        return _no("own_studio is true, or the path of an existing .rbxl or .rbxlx file")
    bad = sorted(k for k in NOT_HERE if given.get(k) not in (None, False))
    if bad or given.get("kind") == "save_place":
        return _no("own_studio runs one fresh probe on a copy: leave out %s" % (", ".join(bad) or "kind save_place"))
    try:
        json.dumps(given)
    except (TypeError, ValueError) as exc:
        return _no("the probe's arguments are not plain values: %s" % exc)
    place, refusal, age = source(T, L, wanted)
    if refusal:
        return refusal
    port = free_port(skip=(T.PORT,))
    if port is None:
        return _no("no free port in %d-%d for the second Studio's daemon" % (PORTS[0], PORTS[-1]))
    limit = LAUNCH_WAIT + float(given.get("lock_wait", 600)) + max(60.0, float(given.get("timeout", 60))) \
        + float(given.get("settle", 0)) + SPARE
    began = time.time()
    with tempfile.TemporaryDirectory(prefix="mif_own_studio_") as folder:
        answer, marks = os.path.join(folder, "answer.json"), os.path.join(folder, "marks.json")
        # a name of its own, so the marked copy rbx_launch makes never meets one another lane saved work in
        stem, ext = os.path.splitext(os.path.basename(place))
        taken = os.path.join(folder, "%s_own_%s%s" % (stem, time.strftime("%Y%m%d_%H%M%S"), ext))
        try:
            shutil.copyfile(place, taken)
        except OSError as exc:
            return _no("the saved place could not be copied: %s" % exc, place=place)
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = dict(os.environ, MIF_ROBLOX_PORT=str(port),
                   PYTHONPATH=here + os.pathsep + os.environ.get("PYTHONPATH", ""))
        env.pop("MIF_ROBLOX_DETACHED_DAEMON", None)        # the daemon ends with the helper
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with open(os.path.join(folder, "log.txt"), "w+", encoding="utf-8", errors="replace") as log:
            # window: none - CREATE_NO_WINDOW; the helper's output goes to its log
            proc = subprocess.Popen(_command(), cwd=here, env=env, stdin=subprocess.PIPE, stdout=log,
                                    stderr=subprocess.STDOUT, creationflags=flags, text=True, encoding="utf-8")
            late = False
            try:
                proc.communicate(json.dumps({"place": taken, "answer": answer, "marks": marks, "probe": given}),
                                 timeout=limit)
            except subprocess.TimeoutExpired:
                late = True
                proc.kill()
                proc.wait(10)
            except BaseException:
                proc.kill()
                proc.wait(10)
                _close_left(L, _load(marks))
                raise
            log.seek(0)
            said = log.read()[-1500:]
        r, mark = _load(answer), _load(marks)
    own = dict(mark, port=port, source=place, sourceAge=age, seconds=round(time.time() - began, 1))
    own["left"] = _close_left(L, mark) + ([] if free_port_is(port) else ["something still listens on port %d" % port])
    if late or not r:
        r = {"ok": False, "outcomeUnknown": True,
             "error": ("the second Studio's run did not end within %g s and its helper was stopped" % limit if late else
                       "the helper ended without an answer (exit code %s): %s" % (proc.returncode, said.strip() or "it "
                                                                                 "printed nothing"))}
    r["ownStudio"] = own
    if own["left"]:
        r.update(ok=False, error="; ".join(filter(None, [r.get("error")] + own["left"])))
    return r


def free_port_is(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def _load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            got = json.load(fh)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _close_left(L, mark):
    """End what the helper left behind, by the pid it recorded: launch.close checks that the pid is still that launch."""
    pid = mark.get("studioPid")
    if not pid or L.PROC_GONE(pid):
        return []
    left = []
    for p, _start in L.leftover_tests(pid):
        if not L.TERMINATE(p):
            left.append("play test process %s is still running" % p)
    done = L.close(pid, True)
    if not done.get("closed"):
        left.append("the second Studio, pid %s, is still running: %s" % (pid, done.get("error") or done))
    return left


def helper(job, T, L):
    """One launch, one probe, one close. Writes its marks as it goes, so a stopped helper's Studio can still be found."""
    mark = {}

    def note(**kw):
        mark.update(kw)
        with open(job["marks"] + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(mark, fh)
        os.replace(job["marks"] + ".tmp", job["marks"])
    try:
        up = T.rbx_launch(place_file=job["place"], wait_seconds=LAUNCH_WAIT, hidden=True)
        note(studioPid=up.get("pid") or next(iter(up.get("studioPids") or []), None), copy=up.get("place"),
             launchSeconds=up.get("waitedSeconds"))
        if not up.get("ok"):
            return dict({k: up.get(k) for k in ("error", "refusedRule", "studios")}, ok=False, ran=False,
                        step="launching the second Studio")
        probe = job["probe"]
        if probe.get("kind") in FULL_KINDS or any(probe.get(k) not in (None, False) for k in FULL):
            mode = T.rbx_set_mode("full")          # its own refusals stand: the person's policy decides
            note(mode=mode.get("mode"), modeError=mode.get("error"))
        return T.rbx_play_probe(**probe)
    finally:
        if mark.get("studioPid"):
            shut = T.rbx_close(discard=True)
            note(closed=shut.get("ok") is True and bool(L.PROC_GONE(mark["studioPid"])), closeError=shut.get("error"))


def main():
    job = json.loads(sys.stdin.read())
    from mif_roblox import launch as L
    from mif_roblox import tools as T
    try:
        r = helper(job, T, L)
    except Exception as exc:  # noqa: BLE001 - the parent reads one answer, a crash's included
        r = {"ok": False, "outcomeUnknown": True, "error": "%s: %s" % (type(exc).__name__, exc)}
    with open(job["answer"] + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(r, fh, default=str)
    os.replace(job["answer"] + ".tmp", job["answer"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
