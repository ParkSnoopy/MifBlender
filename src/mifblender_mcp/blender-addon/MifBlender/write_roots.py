# Copyright 2026 Mifsopo. All Rights Reserved.
"""Where a tool may write on disk: the project, the app workspace, scratch, and folders the person lists.

WHY (Mifsopo, 2026-11-22, on a code audit's S13 "writes that take any path": "Confine writes" - "Project, scratch and
listed folders only; anything else is refused with a message naming the setting"). Tools that write a file took any
path a caller named - an export, a render, a capture, an .ini, a REAPER render - so a caller steered by text it read
could write anywhere the user can. Reads stay free.

THE BASE RULE, shared by the backends (this file for the MCP server; a byte copy, MifBlender/write_roots.py, in the
Blender add-on; MifBridgeSafety.cpp's RefuseFileOutsideProject in Unreal; Gate.cs in the Unity package):
  a write is allowed when its target, with symlinks and `..` resolved, is the project folder or under it, the
  backend's scratch folder or under it, or a listed folder or under it. Anything else is refused before it is written,
  with refusedRule "write-root", the target, the roots it was checked against, and how to list a folder.

The MCP server and Blender additionally allow their own ~/.mifbridge workspace without a settings edit, so the
managed blend store and render scratch work on first use. A symlink escaping this workspace is not included.

THE SETTING: one per-user file, WRITE_ROOTS_FILE_ENV (MIF_WRITE_ROOTS_FILE) else ~/.mifbridge/write_roots.json, beside
the token files:  {"folders": ["D:/Renders", "F:/Work"]}. Read on every check, so an edit applies to the next call with
no restart. A file that is missing lists nothing; one that cannot be parsed lists nothing and the refusal says why.

THE WORK FOLDER (owner's decision, 2026-12-27: "Setup asks for one work folder, and MifBlender can save there from then
on"): one of the listed folders, named again under "workFolder". It is where a file goes when the place asked for is
outside the rule, so the first text, the status call and every refusal name it. Found the same day: a finished build was
refused its output folder three times and left in the temp folder, where nobody looks.
"""
import json
import os
import sys
import tempfile

WRITE_ROOTS_FILE_ENV = "MIF_WRITE_ROOTS_FILE"
RULE = "write-root"


def application_root():
    return os.path.join(os.path.expanduser("~"), ".mifbridge")


def scratch_folder():
    root = application_root()
    folder = os.path.join(root, "tmp")
    if os.path.islink(root) or not _inside(folder, root):
        raise OSError("the application scratch folder must not leave the application workspace")
    os.makedirs(folder, exist_ok=True)
    return folder


def roots_file():
    raw = (os.environ.get(WRITE_ROOTS_FILE_ENV) or "").strip()
    if raw:
        return os.path.abspath(os.path.expanduser(raw))
    return os.path.join(os.path.expanduser("~"), ".mifbridge", "write_roots.json")


def listed_folders():
    """(folders, problem). The person's listed folders, absolute; problem is a sentence when the file is unreadable."""
    path = roots_file()
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return [], None
    except (OSError, ValueError) as exc:
        return [], "%s could not be read (%s), so it lists no folder" % (path, exc)
    raw = data.get("folders") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        return [], "%s has no \"folders\" list, so it lists no folder" % path
    return [os.path.abspath(os.path.expanduser(str(f))) for f in raw if isinstance(f, str) and f.strip()], None


