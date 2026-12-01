import concurrent.futures
import os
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
from task_state import BLOCKED, CANCELLED, COMPLETE, FAILED, REVIEW, RUNNING


class ParallelDispatchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="TeamDesk 并行 ")
        self.addCleanup(temporary.cleanup)
        workspace = Path(temporary.name).resolve()
        patches = [
            patch.object(store, "ROOT", workspace),
            patch.dict(os.environ, {"TEAMDESK_PROJECT_CONCURRENCY": "3",
                                    "TEAMDESK_MAX_CONCURRENCY": "3", "TEAMDESK_AGENT_CONCURRENCY": "{}"}),
            patch.object(runner, "agents", return_value=[{"name": "WorkBuddy", "ready": True}]),
            patch.object(adapters, "invocation", side_effect=self.invocation),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.root = workspace / "工程"
        store.new_project(self.root.name)
        self.addCleanup(self.drain)

    def drain(self):
        with runner.ACTIVE_LOCK:
            items = [ident for root, ident in runner.ACTIVE if root == self.root]
        for ident in items:
            try:
                runner.cancel(self.root, ident, "清理测试任务")
            except ValueError:
                pass
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            with runner.ACTIVE_LOCK:
                if not any(root == self.root for root, _ in runner.ACTIVE):
                    return
            time.sleep(.03)
        self.fail("存在未退出的测试任务")

    def invocation(self, root, task, _):
        body = ('import pathlib,time\n'
                f'for f in ({task["outputs"]}): pathlib.Path(f).write_text("ok {task["attempts"]}")\n'
                'while not pathlib.Path("release.flag").exists(): time.sleep(.03)\n'
                'print(\'{"type":"result","result":"完成 Mock 执行"}\')\n')
        return [sys.executable, "-B", "-c", body], None, None

    def card(self, output=None, **options):
        data = dict(title="并发任务", brief="确定性 Mock", agent="WorkBuddy",
                    mode="write" if output else "read", outputs=[output] if output else [], timeout=8,
                    execution_role="test_execution")
        return board.create_task(self.root, data | options)

    def dispatch(self, ident):
        return runner.dispatch(self.root, ident)

    def release(self):
        (self.root / "release.flag").touch()

    def states(self):
        with store.db(self.root) as con:
            return dict(con.execute("SELECT id,state FROM tasks"))

    def wait(self, target):
        until = time.monotonic() + 10
        while time.monotonic() < until:
            rows = self.states()
            if all(rows[ident] == state for ident, state in target.items()):
                return rows
            time.sleep(.04)
        self.fail(f"期望状态 {target}，实际 {self.states()}")

    def test_three_workers_overlap_and_finish_and_release_locks(self):
        tasks = [self.card(f"run{i}.txt") for i in range(3)]
        for task in tasks:
            self.dispatch(task)
        self.assertEqual(set(self.states().values()), {RUNNING})
        with store.db(self.root) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM resource_locks").fetchone()[0], 3)
        fourth = self.card("fourth.txt")
        with self.assertRaisesRegex(ValueError, "全局并发上限"):
            self.dispatch(fourth)
        self.release()
        self.wait({task: REVIEW for task in tasks})
        with store.db(self.root) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM resource_locks").fetchone()[0], 0)

    def test_write_write_and_read_write_conflict(self):
        first = self.card("same.txt")
        second = self.card("same.txt")
        reader = self.card(read_scope=["same.txt"])
        self.dispatch(first)
        for ident in (second, reader):
            with self.assertRaisesRegex(ValueError, "资源锁冲突"):
                self.dispatch(ident)
        with store.db(self.root) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1)

    def test_one_task_claimed_once_by_two_callers(self):
        ident = self.card("claim.txt")

        def try_dispatch():
            try:
                self.dispatch(ident)
                return True
            except ValueError:
                return False

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            requests = [pool.submit(try_dispatch) for _ in range(2)]
            self.assertEqual(sorted(request.result(timeout=5) for request in requests), [False, True])
        self.release()
        self.wait({ident: REVIEW})
        with store.db(self.root) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1)

    def test_cancel_timeout_and_neighbor_are_independent(self):
        cancel = self.card("cancel.txt")
        timeout = self.card("timeout.txt", timeout=1)
        neighbor = self.card("neighbor.txt")
        for ident in (cancel, timeout, neighbor):
            self.dispatch(ident)
        runner.cancel(self.root, cancel, "取消一项")
        self.wait({cancel: CANCELLED, timeout: FAILED, neighbor: RUNNING})
        self.release()
        self.wait({neighbor: REVIEW})

    def test_failed_dependency_stays_blocked_until_review(self):
        first = self.card("first.txt", timeout=1)
        successor = self.card("successor.txt", deps=[first])
        self.dispatch(first)
        self.wait({first: FAILED})
        with self.assertRaisesRegex(ValueError, "上游任务.*执行失败"):
            self.dispatch(successor)
        board.change(dict(project=self.root.name, action="rework", id=first, text="重做"))
        self.release()
        self.dispatch(first)
        self.wait({first: REVIEW})
        board.change(dict(project=self.root.name, action="review", id=first, text="实查文件"))
        self.assertEqual(self.states()[first], COMPLETE)
        self.dispatch(successor)
        self.wait({successor: REVIEW})

    def test_pause_prevents_dispatch(self):
        ident = self.card("paused.txt")
        board.change(dict(project=self.root.name, action="pause-project"))
        with self.assertRaisesRegex(ValueError, "项目派工已暂停"):
            self.dispatch(ident)
        board.change(dict(project=self.root.name, action="resume-project"))
        self.release()
        self.dispatch(ident)
        self.wait({ident: REVIEW})
