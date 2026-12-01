"""P8 A2b 派工守卫与原生身份证据接入的回归测试。

全部为纯逻辑测试：不读写 DB、不访问 ~/.workbuddy 原生日志、不读凭据、不联网。
"""
import json
import unittest
from unittest.mock import Mock, patch

import delegation
import model_policy
import router
import runner
import store


STRICT_POLICY = {
    "mode": "strict",
    "execution_role": "development",
    "delegation_required": True,
    "allowed_agents": ["WorkBuddy"],
    "allowed_models": ["workbuddy/hy4flash-free"],
    "takeover_policy": {"require_explicit_approval": True,
                        "trusted_interfaces": ["captain_interface"]},
    "run_id": None,
    "implicit_gpt_fallback": False,
}

MANUAL_TASK = {
    "id": 13,
    "mode": "write",
    "agent": "WorkBuddy",
    "model": "workbuddy/hy4flash-free",
    "auto_route": 0,
    "required_capabilities": ["read", "write"],
    "isolated": 1,
    "outputs": '["deliverable.py"]',
}

ROUTE = {
    "agent": "WorkBuddy", "model": "workbuddy/hy4flash-free",
    "provider": "workbuddy", "automatic": False, "route_verified": True,
}


class GovernedModeTests(unittest.TestCase):
    """治理模式只允许 strict / balanced / performance_first。"""

    def test_only_three_modes_allowed(self):
        for mode in ("strict", "balanced", "performance_first"):
            self.assertTrue(model_policy.is_governance_mode(mode))
        for bad in ("manual", "loose", "dev", "normal", "auto", "permissive",
                    "standard", "basic", None, 1):
            self.assertFalse(model_policy.is_governance_mode(bad))

    def test_choose_routes_rejects_legacy_mode(self):
        route = dict(model_policy.CONTROLLED_HISTORY_ROUTE,
                     model_id=model_policy.FREE_MODEL)
        accepted, rejected = model_policy.choose_routes(
            MANUAL_TASK, [route], mode="manual", automatic=False)
        self.assertEqual(accepted, [])
        self.assertTrue(rejected)
        self.assertEqual(rejected[0]["reason"], "unknown_mode")


class ScopeTests(unittest.TestCase):
    """只读 / 历史 / 测试角色保留旧行为，不进入新产品门。"""

    def test_read_only_preserved(self):
        gov = {"legacy": False, "policy": STRICT_POLICY}
        self.assertFalse(runner.governed_scope({"mode": "read"}, gov))

    def test_legacy_preserved(self):
        gov = {"legacy": True, "policy": store.DEFAULT_GOVERNANCE_POLICY}
        self.assertFalse(runner.governed_scope(MANUAL_TASK, gov))

    def test_test_role_preserved(self):
        gov = {"legacy": False,
               "policy": dict(STRICT_POLICY, execution_role="test_execution")}
        self.assertFalse(runner.governed_scope(MANUAL_TASK, gov))

    def test_new_development_is_governed(self):
        gov = {"legacy": False, "policy": STRICT_POLICY}
        self.assertTrue(runner.governed_scope(MANUAL_TASK, gov))

    def test_invalid_policy_does_not_widen_scope(self):
        gov = {"legacy": False, "policy": {"mode": "manual"}}
        self.assertTrue(runner.governed_scope(MANUAL_TASK, gov))


