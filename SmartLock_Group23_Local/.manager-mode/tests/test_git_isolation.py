"""Real Git subprocess tests for project-scoped harness isolation."""
from __future__ import annotations
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HERE / '.manager-mode/scripts'))
import git_guard
import installer_core
import harness


def git(at: Path, *args: str, allowed=(0,)) -> subprocess.CompletedProcess:
    p = subprocess.run(['git', *args], cwd=at, capture_output=True, text=True,
                       encoding='utf-8', errors='replace')
    if p.returncode not in allowed:
        raise AssertionError(f"git {' '.join(args)} expected {allowed}, got {p.returncode}: {p.stdout} {p.stderr}")
    return p


@unittest.skipUnless(shutil.which('git'), 'git required for Git isolation tests')
class GitIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.parent = Path(self.temp.name)
        self.project = self.parent / 'repo'
        self.project.mkdir()
        git(self.project, 'init', '-q')
        git(self.project, 'config', 'user.email', 'test@example.invalid')
        git(self.project, 'config', 'user.name', 'Harness Test')
        # Source install must not read existing project history.
        installer_core.install(self.project)

    def test_git_exclude_and_verify(self):
        report = git_guard.status(self.project)
        self.assertTrue(report['protected'], report)
        ignored = git(self.project, 'check-ignore', '--', 'AGENTS.md', '.manager-mode/scripts/harness.py',
                      '.agents/skills/ai-manager/SKILL.md')
        self.assertEqual(len(ignored.stdout.splitlines()), 3)
        # `agy` may be installed on the user's machine. Make this negative
        # doctor check deterministic with a guaranteed absent local executable.
        cfg_path = self.project / '.manager-mode/config.json'
        cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
        cfg['worker_argv'] = [str(self.project / 'not-installed-test-worker.exe')]
        cfg_path.write_text(json.dumps(cfg, indent=2), encoding='utf-8')
        self.assertEqual(harness.doctor(self.project), 3)
        self.assertTrue(git_guard.status(self.project)['protected'])

    def test_normal_project_file_commits(self):
        (self.project / 'hello.txt').write_text('hello', encoding='utf-8')
        git(self.project, 'add', 'hello.txt')
        git(self.project, 'commit', '-m', 'safe', '-q')
        self.assertEqual(git(self.project, 'ls-files').stdout.strip(), 'hello.txt')

    def test_force_stage_runtime_blocked_by_precommit(self):
        git(self.project, 'add', '-f', '.manager-mode/scripts/harness.py')
        denied = git(self.project, 'commit', '-m', 'oops', allowed=(1,))
        self.assertIn('BLOCKED', denied.stderr)

    def test_force_stage_agents_blocked_by_precommit(self):
        git(self.project, 'add', '-f', 'AGENTS.md')
        denied = git(self.project, 'commit', '-m', 'oops', allowed=(1,))
        self.assertIn('AGENTS.md', denied.stderr)

    def test_pre_push_blocks_bypassed_commit(self):
        (self.project / 'clean.txt').write_text('fine', encoding='utf-8')
        git(self.project, 'add', 'clean.txt')
        git(self.project, 'commit', '-m', 'clean', '-q')
        remote = self.parent / 'remote.git'
        git(self.parent, 'init', '--bare', '-q', str(remote))
        git(self.project, 'remote', 'add', 'origin', str(remote))
        git(self.project, 'push', '-u', 'origin', 'HEAD:refs/heads/main')
        git(self.project, 'add', '-f', '.manager-mode/config.json')
        # Deliberately bypass commit hook; push must still detect the forbidden commit.
        git(self.project, '-c', 'core.hooksPath=/dev/null', 'commit', '-m', 'bad', '-q')
        denied = git(self.project, 'push', 'origin', 'HEAD:refs/heads/main', allowed=(1,))
        self.assertIn('BLOCKED push', denied.stderr)

    def test_uninstall_removes_only_owned_local_git_files(self):
        before = git_guard.repo_info(self.project)
        exclude = before['exclude']
        initial_exclude = exclude.read_bytes()
        exclude.write_bytes(b'# user pattern\n*.local.tmp\n' + initial_exclude)
        installer_core.uninstall(self.project)
        self.assertEqual(exclude.read_bytes(), b'# user pattern\n*.local.tmp\n' + initial_exclude.replace(git_guard._block(''), b''))
        for name in ('pre-commit', 'pre-push', 'ai-manager-git-guard.py'):
            self.assertFalse((before['hooks'] / name).exists())
        self.assertFalse((self.project / 'AGENTS.md').exists())

    def test_uninstall_then_install_again(self):
        installer_core.uninstall(self.project)
        installer_core.install(self.project)
        self.assertTrue(git_guard.status(self.project)['protected'])

    def test_rejects_existing_user_hook_without_touching_it(self):
        installer_core.uninstall(self.project)
        hooks = git_guard.repo_info(self.project)['hooks']
        hook = hooks / 'pre-commit'
        hook.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        with self.assertRaises(git_guard.GitGuardError):
            installer_core.install(self.project)
        self.assertEqual(hook.read_text(encoding='utf-8'), '#!/bin/sh\nexit 0\n')
        self.assertFalse((self.project / '.manager-mode').exists())

    def test_tracked_agents_fails_closed(self):
        installer_core.uninstall(self.project)
        (self.project / 'AGENTS.md').write_text('User instructions', encoding='utf-8')
        git(self.project, 'add', 'AGENTS.md')
        git(self.project, 'commit', '-m', 'rules', '-q')
        with self.assertRaises(git_guard.GitGuardError):
            installer_core.install(self.project)
        self.assertEqual((self.project / 'AGENTS.md').read_text(encoding='utf-8'), 'User instructions')

    def test_upgrade_from_current_kit_keeps_repo_protection(self):
        installer_core.upgrade(self.project)
        self.assertTrue(git_guard.status(self.project)['protected'])
        installer_core.upgrade(self.project)
        self.assertTrue(git_guard.status(self.project)['protected'])

    def test_nested_project_only_ignores_nested_paths(self):
        installer_core.uninstall(self.project)
        nested = self.project / 'nested'
        installer_core.install(nested)
        report = git_guard.status(nested)
        self.assertTrue(report['protected'])
        self.assertEqual(report['prefix'], 'nested')
        (self.project / 'AGENTS.md').write_text('other instructions', encoding='utf-8')
        self.assertNotEqual(git(self.project, 'check-ignore', 'AGENTS.md', allowed=(0,1)).returncode, 0)
        self.assertEqual(git(self.project, 'check-ignore', 'nested/AGENTS.md').returncode, 0)
        installer_core.uninstall(nested)

    def test_git_init_after_install_requires_protection(self):
        installer_core.uninstall(self.project)
        fresh = self.parent / 'fresh'
        installer_core.install(fresh)
        self.assertIsNone(git_guard.status(fresh)['protected'])
        git(fresh, 'init', '-q')
        self.assertFalse(git_guard.status(fresh)['protected'])
        with self.assertRaises(harness.HarnessError):
            harness.execute(fresh, '.manager-mode/jobs/EXAMPLE.json')
        installer_core.git_protect(fresh)
        self.assertTrue(git_guard.status(fresh)['protected'])


if __name__ == '__main__':
    unittest.main()
