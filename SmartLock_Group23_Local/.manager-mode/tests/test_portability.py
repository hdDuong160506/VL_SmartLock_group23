"""Regression tests for moving/renaming an installed project (Windows or POSIX)."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.manager-mode' / 'scripts'))
import harness
import installer_core


class PortableHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.parent = Path(self.tmp.name)
        self.original = self.parent / 'OriginalName'
        installer_core.install(self.original)
        self.config = self.original / '.manager-mode/config.json'
        data = json.loads(self.config.read_text(encoding='utf-8'))
        data['max_calls_per_project'] = 17
        self.config.write_text(json.dumps(data), encoding='utf-8')
        self.job = self.original / '.manager-mode/jobs/user-task.json'
        self.job.write_text('{"id":"user-task"}', encoding='utf-8')
        self.run_name = '20261207T102221Z-caro-offline-001-6d19f93b'
        self.run = self.original / '.manager-mode/runs' / self.run_name
        self.run.mkdir(parents=True)
        self.test_log = self.run / 'test-01.json'
        self.test_log.write_text('{"exit_code":0}', encoding='utf-8')
        self.old_record = {
            'task_id': 'caro-offline-001', 'status': 'PASS',
            'run_dir': r'C:\1_HDD\test\Harness-Caro-Demo\.manager-mode\runs' + '\\' + self.run_name,
            'tests': [{'argv': ['python', '-m', 'unittest'], 'exit_code': 0,
                       'log': r'C:\1_HDD\test\Harness-Caro-Demo\.manager-mode\runs' + '\\' + self.run_name + r'\test-01.json'}],
            'delivery': {'decision': 'ACCEPT', 'reason': 'DELIVERY_VERIFIED'},
        }
        (self.run / 'record.json').write_text(json.dumps(self.old_record), encoding='utf-8')
        self.moved = self.parent / 'RenamedProject'
        self.original.rename(self.moved)
        self.run = self.moved / '.manager-mode/runs' / self.run_name

    def test_status_uses_actual_folder_for_legacy_records(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(harness.status(self.moved), 0)
        result = json.loads(buffer.getvalue())
        self.assertEqual(result['worker_calls'], 1)
        self.assertEqual(result['project'], str(self.moved))
        self.assertEqual(result['runs'][0]['run_dir'], str(self.run.resolve()))
        # Status is a read-only command, even when its history contains stale paths.
        self.assertEqual(json.loads((self.run / 'record.json').read_text(encoding='utf-8')), self.old_record)

    def test_upgrade_migrates_old_absolute_run_and_test_logs(self):
        cfg_before = (self.moved / '.manager-mode/config.json').read_bytes()
        job_before = (self.moved / '.manager-mode/jobs/user-task.json').read_bytes()
        agents_before = (self.moved / 'AGENTS.md').read_bytes()
        installer_core.upgrade(self.moved)
        self.assertEqual((self.moved / '.manager-mode/config.json').read_bytes(), cfg_before)
        self.assertEqual((self.moved / '.manager-mode/jobs/user-task.json').read_bytes(), job_before)
        self.assertEqual((self.moved / 'AGENTS.md').read_bytes(), agents_before)
        record = json.loads((self.run / 'record.json').read_text(encoding='utf-8'))
        relative = f'.manager-mode/runs/{self.run_name}'
        self.assertEqual(record['run_dir'], relative)
        self.assertEqual(record['tests'][0]['log'], relative + '/test-01.json')
        self.assertEqual(record['status'], 'PASS')
        self.assertEqual(record['delivery'], self.old_record['delivery'])
        self.assertTrue((self.moved / record['tests'][0]['log']).is_file())
        archives = list(self.parent.glob('RenamedProject.ai-manager-upgrade-backup-*'))
        self.assertEqual(len(archives), 1)
        self.assertEqual(json.loads((archives[0] / '.manager-mode/runs' / self.run_name / 'record.json').read_text(encoding='utf-8')), self.old_record)
        self.assertTrue((self.moved / '.manager-mode/tests/test_portability.py').is_file())
        self.assertEqual(harness._history(self.moved)[0]['task_id'], 'caro-offline-001')

    def test_upgrade_is_idempotent(self):
        installer_core.upgrade(self.moved)
        installer_core.upgrade(self.moved)
        self.assertEqual(len(list(self.parent.glob('RenamedProject.ai-manager-upgrade-backup-*'))), 1)
        self.assertEqual(len(harness._history(self.moved)), 1)

    def test_uninstall_after_upgrade_preserves_project_instructions(self):
        (self.moved / 'AGENTS.md').write_text('My own rules\n\n' + (self.moved / 'AGENTS.md').read_text(encoding='utf-8'), encoding='utf-8')
        installer_core.upgrade(self.moved)
        installer_core.uninstall(self.moved)
        self.assertEqual((self.moved / 'AGENTS.md').read_text(encoding='utf-8').strip(), 'My own rules')
        self.assertFalse((self.moved / '.manager-mode').exists())
        archives = list(self.parent.glob('RenamedProject.ai-manager-backup-*'))
        self.assertEqual(len(archives), 1)
        self.assertTrue((archives[0] / '.manager-mode/runs' / self.run_name / 'record.json').is_file())

    def test_fresh_fixture_does_not_inherit_existing_project_history(self):
        # Installed projects also carry installer_core.py for its self-tests.
        # A fresh fixture must not inherit production runs or private jobs.
        fresh = self.parent / 'fresh-fixture'
        with mock.patch.object(installer_core, 'SOURCE', self.moved):
            installer_core.install(fresh)
        self.assertEqual(harness._history(fresh), [])
        self.assertFalse((fresh / '.manager-mode/runs').exists())
        self.assertFalse((fresh / '.manager-mode/jobs/user-task.json').exists())
        self.assertTrue((fresh / '.manager-mode/jobs/EXAMPLE.json').is_file())

    def test_upgrade_rejects_missing_marker_without_modifications(self):
        (self.moved / '.manager-mode/INSTALL_MARKER').unlink()
        before = (self.run / 'record.json').read_bytes()
        with self.assertRaises(RuntimeError):
            installer_core.upgrade(self.moved)
        self.assertEqual((self.run / 'record.json').read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