class DispatchGuardTests(unittest.TestCase):
    """新治理产品门：受控手工放行，严格自动与其它路线阻断。"""

    def test_manual_workbuddy_hy4_allowed(self):
        fields, reasons = router.governed_select(
            MANUAL_TASK, STRICT_POLICY, automatic=False)
        self.assertEqual(reasons, ())
        self.assertEqual(fields["agent"], "WorkBuddy")
        self.assertEqual(fields["model"], "workbuddy/hy4flash-free")
        self.assertTrue(fields["route_verified"])
        self.assertFalse(fields["fallback_locked"])
        self.assertEqual(fields["evidence_source"], "native_trace")

        policy = delegation.policy_from(STRICT_POLICY)
        decision = delegation.check_dispatch(
            policy, fields["agent"], fields["model"],
            automatic=False, route_verified=fields["route_verified"])
        self.assertTrue(decision.ok, decision.reasons)

    def test_strict_auto_blocked_without_fallback_lock(self):
        fields, reasons = router.governed_select(
            MANUAL_TASK, STRICT_POLICY, automatic=True)
        self.assertEqual(fields, {})
        self.assertTrue(any("fallback_lock" in r for r in reasons))
        self.assertTrue(any("自动派工一律阻断" in r for r in reasons))

    def test_auto_route_task_blocked(self):
        auto_task = dict(MANUAL_TASK, agent="auto", model="", auto_route=1)
        fields, reasons = router.governed_select(
            auto_task, dict(STRICT_POLICY, allowed_agents=[], allowed_models=[]),
            automatic=True)
        self.assertEqual(fields, {})
        self.assertTrue(reasons)

    def test_other_route_blocked(self):
        other = dict(MANUAL_TASK, agent="Codex", model="codex/x")
        fields, reasons = router.governed_select(
            other,
            dict(STRICT_POLICY, allowed_agents=["Codex"], allowed_models=["codex/x"]),
            automatic=False)
        self.assertEqual(fields, {})
        self.assertTrue(any("非受控路线" in r for r in reasons))

    def test_capability_evidence_required(self):
        task = dict(MANUAL_TASK, required_capabilities=["read", "write", "exec"])
        fields, reasons = router.governed_select(task, STRICT_POLICY, automatic=False)
        self.assertEqual(fields, {})
        self.assertTrue(any("能力" in r for r in reasons))

    def test_billing_must_be_controlled_free(self):
        self.assertEqual(model_policy.CONTROLLED_HISTORY_ROUTE["billing_source"],
                         "free")

    def test_no_catalog_provider_is_trusted(self):
        # catalog 的 provider / billing_source 不得成为 fallback_locked 依据。
        self.assertFalse(router.Selection({}, (), {}, (),).observed)
        self.assertFalse(model_policy.CONTROLLED_HISTORY_ROUTE["fallback_locked"])


class NativeIdentityTests(unittest.TestCase):
    """只认 native_identity 原生读取器的实际响应。"""

    def setUp(self):
        self.route = {"model": "workbuddy/hy4flash-free",
                      "provider": "workbuddy"}

    def _observed(self, **overrides):
        base = {"source": "native_trace", "verified": True, "observed": True,
                "model": "workbuddy/hy4flash-free", "provider": "workbuddy",
                "status": "verified"}
        base.update(overrides)
        return base

    def test_verified_observation(self):
        result = model_policy.verify_observed(self.route, self._observed())
        self.assertEqual(result.status, "verified")

    def test_missing_observation_is_unknown(self):
        result = model_policy.verify_observed(self.route, None)
        self.assertEqual(result.status, "unknown")

    def test_unknown_token_not_filled_from_expected(self):
        result = model_policy.verify_observed(
            self.route, self._observed(model="UNKNOWN"))
        self.assertEqual(result.status, "unknown")

    def test_model_mismatch_blocked(self):
        result = model_policy.verify_observed(
            self.route, self._observed(model="workbuddy/deepseek-v4.1-flash"))
        self.assertEqual(result.status, "model_mismatch")

    def test_self_report_not_credible(self):
        result = model_policy.verify_observed(
            self.route, self._observed(source="self_report"))
        self.assertEqual(result.status, "not_credible")

    def test_reader_injected_without_touching_logs(self):
        fake = {"source": "native_trace", "verified": True, "observed": True,
                "model": "workbuddy/hy4flash-free", "provider": "workbuddy",
                "session_id": "session-1"}
        out = runner.observe_native_identity(
            "WorkBuddy", "/work", "run-1", reader=lambda *args: fake)
        self.assertEqual(out["run_id"], "run-1")
        self.assertEqual(out["model"], fake["model"])
        # 来源规范化为验收门可信标记，原始 trace 来源单列保留。
        self.assertEqual(out["source"], "system")
        self.assertEqual(out["observed_source"], "native_trace")
        self.assertEqual(out["native_source"], "native_trace")
        result = model_policy.verify_observed(self.route, out)
        self.assertEqual(result.status, "verified")

    def test_blank_reader_is_unknown(self):
        out = runner.observe_native_identity(
            "Codex", "/work", "run-1", reader=lambda *args: {})
        result = model_policy.verify_observed(self.route, out)
        self.assertEqual(result.status, "unknown")