def _setting():
    """The setting file as a dict; {} when it is missing, unreadable or not one."""
    try:
        with open(roots_file(), "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def work_folder():
    """The folder the person chose for the assistant's files (absolute), or None. It counts only while it is listed too:
    taking a folder off the list takes it out of use, whatever "workFolder" says."""
    raw = _setting().get("workFolder")
    if not isinstance(raw, str) or not raw.strip():
        return None
    full = os.path.abspath(os.path.expanduser(raw))
    return full if any(_real(f) == _real(full) for f in listed_folders()[0]) else None


def _real(p):
    return os.path.normcase(os.path.realpath(os.path.abspath(os.path.expanduser(p))))


def _inside(target, root):
    t, r = _real(target), _real(root)
    return t == r or t.startswith(r.rstrip("\\/") + os.sep)


def _roots(project, scratch):
    """([(kind, folder)], problem): project, application, scratch, then listed folders; the same folder once."""
    named = [("project", project)] if project else []
    managed = application_root()
    if not os.path.islink(managed):
        named.append(("application", managed))
    named += [("scratch", s) for s in scratch if s]
    folders, problem = listed_folders()
    work = work_folder()
    named += [("work", work)] if work else []
    named += [("listed", f) for f in folders]
    out, seen = [], set()
    for kind, root in named:
        try:
            key = _real(root)
        except (OSError, ValueError):
            key = root
        if key not in seen:
            seen.add(key)
            out.append((kind, os.path.abspath(root)))
    return out, problem


def describe(project=None, scratch=()):
    """What check() allows, said before anything is written: {folders: [{kind, path}], workFolder, setting, howToAdd,
    problem?}. workFolder is the one the person chose at setup, null when none was chosen.

    A caller used to learn this from the refusal of its first save, minutes into the work (found 2026-12-25)."""
    named, problem = _roots(project, scratch)
    path = roots_file()
    out = {"folders": [{"kind": k, "path": r} for k, r in named], "workFolder": work_folder(), "setting": path,
           "howToAdd": ("a person adds a folder by listing it in %s, for example %s, keeping what is listed; the next call "
                        "reads it, with no restart" % (path, json.dumps({"folders": ["<folder>"]})))}
    if problem:
        out["problem"] = problem
    return out


def _windows_folder(guid):
    """A Windows known folder by its GUID, so a Documents moved to another drive or to OneDrive is found; None elsewhere."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        import uuid
        raw = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(guid).bytes_le)
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(raw), 0, None, ctypes.byref(out)):
            return None
        path = out.value
        ctypes.windll.ole32.CoTaskMemFree(out)
        return path or None
    except Exception:  # noqa: BLE001 - the caller falls back to ~/Documents
        return None


def _documents():
    """The person's Documents folder, or None when there is none."""
    if os.name == "nt":
        found = _windows_folder("{FDD39AD0-238F-46AF-ADB4-6C85480369C7}")
        if found and os.path.isdir(found):
            return found
    elif sys.platform != "darwin":
        config = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
        try:
            with open(os.path.join(config, "user-dirs.dirs"), encoding="utf-8") as fh:
                for line in fh:
                    if line.strip().startswith("XDG_DOCUMENTS_DIR="):
                        path = line.split("=", 1)[1].strip().strip('"').replace("$HOME", os.path.expanduser("~"))
                        if os.path.isdir(path) and _real(path) != _real("~"):
                            return path
        except OSError:
            pass
    path = os.path.join(os.path.expanduser("~"), "Documents")
    return path if os.path.isdir(path) else None


def suggested_work_folder(name="MifBlender"):
    """The work folder setup offers: <Documents>/<name>, or ~/<name> where there is no Documents folder."""
    return os.path.join(_documents() or os.path.expanduser("~"), name)


def folder_problem(folder):
    """Why `folder` cannot be a folder the assistant saves into, as a sentence, or None. A whole drive, the home folder
    itself, a hidden folder, and the system's, programs' and start-up folders are refused: a file written there can run
    by itself or break the computer. Only a choice made through add_folder is held to it; what a person listed by hand
    stays."""
    full = os.path.abspath(os.path.expanduser(folder))
    if os.path.dirname(full) == full:
        return "%s is a whole drive - name a folder on it" % full
    tmp = _real(tempfile.gettempdir())
    below = os.path.relpath(_real(full), tmp).replace("\\", "/").split("/") if _inside(full, tmp) else ["."]
    if not any(p.startswith(".") for p in below):
        return None                                    # writable for every tool already, wherever the system keeps it
    # each form is judged: a short Windows name or a link must not hide where it leads
    for path in dict.fromkeys((full, os.path.realpath(full))):
        if os.path.dirname(path) == path:
            return "%s is a whole drive - name a folder on it" % path
        if _real(path) == _real("~"):
            return "%s is your whole home folder - name a folder in it" % path
        parts = [p for p in os.path.splitdrive(path)[1].replace("\\", "/").split("/") if p]
        low = [p.lower() for p in parts]
        if any(p.startswith(".") for p in parts):
            return "%s is in a hidden folder" % path
        if os.name == "nt":
            if "appdata" in low or "startup" in low or low[0] in ("$recycle.bin", "system volume information", "recovery"):
                return "%s is in a hidden or start-up folder" % path
            for key in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData"):
                root = os.environ.get(key)
                if root and _inside(path, root):
                    return "%s is in a system folder (%s)" % (path, root)
            import ctypes
            here = path
            while os.path.dirname(here) != here:
                attributes = ctypes.windll.kernel32.GetFileAttributesW(here)
                if attributes != -1 and attributes & 0x6:                  # hidden or system
                    return "%s is in a hidden or system folder" % path
                here = os.path.dirname(here)
        else:
            roots = ("/bin", "/boot", "/dev", "/etc", "/lib", "/lib32", "/lib64", "/proc", "/run", "/sbin", "/sys", "/usr",
                     "/var", "/System", "/Library", "/Applications", "/private/etc", "/private/var")
            user = ("Library", "Applications")
            if sys.platform == "darwin" and any(_inside(path, os.path.join(os.path.expanduser("~"), u)) for u in user):
                return "%s is in a system folder" % path
            if any(_inside(path, r) for r in roots if os.path.isdir(r)) and not path.startswith(("/run/media/",)):
                return "%s is in a system folder" % path
    return None


def add_folder(folder, make=False, work=False):
    """List one more folder in the setting file: (added, folders now listed). For the setup command a person runs, never
    for a tool an assistant calls. make creates a missing folder; work also names it as the work folder (the one before
    stays listed). Raises ValueError when the folder is missing, one folder_problem refuses, or the file is not one to
    add to."""
    full = os.path.abspath(os.path.expanduser(folder))
    bad = folder_problem(full)
    if bad:
        raise ValueError(bad)
    folders, problem = listed_folders()
    if problem:
        raise ValueError(problem + "; correct or remove it first")
    if make and not os.path.exists(full):
        os.makedirs(full)
    if not os.path.isdir(full):
        raise ValueError("%s is not a folder" % full)
    new = not any(_real(f) == _real(full) for f in folders)
    now_work = work_folder()
    if not new and not (work and (now_work is None or _real(now_work) != _real(full))):
        return False, folders
    path = roots_file()
    data = {}
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)                         # another key in the file is kept
    data["folders"] = [f.replace("\\", "/") for f in folders + ([full] if new else [])]
    if work:
        data["workFolder"] = full.replace("\\", "/")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)
    return new, data["folders"]


