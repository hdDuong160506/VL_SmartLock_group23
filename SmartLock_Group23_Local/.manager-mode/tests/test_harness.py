import json
import os
from pathlib import Path
from unittest import mock
import tempfile
import sys
import unittest

KIT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(KIT / '.manager-mode' / 'scripts'))
import installer_core as install
import harness

FAKE_AGY = r'''
import json, os, pathlib, re, sys
p = sys.argv[sys.argv.index('-p') + 1]
expected = json.loads(re.search(r'REQUIRED changed files: (\[[^\n]*\])', p).group(1))
root = pathlib.Path.cwd()
mode = os.environ.get('FAKE_MODE', 'OK')
if mode != 'MISSING':
    f = root / expected[0]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text('def greet():\n    return "hello"\n', encoding='utf-8')
if mode == 'SCOPE':
    (root / 'unauthorized.txt').write_text('violation', encoding='utf-8')
logdir = pathlib.Path(os.environ['FAKE_LOG_DIR'])
logdir.mkdir(parents=True, exist_ok=True)
log = logdir / 'cli-fake-session.log'
if mode == 'DENIED':
    log.write_text('soft-denying tool confirmation approved=false', encoding='utf-8')
else:
    log.write_text('auto-approving file write "Edit" approved=true', encoding='utf-8')
print(json.dumps({'status':'SUCCESS','response':json.dumps({'status':'SUCCESS','files':expected})}))
'''

TEST_CODE = r'''
import unittest
from pathlib import Path

class TestGreeting(unittest.TestCase):
    def test_exists(self):
        p = Path('src/hello.py')
        self.assertTrue(p.exists())
        self.assertIn('def greet', p.read_text(encoding='utf-8'))
'''

class HarnessUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'project'
        self.root.mkdir()
        (self.root / 'AGENTS.md').write_text('# Original project policy\n', encoding='utf-8')
        install.install(self.root)
        self.fake = self.root / 'fake_agy.py'
        self.fake.write_text(FAKE_AGY, encoding='utf-8')
        (self.root / 'tests').mkdir()
        (self.root / 'tests' / 'test_hello.py').write_text(TEST_CODE, encoding='utf-8')
        self.log_dir = Path(self.tmp.name) / 'logs'
        cfg_path = self.root / '.manager-mode' / 'config.json'
        cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
        cfg.update({'worker_argv': [sys.executable, str(self.fake)], 'log_directory': str(self.log_dir),
                    'max_calls_per_task': 1})
        cfg_path.write_text(json.dumps(cfg), encoding='utf-8')
        self.job_path = self.root / '.manager-mode/jobs/hello.json'
        self.job_path.write_text(json.dumps({'id':'hello-task', 'spec':'Create a greeting function',
            'expected':['src/hello.py'], 'allowed':['src/hello.py'], 'context_files':[],
            'tests': [[sys.executable if os.name != 'nt' else 'python', '-m', 'unittest', 'discover', '-s', 'tests', '-v']]}), encoding='utf-8')
        # Test binary allowlist expects basename 'python', not a full absolute interpreter path.
        data = json.loads(self.job_path.read_text(encoding='utf-8'))
        data['tests'] = [['python','-m','unittest','discover','-s','tests','-v']]
        self.job_path.write_text(json.dumps(data), encoding='utf-8')
        self.env = mock.patch.dict(os.environ, {'FAKE_LOG_DIR': str(self.log_dir)}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)

    def _run(self, mode='OK'):
        with mock.patch.dict(os.environ, {'FAKE_MODE': mode}, clear=False):
            return harness.execute(self.root, '.manager-mode/jobs/hello.json')

    def _record(self):
        records = list((self.root / '.manager-mode/runs').glob('*/record.json'))
        self.assertEqual(len(records), 1)
        return json.loads(records[0].read_text(encoding='utf-8'))

    def test_preview_no_calls(self):
        self.assertEqual(harness.preview(self.root, '.manager-mode/jobs/hello.json'), 0)
        self.assertEqual(harness._history(self.root), [])

    def test_accept_real_files_and_test(self):
        self.assertEqual(self._run(), 0)
        rec = self._record()
        self.assertEqual(rec['status'], 'PASS')
        self.assertEqual(rec['delivery']['reason'], 'DELIVERY_VERIFIED')
        self.assertEqual(len(rec['tests']), 1)
        run_rel = rec['run_dir']
        self.assertTrue(run_rel.startswith('.manager-mode/runs/'))
        self.assertFalse(Path(run_rel).is_absolute())
        self.assertTrue(rec['tests'][0]['log'].startswith(run_rel + '/test-'))
        self.assertTrue((self.root / rec['tests'][0]['log']).is_file())

    def test_reject_missing_file_despite_success(self):
        self.assertEqual(self._run('MISSING'), 2)
        rec = self._record()
        self.assertEqual(rec['status'], 'DELIVERY_REJECTED')
        self.assertEqual(rec['delivery']['reason'], 'MISSING_ARTIFACT')
        self.assertNotIn('tests', rec)

    def test_reject_scope_violation(self):
        self.assertEqual(self._run('SCOPE'), 2)
        self.assertEqual(self._record()['delivery']['reason'], 'SCOPE_VIOLATION')

    def test_reject_tool_denial(self):
        self.assertEqual(self._run('DENIED'), 2)
        self.assertEqual(self._record()['delivery']['reason'], 'TOOL_DENIED')

    def test_test_failure_not_pass(self):
        path = self.root / 'tests/test_hello.py'
        path.write_text('import unittest\nclass A(unittest.TestCase):\n def test_fail(self): self.assertEqual(1, 2)\n', encoding='utf-8')
        self.assertEqual(self._run(), 4)
        self.assertEqual(self._record()['status'], 'TESTS_FAILED')

    def test_budget_prevents_next_call(self):
        self.assertEqual(self._run(), 0)
        with self.assertRaises(harness.HarnessError):
            self._run()

    def test_nonempty_tests_required(self):
        data = json.loads(self.job_path.read_text(encoding='utf-8'))
        data['tests'] = []
        self.job_path.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaises(harness.HarnessError):
            harness.preview(self.root, '.manager-mode/jobs/hello.json')

    def test_protected_file_rejected_before_worker(self):
        data = json.loads(self.job_path.read_text(encoding='utf-8'))
        data['expected'] = ['tests/test_hello.py']
        data['allowed'] = ['tests/test_hello.py']
        self.job_path.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaises(harness.HarnessError):
            harness.preview(self.root, '.manager-mode/jobs/hello.json')

    def test_uninstall_preserves_existing_agents_and_archives_state(self):
        install.uninstall(self.root)
        self.assertEqual((self.root / 'AGENTS.md').read_text(encoding='utf-8').strip(), '# Original project policy')
        self.assertFalse((self.root / '.manager-mode').exists())
        backups = list(self.root.parent.glob('project.ai-manager-backup-*'))
        self.assertEqual(len(backups), 1)
        self.assertTrue((backups[0] / '.manager-mode/config.json').is_file())


if __name__ == '__main__':
    unittest.main()
