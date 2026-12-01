"""P8 D1 / D1a 贡献统计纯函数测试（标准库 unittest，无 Web/DB/网络依赖）。"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from contribution import summarize  # noqa: E402
from model_policy import MODEL_POOL  # noqa: E402

# 固定池中的真实 ID，避免用手写别名冒充真实观测。
POOL_MODEL = "workbuddy/hy4flash-free"
POOL_PROVIDER = "workbuddy"


def contributor(role="developer", source="run:r-1", scope="module"):
    return {"role": role, "source": source, "scope": scope}


def task(tid, ctype="development", contributors=None, takeover=False, semantic="accepted"):
    t = {"id": tid, "contribution_type": ctype}
    if contributors is not None:
        t["actual_contributors"] = contributors
    if takeover is not False:
        t["takeover"] = takeover
    if semantic is not None:
        t["semantic_status"] = semantic
    return t


def run(tid, rid, **overrides):
    r = {
        "task_id": tid,
        "run_id": rid,
        "mock": False,
        "native_launched": True,
        "observed_model": POOL_MODEL,
        "provider": POOL_PROVIDER,
        "model_verified": True,
        "artifact_verified": True,
        "tests_passed": True,
        "semantic_accepted": True,
        "receipt_status": "ok",
        "fallback": False,
        "direct_edit": False,
        "usage": {"input_tokens": 10, "cache_tokens": 2, "output_tokens": 5},
    }
    r.update(overrides)
    return r


class SummarizeTests(unittest.TestCase):
    def test_empty_inputs_use_default_denominator(self):
        result = summarize([], [])
        self.assertEqual(result["denominator"]["count"], 5)
        self.assertEqual(result["denominator"]["source"], "p8_default")
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        self.assertEqual(result["metrics"]["development_success_rate"], 0.0)
        self.assertFalse(result["metrics"]["meets_70_percent"])

    def test_single_development_success(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1")],
            frozen_product_task_ids=["A1"],
        )
        metrics = result["metrics"]
        self.assertEqual(metrics["development_success_count"], 1)
        self.assertEqual(metrics["development_success_rate"], 1.0)
        self.assertEqual(metrics["real_run_starts"], 1)
        self.assertEqual(len(result["development_successes"]), 1)
        unit = result["development_successes"][0]
        self.assertEqual(unit["contributing_runs"], ["r-1"])
        self.assertEqual(unit["observed_model"], POOL_MODEL)
        self.assertEqual(unit["provider"], POOL_PROVIDER)
        self.assertEqual(unit["usage"], {"input_tokens": 10, "cache_tokens": 2, "output_tokens": 5})

    def test_co_development_counts_once_with_all_authors(self):
        tasks = [task("A1", contributors=[
            contributor("developer", "run:r-1", "core"),
            contributor("developer", "run:r-2", "tests"),
        ])]
        runs = [run("A1", "r-1"), run("A1", "r-2")]
        result = summarize(tasks, runs, frozen_product_task_ids=["A1"])
        self.assertEqual(result["metrics"]["development_success_count"], 1)
        self.assertEqual(result["metrics"]["real_run_starts"], 2)
        self.assertEqual(len(result["development_successes"]), 1)
        unit = result["development_successes"][0]
        self.assertTrue(unit["co_developed"])
        self.assertEqual(len(unit["contributors"]), 2)
        self.assertEqual(unit["contributing_runs"], ["r-1", "r-2"])
        self.assertEqual(len(result["categories"]["co_development"]), 1)
        self.assertTrue(result["categories"]["co_development"][0]["counted_once"])

    def test_duplicate_run_id_deduped_as_one_start(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1"), run("A1", "r-1")],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["real_run_starts"], 1)
        self.assertEqual(result["metrics"]["development_success_count"], 1)
        self.assertEqual(result["development_successes"][0]["contributing_runs"], ["r-1"])

    def test_direct_takeover_listed_separately_not_counted(self):
        tasks = [task("A1", contributors=[contributor()], takeover={
            "active": True, "source": "human:approval", "scope": "A1",
        })]
        result = summarize(tasks, [run("A1", "r-1")], frozen_product_task_ids=["A1"])
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        takeovers = result["categories"]["takeovers"]
        self.assertEqual(len(takeovers), 1)
        self.assertFalse(takeovers[0]["counted_as_valid_delegation"])

    def test_failed_receipt_but_valid_evidence_counts(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1", receipt_status="failed")],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 1)
        receipts = result["categories"]["receipt_errors_but_valid"]
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0]["receipt_status"], "failed")
        self.assertTrue(receipts[0]["other_evidence_valid"])
        self.assertIn("failed", result["development_successes"][0]["receipt_statuses"])

    def test_mock_never_counts(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "m-1", mock=True, native_launched=False)],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        self.assertEqual(result["metrics"]["real_run_starts"], 0)
        self.assertIn("mock", [e["reason"] for e in result["categories"]["excluded"]])

    def test_unknown_fields_grouped(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1", observed_model=None, model_verified=None,
                 provider=None, usage={})],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        unknown = result["categories"]["unknown"]
        self.assertTrue(any(u.get("fields") and "observed_model" in u["fields"] for u in unknown))
        self.assertEqual(result["token_usage"]["unknown_usage_runs"], 1)

    def test_model_fallback_to_gpt_blocked_and_flagged(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1", fallback=True, observed_model="gpt-4o", provider="openai")],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        fallbacks = result["categories"]["model_fallbacks"]
        self.assertEqual(len(fallbacks), 1)
        self.assertTrue(fallbacks[0]["fallback_to_gpt"])
        self.assertTrue(fallbacks[0]["blocked_from_numerator"])

    def test_docs_and_review_excluded(self):
        tasks = [
            task("A1", ctype="docs", semantic=None),
            task("A2", ctype="review", semantic=None),
        ]
        result = summarize(tasks, [], frozen_product_task_ids=["A1", "A2"])
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        reasons = [e["reason"] for e in result["categories"]["excluded"]]
        self.assertEqual(reasons.count("contribution_type_not_development"), 2)

    def test_token_usage_kept_separate_no_quota_inference(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1", usage={"input_tokens": 100, "cache_tokens": 20, "output_tokens": 7}),
             run("A1", "r-2", usage={"input_tokens": 50, "cache_tokens": 10, "output_tokens": 3})],
            frozen_product_task_ids=["A1"],
        )
        usage = result["token_usage"]
        self.assertEqual(usage["input_tokens"], 150)
        self.assertEqual(usage["cache_tokens"], 30)
        self.assertEqual(usage["output_tokens"], 10)
        self.assertEqual(result["billing"]["status"], "UNKNOWN")
        blob = json.dumps(result, ensure_ascii=False).lower()
        self.assertNotIn("plus_deduction", blob)
        self.assertNotIn("quota", blob)

    def test_gpt_verified_model_excluded(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1", observed_model="gpt-4o", provider="openai")],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        self.assertIn("gpt_model_or_provider",
                      [e["reason"] for e in result["categories"]["excluded"]])

    def test_semantic_rejected_excluded(self):
        result = summarize(
            [task("A1", contributors=[contributor()], semantic="rejected")],
            [run("A1", "r-1")],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        self.assertIn("semantic_not_accepted",
                      [e["reason"] for e in result["categories"]["excluded"]])

    def test_direct_edit_invalidates_acceptance(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1", direct_edit=True)],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        self.assertEqual(len(result["categories"]["direct_edits"]), 1)

    def test_old_snapshot_without_p8_fields_is_compatible(self):
        old_tasks = [{"id": "legacy-1", "contribution_type": "development"}]
        old_runs = [{"task_id": "legacy-1", "run_id": "legacy-run"}]
        result = summarize(old_tasks, old_runs, frozen_product_task_ids=["legacy-1"])
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        self.assertTrue(any(u.get("reason") == "semantic_acceptance_unknown"
                            for u in result["categories"]["unknown"]))
        self.assertIsInstance(json.dumps(result, ensure_ascii=False), str)

    # ---- D1a 收紧反例 ----

    def test_pool_examples_are_real_ids(self):
        self.assertIn((POOL_MODEL, POOL_PROVIDER), MODEL_POOL)
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1")],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 1)

    def test_other_pool_model_counts(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1", observed_model="trae-cn/glm-5.3-flash-max",
                 provider="trae-cn")],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 1)
        self.assertEqual(result["development_successes"][0]["observed_model"],
                         "trae-cn/glm-5.3-flash-max")
        self.assertEqual(result["development_successes"][0]["provider"], "trae-cn")

    def test_unknown_provider_excluded_and_grouped(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1", provider="UNKNOWN", observed_provider="UNKNOWN")],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        reasons = [e["reason"] for e in result["categories"]["excluded"]]
        self.assertIn("provider_unknown", reasons)
        self.assertTrue(any(u.get("fields") and "provider" in u["fields"]
                            for u in result["categories"]["unknown"]))

    def test_non_string_model_excluded(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1", observed_model={"name": POOL_MODEL})],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        self.assertIn("model_unknown",
                      [e["reason"] for e in result["categories"]["excluded"]])

    def test_pool_external_non_gpt_model_excluded(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1", observed_model="my-private-model", provider=POOL_PROVIDER)],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        self.assertIn("model_out_of_pool",
                      [e["reason"] for e in result["categories"]["excluded"]])

    def test_provider_mismatch_with_pool_model_excluded(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1", observed_model=POOL_MODEL, provider="trae-cn")],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        self.assertIn("model_out_of_pool",
                      [e["reason"] for e in result["categories"]["excluded"]])

    def test_model_fallback_excluded_even_with_pool_model(self):
        result = summarize(
            [task("A1", contributors=[contributor()])],
            [run("A1", "r-1", fallback=True)],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        self.assertIn("model_fallback",
                      [e["reason"] for e in result["categories"]["excluded"]])
        fallbacks = result["categories"]["model_fallbacks"]
        self.assertEqual(len(fallbacks), 1)
        self.assertTrue(fallbacks[0]["blocked_from_numerator"])

    def test_string_and_dict_evidence_not_accepted(self):
        result = summarize(
            [task("A1", contributors=[contributor()]), task("A2", contributors=[contributor()])],
            [run("A1", "r-1", native_launched="true"),
             run("A2", "r-2", artifact_verified={"ok": True})],
            frozen_product_task_ids=["A1", "A2"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        reasons = [e["reason"] for e in result["categories"]["excluded"]]
        self.assertIn("native_not_launched", reasons)
        self.assertIn("artifact_unverified", reasons)

    def test_arbitrary_takeover_dict_not_treated_as_evidence(self):
        result = summarize(
            [task("A1", contributors=[contributor()], takeover={"note": "maybe"})],
            [run("A1", "r-1")],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 1)
        self.assertEqual(len(result["categories"]["takeovers"]), 0)

    def test_contribution_without_real_source_not_confirmed(self):
        result = summarize(
            [task("A1", contributors=[contributor(source=None)])],
            [run("A1", "r-1")],
            frozen_product_task_ids=["A1"],
        )
        self.assertEqual(result["metrics"]["development_success_count"], 0)
        self.assertTrue(any(u.get("reason") == "contributor_source_unknown"
                            for u in result["categories"]["unknown"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
