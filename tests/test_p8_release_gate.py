# -*- coding: utf-8 -*-
"""P8 A2e 发布入口测试：全部使用临时夹具，不访问真实数据库/凭据/网络。

覆盖：
  * 纯发布归因守卫（A2d）：可信基线/受控范围通过，未归因/新增/验收后变更/
    缺基线/缺证据阻断，strict dispatch_guard 与独立人工接管授权。
  * A2e 权威运行库入口：真实已验收 SQLite 夹具通过；伪造外部声明、缺库、
    旧式 JSON 一律非零；范围外增改阻断；符号链接在读取内容前先阻断。
  * 故障关闭回归（候选独立断言）：不可信门输入一律 RuntimeError。

SQLite 夹具修复说明（P8.1 A2 诊断）：
  原 39 项中 11 项报 "unable to open database file"。根因是 build_db 只创建了
  project 目录，但真实 runtime_config.board_path() 把任务库放在
  DATA/projects/<项目名>/board.db，其父目录从未创建；store.db() 本身不建父目录，
  只有 store.new_project() 才会 folder.mkdir(parents=True)。
  修复：测试内把 DATA 重定向到临时目录（保持隔离），并按 store.database_path()
  得到的真实路径创建其父目录后再建库；任务态/运行态改用真实系统值
  task_state.COMPLETE("已完成") 与 "review"。
"""

import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

RUN_ID = "576f68da-03e1-4e68-bc27-bc9949965ff6"
TASK_ID = "24"


def _ensure_module(name, **attrs):
    """隔离工作区可能缺少的历史依赖，提供最小桩以便导入（不落盘）。"""
    if name in sys.modules:
        return
    try:
        __import__(name)
        return
    except ImportError:
        pass
    stub = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(stub, key, value)
    sys.modules[name] = stub


_ensure_module("delivery_evidence", OK="ok", VALID="valid")
_ensure_module(
    "runtime_config",
    DATA=".teamdesk",
    LEGACY_DATA=".teamdesk",
    discover_root=lambda path: _ROOT.parent,
    board_path=lambda root, data: Path(root) / data,
)
_ensure_module("task_state", STATES=())


class _Observed:
    def __init__(self, status="verified", reason=""):
        self.status = status
        self.reason = reason


_ensure_module(
    "model_policy",
    EXPECTED_PROVIDER={"workbuddy/hy4flash-free": "workbuddy"},
    verify_observed=lambda route, identity: _Observed(),
)

import release_governance as rg  # noqa: E402
import runtime_config  # noqa: E402
import store  # noqa: E402


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _load_finalize():
    path = _ROOT / "tools" / "finalize_release.py"
    spec = importlib.util.spec_from_file_location("p8_finalize_release", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReleaseGateFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "web").mkdir(parents=True)
        self.files = {
            "web/app.js": b"console.log('ok');",
            "web/style.css": b"body { color: #000; }",
        }
        for rel, data in self.files.items():
            (self.root / rel).write_bytes(data)
        self.before = {rel: _sha(b"before:" + rel.encode()) for rel in self.files}
        self.after = {rel: _sha(data) for rel, data in self.files.items()}
        self.current = dict(self.after)
        self.scope = list(self.files)
        self.semantic = {
            "source": "captain_interface",
            "verified": True,
            "approved": True,
            "run_id": RUN_ID,
            "reason": "本轮语义验收",
        }

    def gate(self, **overrides):
        kwargs = dict(
            baseline=self.before,
            current=self.current,
            after=self.after,
            scope=self.scope,
            task_id=TASK_ID,
            run_id=RUN_ID,
            current_run_id=RUN_ID,
            root=str(self.root),
            semantic_approval=self.semantic,
        )
        kwargs.update(overrides)
        return store.verify_release_gate(**kwargs)

    def valid_takeover(self):
        return {
            "task_id": TASK_ID,
            "run_id": RUN_ID,
            "authorization_channel_ref": "human_approval",
            "reason": "独立人工授权接管发布验收",
            "scope": ["web/app.js"],
            "approved": True,
            "explicit_confirmation": True,
            "confirmation_source": "captain_interface",
            "verified": True,
        }


