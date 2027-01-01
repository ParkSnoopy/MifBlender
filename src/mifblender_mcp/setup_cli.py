"""`mifblender-mcp setup`: connect AI apps to the server, and install and enable the add-on in Blender.

It shows what it will do and asks first. It merges into a client's config and never replaces it, keeps a backup, and refuses a
file it cannot parse. It never stops a process, and it makes no network call. Every step reports what it verified; a step
that could not be checked says so. The token is never printed.
"""
import argparse
import glob
import hashlib
import importlib.util
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from typing import TypedDict

from mifblender_mcp import __version__, install_transaction

SERVER_NAME = "mifblender"
PACKAGE = "mifblender-mcp"
ADDON_MODULE = "MifBlender"
HERE = os.path.dirname(os.path.abspath(__file__))
ADDON_DIR = os.path.join(HERE, "blender-addon", ADDON_MODULE)
JSON_CLIENTS = ("claude-desktop", "cursor", "windsurf", "vscode")
ALL_CLIENTS = ("claude-code",) + JSON_CLIENTS + ("codex",)
RESULT_MARK = "MIFBLENDER_RESULT "


class _SpawnOptions(TypedDict, total=False):
    creationflags: int


HIDE: _SpawnOptions = {"creationflags": 0x08000000} if os.name == "nt" else {}  # CREATE_NO_WINDOW


def _home():
    return os.path.expanduser("~")


def _linux_config_home():
    """$XDG_CONFIG_HOME, else ~/.config: where Electron apps (Claude Desktop, VS Code) keep their settings on Linux."""
    xdg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
    return xdg if os.path.isabs(xdg) else os.path.join(_home(), ".config")


FLATPAK_VSCODE = os.path.join(".var", "app", "com.visualstudio.code", "config", "Code", "User", "mcp.json")


def client_config_path(client):
    """Where this client keeps its user-level MCP config."""
    home, appdata = _home(), os.environ.get("APPDATA", "")
    mac = sys.platform == "darwin"
    if client == "claude-desktop":
        if os.name == "nt":
            return os.path.join(appdata, "Claude", "claude_desktop_config.json")
        base = os.path.join(home, "Library", "Application Support") if mac else _linux_config_home()
        return os.path.join(base, "Claude", "claude_desktop_config.json")
    if client == "cursor":
        return os.path.join(home, ".cursor", "mcp.json")
    if client == "windsurf":
        return os.path.join(home, ".codeium", "windsurf", "mcp_config.json")
    if client == "vscode":
        if os.name == "nt":
            return os.path.join(appdata, "Code", "User", "mcp.json")
        if mac:
            return os.path.join(home, "Library", "Application Support", "Code", "User", "mcp.json")
        # A Flatpak VS Code keeps its settings in its sandbox's own config folder: used when that is the VS Code there is
        native = os.path.join(_linux_config_home(), "Code", "User", "mcp.json")
        sandboxed = os.path.join(home, FLATPAK_VSCODE)
        if not os.path.isdir(os.path.dirname(os.path.dirname(native))) and os.path.isdir(
                os.path.dirname(os.path.dirname(sandboxed))):
            return sandboxed
        return native
    if client == "codex":
        return os.path.join(home, ".codex", "config.toml")
    raise ValueError(client)


def client_present(client):
    if client == "claude-code":
        return shutil.which("claude") is not None
    if client == "codex" and shutil.which("codex"):
        return True
    if client == "vscode" and shutil.which("code"):
        return True
    return os.path.isdir(os.path.dirname(client_config_path(client)))


def _package_source():
    """The git or local source this package was installed from, or None for a PyPI install."""
    try:
        import importlib.metadata as md
        dist = md.distribution(PACKAGE)
        for f in dist.files or []:
            if f.name == "direct_url.json":
                data = json.loads(dist.read_text(f.name) or "{}")
                url = data.get("url") or ""
                if (data.get("vcs_info") or {}).get("vcs") == "git" and url:
                    revision = data["vcs_info"].get("commit_id")
                    return "git+" + url + ("@" + revision if revision else "")
                if "dir_info" in data and url.startswith("file://"):
                    import urllib.parse
                    path = urllib.parse.unquote(urllib.parse.urlparse(url).path)
                    if re.match(r"^/[A-Za-z]:", path):
                        path = path[1:]
                    return path
    except Exception:
        pass
    return None


def server_command():
    """(command, args) a client starts. uvx's absolute path, because GUI clients often lack the user's PATH; pinned, so the
    server cannot move ahead of the add-on this setup installs. Installed from git or a folder, the client starts that same
    source instead of PyPI."""
    uvx = shutil.which("uvx")
    source = _package_source()
    if uvx:
        if source:
            return uvx.replace("\\", "/"), ["--from", source, PACKAGE]
        return uvx.replace("\\", "/"), ["%s@%s" % (PACKAGE, __version__)]
    return sys.executable.replace("\\", "/"), ["-m", "mifblender_mcp"]


def _backup(path):
    if os.path.exists(path):
        shutil.copy2(path, path + ".bak-mifblender")


def _write_atomic(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), mode="w", encoding="utf-8", newline="\n",
                                     delete=False) as fh:
        try:
            fh.write(text)
            fh.close()
            if os.path.exists(path):
                shutil.copymode(path, fh.name)
            os.replace(fh.name, path)
        finally:
            if os.path.exists(fh.name):
                os.unlink(fh.name)


def _read_json_config(path):
    """(dict) or raises ValueError naming why it will not be touched."""
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return {}
    with open(path, encoding="utf-8-sig") as fh:
        try:
            data = json.load(fh)
        except ValueError as e:
            raise ValueError("%s is not plain JSON (%s), so it was left alone" % (path, e))
    if not isinstance(data, dict):
        raise ValueError("%s is not a JSON object, so it was left alone" % path)
    return data


def _json_key(client):
    return "servers" if client == "vscode" else "mcpServers"


def json_entry(client, command, args, token):
    entry = {"command": command, "args": args}
    if client == "vscode":
        entry = {"type": "stdio", **entry}
    if token is not None:
        entry["env"] = {"MIF_BLENDER_TOKEN": token}
    return entry


TOML_BLOCK = re.compile(r"""(?ms)^[ \t]*\[[ \t]*mcp_servers[ \t]*\.[ \t]*(?:%s|"%s"|'%s')"""
                        r"""[ \t]*(?:\.[^\]\n]+)?\][ \t]*(?:#[^\n]*)?$.*?(?=^[ \t]*\[|\Z)"""
                        % ((re.escape(SERVER_NAME),) * 3))


def _codex_update(old, block):
    rest = TOML_BLOCK.sub("", old).rstrip()
    text = (rest + "\n\n" if rest else "") + block if block else rest + "\n"
    try:
        import tomllib
    except ImportError:                                      # Python 3.10
        return text
    try:
        before, after = tomllib.loads(old), tomllib.loads(text)
        servers = before.setdefault("mcp_servers", {})
        if block:
            servers[SERVER_NAME] = tomllib.loads(block)["mcp_servers"][SERVER_NAME]
        else:
            servers.pop(SERVER_NAME, None)
        after.setdefault("mcp_servers", {})
        if before != after:
            raise ValueError
    except (AttributeError, TypeError, ValueError):
        raise ValueError("cannot safely update config.toml, so it was left alone")
    return text


def _toml_str(s):
    return '"%s"' % s.replace("\\", "\\\\").replace('"', '\\"')


def toml_block(command, args, token, env=None):
    lines = ["[mcp_servers.%s]" % SERVER_NAME, "command = %s" % _toml_str(command),
             "args = [%s]" % ", ".join(_toml_str(a) for a in args)]
    env = dict(env or {})
    if token is not None:
        env["MIF_BLENDER_TOKEN"] = token
    if env:
        lines += ["", "[mcp_servers.%s.env]" % SERVER_NAME]
        lines.extend("%s = %s" % (_toml_str(k), _toml_str(v)) for k, v in env.items())
    return "\n".join(lines) + "\n"