class MockEvidenceTests(unittest.TestCase):
    """Mock 证据永不计入有效委派/验收。"""

    def test_mock_never_accepted(self):
        policy = delegation.policy_from(STRICT_POLICY)
        evidence = {
            "run_id": "run-1", "attempts": 1, "mock": True,
            "dispatch": {"source": "system", "verified": True, "delegated": True,
                         "agent": "WorkBuddy", "model": "workbuddy/hy4flash-free",
                         "automatic": False, "route_verified": False},
            "native_launch": {"source": "system", "verified": True, "launched": True},
            "model_identity": {"source": "native_trace", "verified": True,
                               "observed": True, "model": "workbuddy/hy4flash-free",
                               "provider": "workbuddy"},
            "file_evidence": [],
            "engineering": {"source": "system", "verified": True, "passed": True},
            "semantic_approval": {"source": "captain_interface", "verified": True,
                                  "approved": True},
        }
        decision = delegation.check_acceptance(policy, evidence)
        self.assertFalse(decision.ok)
        self.assertTrue(any("Mock" in reason for reason in decision.reasons))


class EvidenceContractTests(unittest.TestCase):
    """native_identity 与 delivery 两段都必须保留。"""

    def test_both_segments_preserved(self):
        out = store.evidence_contract({"model": "m"}, {"status": "ok"})
        self.assertEqual(out["native_identity"], {"model": "m"})
        self.assertEqual(out["delivery"], {"status": "ok"})


class RouterCapabilityTests(unittest.TestCase):
    """store 的能力/路径是 JSON 文本列：先解码为列表，再校验，绝不 set 字符串。"""

    def test_json_string_capabilities_decoded(self):
        task = dict(MANUAL_TASK, required_capabilities='["read","write"]')
        fields, reasons = router.governed_select(task, STRICT_POLICY, automatic=False)
        self.assertEqual(reasons, ())
        self.assertEqual(fields["model"], "workbuddy/hy4flash-free")

    def test_empty_json_capabilities_allowed(self):
        fields, reasons = router.governed_select(
            dict(MANUAL_TASK, required_capabilities="[]"), STRICT_POLICY, automatic=False)
        self.assertEqual(reasons, ())
        self.assertTrue(fields["route_verified"])

    def test_string_capabilities_never_set_as_characters(self):
        # JSON 字符串解出的仍是 str；拆成字符集合会伪造出能力已覆盖的假象。
        task = dict(MANUAL_TASK, required_capabilities='"read,write"')
        _, reasons = router.governed_select(task, STRICT_POLICY, automatic=False)
        self.assertTrue(any("能力字段无效" in r for r in reasons))
        raw = dict(MANUAL_TASK, required_capabilities='"read,write"')
        with self.assertRaises(ValueError):
            router.select(raw, routes=[dict(ROUTE, billing_source="free",
                                            capabilities=["read", "write"])],
                          health={"WorkBuddy": {"ready": True}}, quotas={}, loads={})

    def test_missing_isolation_blocked(self):
        _, reasons = router.governed_select(
            dict(MANUAL_TASK, isolated=0), STRICT_POLICY, automatic=False)
        self.assertTrue(any("隔离" in r for r in reasons))

    def test_missing_exclusive_path_blocked(self):
        _, reasons = router.governed_select(
            dict(MANUAL_TASK, outputs="[]"), STRICT_POLICY, automatic=False)
        self.assertTrue(any("独占交付路径" in r for r in reasons))

    def test_guard_stops_before_policy_check(self):
        # Mock 仅验证流程：受控选路拒绝后不再进入派工判定。
        called = []
        with patch.object(runner, "governance",
                          return_value={"legacy": False, "policy": STRICT_POLICY}), \
             patch.object(router, "governed_select",
                          side_effect=lambda *a, **k: (called.append("select") or
                                                       ({}, ("隔离缺失",)))), \
             patch.object(delegation, "check_dispatch",
                          side_effect=lambda *a, **k: (called.append("check") or
                                                       Mock(ok=True, reasons=()))):
            guard = runner.governed_dispatch(Mock(), MANUAL_TASK, automatic=False)
        self.assertFalse(guard.ok)
        self.assertEqual(called, ["select"])


def _system_evidence(guard, **overrides):
    """只用系统事实拼出验收证据；回执自述一律不进入。"""
    run_id = guard["run_id"]
    ev = {
        "run_id": run_id,
        "attempts": 1,
        "dispatch": {"source": "system", "verified": True, "delegated": True,
                     "agent": guard["agent"], "model": guard["model"],
                     "automatic": guard["automatic"],
                     "route_verified": guard["route_verified"], "run_id": run_id},
        "native_launch": {"source": "system", "verified": True,
                          "launched": True, "run_id": run_id},
        "model_identity": {"source": "system", "verified": True, "observed": True,
                           "model": guard["model"], "provider": guard["provider"],
                           "run_id": run_id},
        "file_evidence": [{"source": "system", "verified": True,
                           "path": "deliverable.py", "sha256": "0" * 64}],
        "engineering": {"source": "system", "verified": True,
                        "passed": True, "run_id": run_id},
        "semantic_approval": {"source": "captain_interface", "verified": True,
                              "approved": True, "run_id": run_id},
        "mock": False,
    }
    ev.update(overrides)
    return ev


