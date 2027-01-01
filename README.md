# MifBlender

This fork targets Blender 5.x. Worker verification uses Blender 5.3.1.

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

For the bundled add-on, set its bind address to the worker’s trusted tunnel
address. On the client set `MIF_BLENDER_HOST` to that same address and
`MIF_BLENDER_ALLOW_REMOTE=1`. Leave the default TCP port `8792`. Fresh
installs default to **Token: None**; an existing custom token is preserved.
Use only a private, restricted tunnel: any peer that can reach a tokenless
listener can control Blender, including running Python when enabled.

Leave `MIF_RENDER_URL` and `MIF_RENDER_TOKEN` unset for native transfers.
`bl_remote_blend` and `bl_remote_render` use authenticated-as-configured,
length-framed TCP connections to the live port. No extra service or shared
folder is required. The bundle limit is 512 MiB. Explicit HTTP worker URLs
and legacy HTTP-capable add-ons still work. Failed transfers are not replayed.

`bl_save_file` takes a **worker** path. To publish a new scene for download,
save a copy to `<worker-home>/.mifbridge/remote_blends/example.blend/scene.blend`
(or the configured storage root). Then use `bl_remote_blend` with
`action="download"`, `name="example.blend"` and a **client** output path.
Ordinary project saves are not published. Remote viewport and garment previews
return up to four PNGs over TCP (16 MB total). Originals stay on the worker.
The legacy SSH render-farm tools are separate from this workflow.
