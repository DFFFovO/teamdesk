"""P8 A2c 发布治理测试：使用可信夹具演练验收门，不依赖真实授权/真实文件。"""

from __future__ import annotations

import hashlib
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import delegation
import release_governance as rg

RUN_ID = "a53382bc-2022-4267-a821-30f224679296"
TASK_ID = "16"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def binding(digest: str, *, source=delegation.SOURCE_SYSTEM,
            task=TASK_ID, run=RUN_ID, semantic="人工语义验收记录",
            verified=True, accepted=True):
    """可信来源夹具：系统/队长接口记录，verified+accepted。"""
    return rg.binding_from({
        "task_id": task,
        "run_id": run,
        "digest": digest,
        "human_semantic": semantic,
        "source": source,
        "verified": verified,
        "accepted": accepted,
    })


def approval(*, explicit=True, source="human_operator",
             channel=delegation.SOURCE_CAPTAIN, approved=True, verified=True):
    """可信操作者确认夹具（非模型/HTTP 自述）。"""
    return rg.takeover_approval_from({
        "task_id": TASK_ID,
        "run_id": RUN_ID,
        "authorization_channel_ref": channel,
        "reason": "队长明确接管以修复发布门",
        "scope": ["release_governance.py", "tests/test_release_governance.py"],
        "approved": approved,
        "explicit_confirmation": explicit,
        "confirmation_source": source,
        "verified": verified,
    })


class TakeoverTests(unittest.TestCase):
    def test_strict_rejects_missing_explicit_confirmation(self):
        result = rg.verify_takeover(
            approval(explicit=False), expected_task_id=TASK_ID,
            expected_run_id=RUN_ID, mode=delegation.MODE_STRICT)
        self.assertFalse(result.ok)
        self.assertTrue(any("显式确认" in reason for reason in result.reasons))

    def test_strict_rejects_model_and_http_self_report(self):
        for source in ("model_self_report", "http_self_report"):
            with self.subTest(source=source):
                result = rg.verify_takeover(
                    approval(source=source), expected_task_id=TASK_ID,
                    expected_run_id=RUN_ID, mode=delegation.MODE_STRICT)
                self.assertFalse(result.ok)
                self.assertTrue(any("自述" in reason for reason in result.reasons))

    def test_strict_rejects_untrusted_channel_and_missing_fields(self):
        result = rg.verify_takeover(
            approval(channel="model_claim"), expected_task_id=TASK_ID,
            expected_run_id=RUN_ID, mode=delegation.MODE_STRICT)
        self.assertFalse(result.ok)
        self.assertTrue(any("授权通道" in reason for reason in result.reasons))

        result = rg.verify_takeover(
            approval(approved=False), expected_task_id=TASK_ID,
            expected_run_id=RUN_ID, mode=delegation.MODE_STRICT)
        self.assertFalse(result.ok)
        self.assertTrue(any("未获批准" in reason for reason in result.reasons))

    def test_balanced_legal_approval_passes(self):
        result = rg.verify_takeover(
            approval(), expected_task_id=TASK_ID,
            expected_run_id=RUN_ID, mode=delegation.MODE_BALANCED)
        self.assertTrue(result.ok, result.reasons)
        self.assertEqual(result.reasons, ())

    def test_no_record_never_manufactures_authorization(self):
        result = rg.verify_takeover(
            None, expected_task_id=TASK_ID, expected_run_id=RUN_ID)
        self.assertFalse(result.ok)
        self.assertTrue(any("构造" in reason for reason in result.reasons))


