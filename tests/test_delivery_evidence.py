"""P8 B 回执与真实产物解耦的单元测试。"""

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import adapters
import board
import delivery_evidence as de
import runner
import store
import task_state as states


class DeliveryEvidencePolicyTests(unittest.TestCase):
    def test_process_ok_requires_started_and_zero_exit(self):
        self.assertTrue(de.process_ok(True, 0))
        self.assertFalse(de.process_ok(False, 0))
        self.assertFalse(de.process_ok(True, 1))
        self.assertEqual(de.process_status(False, None), de.NOT_STARTED)
        self.assertEqual(de.process_status(True, 0), de.OK)
        self.assertEqual(de.process_status(True, 3), de.FAILED)

    def test_build_evidence_carries_no_receipt_claims(self):
        evidence = de.build_delivery_evidence(
            receipt_valid=False, process_started=True, exit_code=0,
            artifact_errors=[], engineering=[{"exit_code": 0}], expected_checks=1,
            snapshot_stable=True, scope_ok=True, failure_kind=de.RECEIPT, retries=0)
        self.assertEqual(evidence["receipt"]["status"], "invalid")
        self.assertEqual(evidence["artifact"]["status"], "valid")
        self.assertEqual(evidence["process"]["status"], "ok")
        self.assertEqual(evidence["engineering"]["status"], "ok")
        self.assertEqual(evidence["semantic"]["status"], "pending")
        self.assertEqual(evidence["recovery"]["action"], "manual")
        self.assertNotIn("status_claim", json.dumps(evidence, ensure_ascii=False))
        self.assertNotIn("artifacts_claim", json.dumps(evidence, ensure_ascii=False))

    def test_next_action_by_failure_kind(self):
        cases = [
            (de.RECEIPT, "manual"), (de.STALE, "manual"), (de.QUOTA, "wait"),
            (de.TEST, "retry"), (de.UNKNOWN, "retry"), ("not-a-kind", "retry"),
            ("", "review"),
        ]
        for kind, action in cases:
            with self.subTest(kind=kind):
                self.assertEqual(de.next_action(kind)["action"], action)

    def test_bounded_retry_turns_to_manual(self):
        self.assertEqual(de.next_action(de.TEST, retries=0, limit=2)["action"], "retry")
        self.assertEqual(de.next_action(de.TEST, retries=1, limit=2)["action"], "retry")
        self.assertEqual(de.next_action(de.TEST, retries=2, limit=2)["action"], "manual")
        self.assertEqual(de.next_action(de.UNKNOWN, retries=5, limit=2)["action"], "manual")
        self.assertFalse(de.next_action(de.RECEIPT, retries=0)["retry"])
        self.assertFalse(de.next_action(de.STALE, retries=0)["retry"])

    def test_recovery_kind_precedence(self):
        self.assertEqual(de.recovery_kind(receipt_invalid=True, artifact_ok=True,
                                          engineering_ok=True, quota=True), de.QUOTA)
        self.assertEqual(de.recovery_kind(receipt_invalid=True, artifact_ok=True,
                                          engineering_ok=True), de.RECEIPT)
        self.assertEqual(de.recovery_kind(receipt_invalid=False, artifact_ok=False,
                                          engineering_ok=True), de.STALE)
        self.assertEqual(de.recovery_kind(receipt_invalid=False, artifact_ok=True,
                                          engineering_ok=False), de.TEST)
        self.assertEqual(de.recovery_kind(receipt_invalid=False, artifact_ok=True,
                                          engineering_ok=True, exception=True), de.UNKNOWN)


