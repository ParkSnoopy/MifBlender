"""Fast package/installer contracts; no Blender or rendering is simulated as live verification."""
import contextlib
import copy
import ast
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import Mock, patch
import zipfile

from mifblender_mcp import setup_cli as setup


class DistributionContracts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="mif-distribution-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {
            "HOME": str(self.root), "USERPROFILE": str(self.root),
            "APPDATA": str(self.root / "appdata"),
            "XDG_CONFIG_HOME": str(self.root / "config"),
            "MIF_WRITE_ROOTS_FILE": str(self.root / ".mifbridge/write_roots.json"),
            "MIF_BLENDER_TOKEN_FILE": str(self.root / ".mifbridge/blender_token"),
        }).start()
        os.environ.pop("MIF_BLENDER_TOKEN", None)
        os.environ.pop("MIF_RENDER_TOKEN", None)
        os.environ.pop("MIF_RENDER_URL", None)

    def check_archive(self, path):
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            addon = ast.parse(archive.read("MifBlender/__init__.py"))
            info = next(ast.literal_eval(n.value) for n in addon.body if isinstance(n, ast.Assign)
                        and isinstance(n.targets[0], ast.Name) and n.targets[0].id == 'bl_info')
            self.assertEqual(info['blender'], (5, 0, 0))
            self.assertEqual(len(names), len(set(names)), "duplicate ZIP entries")
            self.assertTrue(all(n.startswith("MifBlender/") and ".." not in Path(n).parts for n in names))
            manifest = json.loads(archive.read("MifBlender/MANIFEST.json"))
            body = {n.removeprefix("MifBlender/") for n in names if n != "MifBlender/MANIFEST.json"}
            self.assertEqual(set(manifest["files"]), body)
            self.assertTrue({"__init__.py", "server.py", "remote_worker.py", "write_roots.py"} <= body)
            self.assertFalse(any("__pycache__" in n or n.endswith((".pyc", ".pyo")) for n in names))
            for name, digest in manifest["files"].items():
                self.assertEqual(hashlib.sha256(archive.read("MifBlender/" + name)).hexdigest(), digest, name)
            archive.extractall(self.root / "unpacked")
        checked = setup._install_check().check(str(self.root / "unpacked/MifBlender"))
        self.assertTrue(checked["manifestPresent"] and checked["ok"], checked)

    def test_distribution_archive_matches_its_complete_manifest(self):
        requested = os.environ.get("MIF_TEST_ADDON_ZIP")
        if requested:
            path = Path(requested)
            if path.is_dir():
                candidates = list(path.glob("MifBlender-*.zip"))
                self.assertEqual(len(candidates), 1, "select exactly one built artifact")
                path = candidates[0]
            self.assertTrue(path.is_file(), "the built artifact is missing")
        else:
            path = Path(setup.build_addon_zip(str(self.root / "addon.zip")))
        self.check_archive(path)

    def test_builder_derives_manifest_from_payload_not_stale_metadata(self):
        payload = self.root / "payload"
        shutil.copytree(setup.ADDON_DIR, payload)
        (payload / "MANIFEST.json").write_text('{"files": {}}', encoding="utf-8")
        cache = payload / "__pycache__"
        cache.mkdir(exist_ok=True)
        (cache / "unit-fixture.pyc").write_bytes(b"unit fixture, not executable bytecode")
        with patch.object(setup, "ADDON_DIR", str(payload)):
            path = setup.build_addon_zip(str(self.root / "rebuilt.zip"))
        self.check_archive(path)

    def test_blender_and_mcp_enforce_the_same_write_policy(self):
        addon = Path(setup.ADDON_DIR) / "write_roots.py"
        frontend = Path(setup.HERE) / "mcp-server/mif_write_roots.py"
        self.assertEqual(addon.read_bytes(), frontend.read_bytes())
        self.assertEqual(setup.parse_headless_args([]).port, 8792)

    def test_installer_requires_matching_payload_and_integrity(self):
        valid = {"enabled": True, "sourceHash": "source", "manifestHash": "manifest",
                 "integrity": {"manifestPresent": True, "ok": True}}
        self.assertIsNone(setup.installation_problem(valid, "source", "manifest"))
        variants = [
            {"enabled": False}, {"sourceHash": "other"}, {"manifestHash": "other"},
            {"integrity": {"ok": True, "manifestPresent": False}},
            {"integrity": {"ok": False, "manifestPresent": True}}, {"error": "unit failure"},
        ]
        for change in variants:
            with self.subTest(change=change):
                result = copy.deepcopy(valid)
                result.update(change)
                self.assertIsNotNone(setup.installation_problem(result, "source", "manifest"))

    def test_embedded_blender_entrypoints_compile(self):
        compile(setup.BLENDER_SCRIPT, "installation-helper", "exec")
        compile(setup.HEADLESS_EXPR, "headless-entrypoint", "exec")

    def test_headless_auth_and_optional_host(self):
        addon = Mock()
        token_path = self.root / 'chosen-token'
        def launch(cmd, env, port):
            with patch.dict(os.environ, env, clear=True), patch.object(sys, 'stdout', Mock()), \
                    patch.dict(sys.modules, {'addon_utils': Mock(), 'MifBlender': addon}):
                with self.assertRaises(SystemExit) as stopped:
                    exec(cmd[-1], {})
                return stopped.exception.code
        os.environ.pop('MIFBLENDER_HOST', None)
        with patch.object(setup, 'find_blender_installs', return_value=[{'exe': sys.executable}]), \
                patch.object(setup, '_serve_blender', launch):
            self.assertEqual(setup.serve_headless([]), 0)
            addon.start_server.assert_called_once_with(port=8792, token=None, verbose=True)
            addon.token_store.read_or_create.assert_not_called()
            addon.reset_mock()
            args = ['--host', '127.0.0.1', '--token-file', str(token_path)]
            addon.token_store.read_or_create.return_value = ('fixture', None)
            addon.token_store.token_path.return_value = str(token_path)
            self.assertEqual(setup.serve_headless(args), 0)
            addon.start_server.assert_called_once_with(port=8792, token='fixture', verbose=True, host='127.0.0.1')
            addon.reset_mock()
            addon.token_store.read_or_create.return_value = ('unused', 'unwritable')
            self.assertEqual(setup.serve_headless(args), 4)
            addon.start_server.assert_not_called()

    def test_sidebar_exposes_mode_before_custom_secret(self):
        panel = (Path(setup.ADDON_DIR) / 'ui_panel.py').read_text(encoding='utf-8')
        self.assertIn('col.prop(settings, "token_mode")', panel)
        self.assertIn('if settings.token_mode == "CUSTOM":\n                col.prop(settings, "token")', panel)

    def test_timed_out_native_installer_recovers_before_returning(self):
        target = self.root / "scripts/addons/MifBlender"
        target.mkdir(parents=True)
        (target / "original.py").write_bytes(b"original package")
        preferences = self.root / "config/userpref.blend"
        preferences.parent.mkdir(parents=True)
        preferences.write_bytes(b"exact original preferences")
        actions = []

        def native_boundary(command, **kwargs):
            action = kwargs["env"]["MIFBLENDER_ACTION"]
            actions.append(action)
            tx = setup.install_transaction.InstallationTransaction(target, preferences)
            try:
                if action == "install":
                    self.assertNotIn("--factory-startup", command)
                    tx.begin()
                    tx.detach()
                    preferences.write_bytes(b"interrupted preferences")
                    raise setup.subprocess.TimeoutExpired(command, 300)
                self.assertEqual(action, "recover")
                self.assertIn("--factory-startup", command)
                result = {"transactionFile": str(tx.journal_path), "recoveredPending": tx.recovered}
                return setup.subprocess.CompletedProcess(command, 0, setup.RESULT_MARK + json.dumps(result), "")
            finally:
                tx.close()  # model OS lock release, deliberately NOT Python transaction rollback

        with patch.object(setup.subprocess, "run", side_effect=native_boundary):
            result = setup.run_in_blender("unit-fixture-blender", "install", str(self.root / "candidate.zip"))
        self.assertEqual(actions, ["recover", "install", "recover"])
        self.assertIn("could not run Blender", str(result.get("error")))
        self.assertTrue(result["interruptedTransactionRecovered"])
        self.assertEqual((target / "original.py").read_bytes(), b"original package")
        self.assertEqual(preferences.read_bytes(), b"exact original preferences")

    def test_http_credentials_are_scoped_to_the_implicit_blender_endpoint(self):
        # Execute the real routing functions without importing the MCP server's unrelated startup.
        source = Path(setup.HERE) / "mcp-server/server.py"
        names = {"_remote_worker_url", "_remote_worker_connection"}
        nodes: list[ast.stmt] = [n for n in ast.parse(source.read_text(encoding="utf-8")).body
                                 if isinstance(n, ast.FunctionDef) and n.name in names]
        self.assertEqual({n.name for n in nodes if isinstance(n, ast.FunctionDef)}, names)
        ping = Mock(return_value={"ok": True, "tokenSource": "custom"})
        scope = {"os": os, "BLENDER_HOST": "127.0.0.1", "BLENDER_PORT": 8792,
                 "BLENDER_TOKEN": "unit-native-credential", "_blender": ping}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), scope)
        connect = scope["_remote_worker_connection"]
        if not callable(connect):
            self.fail("the real connection router was not defined")
        self.assertEqual(connect(None), ("http://127.0.0.1:8792", "unit-native-credential", None))
        ping.assert_called_once_with("ping")
        for explicit in ("http://127.0.0.1:8792", "https://example.invalid", "http://127.0.0.1:1"):
            with self.subTest(url=explicit):
                ping.reset_mock()
                self.assertEqual(connect(explicit), (explicit, None, None))
                ping.assert_not_called()
        for env in ({"MIF_RENDER_URL": "http://example.invalid"}, {"MIF_RENDER_TOKEN": ""},
                    {"MIF_RENDER_TOKEN": "unit-explicit-credential"}):
            with self.subTest(setting=list(env)), patch.dict(os.environ, env):
                ping.reset_mock()
                connection = connect(None)
                if not isinstance(connection, tuple):
                    self.fail("connection router did not return a connection tuple")
                self.assertIsNone(connection[1])
                ping.assert_not_called()
        refused = {"ok": False, "error": "unit identity refusal"}
        ping.return_value = refused
        self.assertEqual(connect(None), ("http://127.0.0.1:8792", None, refused))
        ping.return_value = {"ok": True, "tokenSource": "none"}
        self.assertEqual(connect(None), ("http://127.0.0.1:8792", None, None))

    def load_module(self, path):
        spec = importlib.util.spec_from_file_location("unit_remote_render", path)
        if spec is None or spec.loader is None:
            self.fail("remote HTTP client could not be loaded")
        remote = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(remote)
        return remote

    def test_failed_overwrite_keeps_the_previous_bundle(self):
        worker = self.load_module(Path(setup.ADDON_DIR) / "remote_worker.py")
        worker.STORAGE = str(self.root)
        worker._save_bundle("saved.blend", [("scene.blend", b"original")], False)
        dest = self.root / "saved.blend"
        replace = os.replace

        def fail_publication(src, dst):
            if Path(dst) == dest and not str(src).endswith(".previous"):
                raise OSError("publication failure")
            replace(src, dst)

        with patch.object(os, "replace", side_effect=fail_publication), self.assertRaises(OSError):
            worker._save_bundle("saved.blend", [("scene.blend", b"replacement")], True)
        self.assertEqual((dest / "scene.blend").read_bytes(), b"original")
        self.assertEqual(list(self.root.iterdir()), [dest])

    def test_transfer_rejects_missing_digest_and_cleans_failed_download(self):
        remote = self.load_module(Path(setup.HERE) / "mcp-server/mif_remote_render.py")
        out = self.root / "download.blend"
        data = b"test"
        for headers in ({}, {"X-Mif-Sha256": hashlib.sha256(data).hexdigest()}):
            with patch.object(remote, "_http", return_value=(200, headers, data)), \
                    patch.object(os, "link", side_effect=FileExistsError) as publish:
                result = remote.blend_tool("download", name=out.name, output=str(out), worker_url="http://example.invalid")
                self.assertFalse(result["ok"])
                self.assertEqual(publish.called, bool(headers))
                self.assertEqual(list(self.root.iterdir()), [])
        self.assertFalse(remote._json_result(503, b'{"ok":true}')["ok"])

    def test_nested_module_changes_identity_but_cache_does_not(self):
        nested = self.root / "nested"
        nested.mkdir()
        before = setup.addon_source_hash(self.root)
        (nested / "module.py").write_text("value = 1")
        after = setup.addon_source_hash(self.root)
        self.assertNotEqual(before, after)
        (nested / "__pycache__").mkdir()
        (nested / "__pycache__/ignored.py").write_text("value = 2")
        self.assertEqual(after, setup.addon_source_hash(self.root))

    def test_failed_install_does_not_repoint_clients(self):
        with patch.object(setup, "find_blender_installs", return_value=[]), \
                patch.object(setup, "running_blenders", return_value=[]), \
                patch.object(setup, "run_in_blender", return_value={"error": "cancelled"}), \
                patch.object(setup, "connect_client") as connect, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(setup.main(["--yes", "--clients", "cursor", "--blender", sys.executable]), 1)
            connect.assert_not_called()

    def test_authenticated_http_does_not_forward_credentials_on_redirect(self):
        remote = self.load_module(Path(setup.HERE) / "mcp-server/mif_remote_render.py")
        for explicit, expected in ((None, "unit-native"), ("unit-http", "unit-http"), ("", None)):
            with self.subTest(explicit=explicit), patch.dict(os.environ):
                if explicit is not None:
                    os.environ["MIF_RENDER_TOKEN"] = explicit
                with patch.object(remote.urllib.request, "build_opener") as guarded, \
                        patch.object(remote.urllib.request, "urlopen") as plain:
                    remote._http("http://example.invalid/blends", auth_token="unit-native")
                    if expected:
                        plain.assert_not_called()
                        self.assertIsInstance(guarded.call_args.args[0], remote._NoTokenRedirect)
                        request = guarded.return_value.open.call_args.args[0]
                        self.assertEqual(request.get_header("Authorization"), "Bearer " + expected)
                    else:
                        guarded.assert_not_called()
                        self.assertIsNone(plain.call_args.args[0].get_header("Authorization"))
        self.assertIsNone(remote._NoTokenRedirect().redirect_request(None, None, 302, "", {}, "http://example.invalid/other"))

    def test_setup_passes_only_explicit_authentication_to_installer(self):
        verified = {"enabled": True, "sourceHash": setup.addon_source_hash(),
                    "manifestHash": setup.addon_manifest_hash(),
                    "integrity": {"manifestPresent": True, "ok": True}, "version": "unit fixture"}
        for supplied in (None, "", "unit-test-authentication-only"):
            with self.subTest(explicit=supplied is not None), patch.dict(os.environ):
                if supplied is None:
                    os.environ.pop("MIF_BLENDER_TOKEN", None)
                else:
                    os.environ["MIF_BLENDER_TOKEN"] = supplied
                with patch.object(setup, "find_blender_installs", return_value=[]), \
                        patch.object(setup, "running_blenders", return_value=[]), \
                        patch.object(setup, "client_present", return_value=False), \
                        patch.object(setup, "run_in_blender", return_value=verified) as install, \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(setup.main(["--yes", "--no-clients", "--blender", sys.executable]), 0)
                self.assertEqual(install.call_args.args[3], supplied)
                self.assertFalse(Path(setup.token_file_path()).exists())

    def test_update_keeps_each_clients_authentication_and_other_settings(self):
        with patch.object(setup, "server_command", return_value=("uvx", ["mifblender-mcp"])):
            for client in ("cursor", "codex"):
                with self.subTest(client=client):
                    token = "unit-fixture-authentication-" + client
                    self.assertTrue(setup.connect_client(client, token)[0])
                    path = Path(setup.client_config_path(client))
                    if client == "codex":
                        path.write_text('user_setting = "keep"\n' + path.read_text(encoding="utf-8")
                                        + 'MIF_BLENDER_HOST = "example.invalid"\n', encoding="utf-8")
                        load = tomllib.loads
                    else:
                        doc = json.loads(path.read_text(encoding="utf-8"))
                        doc["user_setting"] = "keep"
                        doc["mcpServers"][setup.SERVER_NAME]["env"]["MIF_BLENDER_HOST"] = "example.invalid"
                        path.write_text(json.dumps(doc), encoding="utf-8")
                        load = json.loads
                    before = load(path.read_text(encoding="utf-8"))
                    self.assertTrue(setup.connect_client(client)[0])
                    self.assertEqual(setup.read_existing_token(client), token)
                    self.assertEqual(load(path.read_text(encoding="utf-8")), before)

    def test_setup_does_not_install_over_an_open_user_session(self):
        with patch.object(setup, "find_blender_installs", return_value=[]), \
                patch.object(setup, "running_blenders", return_value=[123]), \
                patch.object(setup, "client_present", return_value=False), \
                patch.object(setup, "run_in_blender") as install, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertNotEqual(setup.main(["--yes", "--no-clients", "--blender", sys.executable]), 0)
            install.assert_not_called()


if __name__ == "__main__":
    unittest.main()
