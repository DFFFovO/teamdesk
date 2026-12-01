"""调度前置检查的独立基础测试。

仅使用标准库 unittest；每个测试自带临时项目目录与内存 SQLite，
不改动项目配置、不依赖已有看板数据。
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import scheduler  # noqa: E402


class SchedulerTests(unittest.TestCase):
    """DAG 校验与资源锁前置检查。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.addCleanup(self._tmp.cleanup)

        # 与 store.migrate_scheduler 中 resource_locks 的定义保持一致。
        self.con = sqlite3.connect(":memory:")
        self.con.row_factory = sqlite3.Row
        self.con.execute(
            "CREATE TABLE resource_locks("
            "run TEXT NOT NULL, path TEXT NOT NULL, "
            "mode TEXT NOT NULL CHECK(mode IN ('read','write')), "
            "PRIMARY KEY(run,path,mode))"
        )
        self.addCleanup(self.con.close)

    @staticmethod
    def make_task(mode="write", inputs=(), outputs=(), read_scope=(), write_scope=(),
                  public_approved=1):
        """构造调度检查所需的最小任务字典；列表字段按看板约定存为 JSON。"""
        return {
            "inputs": json.dumps(list(inputs)),
            "read_scope": json.dumps(list(read_scope)),
            "outputs": json.dumps(list(outputs)),
            "write_scope": json.dumps(list(write_scope)),
            "mode": mode,
            "public_approved": public_approved,
        }

    def held_paths(self):
        return [row["path"] for row in self.con.execute(
            "SELECT path FROM resource_locks ORDER BY run,path")]

    # ---------------- DAG 依赖 ----------------

    def test_valid_dag_passes(self):
        graph = {1: set(), 2: {1}, 3: {1, 2}, 4: {3}}
        scheduler.validate_dependencies(graph)  # 不应抛异常

    def test_missing_dependency_rejected(self):
        with self.assertRaisesRegex(ValueError, "不存在"):
            scheduler.validate_dependencies({1: {99}})

    def test_circular_dependency_rejected(self):
        with self.assertRaisesRegex(ValueError, "循环"):
            scheduler.validate_dependencies({1: {2}, 2: {3}, 3: {1}})

    # ---------------- 资源范围与锁 ----------------

    def test_directory_parent_child_overlap(self):
        """目录与其子文件/子目录相互重叠，不能同时占用。"""
        parent = self.root / "src"
        child = self.root / "src" / "tool.py"
        self.assertTrue(scheduler.intersects(parent, child))
        self.assertTrue(scheduler.intersects(child, parent))
        self.assertFalse(scheduler.intersects(parent, self.root / "docs"))

        scheduler.claim(self.con, self.root, self.make_task(outputs=["src"]), "dir-run")
        with self.assertRaisesRegex(ValueError, "资源锁冲突"):
            scheduler.claim(self.con, self.root,
                            self.make_task(outputs=["src/tool.py"]), "child-run")
        self.assertEqual(len(self.held_paths()), 1)

    def test_read_locks_are_shared(self):
        """多个只读任务可同时占用同一路径。"""
        first = self.make_task(mode="read", inputs=["shared.txt"])
        second = self.make_task(mode="read", inputs=["shared.txt"])
        scheduler.claim(self.con, self.root, first, "read-1")
        scheduler.claim(self.con, self.root, second, "read-2")  # 不冲突
        self.assertEqual(len(self.held_paths()), 2)

    def test_read_write_conflict_in_both_directions(self):
        """读锁与写锁互不相容，无论加锁先后。"""
        reader = self.make_task(mode="read", inputs=["f.txt"])
        writer = self.make_task(mode="write", outputs=["f.txt"])

        scheduler.claim(self.con, self.root, reader, "read-1")
        with self.assertRaisesRegex(ValueError, "资源锁冲突"):
            scheduler.claim(self.con, self.root, writer, "write-1")

        scheduler.release(self.con, "read-1")
        scheduler.claim(self.con, self.root, writer, "write-2")
        with self.assertRaisesRegex(ValueError, "资源锁冲突"):
            scheduler.claim(self.con, self.root, reader, "read-2")

    def test_write_write_conflict(self):
        """写锁互斥。"""
        task = self.make_task(outputs=["result.txt"])
        scheduler.claim(self.con, self.root, task, "write-1")
        with self.assertRaisesRegex(ValueError, "资源锁冲突"):
            scheduler.claim(self.con, self.root, task, "write-2")
        self.assertEqual(len(self.held_paths()), 1)

    def test_release_frees_locks(self):
        """释放后同一资源可重新被其他运行占用。"""
        task = self.make_task(outputs=["result.txt"])
        scheduler.claim(self.con, self.root, task, "old-run")
        with self.assertRaises(ValueError):
            scheduler.claim(self.con, self.root, task, "new-run")

        scheduler.release(self.con, "old-run")
        self.assertEqual(self.held_paths(), [])
        scheduler.claim(self.con, self.root, task, "new-run")
        self.assertEqual(self.held_paths(), [str(self.root / "result.txt")])

    # ---------------- 公共文件审批 ----------------

    def test_public_file_write_requires_approval(self):
        """写入公共文件必须先取得审批；只读与非公共写入不受此限。"""
        public = ["public/notice.txt", "public/readme.txt"]
        with mock.patch.dict(os.environ, {"TEAMDESK_PUBLIC_FILES": json.dumps(public)}):
            unapproved = self.make_task(outputs=["public/notice.txt"], public_approved=0)
            with self.assertRaisesRegex(ValueError, "公共文件"):
                scheduler.claim(self.con, self.root, unapproved, "unapproved-run")

            approved = self.make_task(outputs=["public/notice.txt"], public_approved=1)
            scheduler.claim(self.con, self.root, approved, "approved-run")
            scheduler.release(self.con, "approved-run")

            reading = self.make_task(mode="read", inputs=["public/readme.txt"],
                                     public_approved=0)
            scheduler.claim(self.con, self.root, reading, "read-run")

            ordinary = self.make_task(outputs=["docs/notes.txt"], public_approved=0)
            scheduler.claim(self.con, self.root, ordinary, "ordinary-run")

        self.assertEqual(len(self.held_paths()), 2)


if __name__ == "__main__":
    unittest.main()