class ReleaseGateTests(unittest.TestCase):
    def _clean_inputs(self):
        add_sha = sha("new")
        mod_before = sha("old")
        mod_after = sha("new-mod")
        del_sha = sha("deleted")
        manifest = [
            rg.ManifestEntry("new.py", rg.OP_ADD),
            rg.ManifestEntry("mod.py", rg.OP_MODIFY),
            rg.ManifestEntry("old.py", rg.OP_DELETE),
        ]
        baseline = {"mod.py": mod_before, "old.py": del_sha}
        current = {"mod.py": mod_after, "new.py": add_sha}
        bindings = {
            "new.py": [binding(add_sha)],
            "mod.py": [binding(mod_after)],
            "old.py": [binding(del_sha, source=delegation.SOURCE_CAPTAIN)],
        }
        return manifest, baseline, current, bindings, add_sha, mod_before, mod_after

    def _verify(self, manifest, baseline, current, bindings, **kwargs):
        return rg.verify_release(
            root=ROOT, manifest=manifest, baseline=baseline,
            current=current, bindings=bindings,
            task_id=TASK_ID, run_id=RUN_ID, **kwargs)

    def test_legitimate_release_passes(self):
        manifest, baseline, current, bindings, _, _, _ = self._clean_inputs()
        result = self._verify(manifest, baseline, current, bindings)
        self.assertTrue(result.ok, result.reasons)
        self.assertIsNotNone(result.audit)
        self.assertTrue(result.audit.ok)

    def test_direct_edit_without_claim_rejected(self):
        manifest, baseline, current, bindings, _, _, _ = self._clean_inputs()
        bindings.pop("mod.py")  # 直接编辑：无可信归因
        result = self._verify(manifest, baseline, current, bindings)
        self.assertFalse(result.ok)
        self.assertTrue(any("归因" in reason for reason in result.reasons))

    def test_post_acceptance_remodification_rejected(self):
        manifest, baseline, current, bindings, _, _, mod_after = self._clean_inputs()
        tampered = sha("tampered-after-acceptance")
        current["mod.py"] = tampered
        bindings["mod.py"] = [binding(mod_after)]  # 验收摘要仍为验收时的值
        result = self._verify(manifest, baseline, current, bindings)
        self.assertFalse(result.ok)
        self.assertTrue(any("验收后更改" in reason for reason in result.reasons))

    def test_conflicting_attribution_rejected(self):
        manifest, baseline, current, bindings, add_sha, _, _ = self._clean_inputs()
        bindings["new.py"] = [binding(add_sha), binding(
            add_sha, semantic="另一份冲突语义记录")]
        result = self._verify(manifest, baseline, current, bindings)
        self.assertFalse(result.ok)
        self.assertTrue(any("归因冲突" in reason for reason in result.reasons))

    def test_unregistered_addition_cannot_be_ignored(self):
        manifest, baseline, current, bindings, _, _, _ = self._clean_inputs()
        current["unregistered.py"] = sha("not-in-manifest")
        result = self._verify(manifest, baseline, current, bindings)
        self.assertFalse(result.ok)
        self.assertTrue(any("未登记新增" in reason for reason in result.reasons))

    def test_untrusted_and_unaccepted_source_rejected(self):
        manifest, baseline, current, bindings, add_sha, _, _ = self._clean_inputs()
        bindings["new.py"] = [binding(add_sha, source="model_self_report")]
        result = self._verify(manifest, baseline, current, bindings)
        self.assertFalse(result.ok)
        self.assertTrue(any("不可信" in reason or "未验收" in reason
                            for reason in result.reasons))

        bindings["new.py"] = [binding(add_sha, accepted=False)]
        result = self._verify(manifest, baseline, current, bindings)
        self.assertFalse(result.ok)
        self.assertTrue(any("accepted" in reason for reason in result.reasons))


