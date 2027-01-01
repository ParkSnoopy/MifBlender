"""Real, hardware-only acceptance of an installed wheel. Never attaches to the user's Blender."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import queue
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from unittest.mock import patch
import urllib.error
import urllib.request
import zipfile
import zlib

from mifblender_mcp import setup_cli as setup


TEST_TOKEN = "acceptance-fixture-authentication-only"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_installed_wheel(wheel):
    """A checkout or a different installed version cannot certify this wheel."""
    package = Path(setup.HERE).resolve()
    require(package != Path(__file__).resolve().parents[1] / "src/mifblender_mcp",
            "run this verifier with the wheel-installed interpreter, not PYTHONPATH=src")
    with zipfile.ZipFile(wheel) as archive:
        names = [n for n in archive.namelist() if n.startswith("mifblender_mcp/") and not n.endswith("/")]
        require(names, "the wheel contains no application package")
        for name in names:
            installed = package / name.removeprefix("mifblender_mcp/")
            require(installed.is_file() and installed.read_bytes() == archive.read(name),
                    "installed package differs from the requested wheel: " + name)
    return digest(wheel.read_bytes())


def case_environment(root):
    # Inherit device selection, not credentials, user configs or Python import overrides.
    allowed = ("PATH", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "DISPLAY", "XAUTHORITY",
               "EGL_PLATFORM", "MESA_LOADER_DRIVER_OVERRIDE", "GALLIUM_DRIVER", "MESA_VK_DEVICE_SELECT",
               "DRI_PRIME", "VK_DRIVER_FILES", "CUDA_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES")
    env = {k: os.environ[k] for k in allowed if k in os.environ}
    config_root = os.environ.get("MIF_TEST_CONFIG_ROOT")
    config = Path(config_root).expanduser().resolve() / root.name if config_root else root / "config"
    config.mkdir()  # an existing fixture must never be reused as clean-install evidence
    for name in ("home", "tmp", "scripts", "data", "cache", "appdata"):
        (root / name).mkdir()
    env.update({
        "HOME": str(root / "home"), "USERPROFILE": str(root / "home"),
        "APPDATA": str(root / "appdata"), "LOCALAPPDATA": str(root / "appdata"),
        "XDG_CONFIG_HOME": str(config), "XDG_CACHE_HOME": str(root / "cache"),
        "BLENDER_USER_CONFIG": str(config), "BLENDER_USER_SCRIPTS": str(root / "scripts"),
        "BLENDER_USER_DATAFILES": str(root / "data"),
        "TMPDIR": str(root / "tmp"), "TMP": str(root / "tmp"), "TEMP": str(root / "tmp"),
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1", "PYTHONUNBUFFERED": "1",
    })
    return env


class OwnedProcess:
    def __init__(self, args, env, root, name):
        self.log = (root / (name + ".log")).open("w", encoding="utf-8")
        self.proc = subprocess.Popen(args, env=env, cwd=root, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=self.log, text=True, encoding="utf-8")
        if self.proc.stdin is None or self.proc.stdout is None:
            self.proc.kill()
            self.proc.wait()
            self.log.close()
            raise RuntimeError("could not create process pipes")
        self.input = self.proc.stdin
        self.output = self.proc.stdout
        self.lines = queue.Queue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.output:
            self.lines.put(line)
        self.lines.put(None)

    def next_matching(self, predicate, timeout=120):
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            require(left > 0, "process response timed out; inspect " + self.log.name)
            try:
                line = self.lines.get(timeout=left)
            except queue.Empty:
                raise RuntimeError("process response timed out; inspect " + self.log.name) from None
            require(line is not None, "process exited before verification; inspect " + self.log.name)
            if predicate(line):
                return line

    def close(self):
        if self.proc.stdin:
            self.proc.stdin.close()
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)
        self.proc.wait()
        self.reader.join(timeout=5)
        self.output.close()
        self.log.close()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()


class MCP(OwnedProcess):
    def __init__(self, env, root):
        super().__init__([sys.executable, "-m", "mifblender_mcp"], env, root, "mcp")
        self.sequence = 0
        self.images = []
        self.trace = root / "calls.jsonl"

    def initialize(self):
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "distribution-acceptance", "version": "1"}})
        self.input.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.input.flush()

    def rpc(self, method, params):
        self.sequence += 1
        self.input.write(json.dumps({"jsonrpc": "2.0", "id": self.sequence, "method": method, "params": params}) + "\n")
        self.input.flush()

        def matches(line):
            try:
                return json.loads(line).get("id") == self.sequence
            except ValueError:
                return False

        response = json.loads(self.next_matching(matches))
        require("error" not in response, "MCP request failed: " + str(response.get("error")))
        return response["result"]

    def call(self, tool, **args):
        result = self.rpc("tools/call", {"name": "mif_call", "arguments": {"tool": tool, "args": args}})
        texts = [b["text"] for b in result.get("content", []) if b.get("type") == "text"]
        require(texts, tool + " returned no structured result")
        facts = json.loads(texts[0])
        with self.trace.open("a", encoding="utf-8") as log:
            log.write(json.dumps({"tool": tool, "isError": result.get("isError", False), "result": facts}) + "\n")
        require(not result.get("isError") and facts.get("ok") is not False and "error" not in facts,
                tool + " failed: " + str(facts.get("error", facts)))
        self.images = [base64.b64decode(b["data"], validate=True)
                       for b in result.get("content", []) if b.get("type") == "image"]
        return facts


def verify_png(data, expected):
    require(data.startswith(b"\x89PNG\r\n\x1a\n"), "render did not return a PNG")
    pos, compressed, dimensions, ended = 8, bytearray(), None, False
    while pos + 12 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        require(pos + length + 12 <= len(data), "truncated PNG chunk")
        crc = struct.unpack_from(">I", data, pos + 8 + length)[0]
        require(zlib.crc32(kind + body) & 0xffffffff == crc, "corrupt PNG chunk")
        if kind == b"IHDR":
            dimensions = struct.unpack_from(">II", body)
        elif kind == b"IDAT":
            compressed.extend(body)
        elif kind == b"IEND":
            ended = True
            break
        pos += length + 12
    require(ended and dimensions == expected, "wrong or incomplete render dimensions")
    require(bool(zlib.decompress(compressed)), "the PNG contains no decoded image data")


def verify_pixels(mcp, path):
    stats = mcp.call("bl_image_stats", file=str(path))
    require(stats["size"] == [128, 96] and stats["nanTotal"] == 0 and stats["infTotal"] == 0,
            "rendered image has invalid dimensions or nonfinite pixels")
    require(stats["stats"]["R"]["stddev"] > 0, "rendered image is constant or blank")


def install(blender, archive, token=None):
    result = setup.run_in_blender(str(blender), "install", str(archive), token)
    problem = setup.installation_problem(result, setup.addon_source_hash(), setup.addon_manifest_hash())
    require(problem is None, "installer verification failed: " + str(problem))
    return result


def check_persisted_installation(blender, mode):
    result = setup.run_in_blender(str(blender), "check")
    problem = setup.installation_problem(result, setup.addon_source_hash(), setup.addon_manifest_hash())
    require(problem is None and result.get("tokenMode") == mode, "installation/preferences did not persist: " + str(problem))
    return result


def client_settings():
    out = {}
    for client in ("cursor", "codex"):
        text = Path(setup.client_config_path(client)).read_text(encoding="utf-8")
        out[client] = tomllib.loads(text) if client == "codex" else json.loads(text)
    return out


def verify_case(root, blender, upgrade, release_zip=None, install_only=False):
    root.mkdir()
    env = case_environment(root)
    old_tmp = tempfile.tempdir
    try:
        with patch.dict(os.environ, env, clear=True):
            tempfile.tempdir = str(root / "tmp")
            archive = release_zip or Path(setup.build_addon_zip(str(root / "addon.zip")))
            install(blender, archive, TEST_TOKEN if upgrade else None)
            mode = "CUSTOM" if upgrade else "NONE"
            home = root / "home/.mifbridge"
            roots_file = home / "write_roots.json"
            home.mkdir(exist_ok=True)
            if upgrade:
                for client in ("cursor", "codex"):
                    require(setup.connect_client(client, TEST_TOKEN)[0], "could not create upgrade client fixture")
                before = client_settings()
                roots_file.write_text(json.dumps({"folders": [str(root / "existing-work")]}), encoding="utf-8")
                prior_roots = roots_file.read_bytes()
                preferences = Path(env["BLENDER_USER_CONFIG"]) / "userpref.blend"
                prior_preferences = preferences.read_bytes()
                broken = root / "invalid.zip"
                broken.write_bytes(b"acceptance fixture: not a ZIP archive")
                mismatched = root / "mismatched.zip"
                with zipfile.ZipFile(archive) as original, zipfile.ZipFile(mismatched, "w") as rejected:
                    for entry in original.infolist():
                        content = original.read(entry.filename)
                        if entry.filename == "MifBlender/MANIFEST.json":
                            content = b'{"files": {"missing-fixture.py": "invalid"}}'
                        rejected.writestr(entry, content)
                for rejected in (broken, mismatched):
                    failed = setup.run_in_blender(str(blender), "install", str(rejected))
                    require(bool(failed.get("error")) and failed.get("previousInstallationRestored"),
                            "installer accepted an invalid candidate or failed to restore the prior installation")
                    check_persisted_installation(blender, mode)
                    require(client_settings() == before and roots_file.read_bytes() == prior_roots
                            and preferences.read_bytes() == prior_preferences,
                            "failed update damaged the previous installation or settings")
                # A deliberately outdated installed payload must be replaced, not silently accepted.
                installed = root / "scripts/addons/MifBlender"
                (installed / "MANIFEST.json").write_text('{"files": {"missing-fixture.py": "invalid"}}', encoding="utf-8")
                (installed / "obsolete_fixture.py").write_text("# acceptance fixture, not user code\n", encoding="utf-8")
                # A real owned process dies after moving the original out of addons.
                # Recovery must precede reading even an interrupted preferences file.
                interrupted = subprocess.run([sys.executable, "-c", '''
import os, sys
from pathlib import Path
from mifblender_mcp.install_transaction import InstallationTransaction
tx = InstallationTransaction(sys.argv[1], sys.argv[2])
tx.begin()
tx.detach()
Path(sys.argv[2]).write_bytes(b"interrupted preference save")
os._exit(23)
''', str(installed), str(preferences)], env=env, capture_output=True, text=True, timeout=20)
                require(interrupted.returncode == 23, "interrupted-update fixture did not reach its crash point")
                require(not installed.exists(), "interrupted-update fixture did not detach the old package")
                upgraded = install(blender, archive)
                require(upgraded.get("recoveredInterruptedInstall") is True, "setup did not recover the interrupted update")
                for client in ("cursor", "codex"):
                    require(setup.connect_client(client)[0], "client update failed")
                require(client_settings() == before and roots_file.read_bytes() == prior_roots,
                        "upgrade changed authentication, client settings or allowed folders")
                require(not (installed / "obsolete_fixture.py").exists(), "upgrade left a hybrid installation")
            else:
                require(not roots_file.exists(), "fresh install unexpectedly requires a manual write-root setting")
            persisted = check_persisted_installation(blender, mode)
            require(not (home / "blender_token").exists(), "installation unexpectedly generated a token file")
            if install_only:
                return {"case": root.name, "blender": persisted["blender"], "authentication": mode,
                        "installationPassed": True, "interruptedUpgradeRecovered": True if upgrade else None}
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            server_env = dict(env)
            command = [sys.executable, "-m", "mifblender_mcp", "serve-headless", "--blender", str(blender),
                       "--port", str(port)]
            if not upgrade:
                token_file = root / "explicit-token"
                with OwnedProcess(command + ["--token-file", str(token_file)], server_env, root, "file-auth") as auth:
                    auth.next_matching(lambda line: line.startswith("MifBlender serving on "))
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    request = urllib.request.Request("http://127.0.0.1:%d/blends" % port)
                    try:
                        opener.open(request, timeout=10).close()
                    except urllib.error.HTTPError as error:
                        require(error.code == 401, "wrong --token-file rejection")
                    else:
                        raise RuntimeError("--token-file accepted an unauthenticated request")
                    request.add_header("Authorization", "Bearer " + token_file.read_text().strip())
                    with opener.open(request, timeout=10) as response:
                        require(response.status == 200, "--token-file authentication failed")
            command += ["--host", "127.0.0.1"]
            # Do NOT pass --scripts-dir: it would reinstall and hide a broken installer result.
            with OwnedProcess(command, server_env, root, "blender") as server:
                server.next_matching(lambda line: line.startswith("MifBlender serving on "))

                client_env = dict(env, MIF_TOOL_PACKS="blender_core", MIF_BLENDER_HOST="127.0.0.1",
                                  MIF_BLENDER_PORT=str(port), MIF_BLENDER_TOKEN=TEST_TOKEN if upgrade else "")
                with MCP(client_env, root) as mcp:
                    mcp.initialize()
                    nonce = root.name + "-distribution-acceptance"
                    status = mcp.call("bl_status", echo=nonce)
                    require(status.get("pong") and status.get("echo") == nonce and status.get("install", {}).get("ok"),
                            "live add-on did not identify itself and its intact installed package")
                    require(status["install"].get("manifestHash") == setup.addon_manifest_hash()
                            and status.get("sourceHashAtImport") == setup.addon_source_hash()
                            and status.get("sourceChangedSinceStart") is False, "running add-on differs from wheel")
                    if not upgrade:
                        require(status.get("tokenSource") == "none", "fresh installation is not tokenless")
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    request = urllib.request.Request("http://127.0.0.1:%d/blends" % port)
                    if upgrade:
                        try:
                            opener.open(request, timeout=10).close()
                        except urllib.error.HTTPError as error:
                            require(error.code == 401, "wrong unauthenticated HTTP status")
                        else:
                            raise RuntimeError("custom authentication accepted an unauthenticated HTTP request")
                        request.add_header("Authorization", "Bearer " + TEST_TOKEN)
                    with opener.open(request, timeout=10) as response:
                        require(response.status == 200, "same-port HTTP storage is not ready")
                    mcp.call("bl_book", chapter=12, query="hardware EEVEE still render and result verification", max_chars=1000)
                    mcp.call("bl_book", chapter=4, query="create named primitives and inspect geometry", max_chars=800)
                    scene = mcp.call("bl_create_scene", name="DistributionAcceptance", type="NEW")["name"]
                    mcp.call("bl_set_current_scene", name=scene)
                    cube = mcp.call("bl_create_primitive", kind="cube", name="AcceptanceCube", size=2, location=[0, 0, 1])["name"]
                    mcp.call("bl_create_primitive", kind="plane", name="AcceptanceFloor", size=12, location=[0, 0, 0])
                    mcp.call("bl_create_camera", name="AcceptanceCamera", location=[6, -8, 5], look_at=[0, 0, 1], make_active=True)
                    mcp.call("bl_create_light", type="POINT", name="AcceptanceLight", location=[4, -4, 7], energy=1500)
                    mcp.call("bl_set_render_settings", engine="EEVEE", resolution_x=128, resolution_y=96,
                             percentage=100, samples=16, file_format="PNG", color_depth=8)
                    geometry = mcp.call("bl_object_info", object_name=cube)["object"]
                    require(geometry["verts"] == 8 and geometry["faces"] == 6, "typed tool did not create the requested mesh")
                    native = home / "renders/native.png"
                    rendered = mcp.call("bl_render_still", file_path=str(native), write_still=True, return_image=True,
                                        no_gpu="refuse", allow_cpu_fallback=False)
                    require(rendered.get("wroteFile") and rendered.get("device", {}).get("rendersOn") == "GPU"
                            and not rendered.get("cpuFallback"), "hardware GPU rendering was not verified")
                    verify_png(native.read_bytes(), (128, 96))
                    require(mcp.images, "native render did not return an image through MCP")
                    verify_png(mcp.images[0], (128, 96))
                    verify_pixels(mcp, native)
                    saved = home / "remote_blends/native.blend/scene.blend"
                    mcp.call("bl_save_file", filepath=str(saved), copy=True)
                    listed = mcp.call("bl_remote_blend", action="list")
                    require(listed.get("transport") == "tcp", "native file transport not negotiated")
                    downloaded = root / "downloaded-native.blend"
                    mcp.call("bl_remote_blend", action="download", name="native.blend", output=str(downloaded))
                    require(saved.read_bytes() == downloaded.read_bytes(), "the newly saved scene did not download intact")
                    mcp.call("bl_remote_blend", action="save", name="uploaded.blend", file=str(downloaded))
                    result = mcp.call("bl_remote_render", blend="uploaded.blend", scene=scene, frame=1)
                    require(result.get("transport") == "tcp", "remote render did not use native transport")
                    png = mcp.images[0] if mcp.images else base64.b64decode(result.get("image", ""), validate=True)
                    verify_png(png, (128, 96))
                    worker = root / "worker-render.png"
                    worker.write_bytes(png)
                    verify_pixels(mcp, worker)
                    returned = root / "downloaded-upload.blend"
                    mcp.call("bl_remote_blend", action="download", name="uploaded.blend", output=str(returned))
                    require(downloaded.read_bytes() == returned.read_bytes(), "upload/download changed the scene bytes")
                    mcp.call("bl_open_file", filepath=str(returned), discard_unsaved=True, run_scripts=False)
                    reopened = mcp.call("bl_object_info", object_name=cube)["object"]
                    fields = ("name", "type", "verts", "faces", "locationBU", "dimensionsBU")
                    require(all(geometry[k] == reopened[k] for k in fields), "downloaded scene did not reopen with the same geometry")
                    mcp.call("bl_remote_blend", action="delete", name="uploaded.blend")
                    listing = mcp.call("bl_remote_blend", action="list")
                    require(not any(b["blend"] == "uploaded.blend" for b in listing["blends"]),
                            "HTTP deletion did not remove the task-owned upload")
                    require(roots_file.read_bytes() == prior_roots if upgrade else not roots_file.exists(),
                            "workflow modified or required a manual write-root setting")
                    return {"case": root.name, "passed": True, "blender": persisted["blender"],
                            "authentication": mode, "device": rendered["device"],
                            "rejectedUpdateRestored": True if upgrade else None,
                            "interruptedUpgradeRecovered": True if upgrade else None,
                            "configOnSeparateFilesystem": os.stat(env["BLENDER_USER_CONFIG"]).st_dev != os.stat(env["BLENDER_USER_SCRIPTS"]).st_dev,
                            "sceneSha256": digest(saved.read_bytes()), "renderSha256": digest(native.read_bytes()),
                            "workerRenderSha256": digest(png), "sameSavedSceneDownloadedAndReopened": True}
    finally:
        tempfile.tempdir = old_tmp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--addon-zip", type=Path, help="test the exact release archive against the installed wheel")
    parser.add_argument("--install-only", action="store_true", help="installation checks only; not GPU acceptance")
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True, help="new output directory; existing directories are refused")
    args = parser.parse_args()
    wheel, blender, root = args.wheel.resolve(), args.blender.resolve(), args.work_dir.resolve()
    require(wheel.is_file() and blender.is_file(), "wheel and Blender executable must exist")
    root.mkdir(parents=True, exist_ok=False)
    try:
        wheel_hash = check_installed_wheel(wheel)
        release_zip = args.addon_zip.resolve() if args.addon_zip else None
        cases = []
        for upgrade in (False, True):
            name = "upgrade" if upgrade else "fresh"
            print("Verifying real %s installation" % name, flush=True)
            cases.append(verify_case(root / name, blender, upgrade, release_zip, args.install_only))
        if args.install_only:
            report = {"wheelSha256": wheel_hash, "gpuTested": False, "cases": cases}
            (root / "installation-only.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            print("PASS: install and recovery only; no GPU or MCP acceptance")
            return 0
        report = {"passed": True, "wheel": str(wheel), "wheelSha256": wheel_hash, "cases": cases}
        (root / "verified.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print("PASS: both installed-wheel workflows completed; evidence: " + str(root / "verified.json"))
        return 0
    except Exception as error:
        (root / "failed.json").write_text(json.dumps({"passed": False, "error": str(error)}, indent=2) + "\n", encoding="utf-8")
        raise


if __name__ == "__main__":
    raise SystemExit(main())
