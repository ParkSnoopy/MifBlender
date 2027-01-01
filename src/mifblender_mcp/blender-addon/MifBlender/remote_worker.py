#!/usr/bin/env python3
"""Shared native TCP and legacy HTTP service: .blend bundles and full-size renders.

The Blender add-on serves this on its native port automatically. The standalone
entry point remains available for deployments using a separate worker or gateway.

Run on the render machine (private network, one MCP client):

    python mif_render_worker.py --port 8792 --addon-port 18792 --blender blender

With --addon-port, the listener serves HTTP and forwards MifBlender's framed
TCP protocol unchanged to the add-on on that loopback port. The client-facing
port stays at the upstream default, 8792.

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
import hmac
import http.server
import json
import os
import re
import select
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

DEFAULT_PORT = 8792
BLENDER_TIMEOUT = 1800
# A valid add-on frame is at most 64 MiB. Its first length byte is 0–4,
# disjoint from the printable method token that starts an HTTP request.
MAX_ADDON_FRAME_HIGH_BYTE = 4
STORAGE = ""
WORK_ROOT = ""
BLENDER = "blender"
STATE_LOCK = threading.Lock()


def configure(*, storage=None, blender=None):
    """Prepare the shared HTTP service on Blender's main thread before accepting clients."""
    global STORAGE, WORK_ROOT, BLENDER
    with STATE_LOCK:
        configured = storage or os.environ.get("MIF_RENDER_STORAGE")
        store = os.path.abspath(os.path.expanduser(configured or "~/.mifbridge/remote_blends"))
        scratch = os.path.expanduser("~/.mifbridge/tmp")
        root = os.path.dirname(scratch)
        if (os.path.islink(root)
                or os.path.commonpath([os.path.realpath(root), os.path.realpath(scratch)]) != os.path.realpath(root)):
            raise OSError("the worker scratch folder must not leave the application workspace")
        if os.path.islink(store):
            raise OSError("worker storage must not be a symbolic link")
        os.makedirs(store, exist_ok=True)
        STORAGE = store
        if not WORK_ROOT:
            os.makedirs(scratch, exist_ok=True)
            WORK_ROOT = tempfile.mkdtemp(prefix="worker_", dir=scratch)
            atexit.register(shutil.rmtree, WORK_ROOT, ignore_errors=True)
        if blender:
            BLENDER = blender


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


def _bundle_path(name):
    folder = os.path.join(STORAGE, name)
    if os.path.islink(STORAGE) or os.path.islink(folder) or os.path.islink(os.path.join(folder, "scene.blend")):
        raise StorageUnavailable("worker storage contains a linked bundle")
    return folder


def _save_bundle(name, parts, overwrite):
    final = _bundle_path(name)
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
        backup = None
        if os.path.exists(final):
            if not overwrite:
                raise FileExistsError(name)
            if not os.path.isfile(os.path.join(final, "scene.blend")):
                raise StorageUnavailable("cannot replace an unrelated folder")
            backup = tmp + ".previous"
            os.replace(final, backup)
        try:
            os.replace(tmp, final)
        except OSError:
            if backup:
                os.replace(backup, final)
            raise
        tmp = None
        if backup:
            shutil.rmtree(backup, ignore_errors=True)
        return {"ok": True, "blend": name, "bytes": total, "overwritten": bool(overwrite),
                "files": sorted(names - {"scene.blend"})}
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


def _render_stored(name, frame, scene):
    folder = _bundle_path(name)
    blend = os.path.join(folder, "scene.blend")
    if not os.path.isfile(blend):
        raise FileNotFoundError(name)
    outdir = tempfile.mkdtemp(prefix="out_", dir=WORK_ROOT)
    try:
        cmd = [BLENDER, "-b", "--factory-startup", "--disable-autoexec", blend]
        if scene:
            cmd += ["-S", scene]
        cmd += ["-o", os.path.join(outdir, "frame_####"), "-F", "PNG", "-f", str(frame if frame is not None else 1)]
        try:
            child_env = dict(os.environ, TMPDIR=WORK_ROOT, TMP=WORK_ROOT, TEMP=WORK_ROOT)
            proc = subprocess.run(cmd, cwd=folder, env=child_env, capture_output=True, text=True, timeout=BLENDER_TIMEOUT)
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
        if not name.lower().endswith(".blend"):
            continue
        folder = _bundle_path(name)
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


