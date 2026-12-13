import json
from pathlib import Path
import tempfile
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from gate import evaluate_delivery, snapshot, valid_relative_path


class GateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'a.py').write_text('original', encoding='utf-8')
        self.before = snapshot(self.root)
        (self.root / 'a.py').write_text('changed', encoding='utf-8')
        self.after = snapshot(self.root)
        self.cli = json.dumps({'status': 'SUCCESS', 'response': json.dumps({'status': 'SUCCESS', 'files': ['a.py']})})

    def verify(self, **overrides):
        params = dict(root=self.root, before=self.before, after=self.after,
                      expected=['a.py'], allowed=['a.py'], exit_code=0, stdout=self.cli,
                      stderr='', evidence={'approved_edit': True, 'denied': False, 'log_correlated': True})
        params.update(overrides)
        return evaluate_delivery(**params)

    def test_accept(self):
        self.assertEqual(self.verify()['decision'], 'ACCEPT')

    def test_worker_reports_failure(self):
        cli = json.dumps({'status':'SUCCESS', 'response':json.dumps({'status':'FAIL','files':[]})})
        self.assertEqual(self.verify(stdout=cli)['reason'], 'WORKER_NOT_SUCCESS')

    def test_cli_success_but_missing_file(self):
        (self.root / 'a.py').unlink()
        after = snapshot(self.root)
        self.assertEqual(self.verify(after=after)['reason'], 'MISSING_ARTIFACT')

    def test_nonzero(self):
        self.assertEqual(self.verify(exit_code=1)['reason'], 'NONZERO_EXIT')

    def test_bad_json(self):
        self.assertEqual(self.verify(stdout='not-json')['reason'], 'INVALID_CLI_JSON')

    def test_duplicate_key_json(self):
        self.assertEqual(self.verify(stdout='{"status":"SUCCESS","status":"SUCCESS"}')['reason'], 'INVALID_CLI_JSON')

    def test_denied(self):
        evidence = {'approved_edit': False, 'denied': True, 'log_correlated': True}
        self.assertEqual(self.verify(evidence=evidence)['reason'], 'TOOL_DENIED')

    def test_edit_not_verified(self):
        self.assertEqual(self.verify(evidence={'approved_edit': False, 'log_correlated': False})['reason'], 'EDIT_NOT_VERIFIED')

    def test_unauthorized_change(self):
        (self.root / 'other.py').write_text('oops', encoding='utf-8')
        self.assertEqual(self.verify(after=snapshot(self.root))['reason'], 'SCOPE_VIOLATION')

    def test_unchanged(self):
        (self.root / 'a.py').write_text('original', encoding='utf-8')
        self.assertEqual(self.verify(after=snapshot(self.root))['reason'], 'UNCHANGED_ARTIFACT')

    def test_hash_incorrect(self):
        (self.root / 'a.py').write_text('tampered', encoding='utf-8')
        self.assertEqual(self.verify()['reason'], 'HASH_MISMATCH')

    def test_unsafe_windows_path(self):
        for path in ['../secret', 'C:/Temp/a.txt', '\\\\server\\share\\x', 'COM¹.txt', 'aux.txt', 'src/../x']:
            self.assertFalse(valid_relative_path(self.root, path), path)

    def test_protected_test_even_if_allowed(self):
        self.assertEqual(self.verify(expected=['test_feature.py'], allowed=['test_feature.py'])['reason'], 'PROTECTED_CHANGE')

    def test_protected_policy_even_if_allowed(self):
        self.assertEqual(self.verify(expected=['AGENTS.md'], allowed=['AGENTS.md'])['reason'], 'PROTECTED_CHANGE')

    def test_artifact_mismatch(self):
        cli = json.dumps({'status': 'SUCCESS','response':json.dumps({'status':'SUCCESS','files':['wrong.py']})})
        self.assertEqual(self.verify(stdout=cli)['reason'], 'ARTIFACT_MISMATCH')


if __name__ == '__main__':
    unittest.main()
