"""P8.1 单卡结构化摘要与有界等待的独立用例。

导入期零副作用：不写全局 TEAMDESK_ROOT/DATA，不建目录，不改环境变量。
每个用例在 TemporaryDirectory 内建库，用局部 mock.patch 临时替换模块级
ROOT/DATA，退出时按逆序恢复全部临时状态；不触碰工程内管理目录、不遗留目录。
"""
import contextlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import runtime_config
import store
import server
import team
from task_state import COMPLETE, REVIEW, RUNNING

_ZERO = "0" * 64
_ONE = "1" * 64
_TWO = "2" * 64


class _Clock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value


def _make_case(name, *, current_run="", run=None, state=RUNNING):
    """建一个隔离项目，写入单任务与可选的本轮 run（沿用旧接口）。"""
    root = store.new_project(name)
    with store.db(root, write=True) as con:
        ident = con.execute(
            "INSERT INTO tasks(title,brief,agent,model,mode,inputs,outputs,deps,state,summary) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            ("标题", "说明", "WorkBuddy", "workbuddy/hy4flash-free", "write",
             "[]", "[]", "[]", state, "完成实现"),
        ).lastrowid
        if current_run:
            con.execute("UPDATE tasks SET current_run=? WHERE id=?", (current_run, ident))
        if run is not None:
            evidence = run.get("evidence", {})
            if not isinstance(evidence, str):
                evidence = json.dumps(evidence, ensure_ascii=False)
            con.execute(
                "INSERT INTO runs(id,task,attempt,agent,model,status,reason,before_json,after_json,evidence_json) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (current_run, ident, 1, run.get("agent", "WorkBuddy"),
                 run.get("model", "workbuddy/hy4flash-free"), run.get("status", "review"), "",
                 json.dumps(run.get("before", {}), ensure_ascii=False),
                 json.dumps(run.get("after", {}), ensure_ascii=False), evidence),
            )
    return root, ident