# Only files produced by these typed operations can be read back. Do not turn
# a manifest entry into an arbitrary file read, even with run_python disabled.
_OUTPUTS = {}
_OUTPUT_LOCK = threading.Lock()


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _remember(path, suffix):
    if not isinstance(path, str) or not path.lower().endswith(suffix):
        return
    try:
        info = os.lstat(path)
    except OSError:
        return
    if stat.S_ISREG(info.st_mode):
        with _OUTPUT_LOCK:
            _OUTPUTS.pop(path, None)
            _OUTPUTS[path] = _identity(info)
            if len(_OUTPUTS) > 1024:
                _OUTPUTS.pop(next(iter(_OUTPUTS)))


def _artifact(path):
    with _OUTPUT_LOCK:
        recorded = _OUTPUTS.get(path) if isinstance(path, str) else None
    if not recorded or _identity(os.lstat(path)) != recorded:
        raise ValueError('not an unchanged worker output; export it again')
    if recorded[2] > TRANSFER_LIMIT:
        raise ValueError('worker output exceeds 512 MiB')
    with open(path, 'rb') as stream:
        if _identity(os.fstat(stream.fileno())) != recorded:
            raise ValueError('worker output replaced')
        data = stream.read(recorded[2] + 1)
        if len(data) != recorded[2] or _identity(os.fstat(stream.fileno())) != recorded:
            raise ValueError('worker output changed during transfer')
    return data


def prepare_reply(endpoint, request, response):
    """Attach only pictures produced by this successful operation, never a requested read path."""
    if not response.get("ok"):
        return
    if endpoint == "ping":
        response["nativeTransfer"] = 1
        response["workerScratch"] = os.path.join(WORK_ROOT, "") if WORK_ROOT else None
    elif endpoint == "export_mesh" and response.get("fileExists"):
        _remember(response.get("file"), ".fbx")
    elif endpoint == "kit_preview":
        for row in response.get("rendered") or []:
            _remember(row.get("file"), ".png")
    elif endpoint in ("mixdown_audio", "extract_audio") and response.get("wroteFile"):
        _remember(response.get("filepath") if endpoint == "mixdown_audio" else response["wroteFile"], ".wav")
    if not request.get("returnPictures"):
        return
    if endpoint == "render_viewport":
        files = response.get("files") or []
    elif endpoint in ("preview_garment", "capture_views"):
        files = [v["file"] for v in response.get("views", []) if v.get("file")]
    elif endpoint == "look":
        # Existing pictures passed in show have only show/file, not render dimensions.
        files = [v["file"] for v in response.get("pictures", []) if v.get("width") and v.get("file")]
    elif endpoint == "material_preview_render" and response.get("file"):
        files = [response["file"]]
    else:
        return
    import base64
    response.update(workerImages={}, imageTransport="tcp")
    remaining = 16_000_000
    for path in files[:4]:
        try:
            with open(path, "rb") as image:
                raw = image.read(remaining + 1)
            if len(raw) > remaining or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("expected PNG previews totaling at most 16 MB")
            remaining -= len(raw)
            response["workerImages"][path] = base64.b64encode(raw).decode("ascii")
        except (ValueError, OSError) as exc:
            response["imageError"] = str(exc)
            break


def handoff(server, sock, state, background, framing, params):
    """After native authentication transfer ownership of one counted socket."""
    def run():
        try:
            serve_native(sock, framing, params)
        except OSError:
            server._log("native transfer disconnected")
        finally:
            server._close_counted(sock)

    state["transfer"] = True
    if background:  # never occupy the select loop while waiting for binary data
        try:
            threading.Thread(target=run, name="MifBlenderTransfer", daemon=True).start()
        except RuntimeError:
            state.pop("transfer", None)
            raise
    else:
        run()
    return False


# One authenticated native control frame, then a bounded binary body, never a
# second command. Keep uploads out of the render/store lock until verified.
TRANSFER_LIMIT = 512 * 1024 * 1024
_TRANSFER_SLOT = threading.BoundedSemaphore(1)