def _write_roots():
    """The add-on's own write-root rule (its write_roots.py, standard library only), loaded by path."""
    path = os.path.join(ADDON_DIR, "write_roots.py")
    if not os.path.isfile(path):                     # run from the source tree, where the add-on is beside this folder
        path = os.path.join(os.path.dirname(os.path.dirname(HERE)), "blender-addon", ADDON_MODULE, "write_roots.py")
    spec = importlib.util.spec_from_file_location("mifblender_write_roots", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def add_work_folders(folders):
    """List each folder as one MifBlender's tools may save files in, made if missing; the first is the work folder.
    Prints a line for each; 0 when all are listed."""
    rc, wr = 0, _write_roots()
    for i, f in enumerate(folders):
        full = os.path.abspath(os.path.expanduser(f))
        try:
            before = wr.work_folder()
            added, _now = wr.add_folder(f, make=True, work=i == 0)
            changed = added or (i == 0 and wr.work_folder() != before)
            print("Work folder %s: %s" % (full, "added to %s" % wr.roots_file() if changed else "already listed"))
        except (OSError, ValueError) as exc:
            print("Work folder: FAILED %s" % exc)
            rc = 1
    return rc


WORK_FOLDER_LATER = "To change it later: mifblender-mcp setup --work-folder <folder>"


def choose_work_folder(yes):
    """The one work folder, asked for once: where the assistant saves when a .blend has no folder of its own yet, or when
    the place asked for is not allowed. Nothing is asked when one is set.

    A SETUP NOBODY SITS AT NEVER STOPS HERE: with --yes, or no keyboard, the suggested folder is made, used and named in
    the output. A folder that cannot be used is said and is no failure of the setup - the add-on works without one."""
    wr = _write_roots()
    have = wr.work_folder()
    if have:
        print("Work folder: %s (set before). %s" % (have, WORK_FOLDER_LATER))
        return
    suggested = wr.suggested_work_folder()
    ask = not yes and sys.stdin.isatty()
    if ask:
        print("Your AI may save files beside the open .blend and in one work folder. System, start-up and hidden folders "
              "and whole drives cannot be chosen.")
    for left in ((2, 1, 0) if ask else (0,)):
        reply = ""
        if ask:
            try:
                reply = input("Work folder [%s]: " % suggested).strip().strip('"')
            except EOFError:
                ask = False                                      # the keyboard went away: the suggested one, as with --yes
        try:
            wr.add_folder(reply or suggested, make=True, work=True)
        except (OSError, ValueError) as exc:
            print("Work folder: %s.%s" % (exc, " Try another." if ask and left else
                                          " None is set, so files are saved beside the open .blend only. Set one with "
                                          "mifblender-mcp setup --work-folder <folder>"))
            if ask and left:
                continue
            return
        print("Work folder: %s%s. %s" % (wr.work_folder(), "" if reply else " (the suggested one)", WORK_FOLDER_LATER))
        return


def token_file_path():
    raw = (os.environ.get("MIF_BLENDER_TOKEN_FILE") or "").strip()
    if raw:
        return os.path.abspath(os.path.expanduser(raw))
    return os.path.join(os.path.expanduser("~"), ".mifbridge", "blender_token")


def _usable(tok):
    return isinstance(tok, str) and len(tok) >= 16 and all(" " < c <= "~" for c in tok)


def read_file_token():
    try:
        with open(token_file_path(), encoding="utf-8") as fh:
            tok = fh.read().strip()
    except (OSError, UnicodeDecodeError):
        return None
    return tok if _usable(tok) else None


def read_existing_token(client):
    """A token an earlier setup wrote, so a re-run keeps a working pair."""
    if client == "claude-code":
        return None
    path = client_config_path(client)
    try:
        if client == "codex":
            import tomllib
            with open(path, encoding="utf-8") as fh:
                data = tomllib.loads(fh.read())
            return data.get("mcp_servers", {}).get(SERVER_NAME, {}).get("env", {}).get("MIF_BLENDER_TOKEN")
        return ((_read_json_config(path).get(_json_key(client)) or {}).get(SERVER_NAME) or {}).get("env", {}).get("MIF_BLENDER_TOKEN")
    except (OSError, ValueError, AttributeError):
        return None


def connect_client(client, token=None):
    """Write this client's entry. Returns (ok, message), verified by reading it back."""
    command, args = server_command()
    if client == "claude-code":
        claude = shutil.which("claude")
        if not claude:
            return False, "the claude command is not on PATH"
        # Never put a token on a process command line. Existing file-backed authentication still works.
        if token and read_file_token() != token:
            return False, ("the token is not in %s, and claude mcp add would take it only on its command line, where "
                           "any program can read it; nothing was changed" % token_file_path())
        if token is None:
            existing = subprocess.run([claude, "mcp", "get", SERVER_NAME], capture_output=True, text=True,
                                      encoding="utf-8", errors="replace", creationflags=HIDE.get("creationflags", 0))
            if existing.returncode == 0:
                return True, "existing registration kept unchanged to preserve authentication; update it through Claude Code"
        subprocess.run([claude, "mcp", "remove", "--scope", "user", SERVER_NAME], capture_output=True, text=True, encoding="utf-8", errors="replace", **HIDE)
        cmd = [claude, "mcp", "add", "--scope", "user", SERVER_NAME]
        if token == "":
            cmd += ["--env", "MIF_BLENDER_TOKEN="]
        r = subprocess.run(cmd + ["--", command] + args, capture_output=True, text=True, encoding="utf-8", errors="replace", **HIDE)
        if r.returncode:
            return False, "claude mcp add failed with exit code %d" % r.returncode
        got = subprocess.run([claude, "mcp", "get", SERVER_NAME], capture_output=True, text=True, encoding="utf-8", errors="replace", **HIDE)
        return (got.returncode == 0), ("registered, read back" if got.returncode == 0 else "registered, but not read back")
    path = client_config_path(client)
    # None means no replacement requested; an empty string explicitly disables authentication.
    if token is None:
        token = read_existing_token(client)
    if client == "codex":
        old = ""
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                old = fh.read()
        try:
            import tomllib
            existing = tomllib.loads(old).get("mcp_servers", {}).get(SERVER_NAME, {})
            env = existing.get("env", {})
            if not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values()):
                return False, "invalid Codex server environment; configuration left unchanged"
            if set(existing) - {"command", "args", "env"}:
                return False, "custom Codex server settings; configuration left unchanged"
            text = _codex_update(old, toml_block(command, args, token, env))
        except (ValueError, AttributeError):
            return False, "cannot safely update config.toml, so it was left alone"
        _backup(path)
        _write_atomic(path, text)
        with open(path, encoding="utf-8") as fh:
            return ("[mcp_servers.%s]" % SERVER_NAME in fh.read()), path
    try:
        data = _read_json_config(path)
    except ValueError as e:
        return False, str(e)
    key = _json_key(client)
    if not isinstance(data.get(key, {}), dict):
        return False, "%s: %s is not an object, so it was left alone" % (path, key)
    existing = data.setdefault(key, {}).get(SERVER_NAME, {})
    if not isinstance(existing, dict) or not isinstance(existing.get("env", {}), dict) or "url" in existing:
        return False, "incompatible client registration; configuration left unchanged"
    entry = json_entry(client, command, args, token)
    if "env" in existing:
        entry["env"] = {**existing["env"], **entry.get("env", {})}
    data[key][SERVER_NAME] = {**existing, **entry}
    _backup(path)
    _write_atomic(path, json.dumps(data, indent=2) + "\n")
    return SERVER_NAME in _read_json_config(path).get(key, {}), path


