"""P8 D2 贡献统计看板接入测试。

不访问运行数据库、不读取凭据、不启动服务；只用合成快照验证声明、路由预期、
组合/空缺记录以及只读卡片（DOM textContent）约定。
"""
import json
import unittest
from pathlib import Path
from unittest import mock

import board
import contribution

ROOT = Path(__file__).resolve().parents[1]
APP_JS = ROOT / "web" / "app.js"
INDEX_HTML = ROOT / "web" / "index.html"


def _run(run_id, evidence=None, model=""):
    return {"id": run_id, "model": model, "evidence": evidence or {}}


def _task(task_id, *, role="development", contribution_value="UNKNOWN", runs=None):
    return {
        "id": task_id,
        "governance": {
            "task": task_id,
            "legacy": False,
            "contribution": contribution_value,
            "execution_role": role,
            "mode": "strict",
            "delegation_required": True,
            "allowed_agents": [],
            "allowed_models": [],
            "takeover_policy": {},
        },
        "runs": runs or [],
    }


def _valid_evidence():
    return {
        "native_identity": {
            "model": "workbuddy/hy4flash-free",
            "provider": "workbuddy",
            "observed": True,
            "verified": True,
            "source": "native_trace",
        },
        "delivery": {
            "process": {"status": "ok", "started": True, "exit_code": 0},
            "artifact": {"status": "valid"},
            "engineering": {"status": "ok", "passed": [True]},
        },
    }


class BoardApiTest(unittest.TestCase):
    """声明与路由预期：board API 必须公开 contribution_summary。"""

    def test_snapshot_declares_contribution_summary(self):
        with mock.patch.object(board, "created_projects", return_value=[]), \
                mock.patch("quota.public_snapshot", return_value={}), \
                mock.patch.object(board, "agents", return_value=[]):
            result = board.snapshot()
        self.assertIn("contribution_summary", result)
        self.assertIn("tasks", result)
        self.assertIn("quota", result)
        self.assertIn("states", result)
        self.assertEqual(result["contribution_summary"]["denominator"]["source"], "p8_default")