def _receive_bundle(sock, framing, params):
    files = params.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= 1024:
        raise ValueError("expected a bundle file list")
    names, total = set(), 0
    for item in files:
        path = item.get("path") if isinstance(item, dict) else None
        if not isinstance(path, str) or not path or _safe_name(path) != path or path.casefold() in names:
            raise ValueError("unsafe or duplicate bundle path")
        names.add(path.casefold())
        if path.lower().endswith(".blend") and path != "scene.blend":
            raise ValueError("only scene.blend may be a Blender file")
        size = item.get("bytes")
        if type(size) is not int or size < 0 or not re.fullmatch(r"[0-9a-f]{64}", str(item.get("sha256"))):
            raise ValueError("invalid size or SHA-256")
        total += size
    if "scene.blend" not in names or total > TRANSFER_LIMIT:
        raise ValueError("missing scene.blend or bundle exceeds 512 MiB")
    framing.send_json_message(sock, {"ok": True, "ready": True})
    deadline = time.monotonic() + 300
    parts = []
    for item in files:
        remaining = item["bytes"]
        data = bytearray()
        while remaining:
            chunk = framing.recv_exact(sock, min(remaining, 1024 * 1024), deadline=deadline)
            data.extend(chunk)
            remaining -= len(chunk)
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError("upload SHA-256 mismatch; nothing published")
        parts.append((item["path"], data))
    return parts


def _native_result(sock, framing, params):
    if not isinstance(params, dict):
        raise ValueError("expected native transfer parameters")
    action = params.get("action")
    if action == "artifact":
        data = _artifact(params.get("path"))
        return {"ok": True, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}, data
    if action == "release_audio":
        name = params.get("name")
        if not WORK_ROOT or not isinstance(name, str) or not re.fullmatch(r"normalize_[a-f0-9]{32}\.wav", name):
            raise ValueError("invalid audio scratch name")
        path = os.path.join(WORK_ROOT, name)
        with _OUTPUT_LOCK:
            if _OUTPUTS.get(path) != _identity(os.lstat(path)):
                raise ValueError("not a worker audio scratch output")
            os.unlink(path)
            del _OUTPUTS[path]
        return {"ok": True}, None
    if action == "list":
        with STATE_LOCK:
            return {"ok": True, "blends": _list_blends()}, None
    name = params.get("name")
    if not isinstance(name, str) or _blend_name(name) != name or not name:
        raise ValueError("expected a single .blend name")
    parts = _receive_bundle(sock, framing, params) if action in ("save", "overwrite") else None
    with STATE_LOCK:
        _require_storage()
        if parts is not None:
            return _save_bundle(name, parts, action == "overwrite"), None
        folder = _bundle_path(name)
        path = os.path.join(folder, "scene.blend")
        if action == "delete":
            removed = os.path.isfile(path)
            if removed:
                shutil.rmtree(folder)
            return {"ok": True, "blend": name, "removed": removed}, None
        if not os.path.isfile(path):
            raise FileNotFoundError(name)
        if action == "download":
            with open(path, "rb") as f:
                body = f.read(TRANSFER_LIMIT + 1)
        elif action == "render":
            frame, scene = params.get("frame"), params.get("scene")
            if (frame is not None and type(frame) is not int) or (scene is not None and not isinstance(scene, str)):
                raise ValueError("invalid frame or scene")
            body = _render_stored(name, frame, scene)
        else:
            raise ValueError("unknown native transfer action")
    if len(body) > TRANSFER_LIMIT:
        raise ValueError("reply exceeds 512 MiB")
    return {"ok": True, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}, body


def serve_native(sock, framing, params):
    sock.settimeout(30)
    if not _TRANSFER_SLOT.acquire(False):
        framing.send_json_message(sock, {"ok": False, "error": "another file transfer is active"})
        return
    try:
        try:
            result, body = _native_result(sock, framing, params)
        except FileExistsError:
            result, body = {"ok": False, "error": "blend already exists; use overwrite"}, None
        except FileNotFoundError:
            result, body = {"ok": False, "error": "stored blend not found"}, None
        except (ValueError, RuntimeError, OSError) as exc:
            result, body = {"ok": False, "error": str(exc)}, None
        sock.settimeout(60)
        framing.send_json_message(sock, dict(result, transport="tcp"))
        if body is not None:
            sock.sendall(body)
    finally:
        _TRANSFER_SLOT.release()