def check(target, project=None, scratch=()):
    """None when `target` may be written; else the refusal dict (ok False, nothing written).

    project: the project folder, or None when this backend has none. scratch: the backend's scratch folder(s)."""
    named, problem = _roots(project, scratch)
    folders = [r for k, r in named if k in ("work", "listed")]
    for _kind, root in named:
        try:
            if _inside(target, root):
                return None
        except (OSError, ValueError):
            continue
    path = roots_file()
    work = work_folder()
    instead = os.path.join(work, os.path.basename(os.path.abspath(target))) if work else None
    example = json.dumps({"folders": folders + [os.path.dirname(os.path.abspath(target)).replace("\\", "/")]})
    return {
        "ok": False, "refusedRule": RULE, "target": os.path.abspath(target),
        "writeRoots": [{"kind": k, "path": os.path.abspath(r)} for k, r in named], "setting": path, "saveInstead": instead,
        "error": ("refused: %s is outside the folders tools may write to - %s.%s To allow it, list its folder in %s "
                  "(%s), for example %s; the next call reads it. Nothing was written.%s"
                  % (os.path.abspath(target),
                     "; ".join("%s %s" % (k, os.path.abspath(r)) for k, r in named) or "none is set",
                     " Save it as %s instead, in the user's work folder, and tell them where it is." % instead if instead else "",
                     path, WRITE_ROOTS_FILE_ENV + " moves that file", example,
                     (" " + problem + ".") if problem else "")),
    }