class P8ReceiptDecouplingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="TeamDesk P8B ")
        self.addCleanup(temporary.cleanup)
        workspace = Path(temporary.name).resolve()
        patcher = patch.object(store, "ROOT", workspace)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = workspace / "P8 示例"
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
        data = dict(title="P8 回执解耦", brief="确定性 Mock", agent="WorkBuddy",
                    mode="write", outputs=[self.file.name], timeout=8,
                    execution_role="test_execution")
        return board.create_task(self.root, data | options)

    def invalid_receipt_program(self, code=""):
        reply = json.dumps({"type": "result", "result": '{"schema_version": "2.0"}',
                            "usage": {}}, ensure_ascii=True)
        return code + "\nprint(" + repr(reply) + ")\n"

    def dispatch(self, ident, program):
        with patch.object(runner, "agents", return_value=[{"name": "WorkBuddy", "ready": True}]), \
                patch.object(adapters, "invocation", return_value=(
                    [sys.executable, "-B", "-c", program], None, None)):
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

    def execution(self, ident):
        with store.db(self.root) as con:
            run = store.run_record(con, self.row(ident)["current_run"])
        return run, json.loads(run["evidence_json"])

    def action(self, name, ident, text="队长实际复核"):
        return board.change(dict(project=self.root.name, id=ident, action=name, text=text))

    def test_invalid_receipt_with_trusted_artifact_goes_review(self):
        ident = self.card()
        code = "from pathlib import Path\nPath('交付.txt').write_bytes(b'trusted')"
        row = self.dispatch(ident, self.invalid_receipt_program(code))
        self.assertEqual(row["state"], states.REVIEW, row["summary"])
        self.assertIn("待补回执", row["summary"])
        run, evidence = self.execution(ident)
        self.assertEqual(run["status"], "review")
        delivery = evidence["delivery"]
        self.assertEqual(delivery["receipt"]["status"], "invalid")
        self.assertEqual(delivery["artifact"]["status"], "valid")
        self.assertEqual(delivery["process"]["status"], "ok")
        self.assertEqual(delivery["engineering"]["status"], "ok")
        self.assertEqual(delivery["semantic"]["status"], "pending")
        self.assertEqual(delivery["recovery"]["action"], "manual")
        self.assertEqual(self.file.read_bytes(), b"trusted")
        self.action("review", ident)
        self.assertEqual(self.row(ident)["state"], states.COMPLETE)

    def test_invalid_result_with_trusted_artifact_goes_review(self):
        ident = self.card()
        code = "from pathlib import Path\nPath('交付.txt').write_bytes(b'new')\n"
        program = code + "print(" + repr("不是结构化回执") + ")\n"
        row = self.dispatch(ident, program)
        self.assertEqual(row["state"], states.REVIEW, row["summary"])
        self.assertIn("待补回执", row["summary"])
        _, evidence = self.execution(ident)
        self.assertEqual(evidence["delivery"]["receipt"]["status"], "invalid")
        self.assertEqual(evidence["delivery"]["process"]["status"], "ok")
        self.assertEqual(evidence["delivery"]["artifact"]["status"], "valid")

    def test_old_artifact_cannot_become_success(self):
        self.file.write_bytes(b"old")
        ident = self.card()
        row = self.dispatch(ident, self.invalid_receipt_program())
        self.assertEqual(row["state"], states.BLOCKED, row["summary"])
        _, evidence = self.execution(ident)
        self.assertEqual(evidence["delivery"]["receipt"]["status"], "invalid")
        self.assertEqual(evidence["delivery"]["artifact"]["status"], "invalid")
        self.assertEqual(evidence["delivery"]["process"]["status"], "ok")
        self.assertEqual(evidence["delivery"]["recovery"]["action"], "manual")
        self.assertEqual(self.file.read_bytes(), b"old")

    def test_engineering_failure_keeps_process_ok_but_blocks(self):
        ident = self.card(checks=[["python", "-c", "import sys; sys.exit(1)"]])
        code = "from pathlib import Path\nPath('交付.txt').write_bytes(b'trusted')"
        row = self.dispatch(ident, self.invalid_receipt_program(code))
        self.assertEqual(row["state"], states.BLOCKED, row["summary"])
        _, evidence = self.execution(ident)
        self.assertEqual(evidence["delivery"]["process"]["status"], "ok")
        self.assertEqual(evidence["delivery"]["artifact"]["status"], "valid")
        self.assertEqual(evidence["delivery"]["engineering"]["status"], "failed")
        self.assertEqual(evidence["delivery"]["recovery"]["action"], "manual")

    def test_legacy_text_receipt_still_works(self):
        ident = self.card()
        reply = json.dumps({"type": "result", "result": "已完成：旧文本回执",
                            "usage": {}}, ensure_ascii=True)
        program = ("from pathlib import Path\nPath('交付.txt').write_bytes(b'trusted')\n"
                   "print(" + repr(reply) + ")\n")
        row = self.dispatch(ident, program)
        self.assertEqual(row["state"], states.REVIEW, row["summary"])
        _, evidence = self.execution(ident)
        self.assertEqual(evidence["delivery"]["receipt"]["status"], "valid")

    def test_manual_cancel_still_wins(self):
        ident = self.card(mode="read", outputs=[], timeout=8)
        with patch.object(runner, "agents", return_value=[{"name": "WorkBuddy", "ready": True}]), \
                patch.object(adapters, "invocation", return_value=(
                    [sys.executable, "-B", "-c", "import time; time.sleep(8)"], None, None)):
            runner.dispatch(self.root, ident)
            self.action("cancel", ident, text="队长取消本次")
            row = self.wait_task(ident)
        self.assertEqual(row["state"], states.CANCELLED)
        self.assertEqual(row["summary"], "队长取消本次")


if __name__ == "__main__":
    unittest.main()
