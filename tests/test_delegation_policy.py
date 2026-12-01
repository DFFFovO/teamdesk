"""P8 A1 委派守卫核心测试（仅用标准库 unittest）。

覆盖：strict 拒绝、balanced 有依据且显式授权、未派工、Mock、接管、
仅回执、归因，以及 policy_from 枚举/白名单/隐式 GPT fallback 校验。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from delegation import (
    MODE_STRICT,
    MODE_BALANCED,
    ROLE_DEVELOPMENT,
    ROLE_TEST_EXECUTION,
    SOURCE_SYSTEM,
    SOURCE_CAPTAIN,
    SOURCE_MODEL_SELF,
    policy_from,
    check_dispatch,
    check_acceptance,
    audit_changes,
)


SHA = "a" * 64
SHA2 = "b" * 64


def strict_policy(**overrides):
    data = {
        "mode": MODE_STRICT,
        "execution_role": ROLE_DEVELOPMENT,
        "delegation_required": True,
        "allowed_agents": ["dev-a"],
        "allowed_models": ["deepseek-max", "glm-max"],
        "run_id": "run-1",
    }
    data.update(overrides)
    return policy_from(data)


def valid_evidence(**overrides):
    ev = {
        "run_id": "run-1",
        "attempts": 1,
        "dispatch": {
            "source": SOURCE_SYSTEM, "verified": True, "delegated": True,
            "agent": "dev-a", "model": "deepseek-max",
            "automatic": False, "route_verified": False,
        },
        "native_launch": {
            "source": SOURCE_SYSTEM, "verified": True, "launched": True,
        },
        "model_identity": {
            "source": SOURCE_SYSTEM, "verified": True,
            "model": "deepseek-max", "provider": "deepseek", "observed": True,
        },
        "file_evidence": [
            {"source": SOURCE_SYSTEM, "verified": True,
             "path": "delegation.py", "sha256": SHA},
        ],
        "engineering": {
            "source": SOURCE_SYSTEM, "verified": True, "passed": True,
        },
        "semantic_approval": {
            "source": SOURCE_SYSTEM, "verified": True, "approved": True,
        },
    }
    ev.update(overrides)
    return ev


class TestPolicyFrom(unittest.TestCase):

    def test_defaults_to_strict(self):
        p = policy_from({"allowed_agents": ["a"], "allowed_models": ["m"]})
        self.assertEqual(p.mode, MODE_STRICT)
        self.assertTrue(p.delegation_required)
        self.assertEqual(p.execution_role, ROLE_DEVELOPMENT)
        self.assertFalse(p.implicit_gpt_fallback)

    def test_rejects_bad_mode(self):
        with self.assertRaises(ValueError):
            policy_from({"mode": "yolo", "allowed_agents": ["a"],
                         "allowed_models": ["m"]})

    def test_rejects_bad_execution_role(self):
        with self.assertRaises(ValueError):
            policy_from({"execution_role": "playground",
                         "allowed_agents": ["a"], "allowed_models": ["m"]})

    def test_rejects_empty_or_nonstring_whitelist(self):
        with self.assertRaises(ValueError):
            policy_from({"allowed_agents": [""], "allowed_models": ["m"]})
        with self.assertRaises(ValueError):
            policy_from({"allowed_agents": ["a"], "allowed_models": [123]})

    def test_rejects_implicit_gpt_fallback(self):
        with self.assertRaises(ValueError):
            policy_from({"allowed_agents": ["a"], "allowed_models": ["m"],
                         "implicit_gpt_fallback": True})

    def test_strict_forces_takeover_approval(self):
        p = policy_from({
            "allowed_agents": ["a"], "allowed_models": ["m"],
            "takeover_policy": {"require_explicit_approval": False},
        })
        self.assertTrue(p.takeover_policy["require_explicit_approval"])
        self.assertEqual(p.takeover_policy["trusted_interfaces"],
                         frozenset({SOURCE_CAPTAIN}))


class TestCheckDispatch(unittest.TestCase):

    def test_strict_accepts_verified_non_gpt(self):
        p = strict_policy()
        d = check_dispatch(p, "dev-a", "deepseek-max",
                           automatic=True, route_verified=True)
        self.assertTrue(d, d.reasons)

    def test_strict_rejects_gpt_even_if_whitelisted(self):
        p = strict_policy(allowed_models=["deepseek-max", "gpt-4o"])
        d = check_dispatch(p, "dev-a", "gpt-4o",
                           automatic=False, route_verified=False)
        self.assertFalse(d)
        self.assertTrue(any("GPT" in r for r in d.reasons))

    def test_strict_rejects_empty_model(self):
        p = strict_policy()
        d = check_dispatch(p, "dev-a", "",
                           automatic=False, route_verified=False)
        self.assertFalse(d)
        self.assertTrue(any("空模型" in r for r in d.reasons))

    def test_strict_rejects_agent_outside_whitelist(self):
        p = strict_policy()
        d = check_dispatch(p, "intruder", "deepseek-max",
                           automatic=False, route_verified=False)
        self.assertFalse(d)

    def test_automatic_requires_route_verified(self):
        p = strict_policy()
        d = check_dispatch(p, "dev-a", "deepseek-max",
                           automatic=True, route_verified=False)
        self.assertFalse(d)
        self.assertTrue(any("route_verified" in r for r in d.reasons))

    def test_automatic_gpt_fallback_blocked_in_balanced(self):
        p = policy_from({
            "mode": MODE_BALANCED,
            "allowed_agents": ["dev-a"],
            "allowed_models": ["gpt-4o"],
        })
        d = check_dispatch(p, "dev-a", "gpt-4o",
                           automatic=True, route_verified=True)
        self.assertFalse(d)
        self.assertTrue(any("回退" in r for r in d.reasons))

    def test_balanced_explicit_gpt_allowed_when_whitelisted(self):
        p = policy_from({
            "mode": MODE_BALANCED,
            "allowed_agents": ["dev-a"],
            "allowed_models": ["gpt-4o"],
        })
        d = check_dispatch(p, "dev-a", "gpt-4o",
                           automatic=False, route_verified=False)
        self.assertTrue(d, d.reasons)

    def test_test_execution_role_strict_blocks_gpt(self):
        p = strict_policy(execution_role=ROLE_TEST_EXECUTION)
        d = check_dispatch(p, "dev-a", "gpt-4o",
                           automatic=False, route_verified=False)
        self.assertFalse(d)


class TestCheckAcceptance(unittest.TestCase):

    def test_valid_evidence_passes(self):
        d = check_acceptance(strict_policy(), valid_evidence())
        self.assertTrue(d, d.reasons)

    def test_rejects_no_run_id(self):
        ev = valid_evidence()
        del ev["run_id"]
        d = check_acceptance(strict_policy(), ev)
        self.assertFalse(d)
        self.assertTrue(any("run_id" in r for r in d.reasons))

    def test_rejects_run_id_mismatch(self):
        d = check_acceptance(strict_policy(), valid_evidence(run_id="run-2"))
        self.assertFalse(d)

    def test_rejects_zero_attempts(self):
        d = check_acceptance(strict_policy(), valid_evidence(attempts=0))
        self.assertFalse(d)
        self.assertTrue(any("attempts" in r for r in d.reasons))

    def test_rejects_no_dispatch(self):
        ev = valid_evidence()
        del ev["dispatch"]
        d = check_acceptance(strict_policy(), ev)
        self.assertFalse(d)
        self.assertTrue(any("未派工" in r for r in d.reasons))

    def test_rejects_mock_evidence(self):
        d = check_acceptance(strict_policy(), valid_evidence(mock=True))
        self.assertFalse(d)
        self.assertTrue(any("Mock" in r for r in d.reasons))

    def test_rejects_receipt_only(self):
        ev = {
            "run_id": "run-1",
            "attempts": 1,
            "dispatch": {
                "source": SOURCE_SYSTEM, "verified": True, "delegated": True,
                "agent": "dev-a", "model": "deepseek-max",
                "automatic": False, "route_verified": False,
            },
            "receipt": {"exit_code": 0, "source": SOURCE_SYSTEM},
        }
        d = check_acceptance(strict_policy(), ev)
        self.assertFalse(d)
        self.assertTrue(any("原生启动" in r for r in d.reasons))
        self.assertTrue(any("仅回执" in r for r in d.reasons))

    def test_rejects_gpt_model_identity(self):
        ev = valid_evidence(model_identity={
            "source": SOURCE_SYSTEM, "verified": True,
            "model": "gpt-4o", "provider": "openai", "observed": True,
        })
        d = check_acceptance(strict_policy(), ev)
        self.assertFalse(d)
        self.assertTrue(any("GPT" in r for r in d.reasons))

    def test_rejects_expected_model_used_as_observed(self):
        ev = valid_evidence(model_identity={
            "source": SOURCE_SYSTEM, "verified": True,
            "model": "deepseek-max", "provider": "deepseek", "observed": False,
        })
        d = check_acceptance(strict_policy(), ev)
        self.assertFalse(d)
        self.assertTrue(any("observed" in r for r in d.reasons))

    def test_rejects_unapproved_takeover(self):
        ev = valid_evidence(
            takeover_occurred=True,
            takeover={
                "source": SOURCE_CAPTAIN, "verified": True,
                "approved": False, "reason": "临时", "explicit": True,
            },
        )
        d = check_acceptance(strict_policy(), ev)
        self.assertFalse(d)
        self.assertTrue(any("未获批准" in r for r in d.reasons))

    def test_rejects_model_self_report_takeover(self):
        ev = valid_evidence(
            takeover_occurred=True,
            takeover={
                "source": SOURCE_MODEL_SELF, "verified": True,
                "approved": True, "reason": "我自己批准的", "explicit": True,
            },
        )
        d = check_acceptance(strict_policy(), ev)
        self.assertFalse(d)
        self.assertTrue(any("无可信队长审批" in r for r in d.reasons))

    def test_balanced_takeover_with_evidence_and_explicit_approval(self):
        p = policy_from({
            "mode": MODE_BALANCED,
            "delegation_required": True,
            "allowed_agents": ["dev-a"],
            "allowed_models": ["deepseek-max"],
            "run_id": "run-1",
        })
        ev = valid_evidence(
            takeover_occurred=True,
            takeover={
                "source": SOURCE_CAPTAIN, "verified": True,
                "approved": True, "reason": "队长显式接管", "explicit": True,
            },
        )
        d = check_acceptance(p, ev)
        self.assertTrue(d, d.reasons)

    def test_rejects_swallowed_takeover(self):
        d = check_acceptance(strict_policy(),
                             valid_evidence(takeover_swallowed=True))
        self.assertFalse(d)
        self.assertTrue(any("吞掉" in r for r in d.reasons))


class TestAuditChanges(unittest.TestCase):

    def test_unattributed_change_rejected(self):
        r = audit_changes({"a.py": SHA}, {"a.py": SHA2}, {})
        self.assertFalse(r)
        self.assertIn("a.py", r.unattributed)

    def test_changed_after_acceptance_rejected(self):
        r = audit_changes(
            {"a.py": SHA},
            {"a.py": SHA2},
            {"a.py": {"source": SOURCE_SYSTEM, "verified": True,
                      "accepted_sha256": SHA}},
        )
        self.assertFalse(r)
        self.assertIn("a.py", r.changed_after_acceptance)

    def test_untrusted_attribution_rejected(self):
        r = audit_changes(
            {"a.py": SHA},
            {"a.py": SHA2},
            {"a.py": {"source": SOURCE_MODEL_SELF, "verified": True,
                      "accepted_sha256": SHA2}},
        )
        self.assertFalse(r)
        self.assertIn("a.py", r.untrusted_attribution)

    def test_trusted_attribution_accepted(self):
        r = audit_changes(
            {"a.py": SHA},
            {"a.py": SHA2},
            {"a.py": {"source": SOURCE_SYSTEM, "verified": True,
                      "accepted_sha256": SHA2}},
        )
        self.assertTrue(r, r.reasons)

    def test_unchanged_files_need_no_claim(self):
        r = audit_changes({"a.py": SHA}, {"a.py": SHA}, {})
        self.assertTrue(r, r.reasons)

    def test_new_file_needs_attribution(self):
        r = audit_changes({}, {"new.py": SHA}, {})
        self.assertFalse(r)
        self.assertIn("new.py", r.unattributed)


if __name__ == "__main__":
    unittest.main()