class DispatchGuardEvidenceTests(unittest.TestCase):
    """本轮派工证据来自系统保存的路由；不采信回执自述。"""

    def test_dispatch_guard_tracks_real_system_fields(self):
        task = dict(MANUAL_TASK, route_decision=json.dumps({
            "agent": "WorkBuddy", "model": "workbuddy/glm-5.3-flash",
            "provider": "workbuddy", "automatic": False, "route_verified": True}))
        route = json.loads(task["route_decision"])
        saved = runner.saved_system_route(task, route)
        self.assertEqual(saved["model"], "workbuddy/glm-5.3-flash")
        self.assertEqual(saved["provider"], "workbuddy")
        guard = runner.build_dispatch_guard(task, "run-real", route=route)
        self.assertEqual(set(guard), {"source", "verified", "agent", "model",
                                       "provider", "run_id", "automatic",
                                       "route_verified"})
        self.assertEqual(guard["source"], "system")
        self.assertTrue(guard["verified"])
        self.assertEqual(guard["run_id"], "run-real")
        self.assertEqual(guard["model"], "workbuddy/glm-5.3-flash")
        self.assertFalse(guard["automatic"])
        self.assertTrue(guard["route_verified"])

    def test_receipt_fields_never_copied(self):
        # Mock 仅表示回执自述，不参与证据构造。
        receipt = Mock()
        receipt.source = "model_self_report"
        receipt.status_claim = "verified"
        receipt.model = "gpt-4"
        task = dict(MANUAL_TASK, receipt={"source": receipt.source,
                                          "status_claim": receipt.status_claim,
                                          "model": receipt.model})
        guard = runner.build_dispatch_guard(task, "run-1", route=ROUTE)
        self.assertNotIn("receipt", guard)
        self.assertNotIn("status_claim", guard)
        self.assertNotIn(receipt.model, guard.values())
        self.assertEqual(guard["model"], "workbuddy/hy4flash-free")

    def test_unverified_auto_dispatch_blocked(self):
        guard = runner.build_dispatch_guard(
            dict(MANUAL_TASK, auto_route=1), "run-auto",
            route=dict(ROUTE, automatic=True, route_verified=False))
        self.assertFalse(guard["route_verified"])
        decision = delegation.check_acceptance(
            delegation.policy_from(STRICT_POLICY), _system_evidence(guard))
        self.assertFalse(decision.ok)
        self.assertTrue(any("route_verified" in r for r in decision.reasons))

    def test_wrong_receipt_but_delivery_still_blocked(self):
        # 回执自述完成且产物齐全，但系统路由未核实、身份为自述：验收仍拒绝。
        receipt = Mock()
        receipt.status = "verified"
        receipt.model = "gpt-4"
        guard = runner.build_dispatch_guard(
            dict(MANUAL_TASK, auto_route=1), "run-mismatch",
            route=dict(ROUTE, automatic=True, route_verified=False))
        ev = _system_evidence(guard, model_identity={
            "source": "model_self_report", "verified": True, "observed": True,
            "model": receipt.model, "provider": "openai", "run_id": guard["run_id"]})
        decision = delegation.check_acceptance(delegation.policy_from(STRICT_POLICY), ev)
        self.assertFalse(decision.ok)
        self.assertTrue(any("route_verified" in r for r in decision.reasons))
        self.assertNotEqual(guard["model"], receipt.model)

    def test_saved_route_is_not_fixed_expectation(self):
        route = {"agent": "WorkBuddy", "model": "workbuddy/deepseek-v4.1-flash",
                 "provider": "workbuddy", "automatic": False, "route_verified": True}
        saved = runner.saved_system_route(MANUAL_TASK, route)
        self.assertEqual(saved["model"], "workbuddy/deepseek-v4.1-flash")
        self.assertNotEqual(saved["model"],
                            model_policy.CONTROLLED_HISTORY_ROUTE["model"])

    def test_unknown_identity_keeps_unknown_and_records_reason(self):
        observed = {"source": "UNKNOWN", "model": "UNKNOWN", "provider": "UNKNOWN",
                    "verified": False, "observed": False}
        record, check = runner.finalize_native_identity(
            observed, {"model": "workbuddy/hy4flash-free", "provider": "workbuddy"})
        self.assertEqual(check.status, "unknown")
        self.assertEqual(record["model"], "UNKNOWN")
        self.assertEqual(record["provider"], "UNKNOWN")
        self.assertTrue(record["reason"])
        self.assertEqual(record["identity_check"]["status"], "unknown")
        guard = runner.build_dispatch_guard(MANUAL_TASK, "run-unknown", route=ROUTE)
        ev = _system_evidence(guard, model_identity=dict(
            record, source="system", run_id=guard["run_id"]))
        decision = delegation.check_acceptance(delegation.policy_from(STRICT_POLICY), ev)
        self.assertFalse(decision.ok)


