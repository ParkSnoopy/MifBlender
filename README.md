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