class Handler(http.server.BaseHTTPRequestHandler):
    def __init__(self, request, client_address, server):
        # Both the native Blender listener and HTTPServer provide this request context.
        super().__init__(request, client_address, server)

    def parse_request(self):
        if not super().parse_request():
            return False
        token = getattr(self.server, "token", "")
        if token:
            supplied = self.headers.get("Authorization", "")
            expected = "Bearer " + token
            if not hmac.compare_digest(supplied.encode("utf-8", "surrogatepass"),
                                       expected.encode("utf-8", "surrogatepass")):
                self.close_connection = True
                self._json(401, {"ok": False, "code": "bad_token",
                                 "error": "send the Blender token as Authorization: Bearer <token>"})
                return False
        return True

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
            data = None
            try:
                with STATE_LOCK:
                    scene = os.path.join(_bundle_path(name), "scene.blend")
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
        if length > 512 * 1024 * 1024:
            return self._json(413, {"ok": False, "error": "bundle exceeds the 512 MiB upload limit"})
        body = self.rfile.read(length)    # shortcut: whole bundle in memory; stream for very large scenes
        if len(body) != length:
            return self._json(400, {"ok": False, "error": "incomplete upload body"})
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
                folder = _bundle_path(name)
                removed = os.path.isfile(os.path.join(folder, "scene.blend"))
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

    def __init__(self, address, handler, *, addon_port: int | None = None):
        self.addon_port = addon_port
        super().__init__(address, handler)

    def finish_request(self, request, client_address):
        if self.addon_port is None:
            return super().finish_request(request, client_address)
        request.settimeout(10)
        try:
            first = request.recv(1, socket.MSG_PEEK)
        except OSError:
            return
        finally:
            request.settimeout(None)
        if not first:
            return
        if first[0] <= MAX_ADDON_FRAME_HIGH_BYTE:
            self._relay_addon(request, self.addon_port)
            return
        return super().finish_request(request, client_address)

    @staticmethod
    def _relay_addon(client, port):
        try:
            upstream = socket.create_connection(("127.0.0.1", port), timeout=5)
        except OSError as exc:
            print("mif_render_worker: cannot reach local add-on on port %d: %s" % (port, exc),
                  file=sys.stderr, flush=True)
            body = json.dumps({"ok": False, "code": "addon_unreachable",
                               "error": "gateway could not connect to the loopback Blender add-on"}).encode("utf-8")
            try:
                client.settimeout(5)
                client.sendall(struct.pack(">I", len(body)) + body)
            except OSError:
                pass
            return
        with upstream:
            client.settimeout(30)
            upstream.settimeout(30)
            peers = {client: upstream, upstream: client}
            try:
                while peers:
                    readable, _, _ = select.select(list(peers), [], [], BLENDER_TIMEOUT)
                    if not readable:
                        return
                    for source in readable:
                        dest = peers[source]
                        data = source.recv(64 * 1024)
                        if data:
                            dest.sendall(data)
                        else:
                            dest.shutdown(socket.SHUT_WR)
                            del peers[source]
            except OSError:
                return


def _test_shared_listener(stored_bytes):
    import urllib.request

    with socket.socket() as local:
        local.bind(("127.0.0.1", 0))
        local.listen()
        local.settimeout(5)
        backend_port = local.getsockname()[1]
        gateway = Server(("127.0.0.1", 0), Handler, addon_port=backend_port)
        thread = threading.Thread(target=gateway.serve_forever, daemon=True)
        thread.start()
        try:
            gateway_port = gateway.server_address[1]
            base = "http://127.0.0.1:%d" % gateway_port
            with urllib.request.urlopen(base + "/blends/s.blend", timeout=5) as response:
                assert response.status == 200 and response.read() == stored_bytes

            with socket.create_connection(("127.0.0.1", gateway_port), timeout=5) as native:
                payload = b'{"endpoint":"ping","params":{"echo":"same-listener"}}'
                frame = struct.pack(">I", len(payload)) + payload
                native.sendall(frame[:1])  # The classifier must not consume any bytes.
                native.sendall(frame[1:])
                native.shutdown(socket.SHUT_WR)
                backend, _ = local.accept()
                with backend:
                    backend.settimeout(5)
                    with backend.makefile("rb") as reader:
                        assert reader.read() == frame
                    reply = b'{"ok":true,"pong":true}'
                    packed = struct.pack(">I", len(reply)) + reply
                    backend.sendall(packed)
                    backend.shutdown(socket.SHUT_WR)
                    with native.makefile("rb") as reader:
                        assert reader.read() == packed
            with urllib.request.urlopen(base + "/blends", timeout=5) as response:
                assert response.status == 200 and json.load(response)["ok"]
            local.close()
            with socket.create_connection(("127.0.0.1", gateway_port), timeout=5) as native:
                native.sendall(frame)
                with native.makefile("rb") as reader:
                    length, = struct.unpack(">I", reader.read(4))
                    assert json.loads(reader.read(length))["code"] == "addon_unreachable"
        finally:
            gateway.shutdown()
            gateway.server_close()
            thread.join()


