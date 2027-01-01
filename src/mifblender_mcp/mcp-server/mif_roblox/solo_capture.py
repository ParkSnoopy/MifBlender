# Copyright 2026 Mifsopo. All Rights Reserved.
"""The picture of a SOLO play test: rbx_play_probe kind screenshot with solo true.

A solo play test (StudioTestService:ExecutePlayModeAsync) is the only play session whose client is the device the
simulator has set (RB1800, RB1881); a multiplayer test's client is its own small window (RB1444). It opens no window of
its own: it plays in the edit Studio's window. A play client cannot read the pixels of its own capture (RB1503), so the
edit Studio's window is read (PrintWindow, no focus taken) once a second for as long as the test runs, and the frame kept
is the first one read at or after the moment the client itself says it had run for the asked seconds.

A frame is taken for the client's only when it was read inside the client's own time: at or after that moment, and before
the play server closed its window. The device is judged by numbers, not by the look of the picture: the client's
Camera.ViewportSize against the edit viewport's under the simulator, which a phone's safe area makes a little smaller
(844 x 390 to 749 x 388) and nothing else does.
"""
import threading
import time
import zlib

EVERY = 1.0                 # seconds between two reads of the window
MAX_FRAMES = 150            # compressed; the oldest go first, and the answer says how many
DEVICE_SLACK = 0.2          # how much of a side the simulator's safe area may take off the client's viewport


class SoloWatcher:
    """Reads the edit Studio's own window while a solo play test runs. The same stop, report, shot and client_states a
    _WindowKeeper has, so the probe handles either."""

    def __init__(self, L, own, every=EVERY):
        self.L, self.own, self.every = L, own, every
        self.frames, self.dropped, self.errors, self.reads, self.shot = [], 0, [], 0, None
        self.idents = {}
        self._stop = threading.Event()
        self._th = threading.Thread(target=self._run, daemon=True)
        self._th.start()

    def _read(self):
        desktop = self.L.desktop_for(self.own) if hasattr(self.L, "desktop_for") else None
        if desktop:
            with self.L._w32().window_desktop(desktop):
                return self.L.CAPTURE_WINDOW_CHECKED(self.own), self.L.CHILD_RECTS(self.own)
        return self.L.CAPTURE_WINDOW_CHECKED(self.own), self.L.CHILD_RECTS(self.own)

    def _run(self):
        while not self._stop.wait(self.every):
            at = time.time()
            try:
                info, rects = self._read()
            except Exception as exc:  # noqa: BLE001 - a failed read is said in the answer and never ends the probe
                if str(exc) not in self.errors and len(self.errors) < 5:
                    self.errors.append(str(exc))
                continue
            self.reads += 1
            image = (info or {}).get("image")
            if not image:
                continue
            w, h, rgba = image
            self.frames.append({"at": at, "w": w, "h": h, "z": zlib.compress(bytes(rgba), 1), "rects": rects,
                                "window": {k: v for k, v in info.items() if k != "image"}})
            if len(self.frames) > MAX_FRAMES:
                self.frames.pop(0)
                self.dropped += 1

    def stop(self):
        self._stop.set()
        self._th.join(10)

    def client_states(self):
        return {}

    def report(self):
        return {"minimized": False, "solo": True, "ownStudio": self.own, "reads": self.reads, "frames": len(self.frames),
                "framesDropped": self.dropped, "errors": self.errors}


def pick(frames, from_ms, to_ms):
    """The first frame read in [from_ms, to_ms], or None. Without both times no frame can be shown to be the client's."""
    if not isinstance(from_ms, (int, float)) or not isinstance(to_ms, (int, float)):
        return None
    return next((f for f in frames if from_ms <= f["at"] * 1000 <= to_ms), None)


def device_check(client, edit):
    """(is the client the simulated device, why not) from its viewport and the edit viewport's under the simulator."""
    if not (isinstance(client, list) and len(client) == 2 and isinstance(edit, list) and len(edit) == 2):
        return False, "the client's viewport (%s) or the edit viewport's (%s) was not read" % (client, edit)
    for c, e in zip(client, edit):
        if not -2 <= e - c <= DEVICE_SLACK * e:
            return False, "the client drew %g x %g, the simulated device's viewport is %g x %g" % (*client, *edit)
    return True, None


def answer(r, watcher, device, edit_view, window_end, tools):
    """The probe's answer with the picture put in, or failed saying what is missing. window_end is the play server's own
    clock (seconds) when its window ended and it asked the client for its report. tools gives _viewport_box, _crop_rgba
    and _save_rgba."""
    client = next((c for c in r.get("clients") or [] if isinstance(c, dict)), None)
    r.update(solo=True, simulatedDevice=device, editViewport=edit_view)
    if client is None:
        r.update(ok=False, error=r.get("error") or "the solo client did not report, so no frame can be shown to be its own")
        return r
    size, start = client.get("viewport"), (client.get("capture") or {}).get("atMs")
    end = window_end * 1000 if isinstance(window_end, (int, float)) else None
    r["clientViewport"] = size
    frame = pick(watcher.frames, start, end)
    if frame is None:
        r.update(ok=False, refusedRule="capture-not-this-run", error=(
            "no picture of Studio's window was read between the client's capture time (%s) and its end (%s): %d read, %d "
            "frames kept%s" % (start, end, watcher.reads, len(watcher.frames),
                              "; " + "; ".join(watcher.errors) if watcher.errors else "")))
        return r
    own = frame["window"]
    if own.get("ownerBefore") != watcher.own or own.get("ownerAfter") != watcher.own or own.get("printed") is False:
        r.update(ok=False, refusedRule="capture-not-this-run", windowCheck=own,
                 error="the window read is not shown to be this daemon's Studio (pid %s): %s" % (watcher.own, own))
        return r
    w, h, rgba = frame["w"], frame["h"], zlib.decompress(frame["z"])
    crop, why = tools._viewport_box(frame["rects"], size, w, h)
    if crop is None and device is not None:
        # the simulator draws the device inside the edit viewport, whose window keeps its own size
        crop, why2 = tools._viewport_box(frame["rects"], edit_view, w, h)
        why = "%s; %s" % (why, why2) if crop is None else None
    if crop:
        w, h, rgba = tools._crop_rgba(w, h, rgba, crop)
    shot = tools._save_rgba(w, h, rgba, "play_solo")
    r.update(screenshot=shot, captureRoute="studio-window", ok=bool(r.get("ok")) and bool(shot.get("ok")),
             capture={"atMs": round(frame["at"] * 1000), "clientAskedMs": start,
                      "lateMs": round(frame["at"] * 1000 - start), "pid": watcher.own, "viewport": crop,
                      "clientViewport": size, "cropped": bool(crop)})
    if not shot.get("ok"):
        r["error"] = "the solo play test's picture: %s" % shot.get("error")
    if not crop:
        r["captureWarning"] = "the image is Studio's whole window, not only its 3D viewport: %s" % why
    if device is not None:
        same, why = device_check(size, edit_view)
        r["clientIsDevice"] = same
        if not same:
            r.update(ok=False, refusedRule="not-the-device", error="the simulator is set to %s but %s" % (device, why))
    return r
