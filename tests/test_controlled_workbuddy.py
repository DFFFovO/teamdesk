"""通过真实看板逻辑跑离线替身。这里没有真实外部模型或账户。"""

from pathlib import Path
import json
import os
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import board
import project_memory
import runner
import store
import task_state as states
from adapters import VerifiedRoute, VerifiedWorkBuddy
from tools.probe_admission import ProbeGrant, ProbeObservation


MODEL = "workbuddy/deepseek-v4.1-flash"
ACCOUNT = "fixture-account-a"


class OfflineBackend:
    def __init__(self):
        self.route = VerifiedRoute(MODEL, frozenset({ACCOUNT}), "fixture-probe", time.time() + 90,
                                   "authorized_credits", True, True, True, True, cli_entitled=True)
        self.reserved_accounts = frozenset({ACCOUNT})
        self.calls = []
        self.child_env = None

    def verified_routes(self):
        return (self.route,)

    def reserve(self, model, *, provider):
        self.calls.append(("reserve", model, provider))
        return ProbeGrant(model, provider, self.reserved_accounts, time.time() + 20,
                          1, 5, True, True, True, cli_entitled=True)

    def execute_product(self, root, *, grant, task_id, run_id, read_files, write_files, message, process):
        self.calls.append(("execute", read_files, write_files, message))
        code = ("import os; from pathlib import Path; "
                "assert 'TEAMDESK_TEST_SECRET' not in os.environ; "
                "Path('result.txt').write_text('完成', encoding='utf-8')")
        result = process([sys.executable, "-B", "-c", code], cwd=root, env=self.child_env)
        if result.returncode:
            raise AssertionError("离线替身未写入文件")
        reply = {"schema_version": "1.0", "task_id": task_id, "run_id": run_id, "agent": "WorkBuddy",
                 "model": MODEL, "status": "completed", "summary": "离线替身已交付",
                 "artifacts": ["result.txt"], "verification": {"commands": [], "evidence": [],
                                                             "tests_passed": None, "tests_failed": None},
                 "questions": [], "risks": [], "next_actions": []}
        return ProbeObservation(run_id, MODEL, "workbuddy", ACCOUNT, 1, 1, "fixture-session",
                                ("result.txt",), json.dumps(reply))

    def run_check(self, root, *, argv, process):
        self.calls.append(("check", tuple(argv[1:])))
        return process(argv, cwd=root, env={"PYTHONDONTWRITEBYTECODE": "1"})


class ControlledWorkBuddyTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        parent = Path(temporary.name).resolve()
        self.enterContext(patch.object(store, "ROOT", parent))
        self.enterContext(patch.object(store, "DATA", None))
        store.new_project("示例")
        self.root = parent / "示例"
        (self.root / "input.txt").write_text("合成输入", encoding="utf-8")
        (self.root / "private.txt").write_text("未授权文件", encoding="utf-8")
        project_memory.save(self.root, "PROJECT", "不应出现在提示中的项目记忆",
                            source="离线夹具", trust="fact")
        self.backend = OfflineBackend()
        self.enterContext(patch.dict(runner.registry, WorkBuddy=VerifiedWorkBuddy(self.backend)))

    def card(self, **kwargs):
        data = dict(title="离线演练", brief="只处理指定输入", agent="WorkBuddy", model=MODEL, mode="write",
                    inputs=["input.txt"], outputs=["result.txt"], isolated=True,
                    checks=[["python", "-B", "-c", "from pathlib import Path; assert Path('result.txt').is_file()"]])
        return board.create_task(self.root, data | kwargs)

    def wait_done(self, ident):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            with store.db(self.root) as con:
                task = store.task(con, ident)
                if task["state"] != states.RUNNING:
                    return task
            time.sleep(.02)
        self.fail("离线派工未在限定时间内完成")

    def test_manual_non_hy4_handoff_uses_explicit_inputs_and_sandbox_checks(self):
        ident = self.card()
        with patch.dict(os.environ, {"TEAMDESK_TEST_SECRET": "synthetic-only"}):
            runner.dispatch(self.root, ident)
            row = self.wait_done(ident)
        self.assertEqual(row["state"], states.REVIEW, row["summary"])
        self.assertEqual([(item[0]) for item in self.backend.calls], ["reserve", "execute", "check"])
        _, reads, writes, prompt = self.backend.calls[1]
        self.assertEqual(reads, ("input.txt",))
        self.assertEqual(writes, ("result.txt",))
        self.assertNotIn("不应出现在提示中的项目记忆", prompt)
        self.assertNotIn("private.txt", prompt)
        self.assertNotIn(str(self.root), prompt)
        self.assertEqual((self.root / "result.txt").read_text(encoding="utf-8"), "完成")
        with store.db(self.root) as con:
            evidence = json.loads(store.run_record(con, row["current_run"])["evidence_json"])
        self.assertEqual(evidence["native_identity"]["model"], MODEL)
        self.assertEqual(evidence["native_identity"]["account"], ACCOUNT)
        self.assertEqual(evidence["dispatch_guard"]["model"], MODEL)
        self.assertFalse(evidence["dispatch_guard"]["automatic"])
        board.change({"action": "review", "project": self.root.name, "id": ident,
                      "text": "离线夹具中审查文件和工程记录"})
        self.assertEqual(self.wait_done(ident)["state"], states.COMPLETE)

    def test_test_role_and_directory_scope_cannot_reach_external_backend(self):
        (self.root / "group").mkdir()
        for args in ({"execution_role": "test_execution"}, {"read_scope": ["group"]}):
            with self.subTest(args=args):
                ident = self.card(**args)
                runner.dispatch(self.root, ident)
                row = self.wait_done(ident)
                self.assertEqual(row["state"], states.BLOCKED)
                self.assertEqual(row["current_run"], "")
        self.assertEqual(self.backend.calls, [])

    def test_automatic_start_requires_distinct_permission(self):
        ident = self.card()
        with store.db(self.root, write=True) as con:
            con.execute("UPDATE schedule_config SET automatic=1 WHERE id=1")
        runner.dispatch(self.root, ident, scheduled=True)
        row = self.wait_done(ident)
        self.assertEqual(row["state"], states.BLOCKED)
        self.assertIn("未获准自动派工", row["summary"])
        self.assertEqual(self.backend.calls, [])

    def test_unapproved_account_grant_never_executes(self):
        ident = self.card()
        self.backend.reserved_accounts = frozenset({"fixture-account-b"})
        runner.dispatch(self.root, ident)
        row = self.wait_done(ident)
        self.assertIn("账户", row["summary"])
        self.assertEqual([item[0] for item in self.backend.calls], ["reserve"])
        self.assertFalse((self.root / "result.txt").exists())

    def test_backend_cannot_pass_secret_in_child_environment(self):
        ident = self.card()
        self.backend.child_env = {"TEAMDESK_TEST_SECRET": "synthetic-only"}
        runner.dispatch(self.root, ident)
        row = self.wait_done(ident)
        self.assertEqual(row["state"], states.FAILED)
        self.assertIn("不接受额外环境变量", row["summary"])
        self.assertNotIn("synthetic-only", row["summary"])
        self.assertFalse((self.root / "result.txt").exists())