class TestReleaseGate(ReleaseGateFixture):
    def test_trusted_attribution_passes(self):
        result = self.gate()
        self.assertTrue(result.ok, result.reasons)
        self.assertIsNotNone(result.audit)
        self.assertTrue(result.audit.ok)

    def test_missing_baseline_blocks(self):
        result = self.gate(baseline={})
        self.assertFalse(result.ok)
        self.assertTrue(any("基线" in r for r in result.reasons))

    def test_missing_current_after_snapshot_blocks(self):
        result = self.gate(after={})
        self.assertFalse(result.ok)
        self.assertTrue(any("after" in r for r in result.reasons))

    def test_missing_semantic_approval_blocks(self):
        result = self.gate(semantic_approval=None)
        self.assertFalse(result.ok)
        self.assertTrue(any("语义审批" in r for r in result.reasons))

    def test_semantic_approval_self_report_blocks(self):
        sem = dict(self.semantic, source="model_self_report")
        result = self.gate(semantic_approval=sem)
        self.assertFalse(result.ok)

    def test_semantic_approval_wrong_run_blocks(self):
        sem = dict(self.semantic, run_id="other-run")
        result = self.gate(semantic_approval=sem)
        self.assertFalse(result.ok)

    def test_not_current_run_blocks(self):
        result = self.gate(current_run_id="another-run")
        self.assertFalse(result.ok)
        self.assertTrue(any("当前运行" in r for r in result.reasons))

    def test_changed_after_acceptance_blocks(self):
        after = dict(self.after)
        after["web/app.js"] = _sha(b"changed-after-acceptance")
        result = self.gate(after=after)
        self.assertFalse(result.ok)
        self.assertTrue(any("验收后更改" in r for r in result.reasons))

    def test_added_after_acceptance_blocks(self):
        current = dict(self.current)
        current["web/new.js"] = _sha(b"added-after-acceptance")
        (self.root / "web" / "new.js").write_bytes(b"added-after-acceptance")
        result = self.gate(current=current)
        self.assertFalse(result.ok)
        self.assertTrue(any("未登记新增" in r for r in result.reasons))

    def test_unattributed_change_blocks(self):
        after = dict(self.after)
        after["web/app.js"] = "not-a-sha256"
        result = self.gate(after=after)
        self.assertFalse(result.ok)
        self.assertTrue(any("归因" in r for r in result.reasons))

    def test_out_of_scope_modification_blocks(self):
        (self.root / "web" / "extra.js").write_bytes(b"extra")
        current = dict(self.current)
        current["web/extra.js"] = _sha(b"extra")
        result = self.gate(current=current)
        self.assertFalse(result.ok)


class TestTakeoverAuthorization(ReleaseGateFixture):
    def test_no_takeover_record_fails_closed(self):
        result = self.gate(takeover_occurred=True, takeover_approval=None)
        self.assertFalse(result.ok)
        self.assertTrue(any("fail closed" in r for r in result.reasons))

    def test_agent_self_report_rejected(self):
        approval = self.valid_takeover()
        approval["confirmation_source"] = "model_self_report"
        result = self.gate(takeover_occurred=True, takeover_approval=approval)
        self.assertFalse(result.ok)
        self.assertTrue(any("自述" in r for r in result.reasons))

    def test_cli_channel_rejected(self):
        approval = self.valid_takeover()
        approval["authorization_channel_ref"] = "cli"
        result = self.gate(takeover_occurred=True, takeover_approval=approval)
        self.assertFalse(result.ok)
        self.assertTrue(any("不受信" in r for r in result.reasons))

    def test_unverified_takeover_rejected(self):
        approval = self.valid_takeover()
        approval["verified"] = False
        result = self.gate(takeover_occurred=True, takeover_approval=approval)
        self.assertFalse(result.ok)

    def test_valid_independent_takeover_passes(self):
        result = self.gate(
            takeover_occurred=True,
            takeover_approval=self.valid_takeover(),
            mode="strict",
        )
        self.assertTrue(result.ok, result.reasons)

    def test_balanced_without_record_fails_closed(self):
        result = self.gate(
            takeover_occurred=True,
            takeover_approval=None,
            mode="balanced",
        )
        self.assertFalse(result.ok)

    def test_balanced_allows_without_explicit_when_permitted(self):
        approval = self.valid_takeover()
        approval["explicit_confirmation"] = None
        result = self.gate(
            takeover_occurred=True,
            takeover_approval=approval,
            mode="balanced",
            require_explicit=False,
        )
        self.assertTrue(result.ok, result.reasons)


