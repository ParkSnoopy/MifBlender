#!/usr/bin/env python3
"""Remote Blender server: stores .blend bundles and returns full-size still renders.

Run on the render machine (private network, one MCP client):

    python mif_render_worker.py --host 0.0.0.0 --port 8793 --blender blender

Blend files live here, not on the MCP client:

    PUT    /blends/<name>[?overwrite=1]   multipart: scene.blend + dependency files
    GET    /blends                        list stored .blend files
    GET    /blends/<name>                 download the stored .blend bytes
    DELETE /blends/<name>                 delete a stored .blend and its files
    POST   /render?blend=<name>&frame=&scene=   render one full-size PNG and return it

A stored folder is <storage>/<name>/: scene.blend plus each dependency at its
relative path. Render output goes to a temporary folder, is returned as PNG
bytes, and is removed. Standard library only.
"""
import argparse
import atexit
import email.parser
import email.policy
import hashlib
import http.server
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import urllib.parse

BLENDER_TIMEOUT = 1800
STORAGE = ""
WORK_ROOT = ""
BLENDER = "blender"
STATE_LOCK = threading.Lock()


class StorageUnavailable(OSError):
    pass


def _require_storage():
    try:
        if not stat.S_ISDIR(os.stat(STORAGE).st_mode):
            raise NotADirectoryError(STORAGE)
    except OSError as exc:
        raise StorageUnavailable(str(exc)) from exc


