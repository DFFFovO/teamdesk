import contextlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import board
import quota
import store
import task_state as states


class TaskStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="TeamDesk 状态测试 ")
        self.addCleanup(self.tmp.cleanup)
        workspace = Path(self.tmp.name).resolve()
        replacement = patch.object(store, "ROOT", workspace)
        replacement.start()
        self.addCleanup(replacement.stop)
        self.root = workspace / "示例 项目"
        store.new_project(self.root.name)
        self.ident = board.create_task(self.root, {
            "title": "验证状态", "brief": "只允许合法迁移", "agent": "Codex",
        })

    def change(self, action, text="验证操作"):
        return board.change(dict(project=self.root.name, id=self.ident, action=action, text=text))

    def transition(self, action, **fields):
        with store.db(self.root, write=True) as con:
            return states.transition(con, store.task(con, self.ident), action, fields=fields)

    def state_and_notes(self):
        with store.db(self.root) as con:
            return store.task(con, self.ident), con.execute(
                "SELECT kind FROM notes WHERE task=? ORDER BY id", (self.ident,)
            ).fetchall()

    def test_hold_is_explicit_and_idempotent(self):
        self.transition("dispatch_quota", retry_at=200)
        self.change("hold")
        self.change("hold")
        task, notes = self.state_and_notes()
        self.assertEqual((task["state"], task["retry_at"]), (states.PAUSED, 0))
        self.assertEqual([note["kind"] for note in notes].count("队长暂停"), 1)
        with self.assertRaises(ValueError):
            self.transition("auto_dispatch")
        self.assertEqual(self.transition("dispatch"), states.RUNNING)

    def test_illegal_change_leaves_no_transition_note(self):
        with self.assertRaises(ValueError):
            self.change("review")
        row, notes = self.state_and_notes()
        self.assertEqual(row["state"], states.PENDING)
        self.assertEqual([note["kind"] for note in notes], ["队长建单"])

    def test_question_answer_rebuilds_session(self):
        self.transition("dispatch", session="old", resume_count=1)
        self.transition("run_question")
        self.change("answer")
        row, _ = self.state_and_notes()
        self.assertEqual((row["state"], row["dispatch_reason"], row["session"], row["resume_count"]),
                         (states.PENDING, "answer", "", 0))

    def test_stale_transition_is_rejected(self):
        with store.db(self.root, write=True) as con:
            old = store.task(con, self.ident)
            states.transition(con, old, "dispatch")
            with self.assertRaisesRegex(ValueError, "状态已变化"):
                states.transition(con, old, "hold")
        self.assertEqual(self.state_and_notes()[0]["state"], states.RUNNING)

    def test_failed_and_cancelled_states_differ(self):
        self.transition("dispatch")
        self.transition("run_failed", dispatch_reason="retry")
        self.assertEqual(self.state_and_notes()[0]["state"], states.FAILED)
        self.change("cancel")
        self.change("cancel")
        row, notes = self.state_and_notes()
        self.assertEqual(row["state"], states.CANCELLED)
        self.assertEqual([note["kind"] for note in notes].count("队长取消"), 1)

    def test_rework_drops_old_session_and_resets_retry_budget(self):
        self.transition("dispatch", session="old", retries=1)
        self.transition("run_failed")
        self.change("rework")
        row, _ = self.state_and_notes()
        self.assertEqual((row["state"], row["session"], row["retries"], row["dispatch_reason"]),
                         (states.REWORK, "", 0, "rework"))

    def test_migrates_unversioned_old_database(self):
        database = self.root / store.META / "board.db"
        with contextlib.closing(sqlite3.connect(database)) as con, con:
            con.execute("DROP TABLE audit_events")
            con.execute("DROP TABLE runs")
            for column in ("current_run", "dispatch_reason", "resume_count", "timeout",
                           "idle_timeout", "retry_limit", "retries", "expected_hashes", "checks", "isolated"):
                con.execute(f"ALTER TABLE tasks DROP COLUMN {column}")
            con.execute("PRAGMA user_version=0")
        store.migrate(self.root)
        store.migrate(self.root)
        with store.db(self.root) as con:
            row = store.task(con, self.ident)
            self.assertEqual(row["title"], "验证状态")
            self.assertEqual(row["current_run"], "")
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], store.SCHEMA_VERSION)
            self.assertEqual(con.execute("SELECT count(*) FROM runs").fetchone()[0], 0)


class QuotaCacheTests(unittest.TestCase):
    def test_stale_fields_do_not_survive_failed_and_successful_refresh(self):
        with patch.object(quota, "cached", {}), patch.object(
            quota, "read", side_effect=[{"remaining": 92, "reset": 22, "blocked": False, "unblock": 11},
                                       ValueError("读取失败"),
                                       {"remaining": 80, "reset": 24, "blocked": False, "unblock": 0}]
        ):
            self.assertEqual(quota.current("测试",refresh=True)["unblock"], 11)
            failed = quota.current("测试",refresh=True)
            self.assertIsNone(failed["remaining"])
            self.assertNotIn("unblock", failed)
            self.assertNotIn("error", quota.current("测试",refresh=True))


if __name__ == "__main__":
    unittest.main()