class TestDispatchGuardAndEngineering(unittest.TestCase):
    def setUp(self):
        self.guard = {
            "source": "system",
            "verified": True,
            "run_id": RUN_ID,
            "agent": "WorkBuddy",
            "model": "workbuddy/hy4flash-free",
            "provider": "workbuddy",
            "automatic": False,
            "route_verified": True,
        }
        self.args = dict(
            task_id=TASK_ID,
            run_id=RUN_ID,
            agent="WorkBuddy",
            model="workbuddy/hy4flash-free",
            provider="workbuddy",
        )

    def check(self, guard):
        return store.validate_dispatch_guard(guard, **self.args)

    def test_valid_guard_passes(self):
        self.assertEqual(self.check(self.guard), ())

    def test_missing_guard_rejected(self):
        self.assertTrue(self.check(None))

    def test_non_system_source_rejected(self):
        guard = dict(self.guard, source="api")
        self.assertTrue(any("非系统" in r for r in self.check(guard)))

    def test_unverified_guard_rejected(self):
        guard = dict(self.guard, verified=False)
        self.assertTrue(any("未核实" in r for r in self.check(guard)))

    def test_mismatched_guard_rejected(self):
        guard = dict(self.guard, run_id="other-run", model="gpt-4")
        reasons = self.check(guard)
        self.assertTrue(any("run_id" in r for r in reasons))
        self.assertTrue(any("model" in r for r in reasons))

    def test_typed_bool_flags_required(self):
        guard = dict(self.guard, automatic="true", route_verified=1)
        reasons = self.check(guard)
        self.assertTrue(any("automatic" in r for r in reasons))
        self.assertTrue(any("route_verified" in r for r in reasons))

    def test_engineering_passed_requires_exact_true(self):
        self.assertEqual(store.validate_engineering_passed({"passed": [True, True]}), ())
        self.assertTrue(store.validate_engineering_passed({"passed": [1, True]}))
        self.assertTrue(store.validate_engineering_passed({"passed": ["true"]}))
        self.assertTrue(store.validate_engineering_passed({"passed": []}))


class TestRunRecordIntegration(ReleaseGateFixture):
    def test_gate_from_readonly_run_records(self):
        """只读回放旧记录时，空执行证据必须失败。"""

        class _Cursor:
            def __init__(self, row):
                self._row = row

            def fetchone(self):
                return self._row

        class _Connection:
            def __init__(self, row):
                self._row = row

            def execute(self, sql, params=()):
                return _Cursor(self._row)

        policy = {
            "mode": "strict",
            "execution_role": "development",
            "delegation_required": True,
            "allowed_agents": ["WorkBuddy"],
            "allowed_models": ["workbuddy/hy4flash-free"],
            "takeover_policy": {
                "require_explicit_approval": True,
                "trusted_interfaces": ["captain_interface"],
            },
            "run_id": RUN_ID,
            "implicit_gpt_fallback": False,
        }
        gov_row = {
            "task": int(TASK_ID),
            "policy_json": json.dumps(policy, ensure_ascii=False),
            "semantic_json": json.dumps(self.semantic, ensure_ascii=False),
            "contribution": "UNKNOWN",
            "legacy": 0,
        }
        task_row = {"id": int(TASK_ID), "current_run": RUN_ID, "state": "已完成", "checks": "[]"}
        execution = {
            "id": RUN_ID,
            "agent": "WorkBuddy",
            "model": "workbuddy/hy4flash-free",
            "before_json": json.dumps(
                {k: {"sha256": v} for k, v in self.before.items()}),
            "after_json": json.dumps(
                {k: {"sha256": v} for k, v in self.after.items()}),
            "evidence_json": "{}",
        }
        result = store.release_gate_from_run(
            _Connection(gov_row), task_row, execution,
            scope=self.scope, root=str(self.root), current=self.current)
        self.assertFalse(result.ok)
        self.assertTrue(any("证据" in reason for reason in result.reasons))


