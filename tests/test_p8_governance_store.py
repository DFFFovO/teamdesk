"""P8 A2a 治理持久化与验收门测试（SQLite 迁移 + mock 证据）。

只使用临时 SQLite 库与内存中的可信证据，不接触真实项目目录、派工或网络。
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import delegation
import delivery_evidence as delivery
import store
import task_state


class GovernanceStoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "board.sqlite3"
        patcher = mock.patch.object(store, "database_path", return_value=self.db_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        with store.db(self.root, initialize=True):
            pass

    def add_task(self, **fields):
        values = {
            "title": "治理测试", "brief": "治理测试", "agent": "WorkBuddy",
            "model": "workbuddy/hy4flash-free", "mode": "write",
            "inputs": "[]", "outputs": "[]", "deps": "[]",
            "state": task_state.REVIEW,
        }
        values.update(fields)
        with store.db(self.root, write=True) as con:
            columns = ",".join(values)
            marks = ",".join("?" for _ in values)
            return con.execute(
                f"INSERT INTO tasks({columns}) VALUES({marks})",
                tuple(values.values()),
            ).lastrowid

    def govern(self, ident, **overrides):
        raw = {
            "execution_role": "development",
            "delegation_required": True,
            "allowed_agents": ["WorkBuddy"],
            "allowed_models": ["workbuddy/hy4flash-free"],
            "takeover_policy": {
                "require_explicit_approval": True,
                "trusted_interfaces": ["captain_interface"],
            },
        }
        raw.update(overrides)
        with store.db(self.root, write=True) as con:
            policy = store.validate_governance(raw)
            store.save_governance(con, ident, policy)
        return policy

    def valid_evidence(self, run_id="run-1"):
        evidence = store.evidence_contract(
            {
                "source": delegation.SOURCE_SYSTEM, "verified": True,
                "observed": True, "model": "workbuddy/hy4flash-free",
                "provider": "workbuddy", "run_id": run_id,
            },
            delivery.build_delivery_evidence(
                receipt_valid=True, process_started=True, exit_code=0,
                artifact_errors=[], engineering=[{"exit_code": 0}],
                expected_checks=1, snapshot_stable=True, scope_ok=True,
            ),
        )
        evidence["dispatch_guard"] = {
            "source": delegation.SOURCE_SYSTEM, "verified": True,
            "agent": "WorkBuddy", "model": "workbuddy/hy4flash-free", "provider": "workbuddy",
            "automatic": False, "route_verified": True, "run_id": run_id,
        }
        return evidence

    def execution(self, ident, run_id="run-1", *, evidence=None, attempt=1, after=None):
        return {
            "id": run_id, "task": ident, "attempt": attempt,
            "agent": "WorkBuddy", "model": "workbuddy/hy4flash-free",
            "status": "review", "auto_route": 0,
            "before_json": "{}",
            "after_json": json.dumps(after or {"deliverable.py": {"sha256": "a" * 64}}),
            "evidence_json": json.dumps(
                evidence if evidence is not None else self.valid_evidence(run_id)),
        }

    def assert_rejected(self, ident, execution, fragment):
        with store.db(self.root, write=True) as con:
            ok, reasons = store.governance_review(con, store.task(con, ident), execution)
        self.assertFalse(ok)
        self.assertTrue(any(fragment in reason for reason in reasons), reasons)

    def evidence_with_guard(self, *, automatic=False, route_verified=False,
                            run_id="run-1", **native_overrides):
        evidence = self.valid_evidence(run_id)
        evidence["dispatch_guard"].update({
            "automatic": automatic, "route_verified": route_verified, "run_id": run_id,
        })
        evidence["native_identity"].update(native_overrides)
        return evidence


class TestMigration(GovernanceStoreCase):
    def test_schema_advances_and_legacy_tasks_are_unknown(self):
        ident = self.add_task()
        with store.db(self.root, write=True) as con:
            con.execute("DROP TABLE task_governance")
            con.execute("PRAGMA user_version=5")

        store.migrate(self.root)

        with store.db(self.root) as con:
            version = con.execute("PRAGMA user_version").fetchone()[0]
            self.assertEqual(version, store.SCHEMA_VERSION)
            row = con.execute(
                "SELECT legacy, contribution FROM task_governance WHERE task=?", (ident,)
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["legacy"], 1)
            self.assertEqual(row["contribution"], "UNKNOWN")
            self.assertTrue(store.governance(con, ident)["legacy"])
            self.assertEqual(
                store.public_governance_summary(con, ident)["contribution"], "UNKNOWN")
            # 历史任务保留正常审查行为：治理门直接放行。
            self.assertEqual(
                store.governance_review(con, store.task(con, ident), {"id": "old"}),
                (True, ()),
            )


class TestGovernancePersistence(GovernanceStoreCase):
    def test_validated_inputs_are_persisted(self):
        ident = self.add_task()
        policy = self.govern(ident)
        self.assertEqual(policy["mode"], delegation.MODE_STRICT)
        self.assertEqual(policy["allowed_agents"], ["WorkBuddy"])

        with store.db(self.root) as con:
            gov = store.governance(con, ident)
            self.assertFalse(gov["legacy"])
            self.assertEqual(gov["contribution"], "UNKNOWN")
            self.assertEqual(gov["policy"]["allowed_models"], ["workbuddy/hy4flash-free"])
            summary = store.public_governance_summary(con, ident)
            self.assertEqual(summary["execution_role"], "development")
            self.assertFalse(summary["legacy"])

    def test_invalid_inputs_are_rejected(self):
        base = {"allowed_agents": ["WorkBuddy"], "allowed_models": ["m1"]}
        cases = [
            dict(base, execution_role="unknown"),
            dict(base, allowed_agents=[]),
            dict(base, allowed_models=[]),
            dict(base, implicit_gpt_fallback=True),
            dict(base, takeover_policy={"trusted_interfaces": []}),
            dict(base, policy_mode="root"),
            dict(base, allowed_models=["gpt-4o"]),
            {},
            {"allowed_agents": ["WorkBuddy"]},
            {"allowed_models": ["m1"]},
        ]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ValueError):
                store.validate_governance(case)

    def test_legacy_cannot_be_set_from_client(self):
        ident = self.add_task()
        with store.db(self.root, write=True) as con:
            policy = store.validate_governance({
                "legacy": True,
                "allowed_agents": ["WorkBuddy"],
                "allowed_models": ["workbuddy/hy4flash-free"],
            })
            self.assertNotIn("legacy", policy)
            store.save_governance(con, ident, policy)
            gov = store.governance(con, ident)
            self.assertFalse(gov["legacy"])
            self.assertEqual(gov["contribution"], "UNKNOWN")


class TestReviewGate(GovernanceStoreCase):
    def test_valid_evidence_accepted_and_semantic_from_operator(self):
        ident = self.add_task()
        self.govern(ident)
        evidence = self.valid_evidence()
        # 客户端/回执声明的语义审批不可采信。
        evidence["semantic_approval"] = {
            "source": delegation.SOURCE_SYSTEM, "verified": True, "approved": True}
        evidence["delivery"]["semantic"] = {"status": delivery.OK, "approved": True}

        with store.db(self.root, write=True) as con:
            ok, reasons = store.governance_review(
                con, store.task(con, ident),
                self.execution(ident, evidence=evidence))
            self.assertEqual((ok, reasons), (True, ()))
            gov = store.governance(con, ident)
            self.assertEqual(gov["semantic"]["source"], delegation.SOURCE_CAPTAIN)
            self.assertTrue(gov["semantic"]["approved"])
            self.assertEqual(gov["semantic"]["run_id"], "run-1")
            self.assertNotIn("semantic_approval", evidence["delivery"])
            self.assertEqual(gov["contribution"], "accepted:run-1")

    def test_no_governance_row_is_legacy(self):
        ident = self.add_task()
        with store.db(self.root, write=True) as con:
            self.assertEqual(
                store.governance_review(con, store.task(con, ident), {"id": "r"}),
                (True, ()),
            )

    def test_read_task_keeps_non_product_acceptance(self):
        ident = self.add_task(mode="read")
        self.govern(ident)
        evidence = self.valid_evidence()
        evidence["native_identity"]["source"] = "mock"
        with store.db(self.root, write=True) as con:
            self.assertEqual(
                store.governance_review(
                    con, store.task(con, ident), self.execution(ident, evidence=evidence)),
                (True, ()),
            )
            self.assertEqual(store.governance(con, ident)["contribution"], "UNKNOWN")

    def test_test_role_keeps_non_product_acceptance(self):
        ident = self.add_task()
        self.govern(ident, execution_role="test_execution")
        evidence = self.valid_evidence()
        evidence["native_identity"]["source"] = "mock"
        with store.db(self.root, write=True) as con:
            self.assertEqual(
                store.governance_review(
                    con, store.task(con, ident), self.execution(ident, evidence=evidence)),
                (True, ()),
            )
            self.assertEqual(store.governance(con, ident)["contribution"], "UNKNOWN")

    def test_attempts_zero_rejected(self):
        ident = self.add_task()
        self.govern(ident)
        self.assert_rejected(ident, self.execution(ident, attempt=0), "attempts")

    def test_mock_rejected(self):
        ident = self.add_task()
        self.govern(ident)
        evidence = self.valid_evidence()
        evidence["native_identity"]["source"] = "mock"
        self.assert_rejected(ident, self.execution(ident, evidence=evidence), "Mock")

    def test_unobserved_model_rejected(self):
        ident = self.add_task()
        self.govern(ident)
        evidence = self.valid_evidence()
        evidence["native_identity"]["observed"] = False
        self.assert_rejected(ident, self.execution(ident, evidence=evidence), "observed")

    def test_unknown_identity_rejected(self):
        ident = self.add_task()
        self.govern(ident)
        evidence = self.valid_evidence()
        evidence["native_identity"]["model"] = "UNKNOWN"
        self.assert_rejected(ident, self.execution(ident, evidence=evidence), "UNKNOWN")

    def test_no_real_run_rejected(self):
        ident = self.add_task()
        self.govern(ident)
        evidence = self.valid_evidence()
        evidence["delivery"]["process"]["started"] = False
        self.assert_rejected(ident, self.execution(ident, evidence=evidence), "原生启动")

    def test_no_artifact_rejected(self):
        ident = self.add_task()
        self.govern(ident)
        evidence = self.valid_evidence()
        evidence["delivery"]["artifact"]["status"] = delivery.INVALID
        self.assert_rejected(ident, self.execution(ident, evidence=evidence), "产物")

    def test_no_engineering_state_rejected(self):
        ident = self.add_task()
        self.govern(ident)
        evidence = self.valid_evidence()
        evidence["delivery"].pop("engineering")
        self.assert_rejected(ident, self.execution(ident, evidence=evidence), "工程")

    def test_unbound_run_id_rejected(self):
        ident = self.add_task()
        self.govern(ident)
        evidence = self.valid_evidence(run_id="another-run")
        self.assert_rejected(
            ident, self.execution(ident, run_id="run-1", evidence=evidence), "run_id")


class TestDispatchGuardEvidence(GovernanceStoreCase):
    """A2a2：派工守卫事实、观测核验与交付变更的可信证据测试。"""

    def test_automatic_without_route_verified_is_blocked(self):
        ident = self.add_task()
        self.govern(ident)
        evidence = self.evidence_with_guard(automatic=True, route_verified=False)
        self.assert_rejected(
            ident, self.execution(ident, evidence=evidence), "route_verified")

    def test_string_flags_are_not_trusted(self):
        ident = self.add_task()
        self.govern(ident)
        # 字符串 "true"/"false" 不是布尔标记，守卫必须拒绝。
        evidence = self.evidence_with_guard(automatic="true", route_verified="false")
        self.assert_rejected(
            ident, self.execution(ident, evidence=evidence), "bool")

    def test_forged_non_native_identity_is_blocked(self):
        ident = self.add_task()
        self.govern(ident)
        # 模型自述来源与伪造的 verified 标记不得替代原生观测。
        evidence = self.valid_evidence()
        evidence["native_identity"]["source"] = delegation.SOURCE_MODEL_SELF
        self.assert_rejected(
            ident, self.execution(ident, evidence=evidence), "不可信")

    def test_mode_downgrade_still_requires_observed(self):
        ident = self.add_task()
        self.govern(ident, policy_mode="balanced",
                    allowed_models=["workbuddy/hy4flash-free"])
        evidence = self.evidence_with_guard(observed=False)
        self.assert_rejected(
            ident, self.execution(ident, evidence=evidence), "observed")

    def test_guard_run_id_mismatch_rejected(self):
        ident = self.add_task()
        self.govern(ident)
        evidence = self.evidence_with_guard()
        evidence["dispatch_guard"]["run_id"] = "other-run"
        self.assert_rejected(
            ident, self.execution(ident, evidence=evidence), "run_id")

    def test_scope_and_snapshot_must_be_ok(self):
        ident = self.add_task()
        self.govern(ident)
        evidence = self.valid_evidence()
        evidence["delivery"]["scope"]["status"] = delivery.FAILED
        self.assert_rejected(
            ident, self.execution(ident, evidence=evidence), "范围")
        evidence = self.valid_evidence()
        evidence["delivery"]["snapshot"]["status"] = delivery.FAILED
        self.assert_rejected(
            ident, self.execution(ident, evidence=evidence), "快照")

    def test_same_hash_artifact_does_not_count_as_development_write(self):
        ident = self.add_task()
        self.govern(ident)
        evidence = self.valid_evidence()
        # before 与 after 同哈希：仅确认交付，不计为开发写入。
        exec_row = self.execution(
            ident, evidence=evidence,
            after={"deliverable.py": {"sha256": "a" * 64}})
        exec_row["before_json"] = json.dumps(
            {"deliverable.py": {"sha256": "a" * 64}})
        self.assert_rejected(ident, exec_row, "变更产物")


if __name__ == "__main__":
    unittest.main()