class PathSafetyTests(unittest.TestCase):
    def test_traversal_and_management_dir_rejected(self):
        for path in ("../outside.py", "a/../../b.py", ".workbuddy/config.json",
                     "sub/node_modules/pkg.py", "/abs/path.py", "C:/drive.py"):
            with self.subTest(path=path):
                result = rg.verify_release(
                    root=ROOT,
                    manifest=[rg.ManifestEntry(path, rg.OP_ADD)],
                    baseline={}, current={path: sha("x")},
                    bindings={path: [binding(sha("x"))]},
                    task_id=TASK_ID, run_id=RUN_ID)
                self.assertFalse(result.ok)
                self.assertTrue(any("路径不安全" in reason
                                    for reason in result.reasons))

    def test_symlink_and_reparse_point_rejected(self):
        target = "linked.py"
        def inspector(full_path):
            return {"exists": True,
                    "is_link": full_path.endswith(target),
                    "is_reparse": full_path.endswith("reparse.py")}
        for path in (target, "reparse.py"):
            with self.subTest(path=path):
                result = rg.verify_release(
                    root=ROOT,
                    manifest=[rg.ManifestEntry(path, rg.OP_ADD)],
                    baseline={}, current={path: sha("x")},
                    bindings={path: [binding(sha("x"))]},
                    task_id=TASK_ID, run_id=RUN_ID,
                    path_inspector=inspector)
                self.assertFalse(result.ok)
                self.assertTrue(any("符号链接/重解析点" in reason
                                    for reason in result.reasons))

    def test_out_of_scope_delete_rejected(self):
        deleted = sha("deleted")
        result = rg.verify_release(
            root=ROOT, manifest=[rg.ManifestEntry("in_scope.py", rg.OP_ADD)],
            baseline={"other.py": deleted}, current={}, bindings={},
            task_id=TASK_ID, run_id=RUN_ID)
        self.assertFalse(result.ok)
        self.assertTrue(any("越界删除" in reason for reason in result.reasons))

    def test_malicious_paths_never_reach_disk_probe(self):
        """监控假 inspector：越界/非法路径一次也不得被探测。"""
        visited = []

        def monitor(full_path):
            visited.append(full_path)
            return {"exists": False, "is_link": False, "is_reparse": False}

        malicious = (
            "../outside.py", "a/../../outside.py", ".. /outside.py",
            "a\\..\\outside.py", ".GIT/config.json", "NODE_MODULES/pkg.py",
            "a.py.", "a.py ", "/abs/outside.py", "C:/outside.py",
        )
        for path in malicious:
            with self.subTest(path=path):
                visited.clear()
                result = rg.verify_release(
                    root=ROOT,
                    manifest=[rg.ManifestEntry(path, rg.OP_ADD)],
                    baseline={}, current={path: sha("x")},
                    bindings={path: [binding(sha("x"))]},
                    task_id=TASK_ID, run_id=RUN_ID,
                    path_inspector=monitor)
                self.assertFalse(result.ok)
                self.assertTrue(any("路径不安全" in reason
                                    for reason in result.reasons), result.reasons)
                self.assertEqual(visited, [],
                                 "非法路径被探测: %r" % (visited,))

    def test_valid_path_probe_stays_within_root(self):
        visited = []

        def monitor(full_path):
            visited.append(full_path)
            return {"exists": False, "is_link": False, "is_reparse": False}

        result = rg.verify_release(
            root=ROOT,
            manifest=[rg.ManifestEntry("ok.py", rg.OP_ADD)],
            baseline={}, current={"ok.py": sha("x")},
            bindings={"ok.py": [binding(sha("x"))]},
            task_id=TASK_ID, run_id=RUN_ID, path_inspector=monitor)
        self.assertTrue(result.ok, result.reasons)
        self.assertTrue(visited)
        for probed in visited:
            self.assertTrue(probed == ROOT or probed.startswith(ROOT + os.sep),
                            "探测越出 root: %s" % probed)

    def test_same_physical_path_different_spelling_rejected(self):
        cases = (
            ("sub/a.py", "sub\\a.py"),  # 斜线变体
            ("a.py", "A.PY"),           # 大小写变体
            ("a.py", "a.py."),          # 末尾点变体
        )
        for first, second in cases:
            with self.subTest(first=first, second=second):
                result = rg.verify_release(
                    root=ROOT,
                    manifest=[rg.ManifestEntry(first, rg.OP_ADD),
                              rg.ManifestEntry(second, rg.OP_ADD)],
                    baseline={}, current={}, bindings={},
                    task_id=TASK_ID, run_id=RUN_ID)
                self.assertFalse(result.ok)
                self.assertTrue(any("拼写" in reason or "不安全" in reason
                                    or "重复" in reason
                                    for reason in result.reasons), result.reasons)

    def test_root_reparse_point_rejected_before_components(self):
        visited = []

        def monitor(full_path):
            visited.append(full_path)
            return {"exists": True, "is_link": False,
                    "is_reparse": full_path == ROOT}

        result = rg.verify_release(
            root=ROOT,
            manifest=[rg.ManifestEntry("ok.py", rg.OP_ADD)],
            baseline={}, current={"ok.py": sha("x")},
            bindings={"ok.py": [binding(sha("x"))]},
            task_id=TASK_ID, run_id=RUN_ID, path_inspector=monitor)
        self.assertFalse(result.ok)
        self.assertTrue(any("重解析点" in reason for reason in result.reasons))
        self.assertEqual([p for p in visited if p != ROOT], [], visited)

    def test_non_string_and_broken_inspector_never_crash(self):
        visited = []

        def monitor(full_path):
            visited.append(full_path)
            return None  # 非法探针返回，不得导致异常退出

        result = rg.verify_release(
            root=ROOT,
            manifest=[rg.ManifestEntry(None, rg.OP_ADD)],
            baseline={None: sha("x")}, current={None: sha("x")},
            bindings={None: [binding(sha("x"))]},
            task_id=TASK_ID, run_id=RUN_ID, path_inspector=monitor)
        self.assertFalse(result.ok)
        self.assertTrue(any("非字符串" in reason for reason in result.reasons))
        self.assertEqual(visited, [])


if __name__ == "__main__":
    unittest.main()
