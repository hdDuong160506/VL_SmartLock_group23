"""Bridge regression tests: nested build workspace reuses parent runtime."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

KIT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(KIT / '.manager-mode/scripts'))
import bridge_core
import git_guard
import harness
import installer_core


def git(cwd: Path, *args, allow=(0,)):
    p = subprocess.run(['git', *args], cwd=cwd, capture_output=True, encoding='utf-8', errors='replace')
    if p.returncode not in allow:
        raise AssertionError(f'git {args} returned {p.returncode}: {p.stdout} / {p.stderr}')
    return p


class ChildBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'SmartLock'
        self.root.mkdir()
        self.child = self.root / 'firmware'
        self.child.mkdir()
        (self.child / 'AGENTS.md').write_text('Firmware personal instructions – tiếng Việt\n', encoding='utf-8')
        (self.child / 'platformio.ini').write_text('[env:test]\nplatform = native\n', encoding='utf-8')
        installer_core.install(self.root)
        cfg = self.root / '.manager-mode/config.json'
        obj = json.loads(cfg.read_text(encoding='utf-8'))
        obj['worker_argv'] = [sys.executable]
        cfg.write_text(json.dumps(obj, indent=2), encoding='utf-8')

    def _bridge(self, *args):
        return subprocess.run([sys.executable, '-B', str(self.child / '.manager-bridge/bridge.py'), *args],
                              cwd=self.child, capture_output=True, encoding='utf-8', errors='replace')

    def test_install_bridge_recognizes_parent_from_child(self):
        bridge_core.install_bridge(self.root, 'firmware')
        self.assertFalse((self.child / '.manager-mode').exists())
        self.assertEqual(bridge_core.get_bridges(self.root), ['firmware'])
        self.assertIn('Firmware personal instructions', (self.child / 'AGENTS.md').read_text(encoding='utf-8'))
        locate = self._bridge('locate')
        self.assertEqual(locate.returncode, 0, locate.stderr)
        self.assertEqual(json.loads(locate.stdout)['parent'], str(self.root))
        self.assertEqual(json.loads(self._bridge('doctor').stdout)['bridges'], ['firmware'])
        self.assertEqual(json.loads(self._bridge('status').stdout)['worker_calls'], 0)

    def test_parent_rename_child_bridge_remains_functional(self):
        bridge_core.install_bridge(self.root, 'firmware')
        renamed = self.root.with_name('ĐổiTên_SmartLock_日本')
        self.root.rename(renamed)
        self.root = renamed
        self.child = renamed / 'firmware'
        self.assertEqual(json.loads(self._bridge('locate').stdout)['parent'], str(renamed))
        self.assertEqual(json.loads(self._bridge('status').stdout)['project'], str(renamed))

    def test_uninstall_restores_only_managed_block(self):
        before = (self.child / 'AGENTS.md').read_bytes()
        bridge_core.install_bridge(self.root, 'firmware')
        with self.assertRaisesRegex(RuntimeError, 'Child Bridges still installed'):
            installer_core.uninstall(self.root)
        bridge_core.uninstall_bridge(self.root, 'firmware')
        self.assertEqual((self.child / 'AGENTS.md').read_bytes(), before)
        self.assertFalse((self.child / '.manager-bridge').exists())
        self.assertFalse((self.root / '.manager-mode/bridges.json').exists())
        installer_core.uninstall(self.root)

    def test_invalid_child_and_non_utf8_instructions_fail_closed(self):
        for path in ('../somewhere', '/tmp', 'C:/Windows', 'firmware/../node-red', ''):
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                bridge_core.install_bridge(self.root, path)
        original = b'cp1252:\x93legacy\x94'
        (self.child / 'AGENTS.md').write_bytes(original)
        with self.assertRaisesRegex(RuntimeError, 'UTF-8'):
            bridge_core.install_bridge(self.root, 'firmware')
        self.assertEqual((self.child / 'AGENTS.md').read_bytes(), original)
        self.assertFalse((self.child / '.manager-bridge').exists())

    def test_job_test_workdir_and_platformio_allowed(self):
        bridge_core.install_bridge(self.root, 'firmware')
        path = self.root / '.manager-mode/jobs/build.json'
        path.write_text(json.dumps({'id': 'build', 'spec': 'implement sample',
            'expected': ['firmware/src/sample.cpp'], 'allowed': ['firmware/src/sample.cpp'],
            'test_workdir': 'firmware', 'tests': [['pio', 'run']]}), encoding='utf-8')
        # Upgraded projects preserve their user-defined allowlist, so the test
        # must set up its OWN fixture instead of assuming `pio` is permitted.
        cfg_path = self.root / '.manager-mode/config.json'
        cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
        cfg['test_executables'] = [e for e in cfg.get('test_executables', [])
                                   if e.casefold() != 'pio']
        cfg_path.write_text(json.dumps(cfg, indent=2), encoding='utf-8')
        with self.assertRaisesRegex(harness.HarnessError, 'not in allowlist'):
            harness.preview(self.root, '.manager-mode/jobs/build.json')
        cfg['test_executables'].append('pio')
        cfg_path.write_text(json.dumps(cfg, indent=2), encoding='utf-8')
        preview = self._bridge('preview', '--job', '.manager-mode/jobs/build.json')
        self.assertEqual(preview.returncode, 0, preview.stderr)
        data = json.loads(preview.stdout)
        self.assertEqual(data['test_workdir'], 'firmware')
        self.assertEqual(data['project'], str(self.root))
        # Nonexistent or escaping test roots must be blocked before calling Worker.
        for value in ('../outside', 'not-exist', 'firmware/..'):
            data = json.loads(path.read_text(encoding='utf-8'))
            data['test_workdir'] = value
            path.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaises(harness.HarnessError):
                harness.preview(self.root, '.manager-mode/jobs/build.json')

    def test_only_child_test_runs_in_build_root(self):
        bridge_core.install_bridge(self.root, 'firmware')
        fake = Path(self.tmp.name) / 'fake_worker.py'
        fake.write_text('''import pathlib, json, re, sys, os\nprompt=sys.argv[sys.argv.index('-p')+1]\npaths=json.loads(re.search(r'REQUIRED changed files: (\\[[^\\n]*\\])',prompt).group(1))\np=pathlib.Path.cwd()/paths[0]\np.parent.mkdir(parents=True,exist_ok=True)\np.write_text('ok = True\\n',encoding='utf-8')\nlog=pathlib.Path(os.environ['FAKE_LOGS']);log.mkdir(exist_ok=True)\n(log/'cli-fake.log').write_text('auto-approving file write "Edit" approved=true',encoding='utf-8')\nprint(json.dumps({'status':'SUCCESS','response':json.dumps({'status':'SUCCESS','files':paths})}))\n''', encoding='utf-8')
        logs = Path(self.tmp.name) / 'logs'
        cfgp = self.root / '.manager-mode/config.json'
        cfg = json.loads(cfgp.read_text(encoding='utf-8'))
        cfg['worker_argv'] = [sys.executable, str(fake)]
        cfg['log_directory'] = str(logs)
        cfgp.write_text(json.dumps(cfg), encoding='utf-8')
        job = {'id': 'nested-real-run', 'spec': 'write sample', 'expected': ['firmware/src/new.py'],
               'allowed': ['firmware/src/new.py'], 'test_workdir': 'firmware',
               'tests': [['python', '-c', "import pathlib; assert pathlib.Path('platformio.ini').is_file(); assert pathlib.Path('src/new.py').is_file()"]]}
        jobp = self.root / '.manager-mode/jobs/new.json'
        jobp.write_text(json.dumps(job), encoding='utf-8')
        with mock.patch.dict(os.environ, {'FAKE_LOGS': str(logs)}):
            proc = self._bridge('run', '--job', '.manager-mode/jobs/new.json', '--execute')
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        record = json.loads(proc.stdout)
        self.assertEqual(record['status'], 'PASS')
        self.assertEqual(record['tests'][0]['cwd'], 'firmware')
        self.assertEqual(record['delivery']['decision'], 'ACCEPT')
        self.assertEqual(len(harness._history(self.root)), 1)

    @unittest.skipUnless(shutil.which('git'), 'needs Git CLI')
    def test_bridge_git_ignore_hooks_and_remove(self):
        # Set Git up BEFORE Harness install, parent and child share one repository.
        installer_core.uninstall(self.root)
        git(self.root, 'init', '-q')
        git(self.root, 'config', 'user.email', 'test@example.invalid')
        git(self.root, 'config', 'user.name', 'Harness Tests')
        installer_core.install(self.root)
        bridge_core.install_bridge(self.root, 'firmware')
        self.assertTrue(git_guard.status_bridge(self.root, self.child)['protected'])
        self.assertEqual(git(self.root, 'check-ignore', '--', 'firmware/.manager-bridge/bridge.py').returncode, 0)
        self.assertEqual(git(self.root, 'check-ignore', '--', 'firmware/AGENTS.md').returncode, 0)
        git(self.root, 'add', '-f', 'firmware/.manager-bridge/bridge.py')
        blocked = git(self.root, 'commit', '-m', 'bad-bridge', allow=(1,))
        self.assertIn('BLOCKED', blocked.stderr)
        git(self.root, 'reset', '--', 'firmware/.manager-bridge/bridge.py')
        bridge_core.uninstall_bridge(self.root, 'firmware')
        self.assertIsNotNone(git_guard.status(self.root)['protected'])
        self.assertTrue(git_guard.status(self.root)['protected'])
        self.assertEqual(git(self.root, 'check-ignore', '--', 'firmware/AGENTS.md', allow=(0,1)).returncode, 1)

    @unittest.skipUnless(shutil.which('git'), 'needs Git CLI')
    def test_nested_git_rejected_without_overwriting_hooks(self):
        installer_core.uninstall(self.root)
        git(self.root, 'init', '-q')
        git(self.root, 'config', 'user.email', 'test@example.invalid')
        git(self.root, 'config', 'user.name', 'Harness Tests')
        installer_core.install(self.root)
        git(self.child, 'init', '-q')
        with self.assertRaisesRegex(git_guard.GitGuardError, 'Nested Git repository'):
            bridge_core.install_bridge(self.root, 'firmware')
        self.assertFalse((self.child / '.manager-bridge').exists())


    @unittest.skipUnless(shutil.which('git'), 'needs Git CLI')
    def test_git_init_after_bridge_install_then_protects_both(self):
        bridge_core.install_bridge(self.root, 'firmware')
        git(self.root, 'init', '-q')
        git(self.root, 'config', 'user.email', 'test@example.invalid')
        git(self.root, 'config', 'user.name', 'Harness Tests')
        self.assertFalse(git_guard.status(self.root)['protected'])
        self.assertFalse(git_guard.status_bridge(self.root, self.child)['protected'])
        installer_core.git_protect(self.root)
        self.assertTrue(git_guard.status_bridge(self.root, self.child)['protected'])
        self.assertEqual(self._bridge('doctor').returncode, 0)

    @unittest.skipUnless(shutil.which('git'), 'needs Git CLI')
    def test_parent_installed_inside_outer_repo_archives_outside_git(self):
        installer_core.uninstall(self.root)
        outer = Path(self.tmp.name) / 'outer-git-root'
        outer.mkdir()
        newroot = outer / self.root.name
        self.root.rename(newroot)
        self.root = newroot
        self.child = newroot / 'firmware'
        git(outer, 'init', '-q')
        git(outer, 'config', 'user.email', 'test@example.invalid')
        git(outer, 'config', 'user.name', 'Harness Tests')
        installer_core.install(self.root)
        # A clean install followed by upgrade may require zero changed files.
        # Force one safe managed-file change to exercise the backup destination.
        managed = self.root / '.manager-mode/PLAYBOOK.md'
        managed.write_text('old bundled content', encoding='utf-8')
        installer_core.upgrade(self.root)
        # Repo root is outer; archives must not be nested beneath it.
        archive = [a for a in outer.parent.glob('SmartLock.ai-manager-upgrade-backup-*') if a.is_dir()]
        self.assertTrue(archive)
        self.assertFalse(any(a.is_relative_to(outer) for a in archive))


if __name__ == '__main__':
    unittest.main()
