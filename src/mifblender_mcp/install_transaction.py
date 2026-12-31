"""Crash-recoverable filesystem boundary; loadable by path inside Blender.

Construction acquires a nonblocking OS lock and recovers an older journal. ``begin``
(or context entry) snapshots preferences; ``detach`` empties the install target.
Call ``commit`` only after verification and preference saving. Context exit without
commit rolls back. ``close`` only releases the lock, leaving pending work recoverable.
The persistent lock file must never be unlinked (other processes may hold its inode).
"""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import uuid
import warnings


class TransactionError(RuntimeError):
    """Recovery refused or incomplete; preserve the journal and backups."""


def _plain(path):
    path = Path(path)
    for part in (path, *path.parents):
        if part.exists() or part.is_symlink():
            info = part.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise TransactionError("Refusing link/junction: %s" % part)


def _canonical(path):
    path = Path(os.path.abspath(path))
    _plain(path)
    return path


def _sync_dir(path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _atomic(path, writer):
    """Stage inside the destination filesystem, including CONFIG on another mount."""
    _plain(path)
    fd, name = tempfile.mkstemp(prefix=".mif-stage-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            writer(stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        _sync_dir(path.parent)
    finally:
        if os.path.exists(name):
            os.unlink(name)


class _Lock:
    def __init__(self, journal):
        path = journal.with_suffix(".lock")
        _plain(path)
        self.stream = path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self.stream.seek(0, os.SEEK_END)
                if self.stream.tell() == 0:
                    self.stream.write(b"\0")
                    self.stream.flush()
                self.stream.seek(0)
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.stream.close()
            raise TransactionError("Installer lock unavailable at %s; another installer may be running: %s" % (path, exc)) from exc

    def close(self):
        # Closing releases the OS lock even after native process termination.
        self.stream.close()


def _journal_for(target):
    return target.parent.parent / (".mifblender-%s.transaction.json" % target.name)


def _validate(journal, data):
    fields = {"version", "state", "target", "preferences", "work", "had_target", "had_preferences"}
    if (not isinstance(data, dict) or set(data) != fields or type(data["version"]) is not int
            or data["version"] != 1 or data["state"] not in ("prepared", "installing", "restoring", "restored", "committed")
            or type(data["had_target"]) is not bool or type(data["had_preferences"]) is not bool):
        raise TransactionError("Invalid transaction journal shape: %s" % journal)
    paths = []
    for key in ("target", "preferences", "work"):
        value = data[key]
        if not isinstance(value, str) or not Path(value).is_absolute() or str(_canonical(value)) != value:
            raise TransactionError("Invalid journal path %s in %s" % (key, journal))
        paths.append(Path(value))
    target, preferences, work = paths
    if (target.parent != journal.parent / "addons" or _journal_for(target) != journal
            or work.parent != journal.parent or not re.fullmatch(r"\.mifblender-update-[0-9a-f]{32}", work.name)
            or preferences.name != "userpref.blend" or preferences == target
            or work in preferences.parents or target in preferences.parents):
        raise TransactionError("Unsafe journal paths: %s" % journal)
    if target.exists() and not target.is_dir():
        raise TransactionError("Installation target is not a directory: %s" % target)
    if preferences.exists() and not preferences.is_file():
        raise TransactionError("Preferences are not a regular file: %s" % preferences)
    for child in (work, work / "addon", work / "userpref.blend"):
        _plain(child)
    for directory in (work, work / "addon"):
        if directory.exists() and not directory.is_dir():
            raise TransactionError("Backup directory is not a directory: %s" % directory)
    pref_backup = work / "userpref.blend"
    if pref_backup.exists() and not pref_backup.is_file():
        raise TransactionError("Preference backup is not a regular file: %s" % pref_backup)
    return data


def _read(journal):
    _plain(journal)
    try:
        return _validate(journal, json.loads(journal.read_text(encoding="utf-8")))
    except (ValueError, TypeError, OSError) as exc:
        raise TransactionError("Cannot recover %s; leave its backups in place: %s" % (journal, exc)) from exc


def _write(journal, data, state):
    record = dict(data, state=state)
    _validate(journal, record)
    _atomic(journal, lambda stream: stream.write(json.dumps(record, sort_keys=True).encode("utf-8")))
    data["state"] = state


def _cleanup(journal, data):
    _validate(journal, data)
    work = Path(data["work"])
    if work.exists():
        shutil.rmtree(work)
    journal.unlink()
    _sync_dir(journal.parent)


def _restore(journal, data):
    _validate(journal, data)
    target, preferences, work = (Path(data[k]) for k in ("target", "preferences", "work"))
    backup = work / "addon"
    pref_backup = work / "userpref.blend"
    if data["state"] in ("committed", "restored"):
        _cleanup(journal, data)
        return
    if data["had_preferences"] and not pref_backup.is_file():
        raise TransactionError("Missing preference backup %s; preserve %s for manual recovery" % (pref_backup, journal))
    if data["state"] != "restoring":
        # prepared + no backup means detach never moved the original. Do not delete it.
        if data["had_target"] and not backup.exists():
            if data["state"] != "prepared" or not target.is_dir():
                raise TransactionError("Missing original add-on backup at %s; inspect %s" % (backup, journal))
        else:
            _write(journal, data, "restoring")
    if data["state"] == "restoring":
        if backup.exists() or not data["had_target"]:
            if target.exists():
                shutil.rmtree(target)
            if data["had_target"]:
                os.replace(backup, target)
                _sync_dir(target.parent)
                _sync_dir(work)
        # restoring + absent backup + had_target means the original was already moved back.
        elif not target.is_dir():
            raise TransactionError("Restored add-on missing at %s; inspect %s" % (target, journal))
    if data["had_preferences"]:
        with pref_backup.open("rb") as source:
            _atomic(preferences, lambda stream: shutil.copyfileobj(source, stream))
    elif preferences.exists():
        preferences.unlink()
        _sync_dir(preferences.parent)
    _write(journal, data, "restored")
    _cleanup(journal, data)


def recover_transaction(journal_path) -> bool:
    """Recover an interrupted transaction under its OS lock; False if none exists."""
    journal = _canonical(journal_path)
    if not re.fullmatch(r"\.mifblender-[^/\\]+\.transaction\.json", journal.name):
        raise TransactionError("Invalid transaction journal filename: %s" % journal)
    lock = _Lock(journal)
    try:
        if not journal.exists():
            return False
        try:
            _restore(journal, _read(journal))
        except Exception as exc:
            raise TransactionError("Recovery incomplete; retain %s and its backup directory: %s" % (journal, exc)) from exc
        return True
    finally:
        lock.close()


class InstallationTransaction:
    def __init__(self, target, preferences):
        self.target = _canonical(target)
        self.preferences = _canonical(preferences)
        if self.target.parent.name != "addons":
            raise TransactionError("Target must be directly inside addons")
        self.journal_path = _journal_for(self.target)
        self.work_dir = self.target.parent.parent / (".mifblender-update-" + uuid.uuid4().hex)
        self.recovered = False
        self._data = None
        self._lock = _Lock(self.journal_path)
        try:
            if self.journal_path.exists():
                data = _read(self.journal_path)
                if data["target"] != str(self.target) or data["preferences"] != str(self.preferences):
                    raise TransactionError("Pending journal belongs to different installation paths: %s" % self.journal_path)
                _restore(self.journal_path, data)
                self.recovered = True
        except BaseException:
            self.close()
            raise

    def begin(self):
        if self._lock is None:
            raise TransactionError("Transaction is closed")
        if self._data is not None:
            raise TransactionError("Transaction already begun")
        data = dict(version=1, state="prepared", target=str(self.target), preferences=str(self.preferences),
                    work=str(self.work_dir), had_target=self.target.exists(), had_preferences=self.preferences.exists())
        _validate(self.journal_path, data)
        self.work_dir.mkdir(mode=0o700)
        try:
            if data["had_preferences"]:
                with self.preferences.open("rb") as source:
                    _atomic(self.work_dir / "userpref.blend", lambda stream: shutil.copyfileobj(source, stream))
            _write(self.journal_path, data, "prepared")
        except BaseException:
            # If publication succeeded but fsync failed, leave the recoverable journal intact.
            if not self.journal_path.exists():
                shutil.rmtree(self.work_dir)
            raise
        self._data = data
        return self

    def detach(self):
        data = self._active()
        if data["state"] != "prepared":
            raise TransactionError("detach requires prepared state")
        _validate(self.journal_path, data)
        if data["had_target"]:
            os.replace(self.target, self.work_dir / "addon")
            _sync_dir(self.target.parent)
            _sync_dir(self.work_dir)
        _write(self.journal_path, data, "installing")

    def _active(self):
        if self._lock is None or self._data is None:
            raise TransactionError("Transaction is not active")
        return self._data

    def commit(self):
        data = self._active()
        if data["state"] != "installing":
            raise TransactionError("commit requires installing state")
        try:
            _write(self.journal_path, data, "committed")
        except BaseException:
            # Publication may have succeeded before directory fsync failed. Never
            # reinterpret an on-disk commit as an uncommitted candidate on exit.
            if self.journal_path.exists() and _read(self.journal_path)["state"] == "committed":
                data["state"] = "committed"
            raise
        try:
            _cleanup(self.journal_path, data)
        except OSError as exc:
            warnings.warn("Verified installation committed; cleanup pending at %s: %s" % (self.journal_path, exc),
                          RuntimeWarning, stacklevel=2)
            return False
        return True

    @property
    def committed(self):
        return self._data is not None and self._data["state"] == "committed"

    def rollback(self):
        data = self._active()
        if data["state"] not in ("committed", "restored"):
            _restore(self.journal_path, data)
            return True
        return data["state"] == "restored"

    def close(self):
        if self._lock is not None:
            self._lock.close()
            self._lock = None

    def __enter__(self):
        try:
            return self.begin()
        except BaseException:
            self.close()
            raise

    def __exit__(self, *_exc):
        try:
            self.rollback()
        finally:
            self.close()
