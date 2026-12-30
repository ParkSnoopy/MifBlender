# MifBlender

## Install MCP

With [uv](https://docs.astral.sh/uv/) installed and Blender closed:

```bash
uvx --from git+https://github.com/ParkSnoopy/MifBlender.git \
  mifblender-mcp setup
```

Setup finds Blender and your AI apps, asks which to use, installs and enables the add-on, and connects the apps. Use `--no-addon` to connect the apps only.

## Install Add-On

Download `MifBlender-*.zip` from the [release](https://github.com/ParkSnoopy/MifBlender/releases/latest).

In Blender: **Edit > Preferences > Add-ons > ⌄ > Install from Disk...**, select the zip, and enable **MifBlender**.

Or install it from the command line, with Blender closed:

```bash
uvx --from git+https://github.com/ParkSnoopy/MifBlender.git \
  mifblender-mcp setup --blender "$(which blender)" --no-clients --yes
```

## Remote file downloads and rendering

Use upstream's **TCP `8792`** for both live Blender control and HTTP file/render
requests. The gateway distinguishes the protocols and forwards native requests
to a separate loopback listener without changing the add-on's token checks.

On the Blender machine, set the add-on's bind address to `127.0.0.1` and its
port to `18792`, or pass `--host 127.0.0.1 --port 18792` to `serve-headless`.
Start the gateway from this checkout, after creating the workspace scratch
directory:

```bash
TMPDIR=/path/to/existing/workspace/tmp \
  python3 src/mifblender_mcp/mcp-server/mif_render_worker.py \
    --host 127.0.0.1 --addon-port 18792 --storage /path/to/workspace/blends
```

Forward tunnel traffic on `8792` to `127.0.0.1:8792` with a TCP proxy, not an
HTTP-only proxy. The live MCP client keeps port `8792`, and `MIF_RENDER_URL`
or the tool's `worker_url` should point to `http://<blender-host>:8792`. Set
`MIF_BLENDER_ALLOW_REMOTE=1` only for a trusted tunnel: the native protocol
does not encrypt its token, and the HTTP API does not authenticate clients.
For HTTP-only operation, omit `--addon-port`; the worker still defaults to
`8792` and the port must be free.

`GET /blends` returns `200` even when the worker's store is empty. If the worker
returns `503 storage_unavailable`, check its storage directory and stderr. If
the connection closes without an HTTP response, compare the tunnel endpoint
with `http://127.0.0.1:8792/blends` on the Blender machine. Live `bl_save_file`
writes on the Blender host but does not publish a bundle to the worker. The
download tool can only fetch a bundle in the worker's store.