class ContributionSummaryTest(unittest.TestCase):
    """组合/空缺记录：缺字段保持 UNKNOWN，不制造成功。"""

    def test_empty_records_do_not_fabricate_success(self):
        summary = board.build_contribution_summary([])
        self.assertEqual(summary["denominator"]["source"], "p8_default")
        self.assertEqual(summary["denominator"]["count"], 5)
        self.assertEqual(summary["metrics"]["development_success_count"], 0)
        self.assertEqual(summary["metrics"]["real_run_starts"], 0)
        self.assertEqual(summary["billing"]["status"], "UNKNOWN")
        self.assertEqual(summary["token_usage"]["input_tokens"], 0)
        self.assertTrue(all(item["reason"] == "product_task_missing"
                            for item in summary["categories"]["unknown"]))

    def test_combination_records_classify_unknown_fallback_and_receipt(self):
        fallback = json.loads(json.dumps(_valid_evidence()))
        fallback["native_identity"]["fallback"] = True
        failed = json.loads(json.dumps(_valid_evidence()))
        failed["delivery"]["receipt_status"] = "failed"
        tasks = [
            _task("A1", contribution_value="accepted:r1",
                  runs=[_run("r1", _valid_evidence(), "workbuddy/hy4flash-free")]),
            _task("A2", contribution_value="accepted:r2",
                  runs=[_run("r2", fallback, "workbuddy/hy4flash-free")]),
            _task("B", role="test_execution", runs=[_run("r3", _valid_evidence())]),
            _task("X", runs=[_run("rx", failed, "workbuddy/hy4flash-free")]),
        ]
        summary = board.build_contribution_summary(tasks)
        self.assertEqual(summary["metrics"]["development_success_count"], 0)
        self.assertEqual(summary["metrics"]["real_run_starts"], 4)
        self.assertTrue(any(item.get("reason") == "contributor_source_unknown"
                            for item in summary["categories"]["unknown"]))
        self.assertTrue(any(item.get("run_id") == "r2"
                            for item in summary["categories"]["model_fallbacks"]))
        self.assertTrue(any(item.get("run_id") == "rx"
                            for item in summary["categories"]["receipt_errors_but_valid"]))
        self.assertTrue(any(item.get("task_id") == "X" and
                            item.get("reason") == "not_in_frozen_denominator"
                            for item in summary["categories"]["non_product_tasks"]))
        self.assertEqual(summary["billing"]["status"], "UNKNOWN")

    def test_missing_fields_are_unknown(self):
        tasks = [_task("A1", contribution_value="accepted:r1", runs=[_run("r1", {})])]
        summary = board.build_contribution_summary(tasks)
        by_run = [item for item in summary["categories"]["unknown"]
                  if item.get("run_id") == "r1"]
        self.assertTrue(by_run)
        self.assertIn("receipt_status", by_run[0]["fields"])
        self.assertIn("observed_model", by_run[0]["fields"])

    def test_non_boolean_evidence_never_counts(self):
        evidence = _valid_evidence()
        evidence["native_identity"]["observed"] = "true"
        evidence["native_identity"]["verified"] = 1
        tasks = [_task("A1", contribution_value="accepted:r1",
                       runs=[_run("r1", evidence, "workbuddy/hy4flash-free")])]
        summary = board.build_contribution_summary(tasks)
        self.assertEqual(summary["metrics"]["development_success_count"], 0)
        self.assertTrue(any(item.get("reason") == "model_unverified"
                            for item in summary["categories"]["excluded"]))

    def test_token_usage_is_reported_per_column_without_plus(self):
        evidence = _valid_evidence()
        evidence["native_identity"].update(input_tokens=100, cache_tokens=20, output_tokens=5)
        summary = board.build_contribution_summary(
            [_task("A1", runs=[_run("r1", evidence)])])
        usage = summary["token_usage"]
        self.assertEqual(usage["input_tokens"], 100)
        self.assertEqual(usage["cache_tokens"], 20)
        self.assertEqual(usage["output_tokens"], 5)
        self.assertEqual(summary["billing"]["status"], "UNKNOWN")
        self.assertTrue(set(usage).issubset(
            {"input_tokens", "cache_tokens", "output_tokens", "unknown_usage_runs", "note"}))

    def test_summarize_still_counts_receipt_failed_with_valid_artifact(self):
        run = {
            "task_id": "A1", "run_id": "r9", "mock": False,
            "native_launched": True, "model_verified": True,
            "observed_model": "workbuddy/hy4flash-free",
            "observed_provider": "workbuddy", "artifact_verified": True,
            "tests_passed": True, "semantic_accepted": True,
            "receipt_status": "failed", "usage": {"input_tokens": 10},
        }
        task = {
            "id": "A1", "contribution_type": "development",
            "semantic_status": "accepted",
            "actual_contributors": [{"role": "developer", "source": "run:r9"}],
        }
        summary = contribution.summarize([task], [run])
        self.assertTrue(any(item.get("run_id") == "r9"
                            for item in summary["categories"]["receipt_errors_but_valid"]))
        self.assertEqual(summary["metrics"]["development_success_count"], 1)


def _probe_evidence(*, model="workbuddy/hy4flash-free", provider="workbuddy",
                    passed=(True, True), receipt="ok", changes=None, usage=True):
    """与系统 probe 同形状的 run.evidence_json（全部为系统事实，非回执自述）。"""
    evidence = {
        "native_identity": {
            "model": model, "provider": provider, "run_id": "r1",
            "observed": True, "verified": True, "source": "native_trace",
        },
        "delivery": {
            "process": {"status": "ok", "started": True, "exit_code": 0},
            "artifact": {"status": "valid"},
            "engineering": {"status": "ok", "passed": list(passed)},
            "scope": {"status": "ok", "paths": ["board.py"]},
            "snapshot": {"status": "ok"},
            "receipt": {"status": receipt},
            "changes": {"board.py": "modified"} if changes is None else changes,
        },
    }
    if usage:
        evidence["usage"] = {"input_tokens": 120, "cache_read_tokens": 30, "output_tokens": 8}
    return evidence


def _probe_task(*, accepted="accepted:r1", state="DONE", task_id=41,
                evidence=None, contribution_value=None):
    gov = {
        "task": task_id, "legacy": False,
        "contribution": accepted if contribution_value is None else contribution_value,
        "execution_role": "development", "mode": "strict",
        "delegation_required": True, "allowed_agents": [], "allowed_models": [],
        "takeover_policy": {},
    }
    return {
        "id": task_id, "state": state, "current_run": "r1",
        "outputs": ["board.py"], "write_scope": ["board.py", "web/app.js"],
        "governance": gov,
        "runs": [{
            "id": "r1", "agent": "WorkBuddy", "model": "workbuddy/hy4flash-free",
            "status": "review", "evidence": evidence if evidence is not None else _probe_evidence(),
        }],
    }