class ModelPoolDispatchTests(unittest.TestCase):
    """C3：choose_routes 接入 governed_select 的普通派工入口。"""

    AUTO_POLICY = dict(
        STRICT_POLICY,
        allowed_agents=["WorkBuddy"],
        allowed_models=[
            "workbuddy/hy4flash-free",
            "workbuddy/deepseek-v4.1-flash",
            "trae-cn/deepseek-v4.1-flash-max",
            "trae-cn/glm-5.3-flash-max",
        ],
    )
    POOL = (
        ("trae-cn/deepseek-v4.1-flash-max", "trae-cn"),
        ("trae-cn/glm-5.3-flash-max", "trae-cn"),
        ("workbuddy/deepseek-v4.1-flash", "workbuddy"),
        ("workbuddy/hy4flash-free", "workbuddy"),
    )

    def _candidates(self):
        # 全部为程序内部显式构造的可信候选（fallback_locked=True）。
        return [model_policy.trusted_route(mid, provider=prov,
                                           fallback_locked=True)
                for mid, prov in self.POOL]

    def test_two_trusted_candidates_verify_order(self):
        # 两条可信候选（高复杂度 max 与测试 hy4）：高复杂度任务必须选 max。
        max_route = model_policy.trusted_route(
            "trae-cn/deepseek-v4.1-flash-max", fallback_locked=True)
        hy4_route = model_policy.trusted_route(
            "workbuddy/hy4flash-free", fallback_locked=True)
        for routes, expected in (
                ([hy4_route, max_route], "trae-cn/deepseek-v4.1-flash-max"),
                ([max_route, hy4_route], "trae-cn/deepseek-v4.1-flash-max")):
            fields, reasons = router.governed_select(
                dict(MANUAL_TASK, complexity="high"), self.AUTO_POLICY,
                automatic=True, trusted_routes=routes)
            self.assertEqual(reasons, ())
            self.assertEqual(fields["model"], expected)

    def test_trusted_candidates_sorted_high_medium_normal_test(self):
        candidates = self._candidates()
        cases = [
            ("high", "trae-cn/deepseek-v4.1-flash-max"),
            ("medium", "trae-cn/glm-5.3-flash-max"),
            ("normal", "workbuddy/deepseek-v4.1-flash"),
        ]
        for complexity, expected in cases:
            fields, reasons = router.governed_select(
                dict(MANUAL_TASK, complexity=complexity), self.AUTO_POLICY,
                automatic=True, trusted_routes=candidates)
            self.assertEqual(reasons, (), (complexity, reasons))
            self.assertEqual(fields["model"], expected)

        fields, reasons = router.governed_select(
            dict(MANUAL_TASK, kind="test"), self.AUTO_POLICY,
            automatic=True, trusted_routes=candidates)
        self.assertEqual(reasons, ())
        self.assertEqual(fields["model"], "workbuddy/hy4flash-free")

    def test_default_automatic_blocked_even_with_poisoned_task_fields(self):
        # 任务 / 策略里的自述布尔字段与假 trusted_routes 都不得放行自动派工。
        poisoned = dict(
            MANUAL_TASK,
            fallback_locked=True, route_verified=True, agent_supported=True,
            billing_verified=True, billing_authorized=True, observed=True,
            verified=True, trusted_routes=self._candidates())
        fields, reasons = router.governed_select(
            poisoned, self.AUTO_POLICY, automatic=True)
        self.assertEqual(fields, {})
        self.assertTrue(reasons)
        self.assertTrue(any("自动派工一律阻断" in r for r in reasons))

    def test_false_evidence_rejected_with_reason(self):
        bad = model_policy.trusted_route(
            "workbuddy/hy4flash-free", fallback_locked=False)
        fields, reasons = router.governed_select(
            MANUAL_TASK, self.AUTO_POLICY, automatic=True, trusted_routes=[bad])
        self.assertEqual(fields, {})
        self.assertTrue(any("fallback_lock" in r for r in reasons))

    def test_balanced_auto_also_requires_fallback_evidence(self):
        bad = model_policy.trusted_route(
            "workbuddy/hy4flash-free", fallback_locked=False)
        policy = dict(self.AUTO_POLICY, mode="balanced")
        fields, reasons = router.governed_select(
            MANUAL_TASK, policy, automatic=True, trusted_routes=[bad])
        self.assertEqual(fields, {})
        self.assertTrue(any("回退" in r for r in reasons))

    def test_out_of_pool_model_rejected_by_choose_routes(self):
        # 模型虽在独立白名单，但池外 / GPT 由 choose_routes 拒绝。
        policy = dict(self.AUTO_POLICY,
                      allowed_models=["gpt-4", "workbuddy/hy4flash-free"])
        gpt = model_policy.trusted_route(
            "gpt-4", provider="openai", fallback_locked=True)
        fields, reasons = router.governed_select(
            MANUAL_TASK, policy, automatic=True, trusted_routes=[gpt])
        self.assertEqual(fields, {})
        self.assertTrue(any("gpt" in r.lower() for r in reasons))

    def test_independent_whitelist_blocks_candidate(self):
        candidate = model_policy.trusted_route(
            "trae-cn/deepseek-v4.1-flash-max", fallback_locked=True)
        policy = dict(self.AUTO_POLICY, allowed_models=["workbuddy/hy4flash-free"])
        fields, reasons = router.governed_select(
            dict(MANUAL_TASK, complexity="high"), policy,
            automatic=True, trusted_routes=[candidate])
        self.assertEqual(fields, {})
        self.assertTrue(any("独立白名单" in r for r in reasons))

    def test_automatic_fields_match_runner_contract(self):
        fields, reasons = router.governed_select(
            dict(MANUAL_TASK, kind="test"), self.AUTO_POLICY,
            automatic=True, trusted_routes=self._candidates())
        self.assertEqual(reasons, ())
        self.assertEqual(set(fields), {
            "agent", "model", "provider", "billing_source", "capabilities",
            "route_verified", "fallback_locked", "evidence_source",
            "automatic", "mode"})
        self.assertTrue(fields["automatic"])
        self.assertTrue(fields["route_verified"])
        self.assertTrue(fields["fallback_locked"])
        self.assertEqual(fields["evidence_source"], "native_trace")
        decision = delegation.check_dispatch(
            delegation.policy_from(self.AUTO_POLICY),
            fields["agent"], fields["model"],
            automatic=True, route_verified=fields["route_verified"])
        self.assertTrue(decision.ok, decision.reasons)

    def test_manual_route_ignores_trusted_routes(self):
        # 手工明确指定仍走受控历史，不受 trusted_routes 影响。
        fields, reasons = router.governed_select(
            MANUAL_TASK, self.AUTO_POLICY, automatic=False,
            trusted_routes=self._candidates())
        self.assertEqual(reasons, ())
        self.assertEqual(fields["model"], "workbuddy/hy4flash-free")
        self.assertFalse(fields["fallback_locked"])
        self.assertFalse(fields["automatic"])

    def test_queue_with_manually_pinned_model_will_not_choose_a_backup(self):
        model = "workbuddy/deepseek-v4.1-flash"
        task = dict(MANUAL_TASK, model=model)
        alternate = model_policy.trusted_route("workbuddy/hy4flash-free", fallback_locked=True)
        unavailable = model_policy.trusted_route(model, fallback_locked=False)
        fields, reasons = router.governed_select(task, self.AUTO_POLICY, automatic=True,
                                                selection_automatic=False,
                                                trusted_routes=[alternate, unavailable])
        self.assertFalse(fields)
        self.assertTrue(reasons)
        verified = model_policy.trusted_route(model, fallback_locked=True)
        fields, reasons = router.governed_select(task, self.AUTO_POLICY, automatic=True,
                                                selection_automatic=False,
                                                trusted_routes=[alternate, verified])
        self.assertEqual(reasons, ())
        self.assertEqual(fields["model"], model)
        self.assertIs(fields["automatic"], True)


if __name__ == "__main__":
    unittest.main()
