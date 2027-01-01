# Installation acceptance

A connection, an intact archive and a successful install are different checks. Do not ask a user to update a candidate merely because one of those checks passed.

## Fast publication checks

The add-on build workflow runs these checks against its actual ZIP before upload or release publication:

```sh
PYTHONPATH=src MIF_TEST_ADDON_ZIP=dist python3 tests/test_distribution.py -v
python3 tests/test_install_transaction.py -v
python3 tests/test_native_transfer.py -v
python3 src/mifblender_mcp/mcp-server/mif_render_worker.py --selftest
```

They verify archive/manifest correspondence, the packaged service and write-policy files, installer identity checks, default authentication, preservation of existing client settings, the open-Blender installation guard, and the shared-port service contracts. Filesystem transaction tests also exercise owned-process death, lock contention, interrupted restoration and commit cleanup, malformed journals and cross-filesystem preference restoration. The worker selftest uses an explicitly synthetic backend. These checks **do not certify real rendering or a Mac installation**.

The hosted workflow also installs the exact release ZIP against the wheel in Blender 5.3.1, including cold restart, rejected updates and interrupted upgrade recovery. `--install-only --addon-zip <zip>` writes `installation-only.json`, never `verified.json`. Releases use a version and full commit ID; reruns compare existing ZIP bytes instead of replacing them.

## Real installed-wheel acceptance

Before recommending a candidate installation, run `tests/verify_installation.py` with the interpreter into which that exact wheel was installed. It compares every installed application file with the wheel before testing; a source checkout or a different installed candidate is refused.

The verifier uses new, isolated homes, preferences, scripts, caches and temporary folders. It calls setup's actual ZIP builder and Blender installer helper, then starts a separate background Blender with the resulting installed files. It does **not** pass `serve-headless --scripts-dir`, because that would reinstall the add-on and could conceal a broken installation. It does not attach to, stop or reconfigure the user's open Blender. The normal interactive setup command's open-session guard remains enabled; its dispatch is covered by the fast contract tests rather than bypassed in production.

Both cases must complete:

- **Fresh installation:** no authentication token or manually configured write-root list.
- **Upgrade:** existing custom authentication, JSON/TOML client settings and allowed folders survive; an outdated payload and obsolete module are replaced rather than left as a hybrid installation. Corrupt and mismatched candidates must be rejected while restoring the previous package and the exact preference-file bytes. An owned transaction process is then terminated after detaching the old package and corrupting its task-owned preferences; the next actual installation must recover before loading either. This is a controlled prior-state fixture, not a claim to have tested every historical release.

Setup keeps its journal and backup outside the scanned `addons` directory. A recovery-only factory-startup helper restores pending work without saving preferences; the actual installation then starts with the user's saved preferences. OS locks refuse concurrent recovery. Preference restoration stages inside CONFIG, so CONFIG and SCRIPTS may be on different filesystems. To exercise that physical boundary, set `MIF_TEST_CONFIG_ROOT` to a caller-owned, existing empty fixture directory on another filesystem; both test programs create disposable configuration children there, and the installed-wheel report records whether the filesystems differ. Do not point it at personal configuration.

Each case runs the same complete workflow through `mif_call`:

1. Confirm the live installed add-on identity and same-port HTTP access, including rejection of missing authentication when custom authentication is configured. The implicit HTTP endpoint reuses negotiated Blender authentication; explicitly selected HTTP destinations do not inherit that credential.
2. Create a scene, cube, floor, camera and light; read the actual mesh back.
3. Render with hardware GPU required and CPU fallback disabled. Validate the saved and returned PNG and inspect pixel statistics.
4. Save the created scene directly into the managed blend store without adding a write-root exception.
5. Download **that newly saved scene**, and compare its complete bytes with the saved file.
6. Upload it, render through the native TCP worker and verify the returned PNG.
7. Download it again, compare bytes, reopen with script execution disabled, and verify the same geometry. Delete the task-owned upload and read back its absence.

No Blender, no working hardware GPU, an unavailable service or any incomplete step is a failure, not a skipped success. The verifier writes `verified.json` only after both cases pass. The report records the exact wheel SHA-256, device and output identities. Failed attempts produce `failed.json` instead; an existing output directory is refused to prevent stale success records.

Example from the repository root, with Blender already available (substitute its actual executable path):

```sh
mkdir -p .verification
export UV_CACHE_DIR="$PWD/.verification/uv-cache"
export UV_PYTHON_INSTALL_DIR="$PWD/.verification/python"
run=$(mktemp -d "$PWD/.verification/run.XXXXXX")
uv build --wheel --out-dir "$run/dist"
uv venv --python 3.14 "$run/env"
uv pip install --python "$run/env/bin/python" "$run"/dist/*.whl
"$run/env/bin/python" tests/verify_installation.py \
  --wheel "$run"/dist/*.whl \
  --blender /path/to/blender \
  --work-dir "$run/results"
```

These shell commands are for Linux/macOS; on Windows use the environment's `Scripts/python.exe`. Keep the selected device a physical GPU. The verifier refuses a software/CPU rendering route; it does not enable a fallback to make the check green.

## Blender 5 tunnel sweep

Run `python tests/verify_worker.py --host 10.77.0.2 --out .verification/sweep` in a source environment with `jsonschema` and Pillow. Use a fresh output directory and the worker's assigned address. This starts disposable GUI profiles on test port 18792, accepts only the same host, and uses separate client and worker homes. It does not test a second machine or change the running add-on. Use `--auth` for an ephemeral token.

`summary.json` counts tools with a schema-valid success separately from worker dispatches and failed calls. Inspect each group's `calls.jsonl` for individual refusals. Service-dependent probes deliberately exercise guards without contacting ComfyUI, Roblox Studio or SSH seats. The overlap audit tests both refusal and success. The full run exits nonzero on any refusal; tool coverage is not a functional pass.

## Installation handoff

- Complete available candidate-package checks before asking the user to install again. Group related fixes into one verified candidate rather than using repeated user installations as the development loop.
- A local installed-wheel pass does not prove an already-installed remote copy contains the candidate. Report the installed target separately and never describe an independent uploaded fixture as a download of a newly remote-saved scene.
- Match the report's complete wheel digest to the artifact actually handed over. Any application payload change invalidates the previous candidate's acceptance evidence.
- GPU acceptance is a separate required development check; the ordinary hosted build job does not currently have a hardware GPU and must not be presented as having run it.
- Do not silently add automatic updates, hot-reload a working session or restart the user's Blender to avoid an installation step.