def _selftest():
    global BLENDER, STORAGE, WORK_ROOT
    here = tempfile.mkdtemp(prefix="mif_worker_selftest_")
    import importlib.util
    from unittest.mock import patch
    previous = (BLENDER, STORAGE, WORK_ROOT)
    try:
        with patch.dict(os.environ, {"HOME": os.path.join(here, "home"), "USERPROFILE": os.path.join(here, "home"),
                                     "MIF_WRITE_ROOTS_FILE": os.path.join(here, "roots.json")}):
            os.environ.pop("MIF_RENDER_STORAGE", None)
            WORK_ROOT = ""
            configure()
            managed = os.path.expanduser("~/.mifbridge")
            assert os.path.commonpath([managed, STORAGE]) == managed
            assert os.path.commonpath([managed, WORK_ROOT]) == managed
            assert not os.path.exists(os.environ["MIF_WRITE_ROOTS_FILE"])
            spec = importlib.util.spec_from_file_location("worker_test_write_roots", os.path.join(os.path.dirname(__file__), "write_roots.py"))
            assert spec is not None and spec.loader is not None
            roots = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(roots)
            assert roots.check(os.path.join(STORAGE, "test.blend", "scene.blend")) is None
            assert roots.check(os.path.join(managed, "renders", "test.png")) is None
            assert roots.scratch_folder() == os.path.join(managed, "tmp")
            for path in (os.path.join(here, "outside", "test.png"), managed + "-other/test.png"):
                assert roots.check(path)["refusedRule"] == "write-root"
            if os.name != "nt":
                outside = os.path.join(here, "outside")
                os.makedirs(outside)
                escape = os.path.join(managed, "escape")
                os.symlink(outside, escape)
                assert roots.check(os.path.join(escape, "test.png"))["refusedRule"] == "write-root"
                scratch = roots.scratch_folder()
                shutil.rmtree(scratch)
                os.symlink(outside, scratch)
                try:
                    roots.scratch_folder()
                except OSError:
                    pass
                else:
                    raise AssertionError("an escaping scratch symlink was accepted")
    finally:
        BLENDER, STORAGE, WORK_ROOT = previous
    fake = os.path.join(here, "fake_blender.py")
    with open(fake, "w", encoding="utf-8") as fh:
        fh.write("#!/usr/bin/env python3\n"
                 "import os, sys\n"
                 "a = sys.argv\n"
                 "blend = a[a.index('--disable-autoexec') + 1]\n"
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
        _test_shared_listener(data)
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
    ap = argparse.ArgumentParser(description="MifBlender HTTP worker and optional shared-port gateway")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT,
                    help="client-facing HTTP or shared port (default: %(default)s)")
    ap.add_argument("--addon-port", type=int,
                    help="forward native requests to this Blender add-on port on loopback")
    ap.add_argument("--blender", default="blender")
    ap.add_argument("--storage", default=os.path.expanduser("~/.mifbridge/remote_blends"),
                    help="folder for stored .blend bundles")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        _selftest()
        return 0
    if args.addon_port is not None and not 1 <= args.addon_port <= 65535:
        ap.error("--addon-port must be from 1 to 65535")
    if args.addon_port == args.port:
        ap.error("the gateway and its loopback add-on must use distinct listeners; use a separate internal --addon-port")
    configure(storage=args.storage, blender=args.blender)
    try:
        srv = Server((args.host, args.port), Handler, addon_port=args.addon_port)
    except OSError as exc:
        print("mif_render_worker: cannot bind %s:%d: %s" % (args.host, args.port, exc), file=sys.stderr)
        return 2
    print("mif_render_worker listening on %s:%d (storage %s)" % (srv.server_address[0], srv.server_address[1], STORAGE),
          file=sys.stderr, flush=True)
    if args.addon_port is not None:
        print("mif_render_worker forwarding native requests to 127.0.0.1:%d" % args.addon_port,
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