class RealSnapshotTest(unittest.TestCase):
    """真实验收归因：系统事实齐备才计 1/1；错配与旧快照均不得计入。"""

    def test_success_probe_counts_one_of_one_with_trusted_executor(self):
        summary = board.build_contribution_summary([_probe_task()])
        self.assertEqual(summary["denominator"]["source"], "project_snapshot")
        self.assertEqual(summary["denominator"]["count"], 1)
        self.assertEqual(summary["metrics"]["development_success_count"], 1)
        self.assertEqual(summary["metrics"]["development_success_rate"], 1.0)
        self.assertEqual(summary["token_usage"]["cache_tokens"], 30)
        unit = summary["development_successes"][0]
        self.assertEqual(unit["receipt_statuses"], ["ok"])
        contributor = unit["contributors"][0]
        self.assertEqual(contributor["role"], "executor")
        self.assertEqual(contributor["source"], "run:r1")
        self.assertEqual(contributor["source_kind"], "system")
        self.assertEqual(contributor["agent"], "WorkBuddy")
        self.assertIn("board.py", contributor["scope"])
        # 冻结 A1–D 为独立审计对照，不因本轮数值任务伪造成功。
        self.assertEqual(summary["frozen_audit"]["denominator"]["source"], "p8_default")
        self.assertEqual(summary["frozen_audit"]["metrics"]["development_success_count"], 0)

    def test_receipt_status_comes_from_delivery_receipt(self):
        task = _probe_task(evidence=_probe_evidence(receipt="failed"))
        summary = board.build_contribution_summary([task])
        self.assertEqual(summary["metrics"]["development_success_count"], 1)
        self.assertEqual(summary["development_successes"][0]["receipt_statuses"], ["failed"])
        self.assertTrue(any(item.get("run_id") == "r1" for item in
                            summary["categories"]["receipt_errors_but_valid"]))

    def test_observed_mismatch_and_non_true_engineering_are_blocked(self):
        mismatch = _probe_task(evidence=_probe_evidence(model="workbuddy/glm-5.3-flash"))
        self.assertEqual(board.build_contribution_summary([mismatch])
                         ["metrics"]["development_success_count"], 0)
        not_true = _probe_task(evidence=_probe_evidence(passed=(True, "true")))
        self.assertEqual(board.build_contribution_summary([not_true])
                         ["metrics"]["development_success_count"], 0)

    def test_accepted_run_mismatch_and_old_snapshot_are_not_counted(self):
        mismatch = _probe_task(accepted="accepted:r0")
        self.assertEqual(board.build_contribution_summary([mismatch])
                         ["metrics"]["development_success_count"], 0)
        old = _probe_task(accepted="UNKNOWN", contribution_value="UNKNOWN", evidence={})
        old["governance"]["legacy"] = True  # 旧快照未纳入治理
        summary = board.build_contribution_summary([old])
        self.assertEqual(summary["denominator"]["source"], "p8_default")
        self.assertEqual(summary["metrics"]["development_success_count"], 0)

    def test_missing_usage_is_unknown_not_zero_claim(self):
        task = _probe_task(evidence=_probe_evidence(usage=False))
        summary = board.build_contribution_summary([task])
        self.assertEqual(summary["metrics"]["development_success_count"], 1)
        self.assertEqual(summary["token_usage"]["unknown_usage_runs"], 1)
        self.assertEqual(summary["token_usage"]["input_tokens"], 0)


class UiContractTest(unittest.TestCase):
    """仅建卡：只读卡片由 textContent 构建，禁止新的未转义 HTML。"""

    def test_index_declares_contribution_host(self):
        html = INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn('id="contributionBoard"', html)

    def test_app_js_renders_contribution_without_inner_html(self):
        js = APP_JS.read_text(encoding="utf-8")
        self.assertIn("contribution_summary", js)
        self.assertIn("paintContribution", js)
        self.assertIn("textContent", js)
        self.assertNotIn("innerHTML", js)

    def test_app_js_marks_project_stats_and_frozen_audit_separately(self):
        js = APP_JS.read_text(encoding="utf-8")
        self.assertIn("project_snapshot", js)
        self.assertIn("当前项目统计", js)
        self.assertIn("冻结审计对照", js)
        self.assertIn("frozen_audit", js)


if __name__ == "__main__":
    unittest.main()
