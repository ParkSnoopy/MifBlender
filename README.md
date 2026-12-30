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

The live Blender add-on socket (default TCP `8792`) and the HTTP render worker
(default `8793`) are separate services. On the render machine, create a scratch
directory in an approved workspace and start the worker from this checkout:

```bash
TMPDIR=/path/to/existing/workspace/tmp \
  python3 src/mifblender_mcp/mcp-server/mif_render_worker.py \
    --host 127.0.0.1 --port 8793 --storage /path/to/workspace/blends
```

Keep the worker behind a trusted tunnel. Point `MIF_RENDER_URL` or the tool's
`worker_url` at the HTTP worker, not the live add-on socket. A proxy that uses
one port for both must route HTTP and MifBlender TCP requests separately.

`GET /blends` returns `200` even when the worker's store is empty. If the worker
returns `503 storage_unavailable`, check its storage directory and stderr. If
the connection closes without an HTTP response, check the tunnel's upstream
target and whether the worker is listening there. Live `bl_save_file` writes a
file on the Blender host. It does not publish a bundle to the worker; the
download tool can only fetch a bundle in the worker's store.