class TaskSummaryTests(unittest.TestCase):
    def setUp(self):
        """逐用例临时目录 + 局部 patch；逆序恢复，零残留、不污染其它用例。"""
        stack = contextlib.ExitStack()
        tmp = tempfile.TemporaryDirectory(prefix="p81-summary-test-")
        stack.callback(tmp.cleanup)
        base = Path(tmp.name)
        root = base / "projects"
        data = base / "data"
        root.mkdir()
        data.mkdir()
        for module in (store, runtime_config, server):
            stack.enter_context(mock.patch.object(module, "ROOT", root))
            stack.enter_context(mock.patch.object(module, "DATA", data))
        self.addCleanup(stack.close)
        self.tmp_root = root
        self.tmp_data = data

    def test_success_summary(self):
        """真实系统证据：source=system、绑定本轮、观测已核验、工程逐项通过。"""
        rid = "11111111-1111-1111-1111-111111111111"
        evidence = {
            "native_identity": {
                "source": "system", "verified": True, "observed": True,
                "model": "workbuddy/hy4flash-free", "provider": "workbuddy", "run_id": rid,
            },
            "delivery": {
                "process": {"status": "ok", "started": True, "exit_code": 0},
                "engineering": {"status": "ok", "passed": [True, True]},
                "recovery": {"action": "review", "reason": "trusted"},
            },
        }
        name, ident = _make_case(
            "success", current_run=rid, state=COMPLETE,
            run={"evidence": evidence,
                 "before": {"a.py": {"sha256": _ZERO}},
                 "after": {"a.py": {"sha256": _ONE}, "b.py": {"sha256": _TWO}}},
        )
        with store.db(name, write=True) as con:
            con.execute("UPDATE tasks SET summary=? WHERE id=?", ("完成：password=hunter2", ident))

        result = server.task_summary("success", ident)
        self.assertEqual(result["task_id"], ident)
        self.assertEqual(result["state"], COMPLETE)
        self.assertEqual(result["run_id"], rid)
        self.assertEqual(result["agent"], "WorkBuddy")
        self.assertEqual(result["model"], "workbuddy/hy4flash-free")
        self.assertEqual(result["files"], ["a.py", "b.py"])
        self.assertEqual(result["tests"], "通过 2/2")
        self.assertEqual(result["leftovers"], "无遗留")
        self.assertIn("[已脱敏]", result["changes"])
        self.assertNotIn("hunter2", result["changes"])
        self.assertIn(rid, result["evidence"])
        self.assertIn(str(store.project(name)), result["evidence"])

    def test_process_started_without_native_observation(self):
        """真实进程已启动但原生观测未核验：Agent 可报，Model 仍 UNKNOWN。"""
        rid = "33333333-3333-3333-3333-333333333333"
        evidence = {
            "native_identity": {
                "source": "claim", "verified": False, "observed": False,
                "model": "workbuddy/hy4flash-free", "run_id": rid,
            },
            "delivery": {"process": {"status": "ok", "started": True, "exit_code": 0}},
        }
        _, ident = _make_case("started", current_run=rid, state=RUNNING,
                              run={"evidence": evidence, "before": {}, "after": {}})
        result = server.task_summary("started", ident)
        self.assertEqual(result["agent"], "WorkBuddy")
        self.assertEqual(result["model"], "UNKNOWN")
        self.assertEqual(result["tests"], "UNKNOWN")

    def test_legacy_data_summary(self):
        """旧数据：无本轮 run，身份与测试明确 UNKNOWN，不伪造证据。"""
        _, ident = _make_case("legacy", state=COMPLETE)
        result = server.task_summary("legacy", ident)
        self.assertEqual(result["agent"], "UNKNOWN")
        self.assertEqual(result["model"], "UNKNOWN")
        self.assertEqual(result["files"], [])
        self.assertEqual(result["tests"], "UNKNOWN")
        self.assertEqual(result["changes"], "完成实现")
        self.assertEqual(result["run_id"], "")

    def test_old_schema_fails_closed(self):
        """旧库无 runs 表：读取降级为无 run，身份/测试 UNKNOWN，不报错。"""
        rid = "44444444-4444-4444-4444-444444444444"
        name, ident = _make_case(
            "oldschema", current_run=rid, state=COMPLETE,
            run={"evidence": {"native_identity": {
                     "source": "system", "verified": True, "observed": True,
                     "model": "workbuddy/hy4flash-free", "run_id": rid}},
                 "before": {}, "after": {}},
        )
        with store.db(name, write=True) as con:
            con.execute("DROP TABLE runs")
        result = server.task_summary("oldschema", ident)
        self.assertEqual(result["agent"], "UNKNOWN")
        self.assertEqual(result["model"], "UNKNOWN")
        self.assertEqual(result["tests"], "UNKNOWN")

    def test_missing_evidence_summary(self):
        """缺证据：run 存在但观测未核实/未绑定本轮，Agent 与 Model 均 UNKNOWN。"""
        rid = "22222222-2222-2222-2222-222222222222"
        evidence = {
            "native_identity": {
                "source": "system", "verified": False, "observed": False,
                "model": "workbuddy/hy4flash-free", "run_id": "other-run-id",
            },
        }
        _, ident = _make_case(
            "missing", current_run=rid, state=REVIEW,
            run={"evidence": evidence, "before": {}, "after": {}},
        )
        result = server.task_summary("missing", ident)
        self.assertEqual(result["agent"], "UNKNOWN")
        self.assertEqual(result["model"], "UNKNOWN")
        self.assertEqual(result["tests"], "UNKNOWN")
        self.assertEqual(result["leftovers"], "待队长验收")

    def test_run_mismatch_fails_closed(self):
        """运行错配：run 的 task 与本任务不一致，整条证据不予采信。"""
        rid = "55555555-5555-5555-5555-555555555555"
        name, ident = _make_case(
            "mismatch", current_run=rid, state=COMPLETE,
            run={"evidence": {"native_identity": {
                     "source": "system", "verified": True, "observed": True,
                     "model": "workbuddy/hy4flash-free", "run_id": rid}},
                 "delivery": {"process": {"started": True},
                              "engineering": {"status": "ok", "passed": [True]}}},
        )
        # 历史/异常数据夹具：store.db 固定开启外键约束，无法直接写入错配的
        # runs.task。以原生 sqlite3 打开同一个 board.db，临时关闭外键约束写入
        # 该错配行并提交后关闭连接；仅在夹具内模拟历史残留数据，产品 fail-closed
        # 逻辑与下列断言均无改动。
        con = sqlite3.connect(store.database_path(name))
        try:
            con.execute("PRAGMA foreign_keys=OFF")
            con.execute("UPDATE runs SET task=? WHERE id=?", (ident + 100, rid))
            con.commit()
        finally:
            con.close()
        result = server.task_summary("mismatch", ident)
        self.assertEqual(result["agent"], "UNKNOWN")
        self.assertEqual(result["model"], "UNKNOWN")
        self.assertEqual(result["files"], [])
        self.assertEqual(result["tests"], "UNKNOWN")

    def test_engineering_passed_requires_exact_true(self):
        """工程结果逐项必须布尔 True；1 等 truthy 值一律 UNKNOWN。"""
        rid = "66666666-6666-6666-6666-666666666666"
        evidence = {
            "native_identity": {"source": "system", "verified": True, "observed": True,
                                "model": "workbuddy/hy4flash-free", "run_id": rid},
            "delivery": {"engineering": {"status": "ok", "passed": [True, 1]}},
        }
        _, ident = _make_case("truthy", current_run=rid, state=COMPLETE,
                              run={"evidence": evidence, "before": {}, "after": {}})
        result = server.task_summary("truthy", ident)
        self.assertEqual(result["model"], "workbuddy/hy4flash-free")
        self.assertEqual(result["tests"], "UNKNOWN")

    def test_bounded_wait_timeout(self):
        """有界等待：超时只返回一次摘要并标记 timeout；完成则标记 done。"""
        clock = _Clock()
        calls = []

        def running_api(path):
            calls.append(path)
            return {"task_id": 7, "state": RUNNING}

        def make_advance(counter):
            def advance(seconds):
                counter.value += seconds
            return advance

        out = team.wait_summary("p", 7, timeout=3, interval=1,
                                api_call=running_api, sleep=make_advance(clock), clock=clock)
        self.assertEqual(out["wait"], "timeout")
        self.assertEqual(out["state"], RUNNING)
        self.assertEqual(len(calls), 4)
        self.assertIn("/api/task-summary?", calls[0])

        done_clock = _Clock()
        steps = []

        def done_api(path):
            steps.append(path)
            return {"task_id": 7, "state": COMPLETE} if len(steps) >= 2 else {"task_id": 7, "state": RUNNING}

        out2 = team.wait_summary("p", 7, timeout=10, interval=1,
                                 api_call=done_api, sleep=make_advance(done_clock), clock=done_clock)
        self.assertEqual(out2["wait"], "done")
        self.assertEqual(out2["state"], COMPLETE)
        self.assertEqual(len(steps), 2)

    def test_bounded_wait_truncates_sleep_to_deadline(self):
        """sleep 按 deadline 截短：总偏差不越过 deadline，剩余误差仅单次请求耗时。"""
        clock = _Clock()
        sleeps = []
        calls = []

        def running_api(path):
            calls.append(path)
            return {"task_id": 7, "state": RUNNING}

        def record_sleep(seconds):
            sleeps.append(seconds)
            clock.value += seconds

        out = team.wait_summary("p", 7, timeout=2.5, interval=10,
                                api_call=running_api, sleep=record_sleep, clock=clock)
        self.assertEqual(out["wait"], "timeout")
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(sleeps), 1)
        self.assertEqual(sleeps[0], 2.5)
        self.assertLessEqual(clock.value, 2.5)


if __name__ == "__main__":
    unittest.main()