def disconnect_client(client):
    if client == "claude-code":
        claude = shutil.which("claude")
        if not claude:
            return False, "the claude command is not on PATH"
        r = subprocess.run([claude, "mcp", "remove", "--scope", "user", SERVER_NAME], capture_output=True, text=True, encoding="utf-8", errors="replace", **HIDE)
        return r.returncode == 0, "removed" if r.returncode == 0 else "no entry removed"
    path = client_config_path(client)
    if not os.path.exists(path):
        return True, "no config"
    if client == "codex":
        with open(path, encoding="utf-8") as fh:
            old = fh.read()
        try:
            text = _codex_update(old, "")
        except ValueError as exc:
            return False, str(exc)
        _backup(path)
        _write_atomic(path, text)
        return True, path
    try:
        data = _read_json_config(path)
    except ValueError as e:
        return False, str(e)
    if SERVER_NAME in (data.get(_json_key(client)) or {}):
        del data[_json_key(client)][SERVER_NAME]
        _backup(path)
        _write_atomic(path, json.dumps(data, indent=2) + "\n")
    return True, path


# ---------------------------------------------------------------------------------------------------- Blender


def steam_libraries():
    """macOS and Linux: Steam's own folder and every library its libraryfolders.vdf names (a second disk, an external
    drive), each the folder that holds steamapps. Folders that do not exist are left in; the caller checks for files."""
    if sys.platform == "darwin":
        bases = [os.path.join(_home(), "Library", "Application Support", "Steam")]
    else:
        # ~/.steam/steam is a link to ~/.local/share/Steam on most installs; find_blenders drops the duplicate. The
        # Flatpak Steam is not searched: its Blender keeps its preferences inside the sandbox, not where setup writes.
        bases = [os.path.join(_home(), ".local", "share", "Steam"), os.path.join(_home(), ".steam", "steam")]
    libraries = list(bases)
    for base in bases:
        try:
            with open(os.path.join(base, "steamapps", "libraryfolders.vdf"), encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        libraries += [p.replace("\\\\", "\\") for p in re.findall(r'"path"\s+"([^"]+)"', text)]
    return libraries


def mac_bundle_binary(path):
    """On macOS, a Blender.app bundle names the program inside it (Contents/MacOS/Blender); any other path is returned
    as it was given."""
    if sys.platform == "darwin" and path and path.rstrip("/").lower().endswith(".app") and os.path.isdir(path):
        return os.path.join(path.rstrip("/"), "Contents", "MacOS", "Blender")
    return path


SYSTEM_ROOT = "/"     # macOS and Linux system folders are joined to this, so a test can point it at a fake root


def _sys(*parts):
    return os.path.join(SYSTEM_ROOT, *parts)


FLATPAK_ID = "org.blender.Blender"
FLATPAK_EXE = "flatpak:" + FLATPAK_ID      # a Flatpak Blender has no executable file: `flatpak run org.blender.Blender`


def launch_command(exe):
    """The command that starts this Blender, as a list: the executable alone, or Flatpak's two words and the app id."""
    if exe == FLATPAK_EXE or (isinstance(exe, str) and exe.lower() in ("flatpak", FLATPAK_ID.lower())):
        return ["flatpak", "run", FLATPAK_ID]
    return [exe]


def _flatpak_installed():
    """A Flatpak Blender, system-wide or the user's: its app folder exists and the flatpak command is on PATH."""
    folders = [_sys("var", "lib", "flatpak", "app", FLATPAK_ID),
               os.path.join(_home(), ".local", "share", "flatpak", "app", FLATPAK_ID)]
    return bool(shutil.which("flatpak")) and any(os.path.isdir(f) for f in folders)


def _linux_candidates():
    """(how, path) for each place a Linux Blender is put: the distribution's package, Snap, Steam, and the folders the
    official tarball is unpacked into. PATH is added by find_blender_installs, last."""
    home = _home()
    out = [("package", _sys("usr", "bin", "blender")), ("package", _sys("usr", "local", "bin", "blender")),
           ("snap", _sys("snap", "bin", "blender"))]
    for lib in steam_libraries():
        out.append(("steam", os.path.join(lib, "steamapps", "common", "Blender", "blender")))
    for pattern in (_sys("opt", "blender*", "blender"), _sys("usr", "local", "blender*", "blender"),
                    os.path.join(home, "blender*", "blender"),
                    os.path.join(home, "Downloads", "blender-*", "blender"),
                    os.path.join(home, "Applications", "blender*", "blender"),
                    os.path.join(home, "Applications", "Blender*", "blender"),
                    os.path.join(home, ".local", "share", "blender*", "blender")):
        out += [("tarball", p) for p in sorted(glob.glob(pattern))]
    return out


def find_blender_installs():
    """Every Blender found: [{how, exe, command}], newest name first. how is windows, macos, package, snap, steam, tarball,
    flatpak or path (found only on PATH); command is the list that starts it. A Flatpak Blender's exe is FLATPAK_EXE."""
    found = []
    if os.name == "nt":
        roots = [os.environ.get(k, "") for k in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        for r in filter(None, roots):
            found += glob.glob(os.path.join(r, "Blender Foundation", "Blender*", "blender.exe"))
            found += glob.glob(os.path.join(r, "Programs", "Blender Foundation", "Blender*", "blender.exe"))
            found += glob.glob(os.path.join(r, "Steam", "steamapps", "common", "Blender", "blender.exe"))
    elif sys.platform == "darwin":
        found += glob.glob("/Applications/Blender*.app/Contents/MacOS/Blender")
        found += glob.glob(os.path.join(_home(), "Applications", "Blender*.app", "Contents", "MacOS", "Blender"))
        for lib in steam_libraries():
            found.append(os.path.join(lib, "steamapps", "common", "Blender", "Blender.app", "Contents", "MacOS", "Blender"))
    if os.name != "nt" and sys.platform != "darwin":
        rows = _linux_candidates()
    else:
        rows = [("windows" if os.name == "nt" else "macos", p) for p in found]
    on_path = shutil.which("blender")
    if on_path:
        rows.append(("path", on_path))
    seen, out = set(), []
    for how, p in rows:
        key = os.path.normcase(os.path.realpath(p))
        if key not in seen and os.path.isfile(p):
            seen.add(key)
            out.append({"how": how, "exe": p, "command": [p]})
    out.sort(key=lambda r: r["exe"], reverse=True)
    if os.name != "nt" and sys.platform != "darwin" and _flatpak_installed():
        out.append({"how": "flatpak", "exe": FLATPAK_EXE, "command": launch_command(FLATPAK_EXE)})
    return out


def find_blenders():
    """Every Blender found, newest name first: an executable's path, or FLATPAK_EXE for a Flatpak Blender."""
    return [r["exe"] for r in find_blender_installs()]


def blender_version(exe):
    try:
        r = subprocess.run(launch_command(exe) + ["--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, **HIDE)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"Blender (\d+\.\d+(?:\.\d+)?)", r.stdout or "")
    return m.group(1) if m else None


def running_blenders():
    """PIDs of Blender processes. One that exits later saves its preferences over what this setup enabled."""
    try:
        if os.name == "nt":
            r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq blender.exe", "/NH", "/FO", "CSV"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, **HIDE)
            if r.returncode:
                return None
            return [int(m) for m in re.findall(r'^"blender\.exe","(\d+)"', r.stdout, re.M | re.I)]
        if sys.platform != "darwin" and os.path.isdir("/proc"):
            return proc_blenders("/proc", os.getuid())
        r = subprocess.run(["pgrep", "-ix", "blender"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        if r.returncode == 1 and not r.stdout.strip():
            return []
        if r.returncode or not r.stdout.strip():
            return None
        return [int(x) for x in r.stdout.split()]
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def proc_blenders(proc_root, uid=None):
    """Linux: PIDs whose process name (comm) or executable is Blender's - blender, blender-bin (a wrapper's real program),
    or a Flatpak Blender, whose processes the host sees under their own names. pgrep -ix blender missed the last two.
    With `uid`, that user's only: somebody else's Blender on a shared computer saves its own preferences, not these."""
    pids = []
    for entry in os.listdir(proc_root):
        if not entry.isdigit():
            continue
        names = []
        try:
            if uid is not None and os.stat(os.path.join(proc_root, entry)).st_uid != uid:
                continue
            with open(os.path.join(proc_root, entry, "comm"), encoding="utf-8", errors="replace") as fh:
                names.append(fh.read().strip())
        except OSError:
            continue
        try:
            names.append(os.path.basename(os.readlink(os.path.join(proc_root, entry, "exe"))))
        except OSError:
            pass
        if any(n.lower() in ("blender", "blender-bin") for n in names):
            pids.append(int(entry))
    return sorted(pids)


def addon_source_hash(d=ADDON_DIR):
    """The add-on's own fold: sha256 over each .py's name and bytes, 16 hex characters."""
    return _install_check().source_hash(d)


def _install_check():
    """The add-on's own install_check module (plain Python, no bpy), loaded by path from the add-on this package carries."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("mifblender_install_check", os.path.join(ADDON_DIR, "install_check.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def addon_manifest():
    """Describe exactly the files the ZIP writer includes, never the tracked, potentially stale manifest."""
    ic = _install_check()
    files = [f for f in ic.package_files(ADDON_DIR)
             if f != ic.MANIFEST_NAME and not f.lower().endswith(ic.ZIP_SKIP_EXTS)]
    return ic.manifest_for(ADDON_DIR, files)


def addon_manifest_hash():
    return hashlib.sha256(json.dumps(addon_manifest(), sort_keys=True).encode("utf-8")).hexdigest()


def installation_problem(result, source_hash, manifest_hash):
    """A self-consistent manifest is insufficient: it must also identify this package's exact file set."""
    if result.get("error"):
        return result["error"]
    if not result.get("enabled"):
        return "the add-on is not enabled"
    integrity = result.get("integrity") or {}
    if not integrity.get("manifestPresent") or not integrity.get("ok"):
        return integrity.get("note") or "installation integrity could not be verified (missing or invalid manifest)"
    if result.get("sourceHash") != source_hash or result.get("manifestHash") != manifest_hash:
        return "the installed files/manifest do not match this package; close Blender and reinstall"
    return None


def build_addon_zip(path):
    """Build a deterministic ZIP and a fresh manifest from the same packaged file set."""
    ic = _install_check()
    manifest = addon_manifest()
    ic.write_zip(ADDON_DIR, path, list(manifest["files"]), top=ADDON_MODULE, manifest=manifest)
    return path


BLENDER_SCRIPT = r'''
import importlib.util, json, os, shutil, stat, sys
import addon_utils, bpy
action, mod = os.environ["MIFBLENDER_ACTION"], os.environ["MIFBLENDER_MODULE"]
out = {"blender": bpy.app.version_string, "action": action}
transaction = None


def _redirect_refusal():
    """A BLENDER_USER_CONFIG or BLENDER_USER_SCRIPTS that Blender did not take (a folder that does not exist is ignored
    without a word) leaves it on the user's own preferences, where a save writes over them. Refuse before anything."""
    for kind in ("CONFIG", "SCRIPTS"):
        want = os.environ.get("BLENDER_USER_" + kind)
        if not want:
            continue
        have = bpy.utils.user_resource(kind)
        out["user" + kind.title()] = have
        if os.path.normcase(os.path.abspath(want)) != os.path.normcase(os.path.abspath(have or "")):
            return ("BLENDER_USER_%s is %s, but this Blender uses %s, so nothing was changed. Create that folder, or unset "
                    "the variable to use Blender's own." % (kind, want, have))
    return None


def _linked(path):
    if not os.path.lexists(path):
        return False
    attrs = getattr(os.lstat(path), "st_file_attributes", 0)
    return os.path.islink(path) or bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _forget_modules():
    for name in list(sys.modules):
        if name == mod or name.startswith(mod + "."):
            del sys.modules[name]


def _restore_settings(saved):
    settings = bpy.context.preferences.addons[mod].preferences
    for key, value in saved.items():
        if key in settings.bl_rna.properties:
            setattr(settings, key, value)
    return settings


def _install_candidate(target):
    saved = {}
    previous = bpy.context.preferences.addons.get(mod)
    was_enabled = previous is not None
    if previous and previous.preferences is not None:
        settings = previous.preferences
        for prop in settings.bl_rna.properties:
            key = prop.identifier
            if prop.is_readonly or prop.type in {"POINTER", "COLLECTION"} or not settings.is_property_set(key):
                continue
            value = getattr(settings, key)
            saved[key] = tuple(value) if getattr(prop, "is_array", False) else value
    transaction.begin()
    try:
        addon_utils.disable(mod, default_set=True)
        transaction.detach()
        _forget_modules()
        if "FINISHED" not in bpy.ops.preferences.addon_install(overwrite=True, filepath=os.environ["MIFBLENDER_ZIP"]):
            raise RuntimeError("Blender cancelled add-on installation")
        _forget_modules()
        addon_utils.modules_refresh()
        addon_utils.enable(mod, default_set=True, persistent=True)
        settings = _restore_settings(saved)
        token = os.environ.get("MIFBLENDER_TOKEN")
        if token is not None:
            settings.token = token
            settings.token_mode = "CUSTOM" if token else "NONE"
        installed = sys.modules[mod]
        from MifBlender import install_check
        integrity = install_check.check(os.path.dirname(installed.__file__))
        if not integrity.get("manifestPresent") or not integrity.get("ok"):
            raise RuntimeError(integrity.get("note") or "installed package integrity is unknown")
        if (not os.path.samefile(os.path.dirname(installed.__file__), target)
                or installed.source_hash() != os.environ["MIFBLENDER_SOURCE_HASH"]
                or integrity.get("manifestHash") != os.environ["MIFBLENDER_MANIFEST_HASH"]):
            raise RuntimeError("installed package differs from the candidate; restoring the previous installation")
        if "FINISHED" not in bpy.ops.wm.save_userpref():
            raise RuntimeError("Blender cancelled saving preferences")

    except Exception:
        if transaction.committed:
            raise
        try:
            addon_utils.disable(mod, default_set=True)
        finally:
            _forget_modules()
            transaction.rollback()
            out["previousInstallationRestored"] = True
        addon_utils.modules_refresh()
        if was_enabled:
            addon_utils.enable(mod, default_set=True, persistent=True)
            _restore_settings(saved)
        raise


try:
    refusal = _redirect_refusal()
    if refusal:
        out["refused"] = True
        raise RuntimeError(refusal)
    if action in {"install", "recover"}:
        addons = bpy.utils.user_resource("SCRIPTS", path="addons", create=True)
        target = os.path.join(addons, mod)
        preferences = os.path.join(bpy.utils.user_resource("CONFIG", create=True), "userpref.blend")
        spec = importlib.util.spec_from_file_location("mif_install_transaction", os.environ["MIFBLENDER_TRANSACTION_MODULE"])
        if spec is None or spec.loader is None:
            raise RuntimeError("the installation recovery module is unavailable")
        recovery = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(recovery)
        transaction = recovery.InstallationTransaction(target, preferences)
        out["transactionFile"] = str(transaction.journal_path)
        if action == "recover" or transaction.recovered:
            out["recoveredPending"] = transaction.recovered
        else:
            _install_candidate(target)
    elif action == "remove":
        # Not preferences.addon_remove: it ends in context.area.tag_redraw(), and a background Blender has no area, so it
        # raises before the preferences are saved. A folder that is a link is someone's development setup, so it is left
        # alone: deleting through it would delete what it points at.
        addon_utils.disable(mod, default_set=True)
        path = os.path.join(bpy.utils.user_resource("SCRIPTS", path="addons"), mod)
        if os.path.lexists(path):
            if _linked(path):
                raise RuntimeError("%s is a link, so it was left alone" % path)
            shutil.rmtree(path)
        addon_utils.modules_refresh()
        bpy.ops.wm.save_userpref()
    out["addonsDir"] = bpy.utils.user_resource("SCRIPTS", path="addons")   # the folder Blender itself names, any layout
    enabled = mod in bpy.context.preferences.addons
    out["enabled"] = enabled
    if enabled and not out.get("recoveredPending"):
        m = sys.modules.get(mod)
        out["version"] = ".".join(map(str, m.bl_info["version"]))
        out["sourceHash"] = m.source_hash()[:16] if m.source_hash() else None
        out["tokenSet"] = bpy.context.preferences.addons[mod].preferences.token not in ("", "dev")
        out["tokenMode"] = m.effective_token_mode(bpy.context.preferences.addons[mod].preferences)
        from MifBlender import install_check
        folder = os.path.dirname(m.__file__)
        out["integrity"] = install_check.check(folder)
        out["manifestHash"] = out["integrity"].get("manifestHash")
    if action == "install" and not out.get("recoveredPending"):
        if not enabled or not out["integrity"].get("ok") or out["manifestHash"] != os.environ["MIFBLENDER_MANIFEST_HASH"]:
            raise RuntimeError("installed add-on failed its final verification")
        out["cleanupPending"] = not transaction.commit()
except Exception as e:
    out["error"] = "%s: %s" % (type(e).__name__, e)
finally:
    if transaction is not None:
        try:
            transaction.close()
        except OSError as exc:
            out["closeWarning"] = str(exc)
print("%s%s" % (os.environ["MIFBLENDER_MARK"], json.dumps(out)))
'''


def _work_parent(exe):
    """Where run_in_blender makes its folder. A Flatpak Blender has its own /tmp, so its folder is under ~/.cache and is
    granted to that one run (flatpak run --filesystem); any other Blender uses the system's temporary folder."""
    if launch_command(exe)[0] != "flatpak":
        return None
    parent = os.path.join(_home(), ".cache", "mifblender-setup")
    os.makedirs(parent, exist_ok=True)
    return parent


def blender_command(exe, granted=None, token_file=None):
    """Give a Flatpak run access to its script folder and, when serving, the host's token folder."""
    cmd = launch_command(exe)
    if cmd[0] == "flatpak":
        grants = ["--filesystem=%s" % granted] if granted else []
        if token_file:
            folder = os.path.dirname(token_file)
            if folder != granted:
                grants.append("--filesystem=%s:create" % folder)
        cmd = cmd[:2] + grants + cmd[2:]
    return cmd


def flatpak_token_grant(dry_run=False):
    """A Flatpak Blender sees only what it was granted, so the token file the add-on and the server share
    (~/.mifbridge/blender_token, or MIF_BLENDER_TOKEN_FILE) is granted to it for good with `flatpak override --user`.
    Returns (ok, what was done or would be done)."""
    folder = os.path.dirname(token_file_path())
    cmd = ["flatpak", "override", "--user", "--filesystem=%s:create" % folder, FLATPAK_ID]
    if dry_run:
        return True, "would run: " + " ".join(cmd)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        return False, "%s: %s" % (" ".join(cmd), e)
    return r.returncode == 0, " ".join(cmd) + ("" if r.returncode == 0 else " failed: " + (r.stderr or "").strip()[-200:])


def run_in_blender(exe, action, addon_zip=None, token=None):
    """Use saved preferences for install/remove/check. Recovery alone uses factory startup,
    never saves preferences, and restores interrupted files before an add-on can autoload."""
    journal, recovered = None, False
    if action == "install":
        if not addon_zip:
            return {"error": "installation needs an add-on ZIP"}
        recovery = run_in_blender(exe, "recover")
        if recovery.get("error"):
            return recovery
        journal = recovery.get("transactionFile")
        if not isinstance(journal, str):
            return {"error": "Blender did not identify its installation recovery journal"}
        recovered = bool(recovery.get("recoveredPending"))
    with tempfile.TemporaryDirectory(prefix="mifblender_setup_", dir=_work_parent(exe)) as tmp:
        script = os.path.join(tmp, "mifblender_setup_script.py")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(BLENDER_SCRIPT)
        env = dict(os.environ, MIFBLENDER_ACTION=action, MIFBLENDER_MODULE=ADDON_MODULE, MIFBLENDER_MARK=RESULT_MARK)
        env.pop("MIFBLENDER_TOKEN", None)
        if action in {"install", "recover"}:
            module_path = os.path.join(tmp, "install_transaction.py")
            shutil.copyfile(install_transaction.__file__, module_path)
            env["MIFBLENDER_TRANSACTION_MODULE"] = module_path
        if addon_zip:
            if _work_parent(exe):              # the sandbox cannot read the zip where it was built: a copy beside the script
                shutil.copyfile(addon_zip, os.path.join(tmp, os.path.basename(addon_zip)))
                addon_zip = os.path.join(tmp, os.path.basename(addon_zip))
            env["MIFBLENDER_ZIP"] = addon_zip
        if action == "install":
            env["MIFBLENDER_SOURCE_HASH"] = addon_source_hash()
            env["MIFBLENDER_MANIFEST_HASH"] = addon_manifest_hash()
        if token is not None:
            env["MIFBLENDER_TOKEN"] = token
        command = blender_command(exe, tmp) + ["--background"]
        if action == "recover":
            command.append("--factory-startup")
        command += ["--python-exit-code", "1", "--python", script]
        result: dict[str, object]
        for _attempt in range(2 if action == "install" else 1):
            try:
                r = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   timeout=300, env=env, cwd=tmp, **HIDE)
            except (OSError, subprocess.SubprocessError) as e:
                result = {"error": "could not run Blender: %s" % e}
            else:
                result = {"error": "Blender gave no result (exit code %s)" % r.returncode}
                for line in (r.stdout or "").splitlines():
                    if line.startswith(RESULT_MARK):
                        try:
                            parsed = json.loads(line[len(RESULT_MARK):])
                            if isinstance(parsed, dict):
                                result = parsed
                        except ValueError:
                            result = {"error": "Blender returned invalid setup metadata"}
                        break
                if r.returncode and not result.get("error"):
                    result["error"] = "Blender exited with code %s" % r.returncode
            if action == "install":
                if result.get("recoveredPending") and not result.get("error"):
                    recovered = True
                    continue  # cold-start again with the restored preference file
                if result.get("error"):
                    return _recover_failed_install(exe, result, journal)
                result["recoveredInterruptedInstall"] = recovered
            return result
    return {"error": "installation recovered concurrent interrupted work; no candidate was applied"}


def _recover_failed_install(exe, result, journal):
    if result.get("previousInstallationRestored"):
        return result
    try:
        recovery = run_in_blender(exe, "recover")
        if not recovery.get("error"):
            result["interruptedTransactionRecovered"] = bool(recovery.get("recoveredPending"))
            return result
        if journal:
            result["interruptedTransactionRecovered"] = install_transaction.recover_transaction(journal)
        else:
            result["recoveryError"] = recovery["error"]
    except Exception as error:
        result["recoveryError"] = "recovery needs attention at %s: %s" % (journal, error)
    return result


# ---------------------------------------------------------------------------------------------------- serve-headless
# A HEADLESS MIFBLENDER IN ONE COMMAND (1.5.6, found from a Linux tester's report): a server or CI machine has no GUI, and
# setup refuses while a GUI Blender is open, so the one way to serve was a six-line `blender -b --python-expr ...` typed by
# hand. serve-headless starts the add-on in `blender -b` on a port with the selected authentication (none by default),
# prints one ready line once the add-on is listening, stays in the foreground and exits with Blender's code.
# Ctrl-C ends that Blender by its own process, so none is left behind.

HEADLESS_READY = "[MifBlender] listening on "
HEADLESS_BIND_FAIL = "[MifBlender] FAILED to bind "
HEADLESS_EXPR = (
    "import os, sys, addon_utils\n"
    "sys.stdout.reconfigure(line_buffering=True)\n"          # the add-on's ready line must not wait in a pipe's buffer
    "mod = 'MifBlender'\n"
    "addon_utils.enable(mod, default_set=False)\n"          # this run only: nothing is saved to the preferences
    "m = sys.modules.get(mod)\n"
    "if m is None:\n"
    "    print('MIFBLENDER_HEADLESS_ERROR the MifBlender add-on is not installed in this Blender: run mifblender-mcp setup, '\n"
    "          'or pass --scripts-dir to use a private copy', flush=True)\n"
    "    sys.exit(3)\n"
    "tok = os.environ.get('MIF_BLENDER_TOKEN')\n"
    "if os.environ.get('MIFBLENDER_USE_TOKEN_FILE') == '1':\n"
    "    tok, err = m.token_store.read_or_create()\n"
    "    if err or not tok:\n"
    "        print('MIFBLENDER_HEADLESS_ERROR ' + (err or 'empty token file'), flush=True)\n"
    "        sys.exit(4)\n"
    "    print('MIFBLENDER_HEADLESS_TOKENFILE ' + m.token_store.token_path(), flush=True)\n"
    "host = os.environ.get('MIFBLENDER_HOST')\n"
    "ok = m.start_server(port=int(os.environ['MIFBLENDER_PORT']), token=tok, verbose=True, **({'host': host} if host else {}))\n"
    "sys.exit(0 if ok else 5)\n"
)


def install_private_addon(scripts_dir):
    """Copy this package's add-on to <scripts_dir>/addons/MifBlender, replacing an older copy there. Returns the folder."""
    dest = os.path.join(scripts_dir, "addons", ADDON_MODULE)
    if os.path.isdir(dest) and not os.path.islink(dest):
        shutil.rmtree(dest)
    shutil.copytree(ADDON_DIR, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
    ic = _install_check()
    with open(os.path.join(dest, ic.MANIFEST_NAME), "w", encoding="utf-8") as fh:
        json.dump(addon_manifest(), fh, indent=1, sort_keys=True)
        fh.write("\n")
    return dest


def parse_headless_args(argv):
    ap = argparse.ArgumentParser(prog="mifblender-mcp serve-headless",
                                 description="Start the MifBlender add-on in a background Blender (blender -b) and keep it "
                                             "serving in the foreground until Ctrl-C.")
    ap.add_argument("--blender", metavar="PATH|VERSION|flatpak", help="the Blender to run; else the one found")
    ap.add_argument("--port", type=int, default=8792, help="the port the add-on listens on (default 8792)")
    ap.add_argument("--host", help="IP address to bind (default 127.0.0.1; use a LAN IP or 0.0.0.0 to expose it)")
    ap.add_argument("--scripts-dir", help="a private scripts folder: the add-on is installed into it and Blender uses it "
                                          "(BLENDER_USER_SCRIPTS) instead of your own")
    ap.add_argument("--token-file", help="require authentication with this token file (created if absent); set MIF_BLENDER_TOKEN_FILE on the client")
    ap.add_argument("--ready-timeout", type=float, default=180.0, help="seconds to wait for the add-on to listen")
    return ap.parse_args(argv)


class _Stopped(Exception):
    """A signal that asks this process to end; args[0] is its number."""


def _stop_signals():
    """Turn SIGTERM and SIGHUP into _Stopped and return what puts them back. FOUND 2026-12-25: only Ctrl-C ended the
    Blender, so `kill`, `docker stop` and a closed SSH session left it running and holding the port."""
    def stop(num, _frame):
        raise _Stopped(num)
    old = {}
    for name in ("SIGTERM", "SIGHUP"):
        num = getattr(signal, name, None)
        # one the caller had us ignore (nohup) stays ignored; only the main thread may set a handler
        if num is None or threading.current_thread() is not threading.main_thread() or signal.getsignal(num) == signal.SIG_IGN:
            continue
        old[num] = signal.signal(num, stop)

    def restore():
        for num, handler in old.items():
            signal.signal(num, handler if handler is not None else signal.SIG_DFL)
    return restore


def serve_headless(argv=None):
    a = parse_headless_args(argv or [])
    if not 1024 <= a.port <= 65535:
        print("mifblender serve-headless: --port must be from 1024 to 65535", file=sys.stderr)
        return 2
    found = [r["exe"] for r in find_blender_installs()]
    if a.blender:
        chosen, _q = _choose_blenders(found, [a.blender], True)
    elif len(found) == 1:
        chosen = found
    else:
        print("mifblender serve-headless: %s. Pass --blender <path, version or flatpak>." % (
            "no Blender was found" if not found else "several Blenders were found (%s)" % ", ".join(found)), file=sys.stderr)
        return 2
    exe = chosen[0]
    env = dict(os.environ, MIFBLENDER_PORT=str(a.port))
    if a.host:
        env["MIFBLENDER_HOST"] = a.host
    if a.token_file is not None and not a.token_file.strip():
        print("mifblender serve-headless: --token-file needs a path", file=sys.stderr)
        return 2
    env["MIFBLENDER_USE_TOKEN_FILE"] = "1" if a.token_file is not None else "0"
    token_path = os.path.abspath(os.path.expanduser(a.token_file)) if a.token_file else token_file_path()
    env["MIF_BLENDER_TOKEN_FILE"] = token_path
    scripts = None
    if a.scripts_dir:
        if not os.path.isfile(os.path.join(ADDON_DIR, "__init__.py")):
            print("mifblender serve-headless: this package has no add-on at %s to install" % ADDON_DIR, file=sys.stderr)
            return 1
        scripts = os.path.abspath(os.path.expanduser(a.scripts_dir))
        install_private_addon(scripts)
        env["BLENDER_USER_SCRIPTS"] = scripts
    cmd = blender_command(exe, scripts, token_path)
    cmd += ["--background", "--python-exit-code", "1", "--python-expr", HEADLESS_EXPR]
    restore = _stop_signals()
    try:
        return _serve_blender(cmd, env, a.port)
    except _Stopped as e:
        return 128 + e.args[0]
    finally:
        restore()


def _end_with_this_process(proc):
    """Windows: put proc in a job that ends with this process, and return the job's handle to keep (None elsewhere, or when
    Windows refuses). FOUND 2026-12-26: Windows ends a process without telling it, so a stopped serve-headless left its
    Blender running and holding the port; SIGTERM does not exist there to catch."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    job = k32.CreateJobObjectW(None, None)
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, whose LimitFlags follow two 8-byte times: KILL_ON_JOB_CLOSE is 0x2000
    limits = (ctypes.c_uint32 * ((144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112) // 4))()
    limits[4] = 0x2000
    if job and k32.SetInformationJobObject(job, 9, limits, ctypes.sizeof(limits)) \
            and k32.AssignProcessToJobObject(job, int(proc._handle)):
        return job
    if job:
        k32.CloseHandle(job)
    return None


def _output_lines(proc):
    """proc's output, line by line, read on a thread. FOUND 2026-12-26 on Windows: a main thread blocked reading a silent
    Blender's pipe never sees Ctrl-C, so the command hung until Blender printed again. Waiting in short steps does."""
    lines = queue.Queue()

    def pump():
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)
    threading.Thread(target=pump, daemon=True).start()
    while True:
        try:
            line = lines.get(timeout=0.5)
        except queue.Empty:
            continue
        if line is None:
            return
        yield line


def _serve_blender(cmd, env, port):
    """Run that Blender in the foreground until it ends or this process is told to stop; its exit code."""
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", env=env, **HIDE)
    except OSError as e:
        print("mifblender serve-headless: could not start %s: %s" % (" ".join(cmd[:3]), e), file=sys.stderr)
        return 1
    token_file, ready = None, False
    job = _end_with_this_process(proc)          # held to the end: Windows closes it with this process, however that ends
    try:
        for line in _output_lines(proc):
            # Blender's own output goes to stderr; stdout carries the one ready line, so a script can read it
            sys.stderr.write(line)
            if line.startswith("MIFBLENDER_HEADLESS_TOKENFILE "):
                token_file = line.split(" ", 1)[1].strip()
            elif line.startswith("MIFBLENDER_HEADLESS_ERROR "):
                print("mifblender serve-headless: %s" % line.split(" ", 1)[1].strip(), file=sys.stderr)
            elif not ready and line.startswith(HEADLESS_READY):
                ready = True
                where = line[len(HEADLESS_READY):].split(" ", 1)[0]
                print("MifBlender serving on %s (Blender pid %d)%s. Ctrl-C stops it." % (
                    where, proc.pid, "; token file %s" % token_file if token_file else ""), flush=True)
            elif line.startswith(HEADLESS_BIND_FAIL):
                print("mifblender serve-headless: port %d is taken - pass another --port" % port, file=sys.stderr)
        return proc.wait()
    except KeyboardInterrupt:
        return 130
    finally:
        # THE BLENDER THIS STARTED, BY ITS OWN PROCESS, and only that one: never by name
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=15)
        if job:
            import ctypes
            ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(job))


# ---------------------------------------------------------------------------------------------------- the command


def _ask(question, yes):
    if yes:
        return True
    try:
        return input("%s [y/N] " % question).strip().lower() in ("y", "yes")
    except EOFError:
        return False


def _choose_blenders(found, wanted, yes):
    """Never assumes which Blender is meant. Returns (exes, questions)."""
    chosen = []
    for w in wanted or []:
        w = mac_bundle_binary(w)
        if launch_command(w)[0] == "flatpak":          # --blender flatpak (or org.blender.Blender)
            chosen.append(FLATPAK_EXE)
            continue
        if os.path.isfile(w):
            chosen.append(w)
            continue
        want = w.lstrip("v").split(".")
        hits = [e for e in found if (v := blender_version(e)) and v.split(".")[:len(want)] == want]
        if not hits:
            raise SystemExit("mifblender setup: no Blender found for %r. Pass the path to its executable." % w)
        chosen += hits
    if chosen:
        return list(dict.fromkeys(chosen)), []
    if len(found) == 1 and yes:
        return found, []
    question = {"id": "blender", "ask": "Which Blender should get the add-on?", "candidates": found}
    if yes or not sys.stdin.isatty():
        return [], [question]
    if not found:
        print("No Blender was found. Run setup again with --blender <path to its executable>.")
        return [], []
    versions = [blender_version(e) for e in found]
    print("Blender installs found:")
    for i, (e, v) in enumerate(zip(found, versions), 1):
        print("  %d. %s (%s)" % (i, e, v or "version unknown"))
    for _ in range(3):
        try:
            reply = input("Install into which? List numbers or versions (1,2 or 5.2), 'all', or Enter for none: ")
        except EOFError:
            return [], []
        picks, problem = _parse_blender_reply(reply, found, versions)
        if problem is None:
            return picks, []
        print(problem)
    raise SystemExit("mifblender setup: no Blender chosen. Run setup again, or pass --blender <path or version>.")


def _parse_blender_reply(reply, found, versions):
    """Read the picker's answer as list numbers and/or version strings. Returns (exes, problem).

    A version is matched on whole parts, so '5.2' picks 5.2.2 but never 5.20. Duplicates collapse. Anything that
    names no listed Blender is a problem, never silently dropped: '5.2.2' was once read as the numbers 5, 2 and 2,
    which installed into the second Blender twice."""
    reply = (reply or "").strip().lower()
    if not reply:
        return [], None
    if reply == "all":
        return list(found), None
    picks = []
    for tok in [t for t in re.split(r"[,\s]+", reply) if t]:
        if tok.isdigit() and 1 <= int(tok) <= len(found):
            hits = [found[int(tok) - 1]]
        else:
            want = tok.lstrip("v").split(".")
            hits = [e for e, v in zip(found, versions)
                    if v and re.fullmatch(r"\d+(\.\d+)*", ".".join(want)) and v.split(".")[:len(want)] == want]
        if not hits:
            return [], ("%r is not one of the listed numbers (1-%d) or a version shown above." % (tok, len(found)))
        picks += [h for h in hits if h not in picks]
    return picks, None


def parse_args(argv):
    ap = argparse.ArgumentParser(prog="mifblender-mcp setup", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clients", help="comma-separated: %s. Default: the ones found on this computer" % ",".join(ALL_CLIENTS))
    ap.add_argument("--blender", action="append", metavar="PATH|VERSION", help="a Blender to install into; repeat for several")
    ap.add_argument("--dry-run", action="store_true", help="show what would happen and change nothing")
    ap.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    ap.add_argument("--no-addon", action="store_true", help="only connect the AI apps")
    ap.add_argument("--no-clients", action="store_true", help="only install the add-on")
    ap.add_argument("--check", action="store_true", help="report what is set up, and change nothing")
    ap.add_argument("--upgrade", action="store_true", help="bring the add-on and every client entry to this version")
    ap.add_argument("--uninstall", action="store_true", help="remove the client entries and the add-on")
    ap.add_argument("--work-folder", action="append", metavar="FOLDER",
                    help="the folder the assistant saves files in, besides the open .blend's folder; made if missing. "
                         "Default: asked once, or MifBlender in your Documents with --yes. Repeat to allow more")
    ap.add_argument("--json", action="store_true", help="print the plan and any questions as JSON, and change nothing")
    return ap.parse_args(argv)


def main(argv=None):
    a = parse_args(argv or [])
    if a.clients:
        clients = [c.strip() for c in a.clients.split(",") if c.strip()]
        unknown = sorted(set(clients) - set(ALL_CLIENTS))
        if unknown:
            print("mifblender setup: unknown client(s): %s. Known: %s" % (", ".join(unknown), ", ".join(ALL_CLIENTS)))
            return 2
    else:
        clients = [c for c in ALL_CLIENTS if client_present(c)]
    if a.no_clients:
        clients = []
    found = [] if a.no_addon else find_blender_installs()
    non_interactive_plan = a.json or a.dry_run or a.check
    blenders, questions = ([], []) if a.no_addon else _choose_blenders(
        [r["exe"] for r in found], a.blender, a.yes or non_interactive_plan)
    pids = [] if a.no_addon else running_blenders()

    if a.json or a.dry_run:
        wr = _write_roots()
        chosen = wr.work_folder()
        work_plan = {"folder": os.path.abspath(os.path.expanduser(a.work_folder[0])) if a.work_folder
                     else chosen or wr.suggested_work_folder(), "setBefore": bool(chosen), "change": "--work-folder <folder>"}
        plan = {"version": __version__, "clients": clients, "blenders": blenders, "runningBlenders": pids,
                "uninstall": a.uninstall, "questions": questions, "changed": False,
                "workFolder": work_plan, "workFolders": a.work_folder or [], "writeFolders": wr.describe(scratch=[tempfile.gettempdir()]),
                "clientConfigs": {c: ("claude mcp add (Claude Code's own command)" if c == "claude-code"
                                      else client_config_path(c)) for c in clients}}
        if a.dry_run:
            # WHAT IT WOULD TOUCH, read and not written: each chosen Blender's launch command and the add-on folder that
            # Blender itself names (a read-only run of the check script, which saves nothing), and each client's file
            hows = dict((r["exe"], r["how"]) for r in found)
            plan["blenderInstalls"] = []
            for exe in blenders:
                r = run_in_blender(exe, "check")
                plan["blenderInstalls"].append({"exe": exe, "how": hows.get(exe, "given"), "command": launch_command(exe),
                                                "blender": r.get("blender"), "addonsDir": r.get("addonsDir"),
                                                "error": r.get("error")})
            if FLATPAK_EXE in blenders and not a.uninstall:
                plan["flatpakTokenGrant"] = flatpak_token_grant(dry_run=True)[1]
        if a.json:
            print(json.dumps(plan, indent=2))
            return 0
        print("Would %s (nothing was changed):" % ("remove" if a.uninstall else "set up"))
        for row in plan.get("blenderInstalls") or []:
            print("  Blender %s (%s): started as `%s`, add-on folder %s%s" % (
                row["blender"] or "?", row["how"], " ".join(row["command"]), row["addonsDir"] or "(not read)",
                " - ERROR " + row["error"] if row.get("error") else ""))
        if not blenders:
            print("  Blender: none chosen%s" % (" (found: %s)" % ", ".join(r["exe"] for r in found) if found else ""))
        if plan.get("flatpakTokenGrant"):
            print("  Flatpak: the token folder is granted to it - %s" % plan["flatpakTokenGrant"])
        for c, where in plan["clientConfigs"].items():
            print("  %-15s %s" % (c, where))
        if not clients:
            print("  AI apps: none")
        if not a.uninstall:
            for f in a.work_folder or [work_plan["folder"]]:
                print("  Work folder: %s" % f)
        return 0

    if a.check:
        rc = 0
        if not a.no_addon and not blenders and not found:
            print("No Blender installation was found to verify.")
            return 1
        want, manifest_hash = addon_source_hash(), addon_manifest_hash()
        print("Work folder: %s" % (_write_roots().work_folder() or "none chosen (--work-folder <folder> sets one)"))
        print("Files may be saved in: the open .blend's folder, %s (add one with --work-folder)" % ", ".join(
            f["path"] for f in _write_roots().describe(scratch=[tempfile.gettempdir()])["folders"]))
        for c in clients:
            if c == "claude-code":
                cli = shutil.which("claude")
                present = cli and subprocess.run([cli, "mcp", "get", SERVER_NAME], capture_output=True, **HIDE).returncode == 0
                print("%-15s %s" % (c, "entry found" if present else "registration not verified"))
                if not present:
                    rc = 1
                continue
            path = client_config_path(c)
            try:
                if c == "codex":
                    import tomllib
                    with open(path, "rb") as fh:
                        entries = tomllib.load(fh).get("mcp_servers")
                else:
                    entries = _read_json_config(path).get(_json_key(c))
                entry = entries.get(SERVER_NAME) if isinstance(entries, dict) else None
                present = isinstance(entry, dict) and bool(entry.get("command"))
            except (ValueError, OSError, AttributeError):
                present = False
            print("%-15s %s" % (c, "entry found" if present else "missing or invalid entry"))
            if not present:
                rc = 1
        for exe in blenders or [r["exe"] for r in found]:
            r = run_in_blender(exe, "check")
            problem = installation_problem(r, want, manifest_hash)
            print("%s: enabled %s, version %s, integrity verified against this package: %s%s" % (
                r.get("blender", exe), r.get("enabled"), r.get("version"), not problem,
                " ERROR " + problem if problem else ""))
            rc = rc or (1 if problem else 0)
        return rc

    if questions:
        print("Which Blender? Pass --blender <path>. Found: %s" % (", ".join(r["exe"] for r in found) or "none"))
        return 2
    if pids is None and blenders:
        print("Could not tell whether Blender is running, so the add-on was not installed. Close Blender, and use --no-addon "
              "to skip this step.")
        return 1
    if pids and blenders:
        print("Blender is running (process %s). Close it and run setup again: one that exits later saves its preferences over "
              "this install. Nothing was changed." % ", ".join(map(str, pids)))
        return 1

    verb = "Remove from" if a.uninstall else "Set up"
    print("%s:\n  AI apps: %s\n  Blender: %s" % (verb, ", ".join(clients) or "none", ", ".join(blenders) or "none"))
    if not a.uninstall:
        print("Note: run_python is on by default and lets the assistant run any Python inside Blender. Turn it off in the "
              "add-on's preferences (Allow run_python) to limit it to the typed tools.")
    if not _ask("Continue?", a.yes):
        print("Nothing was changed.")
        return 1

    rc = 0
    if a.work_folder and not a.uninstall:
        rc = add_work_folders(a.work_folder)
        if rc:
            return rc
    elif not a.uninstall:
        choose_work_folder(a.yes)
    if a.uninstall:
        for c in clients:
            ok, msg = disconnect_client(c)
            print("%-15s %s %s" % (c, "removed" if ok else "FAILED", msg))
            rc = rc or (0 if ok else 1)
        for exe in blenders:
            r = run_in_blender(exe, "remove")
            ok = not r.get("error") and not r.get("enabled")
            print("%s: %s" % (r.get("blender", exe), "add-on removed" if ok else "FAILED %s" % r.get("error")))
            rc = rc or (0 if ok else 1)
        return rc

    # A fresh install is tokenless; upgrades keep their preferences and each client's own token.
    # Only an explicitly supplied environment setting replaces authentication (empty opts out).
    token = os.environ.get("MIF_BLENDER_TOKEN")
    if FLATPAK_EXE in blenders:
        # THE TOKEN FILE, REACHABLE FROM BOTH SIDES: the server reads it on the host, the add-on inside the sandbox
        ok, msg = flatpak_token_grant()
        print("Flatpak Blender: token folder %s %s" % ("granted -" if ok else "NOT granted -", msg))
        rc = rc or (0 if ok else 1)
    if blenders:
        with tempfile.TemporaryDirectory(prefix="mifblender_addon_") as tmp:
            zp = build_addon_zip(os.path.join(tmp, "MifBlender-%s.zip" % __version__))
            want = addon_source_hash()
            manifest_hash = addon_manifest_hash()
            for exe in blenders:
                r = run_in_blender(exe, "install", zp, token)
                problem = installation_problem(r, want, manifest_hash)
                ok = problem is None
                print("%s: %s" % (r.get("blender", exe), "add-on %s enabled and verified" % r.get("version") if ok
                                  else "FAILED %s" % problem))
                rc = rc or (0 if ok else 1)
    if rc:
        print("Setup failed; client registrations were not changed.")
        return rc
    for c in clients:
        ok, msg = connect_client(c, token)
        print("%-15s %s %s" % (c, "connected" if ok else "FAILED", msg))
        rc = rc or (0 if ok else 1)
    if not rc:
        print("Done. Restart your AI app, open Blender, and ask it to call bl_status.")
        print("New to it? The free book, the MifBridge Field Manual, covers MifBlender: "
              "https://github.com/mifsopo1/MifBridge-Field-Manual/releases/latest")
        if token:
            print("Explicit custom authentication was configured; the token was not printed or put on a command line.")
    return rc
