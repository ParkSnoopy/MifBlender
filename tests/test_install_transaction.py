"""Filesystem-only recovery tests: no Blender, services, or package startup."""
import errno
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


MODULE = Path(__file__).resolve().parents[1] / "src/mifblender_mcp/install_transaction.py"
spec = importlib.util.spec_from_file_location("standalone_transaction", MODULE)
assert spec is not None and spec.loader is not None
transaction = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transaction)
InstallationTransaction = transaction.InstallationTransaction
recover_transaction = transaction.recover_transaction
TransactionError = transaction.TransactionError


class InstallationTransactionTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="mif-transaction-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.target = self.root / "scripts/addons/MifBlender"
        self.target.mkdir(parents=True)
        (self.target / "obsolete.py").write_bytes(b"old package")
        config = tempfile.TemporaryDirectory(prefix="mif-config-", dir=os.environ.get("MIF_TEST_CONFIG_ROOT"))
        self.addCleanup(config.cleanup)
        self.preferences = Path(config.name).resolve() / "userpref.blend"
        self.original = b"BLENDER\x00exact preferences\xff\r\n"
        self.preferences.write_bytes(self.original)

    def new(self):
        tx = InstallationTransaction(self.target, self.preferences)
        self.addCleanup(tx.close)
        return tx

    def candidate(self):
        self.target.mkdir()
        (self.target / "new.py").write_bytes(b"verified candidate")
        self.preferences.write_bytes(b"new preferences")

    def original_restored(self):
        self.assertEqual((self.target / "obsolete.py").read_bytes(), b"old package")
        self.assertFalse((self.target / "new.py").exists())
        self.assertEqual(self.preferences.read_bytes(), self.original)

    def child(self, action):
        code = '''
import importlib.util, os, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("tx", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
tx = m.InstallationTransaction(sys.argv[2], sys.argv[3])
tx.begin()
''' + action + '\nos._exit(23)\n'
        result = subprocess.run([sys.executable, "-c", code, str(MODULE), str(self.target), str(self.preferences)],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 23, result.stderr)
        return self.target.parent.parent / ".mifblender-MifBlender.transaction.json"

    def test_commit_removes_obsolete_files(self):
        with self.new() as tx:
            self.assertFalse(tx.recovered)
            tx.detach()
            self.candidate()
            tx.commit()
        self.assertTrue((self.target / "new.py").is_file())
        self.assertFalse((self.target / "obsolete.py").exists())
        self.assertEqual(self.preferences.read_bytes(), b"new preferences")
        self.assertFalse(tx.journal_path.exists())
        self.assertFalse(tx.work_dir.exists())
        self.assertFalse(recover_transaction(tx.journal_path))

    def test_exception_rolls_back_exact_preferences(self):
        with self.assertRaisesRegex(ValueError, "verification failed"), self.new() as tx:
            tx.detach()
            self.candidate()
            raise ValueError("verification failed")
        self.original_restored()
        self.assertFalse(tx.journal_path.exists())

    def test_exit_without_commit_rolls_back(self):
        with self.new() as tx:
            tx.detach()
            self.candidate()
        self.original_restored()

    def test_process_death_after_detach(self):
        journal = self.child('tx.detach()\nPath(sys.argv[3]).write_bytes(b"interrupted prefs")')
        self.assertFalse(self.target.exists())
        self.assertTrue(recover_transaction(journal))
        self.original_restored()
        self.assertFalse(recover_transaction(journal))

    def test_constructor_recovers_before_new_begin(self):
        self.child('tx.detach()')
        with self.new() as tx:
            self.assertTrue(tx.recovered)
            self.original_restored()
        self.original_restored()

    def test_process_death_before_detach_keeps_original(self):
        journal = self.child('')
        self.assertTrue(recover_transaction(journal))
        self.original_restored()

    def test_death_between_move_and_installing_state(self):
        journal = self.child('os.replace(tx.target, tx.work_dir / "addon")')
        self.assertEqual(json.loads(journal.read_text())["state"], "prepared")
        self.assertTrue(recover_transaction(journal))
        self.original_restored()

    def test_recovery_interrupted_after_original_move_is_idempotent(self):
        journal = self.child('''tx.detach()
m._write(tx.journal_path, tx._data, "restoring")
os.replace(tx.work_dir / "addon", tx.target)
Path(sys.argv[3]).write_bytes(b"not yet restored")''')
        self.assertTrue(recover_transaction(journal))
        self.original_restored()

    def test_interrupted_committed_cleanup_keeps_candidate(self):
        with self.new() as tx:
            tx.detach()
            self.candidate()
            with patch.object(transaction.shutil, "rmtree", side_effect=OSError("cleanup interrupted")):
                with self.assertWarnsRegex(RuntimeWarning, "committed; cleanup pending"):
                    tx.commit()
            self.assertEqual(json.loads(tx.journal_path.read_text())["state"], "committed")
        self.assertTrue(recover_transaction(tx.journal_path))
        self.assertTrue((self.target / "new.py").exists())
        self.assertEqual(self.preferences.read_bytes(), b"new preferences")

    def test_held_lock_refuses_recovery_and_new_installer(self):
        with self.new() as tx:
            tx.detach()
            code = '''
import importlib.util, sys
spec = importlib.util.spec_from_file_location("tx", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
try:
    m.recover_transaction(sys.argv[2])
except m.TransactionError as exc:
    print(exc)
    sys.exit(42)
sys.exit(0)
'''
            result = subprocess.run([sys.executable, "-c", code, str(MODULE), str(tx.journal_path)],
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 42, result.stderr)
            self.assertIn("lock unavailable", result.stdout)
            with self.assertRaisesRegex(TransactionError, "lock unavailable"):
                InstallationTransaction(self.target, self.preferences)
            self.assertFalse(self.target.exists())
        self.original_restored()

    def test_malformed_and_escaping_journals_preserved(self):
        tx = self.new()
        tx.begin()
        record = json.loads(tx.journal_path.read_text())
        tx.close()
        for bad in ([], {}, dict(record, state="unknown"), dict(record, work=str(self.root)),
                    dict(record, target=str(self.root / "victim")), dict(record, had_target="yes")):
            with self.subTest(record=bad):
                tx.journal_path.write_text(json.dumps(bad))
                with self.assertRaises(TransactionError):
                    recover_transaction(tx.journal_path)
                self.assertTrue(tx.journal_path.exists())
                self.assertTrue(tx.work_dir.exists())
                self.original_restored()
        tx.journal_path.write_text("not JSON")
        with self.assertRaises(TransactionError):
            recover_transaction(tx.journal_path)
        tx.journal_path.write_text(json.dumps(record))
        self.assertTrue(recover_transaction(tx.journal_path))

    def test_missing_backup_failure_preserves_journal(self):
        tx = self.new()
        tx.begin()
        tx.detach()
        tx.close()
        (tx.work_dir / "userpref.blend").unlink()
        with self.assertRaisesRegex(TransactionError, "Missing preference backup"):
            recover_transaction(tx.journal_path)
        self.assertTrue(tx.journal_path.exists())
        self.assertTrue((tx.work_dir / "addon/obsolete.py").exists())

    def test_restore_stages_inside_config_under_simulated_exdev(self):
        replace = os.replace
        calls = []

        def cross_device_guard(source, destination):
            source, destination = Path(source), Path(destination)
            calls.append((source, destination))
            source_config = source.is_relative_to(self.preferences.parent)
            destination_config = destination.is_relative_to(self.preferences.parent)
            if source_config != destination_config:
                raise OSError(errno.EXDEV, "cross-device rename")
            return replace(source, destination)

        with patch.object(transaction.os, "replace", side_effect=cross_device_guard):
            with self.new() as tx:
                tx.detach()
                self.candidate()
        self.original_restored()
        config_moves = [(src, dst) for src, dst in calls if dst == self.preferences]
        self.assertEqual(len(config_moves), 1)
        self.assertEqual(config_moves[0][0].parent, self.preferences.parent)

    def test_fresh_failed_install_removes_created_preferences_and_candidate(self):
        (self.target / "obsolete.py").unlink()
        self.target.rmdir()
        self.preferences.unlink()
        with self.new() as tx:
            tx.detach()
            self.candidate()
        self.assertFalse(self.target.exists())
        self.assertFalse(self.preferences.exists())

    def test_commit_publication_sync_failure_does_not_roll_back(self):
        with self.assertRaisesRegex(OSError, "sync interrupted"):
            with self.new() as tx:
                tx.detach()
                self.candidate()
                with patch.object(transaction, "_sync_dir", side_effect=OSError("sync interrupted")):
                    tx.commit()
        self.assertTrue((self.target / "new.py").exists())
        self.assertTrue(recover_transaction(tx.journal_path))
        self.assertEqual(self.preferences.read_bytes(), b"new preferences")

    def test_committed_cleanup_after_backup_already_removed(self):
        journal = self.child('''tx.detach()
Path(sys.argv[2]).mkdir()
(Path(sys.argv[2]) / "new.py").write_bytes(b"verified candidate")
m._write(tx.journal_path, tx._data, "committed")
m.shutil.rmtree(tx.work_dir)''')
        self.assertTrue(recover_transaction(journal))
        self.assertTrue((self.target / "new.py").exists())

    def test_recovery_retries_after_config_write_failure(self):
        journal = self.child('tx.detach()\nPath(sys.argv[3]).write_bytes(b"interrupted prefs")')
        atomic = transaction._atomic

        def unavailable_config(path, writer):
            if path == self.preferences:
                raise PermissionError("CONFIG unavailable")
            return atomic(path, writer)

        with patch.object(transaction, "_atomic", side_effect=unavailable_config):
            with self.assertRaisesRegex(TransactionError, "CONFIG unavailable"):
                recover_transaction(journal)
        self.assertTrue(journal.exists())
        self.assertEqual((self.target / "obsolete.py").read_bytes(), b"old package")
        self.assertTrue(recover_transaction(journal))
        self.original_restored()

    def test_linked_preferences_and_journal_are_refused(self):
        actual = self.preferences.with_name("actual.blend")
        self.preferences.rename(actual)
        try:
            self.preferences.symlink_to(actual)
        except OSError as exc:
            self.skipTest("symlink unavailable: %s" % exc)
        with self.assertRaisesRegex(TransactionError, "link/junction"):
            self.new()
        self.preferences.unlink()
        actual.rename(self.preferences)
        tx = self.new()
        tx.close()
        victim = self.root / "victim.json"
        victim.write_text("{}")
        tx.journal_path.symlink_to(victim)
        with self.assertRaisesRegex(TransactionError, "link/junction"):
            recover_transaction(tx.journal_path)
        self.assertEqual(victim.read_text(), "{}")

    def test_symlink_target_refused(self):
        alternate = self.root / "development"
        self.target.rename(alternate)
        try:
            self.target.symlink_to(alternate, target_is_directory=True)
        except OSError as exc:
            self.skipTest("symlink unavailable: %s" % exc)
        with self.assertRaisesRegex(TransactionError, "link/junction"):
            self.new()
        self.assertEqual((alternate / "obsolete.py").read_bytes(), b"old package")


if __name__ == "__main__":
    unittest.main()