def _safe_name(name):
    n = (name or "").replace("\\", "/")
    if not n or n.startswith("/") or "\x00" in n or re.match(r"^[A-Za-z]:", n):
        return None
    parts = [p for p in n.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def _blend_name(raw):
    n = urllib.parse.unquote(raw or "").strip()
    if (not n or "/" in n or "\\" in n or "\x00" in n or n in (".", "..")
            or not n.lower().endswith(".blend")):
        return None
    return n


def parse_multipart(ctype, body):
    """[(relative name, bytes)] from a multipart/form-data body. Refuses unsafe names."""
    msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(
        b"Content-Type: " + ctype.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
    if not msg.is_multipart():
        raise ValueError("body is not multipart/form-data")
    out = []
    for part in msg.iter_parts():
        fn = part.get_filename()
        data = part.get_payload(decode=True)
        if fn is None or data is None:
            continue
        safe = _safe_name(fn)
        if safe is None:
            raise ValueError("refused file name %r" % fn)
        out.append((safe, data))
    return out


def _save_bundle(name, parts, overwrite):
    tmp = tempfile.mkdtemp(prefix=".tmp_", dir=STORAGE)
    try:
        blend_data = None
        names, total = set(), 0
        for safe, data in parts:
            if safe in names:
                raise ValueError("duplicate file name %r" % safe)
            names.add(safe)
            if safe.lower().endswith(".blend"):
                if blend_data is not None or safe != "scene.blend":
                    raise ValueError("bundle needs exactly one .blend, sent as scene.blend")
                blend_data = data
                total += len(data)
                continue
            dest = os.path.join(tmp, *safe.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as fh:
                fh.write(data)
            total += len(data)
        if blend_data is None:
            raise ValueError("bundle needs exactly one .blend, sent as scene.blend")
        with open(os.path.join(tmp, "scene.blend"), "wb") as fh:
            fh.write(blend_data)
        final = os.path.join(STORAGE, name)
        if os.path.exists(final):
            if not overwrite:
                raise FileExistsError(name)
            shutil.rmtree(final)
        os.replace(tmp, final)
        tmp = None
        return {"ok": True, "blend": name, "bytes": total, "overwritten": bool(overwrite),
                "files": sorted(names - {"scene.blend"})}
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


def _render_stored(name, frame, scene):
    folder = os.path.join(STORAGE, name)
    blend = os.path.join(folder, "scene.blend")
    if not os.path.isfile(blend):
        raise FileNotFoundError(name)
    outdir = tempfile.mkdtemp(prefix="out_", dir=WORK_ROOT)
    try:
        cmd = [BLENDER, "-b", "--factory-startup", blend]
        if scene:
            cmd += ["-S", scene]
        cmd += ["-o", os.path.join(outdir, "frame_####"), "-F", "PNG", "-f", str(frame if frame is not None else 1)]
        try:
            proc = subprocess.run(cmd, cwd=folder, capture_output=True, text=True, timeout=BLENDER_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise RuntimeError("Blender timed out after %d s" % BLENDER_TIMEOUT)
        except OSError as exc:
            raise RuntimeError("could not start Blender (%s): %s" % (BLENDER, exc))
        if proc.returncode != 0:
            tail = ((proc.stderr or proc.stdout or "").strip().splitlines() or ["no output"])[-1]
            raise RuntimeError("Blender exited %d: %s" % (proc.returncode, tail[:300]))
        pngs = sorted(f for f in os.listdir(outdir) if f.lower().endswith(".png"))
        if len(pngs) != 1:
            raise RuntimeError("expected one PNG render, found %d" % len(pngs))
        with open(os.path.join(outdir, pngs[0]), "rb") as fh:
            return fh.read()
    finally:
        shutil.rmtree(outdir, ignore_errors=True)


def _list_blends():
    rows = []
    for name in sorted(os.listdir(STORAGE)):
        folder = os.path.join(STORAGE, name)
        scene = os.path.join(folder, "scene.blend")
        try:
            info = os.stat(scene)
        except (FileNotFoundError, NotADirectoryError):
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        files = sum(len(fs) for _root, _dirs, fs in os.walk(folder))
        rows.append({"blend": name, "bytes": info.st_size, "files": files,
                     "modified": int(info.st_mtime)})
    return rows


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _send(self, code, ctype, data, headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, obj):
        self._send(code, "application/json", json.dumps(obj).encode("utf-8"))

    def _storage_error(self, operation, exc):
        print("mif_render_worker: %s failed: %s" % (operation, exc), file=sys.stderr, flush=True)
        self._json(503, {"ok": False, "code": "storage_unavailable",
                         "error": "worker storage is unavailable; check the worker's storage path and stderr"})

    def _name(self, path, prefix):
        if not path.startswith(prefix):
            return None
        return _blend_name(path[len(prefix):])

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/blends":
            try:
                with STATE_LOCK:
                    rows = _list_blends()
            except OSError as exc:
                return self._storage_error("list blends", exc)
            return self._json(200, {"ok": True, "blends": rows})
        name = self._name(path, "/blends/") if path.startswith("/blends/") else None
        if name is not None:
            scene = os.path.join(STORAGE, name, "scene.blend")
            data = None
            try:
                with STATE_LOCK:
                    try:
                        if stat.S_ISREG(os.stat(scene).st_mode):
                            with open(scene, "rb") as fh:
                                data = fh.read()
                    except (FileNotFoundError, NotADirectoryError):
                        _require_storage()
            except OSError as exc:
                return self._storage_error("download blend", exc)
            if data is None:
                return self._json(404, {"ok": False, "error": "no stored blend named %r" % name})
            sha = hashlib.sha256(data).hexdigest()
            return self._send(200, "application/octet-stream", data, {"X-Mif-Sha256": sha})
        self._json(404, {"ok": False, "error": "unknown path"})

    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        name = self._name(parsed.path, "/blends/") if parsed.path.startswith("/blends/") else None
        if name is None:
            return self._json(400, {"ok": False, "error": "PUT /blends/<name.blend>"})
        query = urllib.parse.parse_qs(parsed.query)
        overwrite = (query.get("overwrite") or [""])[0].lower() in ("1", "true", "yes")
        ctype = self.headers.get("Content-Type", "")
        if not ctype.lower().startswith("multipart/form-data"):
            return self._json(400, {"ok": False, "error": "PUT /blends/<name> takes multipart/form-data"})
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0:
            return self._json(400, {"ok": False, "error": "empty body"})
        body = self.rfile.read(length)    # shortcut: whole bundle in memory; stream for very large scenes
        try:
            with STATE_LOCK:
                parts = parse_multipart(ctype, body)
                out = _save_bundle(name, parts, overwrite)
        except FileExistsError:
            return self._json(409, {"ok": False, "error": "%r already exists; use overwrite" % name})
        except ValueError as exc:
            return self._json(400, {"ok": False, "error": str(exc)})
        except OSError as exc:
            return self._storage_error("store blend", exc)
        except Exception as exc:  # noqa: BLE001 - one request must not end the worker
            return self._json(500, {"ok": False, "error": "internal error: %s" % exc})
        return self._json(200, out)

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        name = self._name(parsed.path, "/blends/") if parsed.path.startswith("/blends/") else None
        if name is None:
            return self._json(400, {"ok": False, "error": "DELETE /blends/<name.blend>"})
        try:
            with STATE_LOCK:
                _require_storage()
                folder = os.path.join(STORAGE, name)
                removed = os.path.isdir(folder)
                if removed:
                    shutil.rmtree(folder)
        except OSError as exc:
            return self._storage_error("delete blend", exc)
        return self._json(200, {"ok": True, "blend": name, "removed": removed})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/render":
            return self._json(404, {"ok": False, "error": "unknown path"})
        query = urllib.parse.parse_qs(parsed.query)
        name = _blend_name((query.get("blend") or [""])[0])
        if name is None:
            return self._json(400, {"ok": False, "error": "blend=<name.blend> is required"})
        try:
            frame = int(query["frame"][0]) if query.get("frame") else None
        except ValueError:
            return self._json(400, {"ok": False, "error": "frame must be a whole number"})
        scene = (query.get("scene") or [None])[0]
        try:
            with STATE_LOCK:
                _require_storage()
                data = _render_stored(name, frame, scene)
        except FileNotFoundError:
            return self._json(404, {"ok": False, "error": "no stored blend named %r" % name})
        except OSError as exc:
            return self._storage_error("render blend", exc)
        except RuntimeError as exc:
            return self._json(500, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - one request must not end the worker
            return self._json(500, {"ok": False, "error": "internal error: %s" % exc})
        sha = hashlib.sha256(data).hexdigest()
        return self._send(200, "image/png", data, {"X-Mif-Sha256": sha})


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True


def _selftest():
    global BLENDER, STORAGE, WORK_ROOT
    here = tempfile.mkdtemp(prefix="mif_worker_selftest_")
    fake = os.path.join(here, "fake_blender.py")
    with open(fake, "w", encoding="utf-8") as fh:
        fh.write("#!/usr/bin/env python3\n"
                 "import os, sys\n"
                 "a = sys.argv\n"
                 "blend = a[a.index('--factory-startup') + 1]\n"
                 "scene = a[a.index('-S') + 1] if '-S' in a else ''\n"
                 "out = a[a.index('-o') + 1]\n"
                 "frame = int(a[a.index('-f') + 1])\n"
                 "d = os.path.dirname(blend)\n"
                 "data = b'\\x89PNG\\r\\n\\x1a\\n' + scene.encode() + b'|' + str(frame).encode() + b'|'\n"
                 "data += open(blend, 'rb').read()\n"
                 "p = os.path.join(d, 'tex', 'a.png')\n"
                 "if os.path.isfile(p): data += open(p, 'rb').read()\n"
                 "os.makedirs(os.path.dirname(out), exist_ok=True)\n"
                 "open(out.replace('####', '%04d' % frame) + '.png', 'wb').write(data)\n")
    os.chmod(fake, 0o755)
    old = (BLENDER, STORAGE, WORK_ROOT)
    BLENDER = fake
    STORAGE = os.path.join(here, "store")
    os.makedirs(STORAGE)
    WORK_ROOT = os.path.join(here, "work")
    os.makedirs(WORK_ROOT)
    srv = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]

    def call(method, path, data=None, headers=None):
        import urllib.error
        import urllib.request
        req = urllib.request.Request(base + path, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read()

    try:
        boundary = "----selftest"
        hdr = {"Content-Type": "multipart/form-data; boundary=" + boundary}
        body = (("--%s\r\nContent-Disposition: form-data; name=\"f\"; filename=\"scene.blend\"\r\n\r\nS1\r\n"
                 "--%s\r\nContent-Disposition: form-data; name=\"f\"; filename=\"tex/a.png\"\r\n\r\nT1\r\n"
                 "--%s--\r\n") % (boundary, boundary, boundary)).encode()
        code, _h, data = call("PUT", "/blends/s.blend", body, hdr)
        assert code == 200 and json.loads(data)["blend"] == "s.blend", data
        code, _h, data = call("PUT", "/blends/s.blend", body, hdr)
        assert code == 409, (code, data)
        code, _h, data = call("GET", "/blends/s.blend")
        assert code == 200 and data == b"S1"
        open(os.path.join(STORAGE, "not-a-bundle.blend"), "wb").close()
        code, _h, data = call("GET", "/blends")
        assert [r["blend"] for r in json.loads(data)["blends"]] == ["s.blend"]
        code, _h, _d = call("GET", "/blends/not-a-bundle.blend")
        assert code == 404
        code, _h, png = call("POST", "/render?blend=s.blend&frame=2&scene=Main")
        assert code == 200 and png.startswith(b"\x89PNG\r\n\x1a\n") and png.endswith(b"T1"), png
        code, _h, data = call("PUT", "/blends/s.blend?overwrite=1", body.replace(b"S1", b"S2"), hdr)
        assert code == 200 and json.loads(data)["overwritten"] is True
        code, _h, png = call("POST", "/render?blend=s.blend")
        assert code == 200 and b"S2" in png and b"T1" in png
        offline = os.path.join(here, "offline-store")
        os.rename(STORAGE, offline)
        try:
            for method, path in (("GET", "/blends"), ("GET", "/blends/s.blend"),
                                 ("DELETE", "/blends/s.blend"), ("POST", "/render?blend=s.blend")):
                code, _h, data = call(method, path)
                assert code == 503 and json.loads(data)["code"] == "storage_unavailable", (code, data)
            code, _h, data = call("PUT", "/blends/s.blend", body, hdr)
            assert code == 503 and json.loads(data)["code"] == "storage_unavailable", (code, data)
        finally:
            os.rename(offline, STORAGE)
        code, _h, data = call("GET", "/blends/s.blend")
        assert code == 200 and data == b"S2"
        code, _h, data = call("DELETE", "/blends/s.blend")
        assert code == 200 and json.loads(data)["removed"] is True
        code, _h, _d = call("GET", "/blends/s.blend")
        assert code == 404
        code, _h, _d = call("POST", "/render?blend=s.blend")
        assert code == 404
        bad = ("--%s\r\nContent-Disposition: form-data; name=\"f\"; filename=\"../evil\"\r\n\r\nx\r\n"
               "--%s--\r\n" % (boundary, boundary)).encode()
        code, _h, _d = call("PUT", "/blends/t.blend", bad, hdr)
        assert code == 400
        print("selftest ok")
    finally:
        srv.shutdown()
        srv.server_close()
        BLENDER, STORAGE, WORK_ROOT = old
        shutil.rmtree(here, ignore_errors=True)


def main(argv=None):
    global STORAGE, WORK_ROOT, BLENDER
    if argv is None:
        argv = sys.argv[1:]
        if "--" in argv:
            argv = argv[argv.index("--") + 1:]
    ap = argparse.ArgumentParser(description="MifBlender remote Blender server (plain HTTP)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8793)
    ap.add_argument("--blender", default="blender")
    ap.add_argument("--storage", default=os.path.expanduser("~/.mifbridge/remote_blends"),
                    help="folder for stored .blend bundles")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        _selftest()
        return 0
    BLENDER = args.blender
    STORAGE = os.path.abspath(os.path.expanduser(args.storage))
    os.makedirs(STORAGE, exist_ok=True)
    WORK_ROOT = tempfile.mkdtemp(prefix="mif_render_worker_")
    atexit.register(shutil.rmtree, WORK_ROOT, ignore_errors=True)
    try:
        srv = Server((args.host, args.port), Handler)
    except OSError as exc:
        print("mif_render_worker: cannot bind %s:%d: %s" % (args.host, args.port, exc), file=sys.stderr)
        return 2
    print("mif_render_worker listening on %s:%d (storage %s)" % (srv.server_address[0], srv.server_address[1], STORAGE),
          file=sys.stderr, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
