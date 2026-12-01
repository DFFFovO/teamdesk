import hashlib
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import adapters
import board
import runner
import store
import task_state as states


class RunnerIntegrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="TeamDesk 执行集成 ")
        self.addCleanup(temporary.cleanup)
        workspace = Path(temporary.name).resolve()
        patcher = patch.object(store, "ROOT", workspace)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = workspace / "候选 示例"
        store.new_project(self.root.name)
        self.addCleanup(self.wait_for_cleanup)
        self.file = self.root / "交付.txt"

    def wait_for_cleanup(self):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            with runner.ACTIVE_LOCK:
                active = [ident for root, ident in runner.ACTIVE if root == self.root]
            if not active:
                return
            for ident in active:
                try:
                    runner.cancel(self.root, ident, "测试退出清理")
                except ValueError:
                    pass
            time.sleep(0.025)
        self.fail("测试进程没有按时退出")

    def card(self, **options):
        data = dict(title="验证运行过程", brief="使用确定性 Mock", agent="WorkBuddy",
                    mode="write", outputs=[self.file.name], timeout=8,
                    execution_role="test_execution")
        return board.create_task(self.root, data | options)

    def action(self, action, ident, text="队长实际复核"):
        return board.change(dict(project=self.root.name,id=ident,action=action,text=text))

    def dispatch(self, ident, code=""):
        reply = json.dumps(dict(type="result", result="Mock 已交付", usage={"input_tokens": 5}),
                           ensure_ascii=True)
        program = code + "\nprint(" + repr(reply) + ")\n"
        with patch.object(runner, "agents", return_value=[{"name": "WorkBuddy", "ready": True}]), \
                patch.object(adapters, "invocation", return_value=(
                    [sys.executable, "-B", "-c", program], None, None
                )):
            runner.dispatch(self.root, ident)
            return self.wait_task(ident)

    def row(self, ident):
        with store.db(self.root) as con:
            return store.task(con, ident)

    def wait_task(self, ident):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            row = self.row(ident)
            if row["state"] != states.RUNNING:
                return row
            time.sleep(0.025)
        self.fail("任务未在测试窗口内完成")

    def test_historical_artifact_rejected_then_rework_tracks_both_runs(self):
        self.file.write_bytes(b"old")
        ident = self.card()
        rejected = self.dispatch(ident)
        self.assertEqual(rejected["state"], states.BLOCKED)
        self.action("rework", ident)
        written = self.dispatch(ident, "from pathlib import Path\nPath('交付.txt').write_bytes(b'new')")
        self.assertEqual(written["state"], states.REVIEW, written["summary"])
        self.action("review", ident)
        self.assertEqual(self.row(ident)["state"], states.COMPLETE)
        self.assertNotEqual(rejected["current_run"], written["current_run"])
        with store.db(self.root) as con:
            run = store.run_record(con, written["current_run"])
            self.assertEqual((run["task"], run["agent"], run["attempt"]), (ident, "WorkBuddy", 2))
            self.assertEqual(json.loads(run["evidence_json"])["changes"], {self.file.name: "modified"})

    def test_expected_hash_accepts_unchanged_and_rejects_post_run_tamper(self):
        text = b"trusted"
        self.file.write_bytes(text)
        ident = self.card(expected_hashes={self.file.name: hashlib.sha256(text).hexdigest()})
        result = self.dispatch(ident)
        self.assertEqual(result["state"], states.REVIEW, result["summary"])
        self.file.write_bytes(b"malformed")
        with self.assertRaisesRegex(ValueError, "执行结束后发生变化"):
            self.action("review", ident)
        self.file.write_bytes(text)
        self.action("review", ident)

    def test_runner_timeout_and_manual_retry_limit(self):
        ident = self.card(mode="read", outputs=[], timeout=1, retry_limit=0)
        row = self.dispatch(ident, "import time\ntime.sleep(8)")
        self.assertEqual(row["state"], states.FAILED)
        with store.db(self.root) as con:
            run = store.run_record(con, row["current_run"])
            self.assertEqual(json.loads(run["evidence_json"])["failure_reason"], "timeout")
        with self.assertRaisesRegex(ValueError, "重试上限"):
            self.dispatch(ident)

    def test_running_cancellation_finishes_run(self):
        ident = self.card(mode="read", outputs=[])
        with patch.object(runner, "agents", return_value=[{"name": "WorkBuddy", "ready": True}]), \
                patch.object(adapters, "invocation", return_value=(
                    [sys.executable, "-B", "-c", "import time; time.sleep(8)"], None, None
                )):
            runner.dispatch(self.root, ident)
            self.action("cancel", ident, "队长取消本次")
            row = self.wait_task(ident)
        self.assertEqual(row["state"], states.CANCELLED)
        self.assertEqual(row["summary"], "队长取消本次")
        with store.db(self.root) as con:
            self.assertEqual(store.run_record(con, row["current_run"])["status"], "cancelled")