class TestLegacySnapshot(unittest.TestCase):
    def test_snapshot_is_limited_to_declared_workspace(self):
        finalize = _load_finalize()
        with self.assertRaises(RuntimeError):
            finalize.compute_snapshot(str(_ROOT), ["../outside.txt"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.js").write_bytes(b"x")
            snapshot = finalize.compute_snapshot(str(root), ["app.js"])
            self.assertEqual(snapshot, {"app.js": _sha(b"x")})


class TestAuthoritativeReleaseEntry(unittest.TestCase):
    """P8.1：门输入只作定位器，权威数据全部来自已验收 SQLite 行。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        # 受信启动环境：独立 TEAMDESK_ROOT 下登记真实中文项目名。
        self.teamdesk_root = self.base / "teamdesk"
        self.teamdesk_root.mkdir(parents=True)
        self.project = self.teamdesk_root / "发布项目"
        self.release = self.base / "release"
        (self.release / "web").mkdir(parents=True)
        self.files = {
            "web/app.js": b"console.log('ok');",
            "web/style.css": b"body { color: #000; }",
            "web/notes.txt": b"unchanged note",
        }
        for rel, data in self.files.items():
            (self.release / rel).write_bytes(data)
        self.scope = ["web/app.js", "web/style.css"]
        # 基线覆盖完整发布树；受控文件在验收时发生变化，范围外文件保持不变。
        self.before = {rel: _sha(data) for rel, data in self.files.items()}
        for rel in self.scope:
            self.before[rel] = _sha(b"before:" + rel.encode())
        self.after = {rel: _sha(data) for rel, data in self.files.items()}
        self.semantic = {
            "source": "captain_interface",
            "verified": True,
            "approved": True,
            "run_id": RUN_ID,
            "reason": "本轮语义验收",
        }
        self.finalize = _load_finalize()
        self.finalize.CONTROL_ROOT = self.base / "controller"
        self.finalize.CONTROL_ROOT.mkdir()

        # 将运行数据目录与项目根重定向到本测试临时目录：既保持隔离，又沿用真实的
        # runtime_config.board_path()/store.database_path()/store.project() 逻辑。
        self.data_dir = self.base / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._orig_rc_data = runtime_config.DATA
        self._orig_store_data = store.DATA
        self._orig_store_root = store.ROOT
        runtime_config.DATA = self.data_dir
        store.DATA = self.data_dir
        store.ROOT = self.teamdesk_root
        self.addCleanup(self._restore_data)

        # 受信启动环境独立提供整树基线文件 + 锚定 SHA-256；门配置不含信任锚。
        self._env_keys = ("TEAMDESK_RELEASE_BASELINE", "TEAMDESK_RELEASE_BASELINE_SHA256")
        self._orig_env = {key: os.environ.get(key) for key in self._env_keys}
        self.addCleanup(self._restore_baseline_env)
        self.write_baseline()

    def _restore_data(self):
        runtime_config.DATA = self._orig_rc_data
        store.DATA = self._orig_store_data
        store.ROOT = self._orig_store_root

    def _restore_baseline_env(self):
        for key, value in self._orig_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def write_baseline(self, baseline=None, *, digest=None, authorize=True):
        """模拟受信启动环境写入独立整树基线，并返回锚定摘要。"""
        data = dict(self.before if baseline is None else baseline)
        path = self.base / "baseline.json"
        content = json.dumps(data, ensure_ascii=False, sort_keys=True)
        path.write_text(content, encoding="utf-8")
        anchored = digest if digest is not None else _sha(content.encode("utf-8"))
        os.environ["TEAMDESK_RELEASE_BASELINE"] = str(path)
        os.environ["TEAMDESK_RELEASE_BASELINE_SHA256"] = anchored
        if authorize:
            control = {
                "version": "a2e", "project_root": str(self.project.resolve()),
                "database": str(store.database_path(str(self.project)).resolve()),
                "release_root": str(self.release.resolve()), "task_id": str(TASK_ID),
                "run_id": RUN_ID, "baseline_sha256": _sha(content.encode("utf-8")),
                "frozen_at": "2000-01-01T00:00:00+00:00",
            }
            (self.finalize.CONTROL_ROOT / "authorization.json").write_text(
                json.dumps(control), encoding="utf-8")
        return anchored

    def policy(self):
        return {
            "mode": "strict",
            "execution_role": "development",
            "delegation_required": True,
            "allowed_agents": ["WorkBuddy"],
            "allowed_models": ["workbuddy/hy4flash-free"],
            "takeover_policy": {
                "require_explicit_approval": True,
                "trusted_interfaces": ["captain_interface"],
            },
            "run_id": RUN_ID,
            "implicit_gpt_fallback": False,
        }

    def build_db(self, *, state="已完成", status="review", semantic=None,
                 policy=None, before=None, after=None, current_run=RUN_ID,
                 scope=None, contribution=None, evidence=None):
        self.project.mkdir(parents=True, exist_ok=True)
        # 关键修复：store.db() 不创建任务库父目录；按真实路径先建父目录，
        # 与 store.new_project() 的 folder.mkdir(parents=True) 行为一致。
        db_file = store.database_path(str(self.project))
        db_file.parent.mkdir(parents=True, exist_ok=True)
        before = dict(self.before if before is None else before)
        after = dict(self.after if after is None else after)
        policy = self.policy() if policy is None else policy
        semantic = self.semantic if semantic is None else semantic
        scope = list(self.scope if scope is None else scope)
        contribution = ("accepted:" + RUN_ID if contribution is None else contribution)
        model = "workbuddy/hy4flash-free"
        commands = [["node", "--check", "web/app.js"]]
        if evidence is None:
            evidence = {
                "dispatch_guard": {"source": "system", "verified": True, "agent": "WorkBuddy",
                                   "model": model, "provider": "workbuddy", "run_id": RUN_ID,
                                   "automatic": False, "route_verified": True},
                "native_identity": {"source": "system", "native_source": "native_trace",
                                    "session_id": "fixture-session", "run_id": RUN_ID,
                                    "observed": True, "verified": True, "model": model,
                                    "provider": "workbuddy"},
                "engineering": [{"argv": commands[0], "exit_code": 0}],
                "delivery": {"process": {"status": "ok", "started": True, "exit_code": 0},
                             "engineering": {"status": "ok", "passed": [True]},
                             "artifact": {"status": "valid"}, "snapshot": {"status": "ok"},
                             "scope": {"status": "ok"}},
            }
        with store.db(str(self.project), initialize=True, write=True) as con:
            con.execute(
                "INSERT INTO tasks"
                "(id,title,brief,agent,model,mode,inputs,outputs,deps,state,current_run,checks) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (int(TASK_ID), "发布任务", "说明", "WorkBuddy", "workbuddy/hy4flash-free",
                 "development", "[]", json.dumps(scope, ensure_ascii=False),
                 "[]", state, current_run, json.dumps(commands)))
            con.execute(
                "INSERT INTO runs"
                "(id,task,attempt,agent,model,status,before_json,after_json,evidence_json,ended) "
                "VALUES(?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)",
                (RUN_ID, int(TASK_ID), 1, "WorkBuddy", "workbuddy/hy4flash-free", status,
                 json.dumps({k: {"sha256": v} for k, v in before.items()}, ensure_ascii=False),
                 json.dumps({k: {"sha256": v} for k, v in after.items()}, ensure_ascii=False),
                 json.dumps(evidence)))
            con.execute(
                "INSERT INTO task_governance"
                "(task,policy_json,semantic_json,contribution,legacy) VALUES(?,?,?,?,?)",
                (int(TASK_ID), json.dumps(policy, ensure_ascii=False),
                 json.dumps(semantic, ensure_ascii=False), contribution, 0))
            con.execute(
                "INSERT INTO audit_events(task,run,kind,before_state,after_state) VALUES(?,?,?,?,?)",
                (int(TASK_ID), RUN_ID, "review", "待验收", state))

    def write_config(self, filename="gate.json", **overrides):
        cfg = {
            "version": "a2e",
            "task_id": TASK_ID,
            "project_root": str(self.project),
            "release_root": str(self.release),
        }
        cfg.update(overrides)
        path = self.base / filename
        path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        return path

    def run_gate(self, cfg_path, **kwargs):
        lines = []
        original = self.finalize.GATE_INPUT
        self.finalize.GATE_INPUT = str(cfg_path)
        try:
            self.finalize.run_release_gate(lines, **kwargs)
        finally:
            self.finalize.GATE_INPUT = original
        return lines

    def test_real_accepted_database_fixture_passes(self):
        self.build_db()
        lines = self.run_gate(self.write_config())
        self.assertTrue(any("通过" in line for line in lines), lines)

    def test_empty_run_evidence_cannot_pass_with_accepted_label(self):
        self.build_db(evidence={})
        with self.assertRaisesRegex(RuntimeError, "证据"):
            self.run_gate(self.write_config())

    def test_caller_cannot_replace_baseline_and_digest_together(self):
        replacement = dict(self.before, **{"web/notes.txt": _sha(b"replacement")})
        (self.release / "web/notes.txt").write_bytes(b"replacement")
        self.write_baseline(replacement, authorize=False)
        self.build_db()
        with self.assertRaisesRegex(RuntimeError, "独立发布控制记录"):
            self.run_gate(self.write_config())

    def test_pack_reads_verified_root_and_cross_checks_manifest(self):
        self.build_db()
        lines = []
        self.finalize.GATE_INPUT = str(self.write_config())
        root, snapshot = self.finalize.run_release_gate(lines)
        output = self.base / "sealed"
        output.mkdir()
        self.finalize.pack_verified_tree(root, snapshot, output)
        manifest = json.loads((output / "SOURCE_MANIFEST.json").read_bytes())
        self.assertEqual(manifest["files"], self.after)
        from zipfile import ZipFile
        with ZipFile(output / "TeamDesk-RC1-candidate.zip") as archive:
            self.assertEqual({entry: _sha(archive.read(entry)) for entry in archive.namelist()}, self.after)

    def test_pack_blocks_different_or_mutated_tree(self):
        output = self.base / "sealed"
        output.mkdir()
        another = self.base / "other"
        another.mkdir()
        with self.assertRaisesRegex(RuntimeError, "发布树不一致"):
            self.finalize.pack_verified_tree(another, self.after, output)
        (self.release / "web/app.js").write_bytes(b"changed after review")
        with self.assertRaisesRegex(RuntimeError, "发布树不一致"):
            self.finalize.pack_verified_tree(self.release, self.after, output)
        self.assertEqual(list(output.iterdir()), [])

    def test_forged_external_declaration_cannot_pass(self):
        self.build_db()
        forged = {
            "version": "a2e",
            "task_id": TASK_ID,
            "project_root": str(self.project),
            "release_root": str(self.release),
            "semantic_approval": {
                "source": "model_self_report", "verified": True,
                "approved": True, "run_id": RUN_ID, "reason": "伪造",
            },
            "after": {rel: _sha(b"forged") for rel in self.files},
            "takeover_approval": None,
        }
        path = self.base / "forged.json"
        path.write_text(json.dumps(forged, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.run_gate(path)

        legacy = {
            "task_id": TASK_ID, "run_id": RUN_ID, "root": str(self.release),
            "scope": self.scope, "baseline": self.before, "after": self.after,
            "semantic_approval": self.semantic,
        }
        path2 = self.base / "legacy.json"
        path2.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.run_gate(path2)

    def test_missing_database_blocks(self):
        # 未 build_db：project_root 无 SQLite 库，必须非零。
        with self.assertRaises(RuntimeError):
            self.run_gate(self.write_config())

    def test_no_governance_config_blocks(self):
        self.build_db()
        with store.db(str(self.project), write=True) as con:
            con.execute("DELETE FROM task_governance WHERE task=?", (int(TASK_ID),))
        with self.assertRaises(RuntimeError):
            self.run_gate(self.write_config())

    def test_incomplete_task_blocks(self):
        self.build_db(state="执行中")
        with self.assertRaises(RuntimeError):
            self.run_gate(self.write_config())

    def test_incomplete_run_blocks(self):
        self.build_db(status="执行中")
        with self.assertRaises(RuntimeError):
            self.run_gate(self.write_config())

    def test_task_run_mismatch_blocks(self):
        self.build_db(current_run="other-run")
        with self.assertRaises(RuntimeError):
            self.run_gate(self.write_config())

    def test_self_reported_semantic_in_db_blocks(self):
        forged = dict(self.semantic, source="model_self_report")
        self.build_db(semantic=forged)
        with self.assertRaises(RuntimeError):
            self.run_gate(self.write_config())

    def test_out_of_scope_addition_and_change_block(self):
        self.build_db()
        (self.release / "web" / "new.js").write_bytes(b"new")
        with self.assertRaises(RuntimeError) as ctx:
            self.run_gate(self.write_config())
        self.assertIn("未登记新增", str(ctx.exception))

        (self.release / "web" / "new.js").unlink()
        (self.release / "web" / "notes.txt").write_bytes(b"tampered")
        with self.assertRaises(RuntimeError) as ctx2:
            self.run_gate(self.write_config())
        self.assertIn("越界修改", str(ctx2.exception))

    def test_symlink_component_blocked_before_read(self):
        self.build_db()

        def fake_inspector(path):
            info = rg.default_inspector(path)
            if os.path.basename(path) == "app.js":
                info["is_link"] = True
            return info

        with self.assertRaises(RuntimeError) as ctx:
            self.run_gate(self.write_config(), path_inspector=fake_inspector)
        self.assertIn("链接", str(ctx.exception))

    def test_real_symlink_blocked_before_read(self):
        self.build_db()
        target = self.release / "web" / "notes.txt"
        link = self.release / "web" / "app.js"
        try:
            link.unlink()
            os.symlink(str(target), str(link))
        except (OSError, NotImplementedError) as exc:
            self.skipTest("当前环境不支持创建符号链接: %s" % exc)
        with self.assertRaises(RuntimeError) as ctx:
            self.run_gate(self.write_config())
        self.assertIn("链接", str(ctx.exception))

    def test_config_symlink_blocked(self):
        self.build_db()
        real_cfg = self.write_config("real.json")
        link_cfg = self.base / "linked.json"
        try:
            os.symlink(str(real_cfg), str(link_cfg))
        except (OSError, NotImplementedError) as exc:
            self.skipTest("当前环境不支持创建符号链接: %s" % exc)
        with self.assertRaises(RuntimeError):
            self.run_gate(link_cfg)

    def test_registered_project_binding_blocks_unregistered_root(self):
        self.build_db()
        cfg = self.write_config(project_root=str(self.release))
        with self.assertRaises(RuntimeError) as ctx:
            self.run_gate(cfg)
        self.assertIn("TEAMDESK_ROOT", str(ctx.exception))

    def test_contribution_must_bind_current_run(self):
        self.build_db(contribution="accepted:other-run")
        with self.assertRaises(RuntimeError) as ctx:
            self.run_gate(self.write_config())
        self.assertIn("精确绑定", str(ctx.exception))

    def test_run_status_must_be_review(self):
        self.build_db(status="accepted")
        with self.assertRaises(RuntimeError) as ctx:
            self.run_gate(self.write_config())
        self.assertIn("未验收完成", str(ctx.exception))

    def test_task_state_must_be_real_chinese_complete(self):
        self.build_db(state="COMPLETE")
        with self.assertRaises(RuntimeError) as ctx:
            self.run_gate(self.write_config())
        self.assertIn("未完成验收", str(ctx.exception))

    def test_missing_baseline_anchor_blocks(self):
        self.build_db()
        os.environ.pop("TEAMDESK_RELEASE_BASELINE", None)
        with self.assertRaises(RuntimeError) as ctx:
            self.run_gate(self.write_config())
        self.assertIn("基线", str(ctx.exception))

    def test_baseline_digest_mismatch_blocks(self):
        self.build_db()
        self.write_baseline(digest="0" * 64)
        with self.assertRaises(RuntimeError) as ctx:
            self.run_gate(self.write_config())
        self.assertIn("基线摘要不符", str(ctx.exception))

    def test_baseline_out_of_scope_tamper_blocks(self):
        tampered = dict(self.before)
        tampered["web/notes.txt"] = _sha(b"tampered")
        self.write_baseline(baseline=tampered)
        self.build_db()
        with self.assertRaises(RuntimeError) as ctx:
            self.run_gate(self.write_config())
        self.assertIn("越界修改", str(ctx.exception))

    def test_new_file_with_empty_before_snapshot_passes(self):
        """真实新建文件 before 快照为空不得被拒；独立整树基线仍非空。"""
        new_rel = "web/new.py"
        new_data = b"print('new')\n"
        (self.release / new_rel).write_bytes(new_data)
        before = dict(self.before)
        before[new_rel] = ""  # 真实运行中 missing 文件的 before.sha256 为空
        after = dict(self.after)
        after[new_rel] = _sha(new_data)
        scope = list(self.scope) + [new_rel]
        self.build_db(before=before, after=after, scope=scope)
        lines = self.run_gate(self.write_config())
        self.assertTrue(any("通过" in line for line in lines), lines)

    def test_baseline_field_in_gate_config_rejected(self):
        self.build_db()
        cfg = self.write_config(baseline={key: _sha(b"forged")
                                          for key in self.files})
        with self.assertRaises(RuntimeError):
            self.run_gate(cfg)


class TestAbsoluteRootInspection(unittest.TestCase):
    """P8.1：绝对根用可信路径逐级校验，不再用被禁止的 "." 相对写法。"""

    def test_normal_absolute_directory_accepted(self):
        finalize = _load_finalize()
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(finalize.inspect_absolute_path(tmp, rg.default_inspector), ())

    def test_link_component_rejected(self):
        finalize = _load_finalize()
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "linked")

            def inspector(path):
                info = rg.default_inspector(path)
                if os.path.normcase(path) == os.path.normcase(target):
                    info["is_link"] = True
                return info

            why = finalize.inspect_absolute_path(target, inspector)
            self.assertTrue(why)
            self.assertTrue(any("链接" in reason for reason in why))


class TestFinalizeIntegration(ReleaseGateFixture):
    """候选期独立故障关闭断言：不可信门输入一律非零放行。"""

    def test_snapshot_is_limited_to_declared_workspace(self):
        finalize = _load_finalize()
        with self.assertRaises(RuntimeError):
            finalize.compute_snapshot(str(self.root), ["../outside.txt"])
        snapshot = finalize.compute_snapshot(str(self.root), ["web/app.js"])
        self.assertEqual(snapshot, {"web/app.js": _sha(self.files["web/app.js"])})

    def test_external_gate_input_cannot_approve_candidate_release(self):
        finalize = _load_finalize()
        cfg = {
            "task_id": TASK_ID,
            "run_id": RUN_ID,
            "current_run_id": RUN_ID,
            "root": str(self.root),
            "scope": self.scope,
            "baseline": self.before,
            "after": self.after,
            "semantic_approval": self.semantic,
        }
        cfg_path = self.root / "gate.json"
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        lines = []
        original = finalize.GATE_INPUT
        finalize.GATE_INPUT = str(cfg_path)
        try:
            with self.assertRaises(RuntimeError):
                finalize.run_release_gate(lines)
        finally:
            finalize.GATE_INPUT = original
        self.assertFalse(lines)

    def test_bad_gate_input_blocks_release(self):
        finalize = _load_finalize()
        cfg = {
            "version": "a2e",
            "task_id": TASK_ID,
            "project_root": str(self.root),
            "release_root": str(self.root),
            "current_run_id": "not-the-current-run",
        }
        cfg_path = self.root / "gate-bad.json"
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        lines = []
        original = finalize.GATE_INPUT
        finalize.GATE_INPUT = str(cfg_path)
        try:
            with self.assertRaises(RuntimeError):
                finalize.run_release_gate(lines)
        finally:
            finalize.GATE_INPUT = original

    def test_main_without_gate_input_fails_closed(self):
        """缺 GATE_INPUT 必须直接失败：不复制源 CSS、不报告成功。"""
        finalize = _load_finalize()
        originals = (finalize.GATE_INPUT, finalize.REPORT_PATH,
                     finalize.SOURCE_CSS, finalize.TARGET_CSS)
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "release-check.txt"
            source = Path(tmp) / "source.css"
            target = Path(tmp) / "web" / "style.css"
            target.parent.mkdir(parents=True)
            source.write_bytes(b"body { color: red; }")
            finalize.GATE_INPUT = None
            finalize.REPORT_PATH = str(report)
            finalize.SOURCE_CSS = str(source)
            finalize.TARGET_CSS = str(target)
            try:
                with self.assertRaises(SystemExit) as ctx:
                    finalize.main()
                self.assertEqual(ctx.exception.code, 1)
                text = report.read_text(encoding="utf-8")
                self.assertIn("总体结果：失败", text)
                self.assertNotIn("总体结果：全部通过", text)
                self.assertFalse(target.exists())
            finally:
                (finalize.GATE_INPUT, finalize.REPORT_PATH,
                 finalize.SOURCE_CSS, finalize.TARGET_CSS) = originals


if __name__ == "__main__":
    unittest.main()
