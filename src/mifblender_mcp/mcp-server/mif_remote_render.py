"""Local MCP side of the remote Blender server: .blend file management and full-size renders.

.blend files live on the remote server. This module exposes save, overwrite,
download, delete and list over native TCP or explicit HTTP, plus a render call that returns the
full-size PNG bytes as base64 for an MCP image block. It needs no local Blender.

The live server supplies a checked connection; worker_url or MIF_RENDER_URL selects HTTP.
"""
import base64
import hashlib
import http.client
import json
import os
import re
import struct
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid

DEFAULT_TIMEOUT = 1860.0


class WorkerConnectionError(ConnectionError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class _NoTokenRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # never forward an explicitly configured token to a redirect target


def _connection_failure(url, exc):
    return {"ok": False, "code": exc.code, "error": "worker request to %s failed: %s" % (url, exc)}


def report_rows(log):
    """Map the worker's existing call_log response to the local report reader's rows."""
    sessions = [dict(s, died=bool(s.get('died'))) for s in log['sessions']]
    indexes = {(s['pid'], s['t']): i for i, s in enumerate(sessions)}
    calls = [dict(c, err=c.get('error'), keys=c.get('keys') or [],
                  session=indexes.get((c['pid'], c.get('session')))) for c in reversed(log['calls'])]
    return calls, sessions, log.get('unreadableLines', 0)


def _url(worker_url):
    if callable(worker_url):  # only the live client can supply a checked socket factory
        return worker_url
    u = (worker_url or os.environ.get("MIF_RENDER_URL") or "").strip().rstrip("/")
    return u or None


def _safe_blend_name(name):
    n = (name or "").strip()
    if (not n or "/" in n or "\\" in n or "\x00" in n or n in (".", "..")
            or not n.lower().endswith(".blend")):
        return None
    return n


def _safe_part(rel):
    n = (rel or "").replace("\\", "/")
    if not n or n.startswith("/") or "\x00" in n or re.match(r"^[A-Za-z]:", n):
        return None
    parts = [p for p in n.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def _multipart(files):
    """(boundary, body) for [(part filename, local path)]."""
    boundary = "----mifremote" + uuid.uuid4().hex
    chunks = []
    for name, path in files:
        if '"' in name or "\r" in name or "\n" in name:
            raise ValueError("file name cannot be sent: %r" % name)
        with open(path, "rb") as fh:
            data = fh.read()
        chunks.append(("--%s\r\nContent-Disposition: form-data; name=\"files\"; filename=\"%s\"\r\n"
                       "Content-Type: application/octet-stream\r\n\r\n" % (boundary, name)).encode("utf-8"))
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(("--%s--\r\n" % boundary).encode("utf-8"))
    boundary_body = b"".join(chunks)    # shortcut: whole bundle in memory; stream for very large scenes
    return boundary, boundary_body


def exchange(sock, receive, token, params, pairs):
    """One authenticated request per connection. Never retry ambiguous mutations."""
    def header():
        size, = struct.unpack(">I", receive(sock, 4))
        if not 0 < size <= 4 * 1024 * 1024:
            raise ValueError("invalid worker control length")
        msg = json.loads(receive(sock, size))
        if not isinstance(msg, dict) or type(msg.get("ok")) is not bool:
            raise ValueError("invalid worker response")
        return msg

    control = json.dumps({"endpoint": "worker_transfer_v1", "token": token, "params": params}).encode()
    if len(control) > 1024 * 1024:
        raise ValueError("bundle manifest too large")
    sock.settimeout(DEFAULT_TIMEOUT if params["action"] == "render" else 300)
    sock.sendall(struct.pack(">I", len(control)) + control)
    reply = header()
    if pairs and reply["ok"]:
        if reply.get("ready") is not True:
            raise ValueError("worker did not acknowledge upload")
        for (_, path), item in zip(pairs, params["files"], strict=True):
            remaining = item["bytes"]
            with open(path, "rb") as stream:
                while remaining:
                    chunk = stream.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise ValueError("file changed during transfer")
                    sock.sendall(chunk)
                    remaining -= len(chunk)
        reply = header()
    if not reply["ok"]:
        return reply, None
    if reply.get("transport") != "tcp":
        raise ValueError("invalid native worker response")
    if params["action"] not in ("download", "render", "artifact"):
        return reply, None
    size = reply.get("bytes")
    if type(size) is not int or not 0 <= size <= 512 * 1024 * 1024:
        raise ValueError("invalid download length")
    data = receive(sock, size)
    if hashlib.sha256(data).hexdigest() != reply.get("sha256"):
        raise ValueError("worker SHA-256 mismatch")
    return reply, data


def _native(connect, token, action, name=None, pairs=(), **extra):
    params = dict(action=action, name=name, **extra)
    try:
        if pairs:
            manifest = []
            total = 0
            for rel, path in pairs:
                with open(path, "rb") as stream:
                    size = os.fstat(stream.fileno()).st_size
                    total += size
                    if total > 512 * 1024 * 1024:
                        raise ValueError("bundle exceeds 512 MiB")
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                manifest.append(dict(path=rel, bytes=size, sha256=digest))
            params["files"] = manifest
        return connect(token, params, pairs)
    except (OSError, ValueError, EOFError, struct.error) as exc:
        return {"ok": False, "error": "native transfer failed: %s" % exc, "retryable": False,
                "outcomeUnknown": action in ("save", "overwrite", "delete", "render")}, None


def _http(url, method="GET", data=None, headers=None, timeout=DEFAULT_TIMEOUT, auth_token=None):
    """(status, headers, body). Transport failures raise WorkerConnectionError."""
    request_headers = dict(headers or {})
    token = os.environ.get("MIF_RENDER_TOKEN", auth_token)
    if token:
        request_headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, method=method, headers=request_headers)
    try:
        try:
            authenticated = any(k.lower() == "authorization" for k in request_headers)
            open_request = urllib.request.build_opener(_NoTokenRedirect()).open if authenticated else urllib.request.urlopen
            with open_request(req, timeout=timeout) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, exc.headers, exc.read()
    except (http.client.HTTPException, OSError, ValueError) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        if isinstance(reason, http.client.RemoteDisconnected):
            raise WorkerConnectionError("worker_no_http_response",
                                        "connection closed before any HTTP response; check that this endpoint "
                                        "routes to the HTTP worker, not the Blender add-on socket") from exc
        if isinstance(reason, http.client.IncompleteRead):
            raise WorkerConnectionError("worker_incomplete_response", "incomplete HTTP response: %s" % reason) from exc
        raise WorkerConnectionError("worker_connection_failed", str(reason)) from exc


def _json_result(code, data):
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        obj = None
    if isinstance(obj, dict) and obj.get("ok") is False:
        return obj
    if 200 <= code < 300 and isinstance(obj, dict) and obj.get("ok") is True and not obj.get("error"):
        return obj
    return {"ok": False, "error": "worker answered HTTP %d: %s"
                                  % (code, data[:300].decode("utf-8", "replace"))}


def _png_size(data):
    return struct.unpack(">II", data[16:24]) if len(data) >= 24 and data.startswith(b"\x89PNG\r\n\x1a\n") else (None, None)


def blend_tool(action=None, name=None, file=None, files=None, output=None, overwrite=None, worker_url=None, auth_token=None):
    """SAVE/OVERWRITE upload a local .blend (+ optional dependency files); DOWNLOAD, DELETE, LIST."""
    url = _url(worker_url)
    if not url:
        return {"ok": False, "error": "no worker URL: pass worker_url or set MIF_RENDER_URL."}
    act = (action or "").strip().lower()
    if act == "list":
        if callable(url):
            return _native(url, auth_token, act)[0]
        try:
            code, _h, data = _http(url + "/blends", timeout=60, auth_token=auth_token)
        except WorkerConnectionError as exc:
            return _connection_failure(url, exc)
        return _json_result(code, data)
    if act in ("save", "overwrite"):
        if not file:
            return {"ok": False, "error": "action %s needs file: a local .blend path." % act}
        local = os.path.abspath(os.path.expanduser(file))
        if not os.path.isfile(local):
            return {"ok": False, "error": "no local .blend at %s." % local}
        nm = _safe_blend_name(name or os.path.basename(local))
        if nm is None:
            return {"ok": False, "error": "name must be a single .blend file name, got %r." % (name or os.path.basename(local))}
        base_dir = os.path.dirname(local)
        pairs = [("scene.blend", local)]
        if files is not None:
            if not isinstance(files, list) or any(not isinstance(x, str) for x in files):
                return {"ok": False, "error": "files must be a list of local file paths."}
            for path in files:
                lp = os.path.abspath(os.path.expanduser(path))
                if not os.path.isfile(lp):
                    return {"ok": False, "error": "dependency file not found: %s" % lp}
                rel = os.path.relpath(lp, base_dir).replace(os.sep, "/")
                safe = _safe_part(rel)
                if safe is None or safe == "scene.blend":
                    return {"ok": False, "error": "dependency %s must be under %s and not named scene.blend."
                                                  % (lp, base_dir)}
                pairs.append((safe, lp))
        if callable(url):
            return _native(url, auth_token, act, nm, pairs)[0]
        try:
            boundary, body = _multipart(pairs)
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": "could not read the bundle: %s" % exc}
        target = url + "/blends/" + urllib.parse.quote(nm) + ("?overwrite=1" if act == "overwrite" else "")
        try:
            code, _h, data = _http(target, "PUT", body,
                                   {"Content-Type": "multipart/form-data; boundary=" + boundary}, auth_token=auth_token)
        except WorkerConnectionError as exc:
            return _connection_failure(url, exc)
        return _json_result(code, data)
    if act == "download":
        nm = _safe_blend_name(name)
        if nm is None:
            return {"ok": False, "error": "download needs name: a stored .blend file name."}
        if callable(url):
            reply, data = _native(url, auth_token, "download", nm)
            if data is None:
                return reply
            digest = reply["sha256"]
        else:
            try:
                code, headers, data = _http(url + "/blends/" + urllib.parse.quote(nm), auth_token=auth_token)
            except WorkerConnectionError as exc:
                return _connection_failure(url, exc)
            if code != 200:
                return _json_result(code, data)
            digest = hashlib.sha256(data).hexdigest()
            want = headers.get("X-Mif-Sha256") if headers is not None else None
            if not want or want != digest:
                return {"ok": False, "error": "downloaded .blend failed its sha256 check; nothing was saved."}
        out = os.path.abspath(os.path.expanduser(output)) if output else os.path.abspath(nm)
        if os.path.exists(out) and not overwrite:
            return {"ok": False, "error": "output already exists: %s. Pass overwrite true." % out}
        if not os.path.isdir(os.path.dirname(out) or "."):
            return {"ok": False, "error": "output folder does not exist: %s." % (os.path.dirname(out) or ".")}
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(dir=os.path.dirname(out), delete=False) as fh:
                tmp = fh.name
                fh.write(data)
            if overwrite:
                os.replace(tmp, out)
                tmp = None
            else:
                os.link(tmp, out)  # publish only if no concurrent writer won
        except OSError as exc:
            return {"ok": False, "error": "downloaded, not saved: %s (%s)." % (out, exc)}
        finally:
            if tmp is not None:
                os.unlink(tmp)
        return {"ok": True, "blend": nm, "file": out, "bytes": len(data), "sha256": digest,
                "transport": "tcp" if callable(url) else "http"}
    if act == "delete":
        nm = _safe_blend_name(name)
        if nm is None:
            return {"ok": False, "error": "delete needs name: a stored .blend file name."}
        if callable(url):
            return _native(url, auth_token, act, nm)[0]
        try:
            code, _h, data = _http(url + "/blends/" + urllib.parse.quote(nm), "DELETE", b"", auth_token=auth_token)
        except WorkerConnectionError as exc:
            return _connection_failure(url, exc)
        return _json_result(code, data)
    return {"ok": False, "error": "action must be save, overwrite, download, delete or list."}


def render(blend=None, frame=None, scene=None, worker_url=None, auth_token=None):
    """Render a stored .blend on the remote server and return the full-size PNG as base64."""
    url = _url(worker_url)
    if not url:
        return {"ok": False, "error": "no worker URL: pass worker_url or set MIF_RENDER_URL. Nothing was rendered."}
    nm = _safe_blend_name(blend)
    if nm is None:
        return {"ok": False, "error": "blend is required: the stored .blend name on the server (ending .blend). "
                                      "Nothing was rendered."}
    if callable(url):
        reply, data = _native(url, auth_token, "render", nm, frame=frame, scene=scene)
        if data is None:
            return reply
        digest = reply["sha256"]
    else:
        query = {"blend": nm}
        if frame is not None:
            query["frame"] = str(frame)
        if scene:
            query["scene"] = str(scene)
        target = url + "/render?" + urllib.parse.urlencode(query)
        try:
            code, headers, data = _http(target, "POST", b"", {"Accept": "image/png"}, auth_token=auth_token)
        except WorkerConnectionError as exc:
            return _connection_failure(url, exc)
        if code != 200:
            return _json_result(code, data)
        ctype = (headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "image/png":
            return {"ok": False, "error": "worker answered %s, not image/png: %s"
                                          % (ctype or "no content type", data[:300].decode("utf-8", "replace"))}
        digest = hashlib.sha256(data).hexdigest()
        want = headers.get("X-Mif-Sha256")
        if not want or want != digest:
            return {"ok": False, "error": "rendered PNG failed its sha256 check; nothing was returned."}
    width, height = _png_size(data)
    if width is None:
        return {"ok": False, "error": "worker answered image/png but not a readable PNG."}
    reply = {"ok": True, "blend": nm, "bytes": len(data), "sha256": digest, "width": width, "height": height,
             "image": base64.b64encode(data).decode("ascii"), "transport": "tcp" if callable(url) else "http"}
    if frame is not None:
        reply["frame"] = frame
    if scene:
        reply["scene"] = scene
    return reply
