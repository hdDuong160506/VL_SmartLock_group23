"""Regression tests for UTF-8 I/O, Windows legacy consoles and Unicode projects.

These checks do not call Antigravity or modify an actual user's project.
"""
from __future__ import annotations

import ast
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

KIT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(KIT / '.manager-mode' / 'scripts'))
import gate
import harness
import installer_core
import git_guard


class EncodingPortabilityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='harness-utf8-')
        self.addCleanup(self.temporary.cleanup)
        self.parent = Path(self.temporary.name)
        self.project = self.parent / 'Dự án_日本語_🚀'

    def test_all_first_party_text_paths_explicitly_use_utf8(self):
        # Static guard: no new regression from default Windows CP1252 file I/O.
        files = list((KIT / '.manager-mode').rglob('*.py'))
        if (KIT / 'install.py').is_file():
            files.append(KIT / 'install.py')
        for file in files:
            if '__pycache__' in file.parts:
                continue
            tree = ast.parse(file.read_text(encoding='utf-8'), filename=str(file))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                if node.func.attr in {'read_text', 'write_text'}:
                    kwargs = {kw.arg: kw.value for kw in node.keywords}
                    self.assertIn('encoding', kwargs, f'{file}:{node.lineno} must specify text encoding')
                    self.assertIsNotNone(kwargs['encoding'])
                if node.func.attr == 'open' and (not node.args or not isinstance(node.args[0], ast.Constant)
                                                 or 'b' not in str(node.args[0].value)):
                    self.assertIn('encoding', {kw.arg for kw in node.keywords},
                                  f'{file}:{node.lineno} must specify text encoding for open()')

    def test_utf8_existing_agents_and_unicode_folder_survive_install_and_uninstall(self):
        self.project.mkdir()
        before = '# Quy tắc riêng của dự án – 日本語 🚀\n'
        (self.project / 'AGENTS.md').write_text(before, encoding='utf-8')
        installer_core.install(self.project)
        self.assertIn(before, (self.project / 'AGENTS.md').read_text(encoding='utf-8'))
        self.assertEqual(harness.status(self.project), 0)
        installer_core.upgrade(self.project)
        installer_core.uninstall(self.project)
        self.assertEqual((self.project / 'AGENTS.md').read_text(encoding='utf-8'), before)

    def test_install_does_not_touch_non_utf8_agents(self):
        self.project.mkdir()
        legacy = self.project / 'AGENTS.md'
        content = b'# project legacy cp1252: \x93internal\x94\n'
        legacy.write_bytes(content)
        with self.assertRaisesRegex(RuntimeError, 'not valid UTF-8'):
            installer_core.install(self.project)
        self.assertEqual(legacy.read_bytes(), content)
        self.assertFalse((self.project / '.manager-mode').exists())

    def test_upgrade_does_not_touch_non_utf8_agents_or_history(self):
        installer_core.install(self.project)
        cfg = self.project / '.manager-mode/config.json'
        cfg_before = cfg.read_bytes()
        legacy = self.project / 'AGENTS.md'
        data = legacy.read_bytes() + b'\x93legacy\x94\n'
        legacy.write_bytes(data)
        with self.assertRaisesRegex(RuntimeError, 'not valid UTF-8'):
            installer_core.upgrade(self.project)
        self.assertEqual(legacy.read_bytes(), data)
        self.assertEqual(cfg.read_bytes(), cfg_before)
        self.assertFalse(list(self.parent.glob('*.ai-manager-upgrade-backup-*')))

    def test_invalid_context_blocks_before_any_worker_or_run_record(self):
        installer_core.install(self.project)
        context = self.project / 'src' / 'notes_đặc_biệt.txt'
        context.parent.mkdir(parents=True)
        context.write_bytes(b'legacy \x93smart quotes\x94')
        job = self.project / '.manager-mode/jobs/unicode.json'
        job.write_text(json.dumps({
            'id': 'context-safety', 'spec': 'Create a module',
            'expected': ['src/new.py'], 'allowed': ['src/new.py'],
            'context_files': ['src/notes_đặc_biệt.txt'],
            'tests': [['python', '-m', 'unittest', 'discover', '-s', 'tests']],
        }, ensure_ascii=False), encoding='utf-8')
        with self.assertRaisesRegex(harness.HarnessError, 'not valid UTF-8'):
            harness.preview(self.project, '.manager-mode/jobs/unicode.json')
        with self.assertRaisesRegex(harness.HarnessError, 'not valid UTF-8'):
            harness.execute(self.project, '.manager-mode/jobs/unicode.json')
        self.assertFalse((self.project / '.manager-mode/runs').exists())

    def test_malformed_utf8_config_is_rejected_before_running_worker(self):
        installer_core.install(self.project)
        cfg = self.project / '.manager-mode/config.json'
        content = b'{"worker_argv": ["agy"], "memo": "bad \x93 byte"}'
        cfg.write_bytes(content)
        with self.assertRaisesRegex(harness.HarnessError, 'Cannot read JSON'):
            harness.doctor(self.project)
        self.assertEqual(cfg.read_bytes(), content)
        self.assertFalse((self.project / '.manager-mode/runs').exists())

    def test_unicode_artifact_path_is_valid_and_gate_verifies_sha(self):
        self.project.mkdir()
        target = self.project / 'src' / 'đếm_测试_🚀.py'
        target.parent.mkdir()
        self.assertTrue(gate.valid_relative_path(self.project, 'src/đếm_测试_🚀.py'))
        before = gate.snapshot(self.project)
        target.write_text('answer = 42\n', encoding='utf-8')
        after = gate.snapshot(self.project)
        files = ['src/đếm_测试_🚀.py']
        cli = json.dumps({'status': 'SUCCESS', 'response': json.dumps({'status': 'SUCCESS', 'files': files}, ensure_ascii=False)}, ensure_ascii=False)
        result = gate.evaluate_delivery(root=self.project, before=before, after=after, expected=files,
                                        allowed=files, exit_code=0, stdout=cli, stderr='',
                                        evidence={'approved_edit': True, 'log_correlated': True, 'denied': False})
        self.assertEqual(result['decision'], 'ACCEPT', result)

    def test_cp1252_console_install_doctor_status_uninstall(self):
        # Force legacy console output regardless of host OS default and ensure
        # project path / JSON remain usable without changing system settings.
        env = {**os.environ, 'PYTHONIOENCODING': 'cp1252:strict', 'PYTHONUTF8': '0'}
        def run(cmd: list[str], cwd: Path):
            proc = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True)
            self.assertEqual(proc.returncode, 0,
                             (proc.stdout + proc.stderr).decode('cp1252', 'replace'))
            return proc.stdout.decode('cp1252', 'strict')
        run([sys.executable, str(KIT / '.manager-mode/scripts/installer_core.py'), 'install', '--target', str(self.project)], KIT)
        config = self.project / '.manager-mode/config.json'
        cfg = json.loads(config.read_text(encoding='utf-8'))
        cfg['worker_argv'] = [sys.executable]
        config.write_text(json.dumps(cfg), encoding='utf-8')
        runtime = self.project / '.manager-mode/scripts/harness.py'
        result = json.loads(run([sys.executable, str(runtime), 'doctor'], self.project))
        self.assertEqual(result['project'], str(self.project))
        self.assertTrue(result['worker_found'])
        status = json.loads(run([sys.executable, str(runtime), 'status'], self.project))
        self.assertEqual(status['project'], str(self.project))
        run([sys.executable, str(KIT / '.manager-mode/scripts/installer_core.py'), 'uninstall', '--target', str(self.project)], KIT)
        self.assertFalse((self.project / '.manager-mode').exists())

    def test_child_python_io_is_forced_to_utf8_only_in_child_environment(self):
        original = os.environ.get('PYTHONIOENCODING')
        child = harness._child_environment()
        self.assertEqual(child['PYTHONIOENCODING'], 'utf-8')
        self.assertEqual(child['PYTHONUTF8'], '1')
        self.assertEqual(os.environ.get('PYTHONIOENCODING'), original)
        result = subprocess.run([sys.executable, '-c', "print('Tiếng Việt 日本語 🚀')"],
                                env={**child, 'PYTHONIOENCODING': 'utf-8:strict'},
                                capture_output=True, check=True)
        self.assertEqual(result.stdout.decode('utf-8').strip(), 'Tiếng Việt 日本語 🚀')

    def test_longish_nested_unicode_project_can_be_renamed(self):
        target = self.parent / ('dự_án_' + 'x'*44) / ('nhóm_' + 'y'*44) / '中_日本'
        # Supports ordinary long names on Windows without requiring registry-level long paths.
        try:
            target.mkdir(parents=True, exist_ok=False)
        except OSError as exc:
            self.skipTest(f'Host filesystem rejects this path: {exc}')
        installer_core.install(target)
        renamed = target.with_name('đổi_tên_日本')
        target.rename(renamed)
        self.assertEqual(harness.status(renamed), 0)
        installer_core.upgrade(renamed)
        self.assertEqual(harness._history(renamed), [])

    @unittest.skipUnless(shutil.which('git'), 'git required for Unicode Git checks')
    def test_git_isolation_inside_unicode_folder(self):
        self.project.mkdir()
        def git(*args: str, expected=0):
            result = subprocess.run(['git', *args], cwd=self.project,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(result.returncode, expected,
                             result.stderr.decode('utf-8', 'replace'))
            return result
        git('init', '-q')
        git('config', 'user.email', 'test@example.invalid')
        git('config', 'user.name', 'Harness UTF-8')
        installer_core.install(self.project)
        self.assertTrue(git_guard.status(self.project)['protected'])
        tracked = self.project / 'tên_测试_🚀.txt'
        tracked.write_text('nội dung có dấu', encoding='utf-8')
        git('add', tracked.name)
        git('commit', '-m', 'source Unicode', '-q')
        git('add', '-f', '.manager-mode/config.json')
        result = subprocess.run(['git', 'commit', '-m', 'forbidden'], cwd=self.project,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'BLOCKED', result.stderr)
        self.assertTrue(git_guard.status(self.project)['protected'])


if __name__ == '__main__':
    unittest.main()
