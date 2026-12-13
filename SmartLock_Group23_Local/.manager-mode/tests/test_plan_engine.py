"""Build Plan acceptance, constraints, DAG scheduling and runner integration."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

KIT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(KIT / '.manager-mode' / 'scripts'))
import installer_core
import plan_engine as plan
import harness
import test_harness


class PlanEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'SmartLock_Group23_Local'
        self.root.mkdir()
        (self.root / 'firmware').mkdir()
        installer_core.install(self.root)
        self.draft = self.root / 'draft.json'
        self.plan = {
            'schema': 1, 'id': 'smartlock-pilot', 'title': 'Smart Lock supervised pilot',
            'goal': 'Independent firmware and dashboard work with verified integration',
            'tasks': [
                {'id': 'firmware', 'title': 'Build MQTT firmware', 'depends_on': [],
                 'job': '.manager-mode/jobs/firmware.json',
                 'allowed': ['firmware/src/main.cpp'], 'expected': ['firmware/src/main.cpp']},
                {'id': 'dashboard', 'title': 'Dashboard Node-RED', 'depends_on': [],
                 'job': '.manager-mode/jobs/dashboard.json',
                 'allowed': ['node-red/flows.json'], 'expected': ['node-red/flows.json']},
                {'id': 'integration', 'title': 'Verify shared MQTT protocol',
                 'depends_on': ['firmware', 'dashboard'],
                 'job': '.manager-mode/jobs/integration.json',
                 'allowed': ['qa/integration.py'], 'expected': ['qa/integration.py']},
            ]
        }
        self._draft()

    def _draft(self):
        self.draft.write_text(json.dumps(self.plan, ensure_ascii=False), encoding='utf-8')

    def _create(self):
        return plan.create(self.root, 'draft.json')

    def _approve(self):
        return plan.approve(self.root, self.plan['id'], confirmed=True)

    def test_create_markdown_visible_and_needs_approval(self):
        result = self._create()
        self.assertEqual(result['status'], 'AWAITING_USER_APPROVAL')
        md = (self.root / '.manager-mode/plans/smartlock-pilot/BUILD_PLAN.md').read_text(encoding='utf-8')
        self.assertIn('Smart Lock supervised pilot', md)
        self.assertIn('AWAITING USER APPROVAL', md)
        self.assertEqual(plan.describe(self.root, 'smartlock-pilot')['schedule']['ready'], [])

    def test_plan_approval_requires_confirmation(self):
        self._create()
        with self.assertRaises(plan.PlanError):
            plan.approve(self.root, 'smartlock-pilot', confirmed=False)
        self.assertTrue(self._approve()['approved'])
        with self.assertRaises(plan.PlanError):
            self._approve()

    def test_critical_path_chooses_two_independent_tasks(self):
        self._create(); self._approve()
        result = plan.describe(self.root, 'smartlock-pilot')['schedule']
        self.assertEqual(result['ready'], ['dashboard', 'firmware'])
        self.assertEqual(result['parallel_candidates'], ['dashboard', 'firmware'])
        self.assertEqual(result['execution_policy'], 'SERIAL_SAFE_FALLBACK')
        self.assertEqual(result['statuses']['integration'], 'BLOCKED')

    def test_one_slot_fallback(self):
        self._create(); self._approve()
        result = plan.schedule(*plan._load(self.root, 'smartlock-pilot'), max_workers=1)
        self.assertEqual(len(result['parallel_candidates']), 1)
        self.assertEqual(result['deferred'][0]['reason'], 'CAPACITY_LIMIT')

    def test_scope_conflict_disallows_parallel_pair(self):
        self.plan['tasks'][1]['allowed'] = ['firmware/src/main.cpp']
        self.plan['tasks'][1]['expected'] = ['firmware/src/main.cpp']
        self._draft(); self._create(); self._approve()
        result = plan.describe(self.root, 'smartlock-pilot')['schedule']
        self.assertEqual(len(result['parallel_candidates']), 1)
        self.assertEqual(result['deferred'][0]['reason'], 'WRITE_SCOPE_CONFLICT')

    def test_cycle_rejected_without_creating_plan(self):
        self.plan['tasks'][0]['depends_on'] = ['integration']
        self._draft()
        with self.assertRaisesRegex(plan.PlanError, 'cycle'):
            self._create()
        self.assertFalse((self.root / '.manager-mode/plans/smartlock-pilot').exists())

    def test_unknown_dependency_rejected(self):
        self.plan['tasks'][0]['depends_on'] = ['missing']
        self._draft()
        with self.assertRaisesRegex(plan.PlanError, 'unknown dependency'):
            self._create()

    def test_path_traversal_and_protected_test_rejected(self):
        self.plan['tasks'][0]['allowed'] = ['../outside.py']
        self._draft()
        with self.assertRaises(plan.PlanError): self._create()
        self.plan['tasks'][0]['allowed'] = ['tests/test_firmware.py']
        self.plan['tasks'][0]['expected'] = ['tests/test_firmware.py']
        self._draft()
        with self.assertRaises(plan.PlanError): self._create()

    def test_duplicate_task_ids_casefold_rejected(self):
        self.plan['tasks'][1]['id'] = 'Firmware'
        self._draft()
        with self.assertRaisesRegex(plan.PlanError, 'Duplicate'):
            self._create()

    def test_mutating_approved_plan_blocks_everything(self):
        self._create(); self._approve()
        path = self.root / '.manager-mode/plans/smartlock-pilot/plan.json'
        changed = json.loads(path.read_text(encoding='utf-8'))
        changed['tasks'][0]['title'] = 'Unapproved silent change'
        path.write_text(json.dumps(changed), encoding='utf-8')
        with self.assertRaisesRegex(plan.PlanError, 'changed without reapproval'):
            plan.describe(self.root, 'smartlock-pilot')

    def test_standalone_job_blocked_once_plan_exists(self):
        self._create(); self._approve()
        with self.assertRaisesRegex(plan.PlanError, 'not in any plan'):
            plan.check_job(self.root, '.manager-mode/jobs/unplanned.json',
                           {'id': 'unplanned', 'expected': ['src/a.py'], 'allowed': ['src/a.py']})

    def test_unapproved_job_cannot_launch(self):
        self._create()
        job = {'id': 'firmware', 'allowed': ['firmware/src/main.cpp'], 'expected': ['firmware/src/main.cpp']}
        with self.assertRaisesRegex(plan.PlanError, 'not READY'):
            plan.check_job(self.root, '.manager-mode/jobs/firmware.json', job)

    def test_approved_scope_expansion_blocked(self):
        self._create(); self._approve()
        job = {'id': 'firmware', 'allowed': ['firmware/src/main.cpp','firmware/platformio.ini'],
               'expected': ['firmware/src/main.cpp']}
        with self.assertRaisesRegex(plan.PlanError, 'exceeds approved plan scope'):
            plan.check_job(self.root, '.manager-mode/jobs/firmware.json', job)

    def test_dependency_does_not_unlock_until_both_pass(self):
        self._create(); self._approve()
        plan.mark_running(self.root, ('smartlock-pilot', 'firmware'))
        plan.finish(self.root, ('smartlock-pilot', 'firmware'), 'PASS', 'runs/firmware')
        r = plan.describe(self.root, 'smartlock-pilot')['schedule']
        self.assertEqual(r['statuses']['integration'], 'BLOCKED')
        plan.mark_running(self.root, ('smartlock-pilot', 'dashboard'))
        plan.finish(self.root, ('smartlock-pilot', 'dashboard'), 'PASS', 'runs/dashboard')
        r = plan.describe(self.root, 'smartlock-pilot')['schedule']
        self.assertEqual(r['statuses']['integration'], 'READY')

    def test_failure_blocks_dependents_until_reviewed(self):
        self._create(); self._approve()
        plan.mark_running(self.root, ('smartlock-pilot', 'firmware'))
        plan.finish(self.root, ('smartlock-pilot', 'firmware'), 'FAILED', 'runs/failed')
        self.assertEqual(plan.describe(self.root, 'smartlock-pilot')['schedule']['statuses']['integration'], 'BLOCKED')
        with self.assertRaises(plan.PlanError):
            plan.recover_failure(self.root, 'smartlock-pilot','firmware',confirmed=False)
        plan.recover_failure(self.root, 'smartlock-pilot','firmware',confirmed=True)
        self.assertEqual(plan.describe(self.root, 'smartlock-pilot')['schedule']['statuses']['firmware'], 'READY')

    def test_revise_revokes_approval_and_preserves_completed_tasks(self):
        self._create(); self._approve()
        plan.mark_running(self.root, ('smartlock-pilot', 'firmware'))
        plan.finish(self.root, ('smartlock-pilot', 'firmware'), 'PASS', 'runs/good')
        self.plan['tasks'][1]['title'] = 'Revise dashboard layout'
        self._draft()
        changed = plan.revise(self.root, 'smartlock-pilot', 'draft.json')
        self.assertEqual(changed['revision'], 2)
        self.assertEqual(plan.describe(self.root, 'smartlock-pilot')['schedule']['statuses']['firmware'], 'PASS')
        self.assertEqual(plan.describe(self.root, 'smartlock-pilot')['approval'], 'AWAITING_USER_APPROVAL')
        self.assertTrue((self.root / '.manager-mode/plans/smartlock-pilot/plan.rev1.json').is_file())
        self.plan['tasks'][0]['title'] = 'Rewrite PASS task'
        self._draft()
        with self.assertRaisesRegex(plan.PlanError, 'completed task'):
            plan.revise(self.root, 'smartlock-pilot', 'draft.json')

    def test_lock_prevents_overlapping_runs(self):
        with plan.runner_lock(self.root):
            with self.assertRaisesRegex(plan.PlanError, 'Another worker run'):
                with plan.runner_lock(self.root): pass
        self.assertFalse((self.root / '.manager-mode/locks/worker-execution.lock').exists())

    def test_build_plan_stays_in_ignored_harness_dir(self):
        self._create()
        directory = self.root / '.manager-mode/plans/smartlock-pilot'
        self.assertTrue((directory / 'BUILD_PLAN.md').is_file())
        self.assertFalse((self.root / 'BUILD_PLAN.md').exists())
        self.assertTrue((self.root / '.manager-mode/.gitignore').is_file())

    def test_fresh_install_does_not_copy_plan_history(self):
        self._create()
        fresh = Path(self.temp.name) / 'fresh'
        fresh.mkdir()
        # Simulate reinstalling using an already-installed kit as SOURCE.
        original = installer_core.SOURCE
        try:
            installer_core.SOURCE = self.root
            installer_core.install(fresh)
        finally:
            installer_core.SOURCE = original
        self.assertFalse((fresh / '.manager-mode/plans/smartlock-pilot').exists())
        self.assertTrue((fresh / '.manager-mode/plans/EXAMPLE.json').is_file())


class PlanExecutionTests(unittest.TestCase):
    """Verify real gate/test outcomes feed plan state, without calling a real AI."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'repo'
        self.root.mkdir()
        installer_core.install(self.root)
        self.fake = self.root / 'fake_agy.py'
        self.fake.write_text(test_harness.FAKE_AGY, encoding='utf-8')
        (self.root / 'tests').mkdir()
        (self.root / 'tests/test_hello.py').write_text(test_harness.TEST_CODE, encoding='utf-8')
        cfg_path = self.root / '.manager-mode/config.json'
        cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
        self.log_dir = Path(self.temp.name) / 'logs'
        cfg.update({'worker_argv': [sys.executable, str(self.fake)], 'log_directory': str(self.log_dir)})
        cfg_path.write_text(json.dumps(cfg), encoding='utf-8')
        self.draft = self.root / 'draft.json'
        self.p = {'schema':1,'id':'pilot','title':'Pilot','goal':'Greeting demo', 'tasks': [
            {'id':'hello','title':'Hello','depends_on':[], 'job':'.manager-mode/jobs/hello.json',
             'allowed':['src/hello.py'], 'expected':['src/hello.py']} ]}
        self.draft.write_text(json.dumps(self.p), encoding='utf-8')
        plan.create(self.root, 'draft.json')
        self.job = self.root / '.manager-mode/jobs/hello.json'
        self.job.write_text(json.dumps({'id':'hello','spec':'Create a greeting function',
            'allowed':['src/hello.py'],'expected':['src/hello.py'],
            'tests':[['python','-m','unittest','discover','-s','tests','-v']]}), encoding='utf-8')
        self.env = mock.patch.dict(os.environ, {'FAKE_LOG_DIR': str(self.log_dir)}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_runner_blocks_preapproval(self):
        with self.assertRaises(plan.PlanError):
            harness.execute(self.root, '.manager-mode/jobs/hello.json')
        self.assertEqual(harness._history(self.root), [])

    def test_success_produces_pass_and_evidence(self):
        plan.approve(self.root, 'pilot', confirmed=True)
        self.assertEqual(harness.execute(self.root, '.manager-mode/jobs/hello.json'), 0)
        self.assertEqual(plan.describe(self.root, 'pilot')['schedule']['statuses']['hello'], 'PASS')
        self.assertEqual(len(harness._history(self.root)), 1)
        self.assertEqual(harness._history(self.root)[0]['delivery']['decision'], 'ACCEPT')

    def test_delivery_denial_produces_failed_task(self):
        plan.approve(self.root, 'pilot', confirmed=True)
        with mock.patch.dict(os.environ, {'FAKE_MODE': 'DENIED'}, clear=False):
            self.assertEqual(harness.execute(self.root, '.manager-mode/jobs/hello.json'), 2)
        self.assertEqual(plan.describe(self.root, 'pilot')['schedule']['statuses']['hello'], 'FAILED')

    def test_test_failure_produces_failed_task(self):
        plan.approve(self.root, 'pilot', confirmed=True)
        (self.root/'tests/test_hello.py').write_text('import unittest\nclass T(unittest.TestCase):\n def test_bad(self): self.assertEqual(1,2)\n', encoding='utf-8')
        self.assertEqual(harness.execute(self.root, '.manager-mode/jobs/hello.json'), 4)
        self.assertEqual(plan.describe(self.root, 'pilot')['schedule']['statuses']['hello'], 'FAILED')

    def test_bridge_can_forward_plan_commands_using_parent_runtime(self):
        # Bridge's own integration tests cover the dispatcher; here validate parser surface.
        self.assertEqual(harness.main(['--root', str(self.root), 'plan', 'next', '--id', 'pilot']), 0)
        self.assertEqual(harness.main(['--root', str(self.root), 'plan', 'run-next', '--id', 'pilot']), 3)


if __name__ == '__main__':
    unittest.main()

# Extra regression checks for incremental upgrades are intentionally above
# unittest.main(), because test discovery imports modules rather than executing
# them as scripts.
class PlanUpgradeRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'SmartLock_Group23_Local'
        self.root.mkdir()
        (self.root / 'firmware').mkdir()
        (self.root / 'firmware/AGENTS.md').write_text('My firmware notes\n', encoding='utf-8')
        installer_core.install(self.root)

    def test_upgrade_refreshes_child_instructions_without_deleting_own_text(self):
        import bridge_core
        bridge_core.install_bridge(self.root, 'firmware')
        child_agents = self.root / 'firmware/AGENTS.md'
        # Simulate the old v1.0.4 Bridge instructions (without planning text).
        # The split above still contains a prior managed END marker: rebuild
        # the old block structurally instead of changing the user's notes.
        old = child_agents.read_text(encoding='utf-8')
        start = old.index('## Build Plan via shared parent (v1.1)')
        end = old.index(bridge_core.END, start)
        child_agents.write_text(old[:start] + old[end:], encoding='utf-8')
        installer_core.upgrade(self.root)
        new_text = child_agents.read_text(encoding='utf-8')
        self.assertIn('My firmware notes', new_text)
        self.assertIn('## Build Plan via shared parent (v1.1)', new_text)
        self.assertTrue((self.root / '.manager-mode/scripts/plan_engine.py').is_file())
        self.assertFalse((self.root / 'BUILD_PLAN.md').exists())
        # A second upgrade must not duplicate the bridge's managed block.
        installer_core.upgrade(self.root)
        final = child_agents.read_text(encoding='utf-8')
        self.assertEqual(final.count('## Build Plan via shared parent (v1.1)'), 1)

    def test_git_does_not_stage_plan_data(self):
        import subprocess
        import shutil
        if not shutil.which('git'):
            self.skipTest('git not installed')
        # Git was initialized AFTER Harness install; activate local isolation.
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        installer_core.git_protect(self.root)
        draft = self.root / 'draft.json'
        draft.write_text(json.dumps({'schema':1,'id':'p','title':'T','goal':'G',
          'tasks':[{'id':'a','title':'A','depends_on':[],
           'job':'.manager-mode/jobs/a.json','allowed':['src/a.py'], 'expected':['src/a.py']}]}), encoding='utf-8')
        plan.create(self.root, 'draft.json')
        subprocess.run(['git', 'add', '-A'], cwd=self.root, check=True)
        names = subprocess.run(['git', 'diff', '--cached', '--name-only'], cwd=self.root,
                               stdout=subprocess.PIPE, text=True, check=True).stdout
        self.assertNotIn('.manager-mode/', names)
        self.assertNotIn('\nAGENTS.md\n', '\n' + names)
        # A user-authored file inside firmware remains normally trackable.
        self.assertIn('firmware/AGENTS.md', names)
        self.assertIn('draft.json', names)
