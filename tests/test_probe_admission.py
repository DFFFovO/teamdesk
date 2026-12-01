from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock

from tools import probe_admission as probe

MODEL = "workbuddy/deepseek-v4.1-flash"


def fake_agent(root, *, grant, run_id, task_id, read_files, write_files, timeout):
    assert set(read_files) == set(probe.FILES) and write_files == (probe.INPUT,)
    assert set(p.name for p in root.iterdir()) == set(read_files)
    assert 0 < timeout <= probe.MAX_SECONDS
    (root / probe.INPUT).write_text("def normalize_label(value):\n    return value.strip().lower()\n",
                                    encoding="utf-8")
    reply = dict(schema_version="1.0", task_id=task_id, run_id=run_id, agent="WorkBuddy",
                 model=grant.model, status="completed", summary="合成代码已写入", artifacts=[probe.INPUT],
                 verification=dict(commands=[], evidence=[], tests_passed=None, tests_failed=None),
                 questions=[], risks=[], next_actions=[])
    return probe.ProbeObservation(run_id, MODEL, "workbuddy", "account-a", 1, 1, "test-only",
                                  (probe.INPUT,), json.dumps(reply))


class ProbeAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.grant = probe.ProbeGrant(MODEL, "workbuddy", frozenset(("account-a",)),
                                      time.time() + 60, 2, 10, True, True, True, cli_entitled=True)
        self.backend = Mock()
        self.backend.reserve.return_value = self.grant
        self.backend.execute.side_effect = fake_agent
        self.backend.check.return_value = 0
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.area = Path(temp.name)

    def test_first_probe_needs_no_preexisting_native_identity(self):
        result = probe.run_probe(MODEL, self.backend, directory=self.area)
        self.assertEqual((result["level"], result["account"]), (1, "account-a"))
        self.assertEqual(len(result["artifact"][probe.INPUT]), 64)
        self.backend.execute.assert_called_once()
        self.backend.check.assert_called_once()
        self.assertEqual(list(self.area.iterdir()), [])

    def test_unproved_preconditions_never_execute(self):
        for fields in ({"accounts": frozenset()}, {"no_overage": False}, {"exact_route_only": False},
                       {"isolated_io": False}, {"cli_entitled": False}, {"expires_at": 0}, {"spending_limit": True},
                       {"model": "gpt"}, {"provider": "other"}):
            with self.subTest(fields=fields):
                self.backend.reserve.return_value = replace(self.grant, **fields)
                with self.assertRaises(probe.ProbeDenied):
                    probe.run_probe(MODEL, self.backend, directory=self.area)
        self.backend.execute.assert_not_called()

    def test_forbidden_model_rejected_before_reservation(self):
        with self.assertRaises(probe.ProbeDenied):
            probe.run_probe("gpt", self.backend, directory=self.area)
        self.backend.reserve.assert_not_called()

    def test_unexpected_account_and_model_do_not_pass(self):
        for fields in ({"account": "account-b"}, {"model": "gpt"}, {"provider": "other"},
                       {"spent": 11}, {"request_count": 3}, {"native_trace_id": ""}):
            with self.subTest(fields=fields):
                self.backend.execute.side_effect = lambda *a, **kw: replace(fake_agent(*a, **kw), **fields)
                with self.assertRaises(probe.ProbeDenied):
                    probe.run_probe(MODEL, self.backend, directory=self.area)
        self.backend.check.assert_not_called()

    def test_changes_to_test_or_unlisted_files_block_handoff(self):
        for name in (probe.TEST, "extra.py"):
            def changed(root, **kwargs):
                result = fake_agent(root, **kwargs)
                (root / name).write_text("unexpected")
                return result
            with self.subTest(name=name), self.assertRaises(probe.ProbeDenied):
                self.backend.execute.side_effect = changed
                probe.run_probe(MODEL, self.backend, directory=self.area)
        self.backend.check.assert_not_called()

    def test_failed_independent_test_is_not_retried(self):
        self.backend.check.return_value = 1
        with self.assertRaises(probe.ProbeDenied):
            probe.run_probe(MODEL, self.backend, directory=self.area)
        self.backend.execute.assert_called_once()
