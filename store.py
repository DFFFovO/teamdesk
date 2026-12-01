"""共享项目、任务与交接记录。"""
import contextlib
import json
import ntpath
import re
import sqlite3
from collections.abc import Mapping
from pathlib import Path
import delegation
import release_governance
import delivery_evidence as delivery
import model_policy
import runtime_config
from task_state import STATES

HOME = Path(__file__).resolve().parent
ROOT = runtime_config.discover_root(HOME)
DATA = runtime_config.DATA
META = str(runtime_config.LEGACY_DATA)
SCHEMA_VERSION = 6
AGENTS = ("Codex", "WorkBuddy", "Antigravity", "DeepSeek Harness")

# A2a 治理默认值。仅供历史/缺失治理行的展示与贡献 UNKNOWN 使用；
# 绝不作为新建受治理任务的持久化策略（空白名单是不可判定的占位策略）。
DEFAULT_GOVERNANCE_POLICY = {
    "mode": delegation.MODE_STRICT,
    "execution_role": delegation.ROLE_DEVELOPMENT,
    "delegation_required": True,
    "allowed_agents": [],
    "allowed_models": [],
    "takeover_policy": {
        "require_explicit_approval": True,
        "trusted_interfaces": [delegation.SOURCE_CAPTAIN],
    },
    "run_id": None,
    "implicit_gpt_fallback": False,
}

GOVERNANCE_SCHEMA = """
CREATE TABLE IF NOT EXISTS task_governance(
    task INTEGER PRIMARY KEY REFERENCES tasks(id),
    policy_json TEXT NOT NULL DEFAULT '{}',
    semantic_json TEXT NOT NULL DEFAULT '{}',
    contribution TEXT NOT NULL DEFAULT 'UNKNOWN',
    legacy INTEGER NOT NULL DEFAULT 1,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def clean(value, limit=8000):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("文本格式或长度超出限制")
    return value.strip()


def is_reserved(value):
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(value)
    return bool(re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]",
                             value.upper().partition(".")[0].rstrip()))


def component(value):
    value = clean(value, 100)
    if (not value or value.startswith(".") or value.endswith((".", " "))
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', value)
            or is_reserved(value)):
        raise ValueError("请使用有效的 Windows 文件或目录名")
    return value


def project(name):
    name = component(name)
    path = ROOT / name
    if path.resolve() == HOME or path.resolve() != path or path.resolve().parent != ROOT:
        raise ValueError("该目录不可用作项目")
    return path


def resource(root, value):
    value = clean(value, 400).replace("\\", "/")
    parts = value.split("/")
    for part in parts:
        # 任务仅通过普通项目文件交接，管理目录与重解析点不作为资源。
        if component(part) != part:
            raise ValueError("文件路径无效")
    path = root.joinpath(*parts)
    if path.resolve() != path or not path.resolve().is_relative_to(root):
        raise ValueError("文件必须位于当前项目中")
    return path


def paths(root, values):
    if not isinstance(values, list) or len(values) > 40:
        raise ValueError("文件清单格式错误")
    result = []
    for value in values:
        name = resource(root, value).relative_to(root).as_posix()
        if name.casefold() not in [item.casefold() for item in result]:
            result.append(name)
    return result


def created_projects():
    return sorted(p.name for p in ROOT.iterdir() if p.is_dir() and p.resolve() == p
                  and p != HOME and database_path(p).is_file())


def database_path(root):
    return runtime_config.board_path(root, DATA)


SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks(
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, brief TEXT NOT NULL, agent TEXT NOT NULL,
 model TEXT NOT NULL, mode TEXT NOT NULL, inputs TEXT NOT NULL, outputs TEXT NOT NULL,
 deps TEXT NOT NULL, state TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '',
 command TEXT NOT NULL DEFAULT '', script_hash TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0,
 important INTEGER NOT NULL DEFAULT 0, captain INTEGER NOT NULL DEFAULT 0, session TEXT NOT NULL DEFAULT '',
 retry_at INTEGER NOT NULL DEFAULT 0,
 current_run TEXT NOT NULL DEFAULT '', dispatch_reason TEXT NOT NULL DEFAULT 'initial',
 resume_count INTEGER NOT NULL DEFAULT 0,
 timeout INTEGER NOT NULL DEFAULT 600, idle_timeout INTEGER NOT NULL DEFAULT 0,
 retry_limit INTEGER NOT NULL DEFAULT 1, retries INTEGER NOT NULL DEFAULT 0,
 expected_hashes TEXT NOT NULL DEFAULT '{}',
 usage TEXT NOT NULL DEFAULT '{}', created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, task INTEGER NOT NULL REFERENCES tasks(id),
 kind TEXT NOT NULL, body TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
""" + GOVERNANCE_SCHEMA

RUN_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
 id TEXT PRIMARY KEY, task INTEGER NOT NULL REFERENCES tasks(id), attempt INTEGER NOT NULL,
 agent TEXT NOT NULL, model TEXT NOT NULL, status TEXT NOT NULL,
 reason TEXT NOT NULL DEFAULT '', before_json TEXT NOT NULL DEFAULT '{}',
 after_json TEXT NOT NULL DEFAULT '{}', evidence_json TEXT NOT NULL DEFAULT '{}',
 session TEXT NOT NULL DEFAULT '', started TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 ended TEXT, UNIQUE(task, attempt))
"""


@contextlib.contextmanager
def db(root, *, initialize=False, write=False):
    file = database_path(root)
    folder = file.parent
    if folder.resolve() != folder or file.resolve() != file:
        raise ValueError("项目管理目录无效")
    if not initialize and not file.is_file():
        raise ValueError("项目尚未接入")
    con = sqlite3.connect(file, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys=ON")
        if not write and not initialize:
            con.execute("PRAGMA query_only=ON")
        if initialize:
            con.executescript(SCHEMA)
        con.execute("BEGIN IMMEDIATE" if write or initialize else "BEGIN")
        if initialize:
            migrate_schema(con)
        yield con
        con.commit()
    finally:
        con.close()


def new_project(name, adopt=False):
    root = project(name)
    existed = root.exists()
    if existed and not adopt:
        raise ValueError("目录已存在。如要使用已有项目，请勾选接入已有目录")
    if not existed and adopt:
        raise ValueError("要接入的目录不存在")
    if not existed:
        root.mkdir()
    folder = database_path(root).parent
    if folder.resolve() != folder or folder.exists():
        raise ValueError("该项目已接入，或其管理目录已被占用")
    folder.mkdir(parents=True)
    with db(root, initialize=True):
        pass
    if not existed:
        (root / "AGENTS.md").write_text(
            f"# 项目协作\n\n工作根目录为本文件所在目录。共用项目中的文件，按任务指定路径交付。"
            f"遇到需求歧义时向队长提问。\n\n队长通过以下本地命令访问看板：\n\n"
            f'`python "{HOME / "team.py"}" board "{root.name}"`\n\n'
            f'使用 `python "{HOME / "team.py"}" --help` 查看派工与验收命令。'
            "所有说明、交接和代码注释使用简体中文。\n", encoding="utf-8")
    return root.name


def task(con, ident):
    row = con.execute("SELECT * FROM tasks WHERE id=?", (int(ident),)).fetchone()
    if not row:
        raise ValueError("任务不存在")
    return dict(row)


def add_note(con, ident, kind, body):
    con.execute("INSERT INTO notes(task,kind,body) VALUES(?,?,?)", (ident, kind, body))


def run_record(con, run_id):
    if not run_id:
        return None
    row = con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    return dict(row) if row else None


def add_run(con, task, run_id, reason, before):
    con.execute(
        "INSERT INTO runs(id, task, attempt, agent, model, status, reason, before_json) "
        "VALUES(?,?,?,?,?,'running',?,?)",
        (run_id, task["id"], task["attempts"]+1, task["agent"], task["model"],
         reason, json.dumps(before, ensure_ascii=False)),
    )


def end_run(con, run_id, status, after, evidence):
    result = con.execute(
        "UPDATE runs SET status=?, after_json=?, evidence_json=?, ended=CURRENT_TIMESTAMP "
        "WHERE id=? AND status='running'",
        (status, json.dumps(after, ensure_ascii=False), json.dumps(evidence, ensure_ascii=False), run_id),
    )
    if result.rowcount:
        con.execute("DELETE FROM resource_locks WHERE run=?", (run_id,))
    return result.rowcount == 1


def migrate(root):
    with db(root,write=True) as con:
        migrate_schema(con)


def migrate_schema(con):
    version = con.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise ValueError("此任务库需要更新的 TeamDesk 版本")
    if version < 1:
        migrate_runs(con)
    if version < 2:
        con.execute("""CREATE TABLE IF NOT EXISTS audit_events(
            id INTEGER PRIMARY KEY, task INTEGER NOT NULL REFERENCES tasks(id),
            run TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL,
            before_state TEXT NOT NULL, after_state TEXT NOT NULL,
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        con.execute("CREATE INDEX IF NOT EXISTS audit_task ON audit_events(task,id)")
        con.execute("CREATE INDEX IF NOT EXISTS notes_task ON notes(task,id)")
    if version < 3:
        migrate_scheduler(con)
    if version < 4:
        migrate_routing(con)
    if version < 5:
        con.execute("ALTER TABLE tasks ADD COLUMN checks TEXT NOT NULL DEFAULT '[]'")
        con.execute("ALTER TABLE tasks ADD COLUMN isolated INTEGER NOT NULL DEFAULT 0")
    if version < 6:
        con.execute(GOVERNANCE_SCHEMA)
        # 历史任务一律标 legacy，贡献为 UNKNOWN；展示用默认策略不可用于新任务验收。
        for row in con.execute("SELECT id FROM tasks").fetchall():
            con.execute(
                "INSERT OR IGNORE INTO task_governance(task, policy_json, contribution, legacy) "
                "VALUES(?,?,'UNKNOWN',1)",
                (row["id"], json.dumps(DEFAULT_GOVERNANCE_POLICY, ensure_ascii=False, sort_keys=True)),
            )
    con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")


def migrate_runs(con):
    columns = {row["name"] for row in con.execute("PRAGMA table_info(tasks)")}
    for name, definition in (
        ("important", "INTEGER NOT NULL DEFAULT 0"), ("captain", "INTEGER NOT NULL DEFAULT 0"),
        ("session", "TEXT NOT NULL DEFAULT ''"), ("retry_at", "INTEGER NOT NULL DEFAULT 0"),
        ("current_run", "TEXT NOT NULL DEFAULT ''"),
        ("dispatch_reason", "TEXT NOT NULL DEFAULT 'initial'"),
        ("resume_count", "INTEGER NOT NULL DEFAULT 0"),
        ("timeout", "INTEGER NOT NULL DEFAULT 600"),
        ("idle_timeout", "INTEGER NOT NULL DEFAULT 0"),
        ("retry_limit", "INTEGER NOT NULL DEFAULT 1"),
        ("retries", "INTEGER NOT NULL DEFAULT 0"),
        ("expected_hashes", "TEXT NOT NULL DEFAULT '{}'"),
    ):
        if name not in columns:
            con.execute(f"ALTER TABLE tasks ADD COLUMN {name} {definition}")
    con.execute(RUN_SCHEMA)


def migrate_scheduler(con):
    columns = {row["name"] for row in con.execute("PRAGMA table_info(tasks)")}
    for name, definition in (
        ("read_scope", "TEXT NOT NULL DEFAULT '[]'"),
        ("write_scope", "TEXT NOT NULL DEFAULT '[]'"),
        ("public_approved", "INTEGER NOT NULL DEFAULT 0"),
        ("priority", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if name not in columns:
            con.execute(f"ALTER TABLE tasks ADD COLUMN {name} {definition}")
    con.execute("""CREATE TABLE IF NOT EXISTS resource_locks(
        run TEXT NOT NULL REFERENCES runs(id), path TEXT NOT NULL,
        mode TEXT NOT NULL CHECK(mode IN ('read','write')), PRIMARY KEY(run,path,mode)
    )""")
    con.execute("""CREATE TABLE IF NOT EXISTS schedule_config(
        id INTEGER PRIMARY KEY CHECK(id=1),
        paused INTEGER NOT NULL DEFAULT 0, automatic INTEGER NOT NULL DEFAULT 0
    )""")
    con.execute("INSERT OR IGNORE INTO schedule_config(id) VALUES(1)")
    con.execute("CREATE INDEX IF NOT EXISTS tasks_queue ON tasks(state,priority DESC,id)")


def migrate_routing(con):
    columns = {row["name"] for row in con.execute("PRAGMA table_info(tasks)")}
    for name, definition in (
        ("auto_route", "INTEGER NOT NULL DEFAULT 0"),
        ("required_capabilities", "TEXT NOT NULL DEFAULT '[]'"),
        ("billing_source", "TEXT NOT NULL DEFAULT 'unknown'"),
        ("route_decision", "TEXT NOT NULL DEFAULT '{}'"),
        ("max_tokens", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if name not in columns:
            con.execute(f"ALTER TABLE tasks ADD COLUMN {name} {definition}")


# ---------------------------------------------------------------------------
# P8 A2a 任务治理持久化（可迁移 JSON；A1 策略由 delegation 校验）
# ---------------------------------------------------------------------------

def policy_to_dict(policy):
    """delegation.Policy -> 可 JSON 序列化的治理策略字典。"""
    return {
        "mode": policy.mode,
        "execution_role": policy.execution_role,
        "delegation_required": policy.delegation_required,
        "allowed_agents": sorted(policy.allowed_agents),
        "allowed_models": sorted(policy.allowed_models),
        "takeover_policy": {
            "require_explicit_approval": bool(
                policy.takeover_policy.get("require_explicit_approval", True)),
            "trusted_interfaces": sorted(
                policy.takeover_policy.get("trusted_interfaces", ())),
        },
        "run_id": policy.run_id,
        "implicit_gpt_fallback": policy.implicit_gpt_fallback,
    }


def validate_governance(data):
    """校验 CLI/API 的治理输入，返回规范化策略字典；失败抛 ValueError。

    legacy 不属于客户端字段，不进入 raw，客户端无法把新任务标成历史任务。
    本层不补造默认白名单；白名单缺失或非法一律抛错，由调用方明确阻断建单。
    """
    if not isinstance(data, Mapping):
        raise ValueError("治理输入必须为映射对象")
    raw = {
        "mode": data.get("policy_mode", data.get("mode", delegation.MODE_STRICT)),
        "execution_role": data.get("execution_role", delegation.ROLE_DEVELOPMENT),
        "delegation_required": data.get("delegation_required", True),
        "allowed_agents": data.get("allowed_agents", []),
        "allowed_models": data.get("allowed_models", []),
        "takeover_policy": data.get("takeover_policy", {}),
        "run_id": data.get("run_id"),
        "implicit_gpt_fallback": data.get("implicit_gpt_fallback", False),
    }
    policy = delegation.policy_from(raw)
    # strict 下 GPT 模型永远无法通过验收，白名单含 GPT 即为天生不可判定策略。
    if policy.mode == delegation.MODE_STRICT and any(
            delegation.is_gpt_model(model) for model in policy.allowed_models):
        raise ValueError("strict 策略的 allowed_models 禁止含 GPT 系模型")
    return policy_to_dict(policy)


def save_governance(con, ident, policy_dict, *, legacy=False):
    """写入/覆盖任务治理策略；贡献默认 UNKNOWN，待验收后单列更新。

    legacy 仅可作为内部关键字参数由迁移流程使用，绝不从客户端字段推导。
    调用方（建单）以默认 legacy=False 写入，保证新任务始终为受治理任务。
    """
    if not isinstance(policy_dict, Mapping):
        raise ValueError("治理策略格式错误")
    con.execute(
        "INSERT OR REPLACE INTO task_governance"
        "(task, policy_json, semantic_json, contribution, legacy, created, updated) "
        "VALUES(?,?,?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)",
        (int(ident), json.dumps(dict(policy_dict), ensure_ascii=False, sort_keys=True),
         "{}", "UNKNOWN", int(bool(legacy))),
    )


def governance(con, ident):
    """读取治理记录；缺行或旧库视为历史任务，贡献 UNKNOWN。"""
    try:
        row = con.execute("SELECT * FROM task_governance WHERE task=?", (int(ident),)).fetchone()
    except sqlite3.OperationalError:
        row = None
    if not row:
        return {"legacy": True, "policy": dict(DEFAULT_GOVERNANCE_POLICY),
                "contribution": "UNKNOWN", "semantic": {}}
    result = dict(row)
    try:
        policy = json.loads(result.pop("policy_json"))
    except (ValueError, TypeError):
        policy = None
    result["policy"] = dict(policy) if isinstance(policy, Mapping) else dict(DEFAULT_GOVERNANCE_POLICY)
    try:
        semantic = json.loads(result.pop("semantic_json"))
    except (ValueError, TypeError):
        semantic = None
    result["semantic"] = dict(semantic) if isinstance(semantic, Mapping) else {}
    result["legacy"] = bool(result["legacy"])
    return result


def set_semantic_approval(con, ident, *, run_id, source=None):
    """仅由本机操作者的 review 动作调用，写入语义审批记录。

    客户端/回执声明的 source、verified、approved 一概不采信。
    """
    record = {
        "source": source or delegation.SOURCE_CAPTAIN,
        "verified": True,
        "approved": True,
        "run_id": run_id,
    }
    con.execute(
        "UPDATE task_governance SET semantic_json=?, updated=CURRENT_TIMESTAMP WHERE task=?",
        (json.dumps(record, ensure_ascii=False, sort_keys=True), int(ident)),
    )
    return record


def set_contribution(con, ident, summary):
    """更新单列的治理/贡献摘要（供后续 D 汇总）。"""
    if not isinstance(summary, str) or not summary.strip() or len(summary) > 200:
        raise ValueError("贡献摘要无效")
    con.execute(
        "UPDATE task_governance SET contribution=?, updated=CURRENT_TIMESTAMP WHERE task=?",
        (summary.strip(), int(ident)),
    )


def public_governance_summary(con, ident):
    """公开给后续 D 的治理/贡献摘要；旧任务贡献 UNKNOWN。"""
    gov = governance(con, ident)
    policy = gov["policy"]
    return {
        "task": int(ident),
        "legacy": gov["legacy"],
        "contribution": gov["contribution"],
        "mode": policy.get("mode", delegation.MODE_STRICT),
        "execution_role": policy.get("execution_role", delegation.ROLE_DEVELOPMENT),
        "delegation_required": policy.get("delegation_required", True),
        "allowed_agents": list(policy.get("allowed_agents", [])),
        "allowed_models": list(policy.get("allowed_models", [])),
        "takeover_policy": dict(policy.get("takeover_policy", {})),
    }


def evidence_contract(native_identity, delivery_evidence):
    """按 A2 约定组装 run.evidence_json 的 native_identity / delivery 两段。"""
    return {
        "native_identity": dict(native_identity) if isinstance(native_identity, Mapping) else {},
        "delivery": dict(delivery_evidence) if isinstance(delivery_evidence, Mapping) else {},
    }


# ---------------------------------------------------------------------------
# P8 A2d 发布归因守卫（只读已验收记录，纯判定；不制造授权、不发版）
# ---------------------------------------------------------------------------

_TRUSTED_SEMANTIC_SOURCES = release_governance.TRUSTED_CONFIRMATION_SOURCES


def _result(reasons, audit=None):
    """用 release_governance 的结果对象统一返回，保持失败原因可追溯。"""
    return release_governance.GovernanceResult(
        ok=not reasons, reasons=tuple(reasons), audit=audit)


def _snapshot_shas(raw):
    """从只读 JSON 快照重建 path -> sha256；不采信任何客户端声明。"""
    try:
        data = json.loads(raw or "{}")
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, Mapping):
        return {}
    out = {}
    for path, info in data.items():
        if not isinstance(path, str) or not path.strip():
            continue
        sha = info.get("sha256") if isinstance(info, Mapping) else info
        if isinstance(sha, str):
            out[path] = sha
    return out


def trusted_semantic_approval(record, run_id):
    """语义审批须来自可信人工通道、已核实、已批准且绑定本轮 run_id。"""
    if not isinstance(record, Mapping):
        return False
    source = record.get("source")
    if source not in _TRUSTED_SEMANTIC_SOURCES:
        return False
    if source in release_governance.SELF_REPORT_SOURCES:
        return False
    if record.get("verified") is not True:
        return False
    if record.get("approved") is not True:
        return False
    return record.get("run_id") == run_id


def validate_dispatch_guard(guard, *, task_id, run_id, agent, model, provider):
    """strict 产品路径：派工事实缺失/非系统/未核实/错配一律拒绝。

    agent/model/provider/run_id 必须存在且与实际执行一致；automatic 与
    route_verified 必须是严格布尔值（字符串/整数一律拒绝）。
    """
    if not isinstance(guard, Mapping):
        return ("dispatch_guard 缺失或格式错误",)
    reasons = []
    if guard.get("source") != delegation.SOURCE_SYSTEM:
        reasons.append("dispatch_guard 来源非系统")
    if guard.get("verified") is not True:
        reasons.append("dispatch_guard 未核实")
    if guard.get("task_id") not in (None, task_id):
        reasons.append("dispatch_guard task_id 不匹配")
    if guard.get("run_id") != run_id:
        reasons.append("dispatch_guard run_id 不匹配")
    for field, expected in (("agent", agent), ("model", model), ("provider", provider)):
        value = guard.get(field)
        if not isinstance(value, str) or not value.strip():
            reasons.append("dispatch_guard 缺少 %s" % field)
        elif value != expected:
            reasons.append("dispatch_guard %s 不匹配" % field)
    for flag in ("automatic", "route_verified"):
        if not isinstance(guard.get(flag), bool):
            reasons.append("dispatch_guard %s 必须为布尔值" % flag)
    return tuple(reasons)


def validate_engineering_passed(record):
    """工程通过项必须逐项 is True；1/'true'/truthy 一律拒绝。"""
    passed = record.get("passed") if isinstance(record, Mapping) else None
    if not isinstance(passed, (list, tuple)) or not passed:
        return ("工程通过项缺失或格式错误",)
    if not all(item is True for item in passed):
        return ("工程通过项必须逐项 is True",)
    return ()


def verify_takeover_approval(approval, *, task_id, run_id, mode=None,
                             require_explicit=None):
    """独立人工授权记录验证接管；CLI/API/Agent 自述不算，无记录 fail closed。"""
    if approval is None:
        return _result(("缺少独立人工授权记录，接管 fail closed",))
    kwargs = {"expected_task_id": str(task_id), "expected_run_id": str(run_id)}
    if mode is not None:
        kwargs["mode"] = mode
    if require_explicit is not None:
        kwargs["require_explicit"] = require_explicit
    try:
        return release_governance.verify_takeover(approval, **kwargs)
    except (ValueError, TypeError) as exc:
        return _result(("接管授权记录无效: %s" % exc,))


def verify_release_gate(
    *, baseline, current, after, scope, task_id, run_id, root,
    current_run_id=None, semantic_approval=None, takeover_approval=None,
    takeover_occurred=False, mode=None, require_explicit=None,
    path_inspector=None,
):
    """只读已验收记录构造归因并调用 release_governance.verify_release。

    收到可信基线、受控项目范围与当前快照后，用本轮只读已验收记录构造归因：
    严格核对 task/run、当前运行、语义审批以及本轮 after SHA-256。未归因、
    新增、验收后变更、缺基线或缺证据一律 fail closed，不给发布通过。
    """
    reasons = []
    if not isinstance(task_id, str) or not task_id.strip():
        reasons.append("task_id 无效")
    if not isinstance(run_id, str) or not run_id.strip():
        reasons.append("run_id 无效")
    if current_run_id is not None and run_id != current_run_id:
        reasons.append("运行不是本轮当前运行")
    if not isinstance(baseline, Mapping) or not baseline:
        reasons.append("缺少可信基线")
    if not isinstance(after, Mapping) or not after:
        reasons.append("缺少本轮验收 after 快照")
    if not isinstance(current, Mapping):
        reasons.append("当前快照无效")
    if not isinstance(scope, (list, tuple)) or not scope:
        reasons.append("受控项目范围为空")
    if not trusted_semantic_approval(semantic_approval, run_id):
        reasons.append("缺少本轮可信语义审批")
    if takeover_occurred or takeover_approval is not None:
        takeover = verify_takeover_approval(
            takeover_approval, task_id=task_id, run_id=run_id,
            mode=mode, require_explicit=require_explicit)
        for why in takeover.reasons:
            reasons.append("接管授权无效: %s" % why)
    if reasons:
        return _result(reasons)

    manifest = []
    for raw in scope:
        if not isinstance(raw, str) or not raw.strip():
            reasons.append("受控范围含无效路径")
            continue
        key = raw.replace("\\", "/")
        if key in baseline and key in after:
            op = release_governance.OP_MODIFY
        elif key not in baseline and key in after:
            op = release_governance.OP_ADD
        elif key in baseline and key not in after:
            op = release_governance.OP_DELETE
        else:
            op = release_governance.OP_MODIFY
        manifest.append(release_governance.ManifestEntry(key, op))

    semantic_text = (semantic_approval.get("reason")
                     if isinstance(semantic_approval, Mapping) else None)
    if not (isinstance(semantic_text, str) and semantic_text.strip()):
        semantic_text = "semantic approval"
    bindings = {}
    for path, sha in after.items():
        if not isinstance(path, str) or not isinstance(sha, str):
            continue
        if baseline.get(path) == sha:
            continue
        bindings[path] = [release_governance.binding_from({
            "task_id": task_id,
            "run_id": run_id,
            "digest": sha,
            "human_semantic": semantic_text,
            "source": delegation.SOURCE_SYSTEM,
            "verified": True,
            "accepted": True,
        })]

    result = release_governance.verify_release(
        root=root, manifest=manifest, baseline=baseline, current=current,
        bindings=bindings, task_id=task_id, run_id=run_id,
        path_inspector=path_inspector)
    reasons.extend(result.reasons)
    return _result(reasons, result.audit)


def release_gate_from_run(con, task_row, execution, *, scope, root, current,
                          path_inspector=None, execution_kind="agent"):
    """从只读已验收本轮记录（任务/运行/语义审批/before+after）执行发布归因门。"""
    gov = governance(con, task_row["id"])
    try:
        policy = delegation.policy_from(gov["policy"])
        mode = policy.mode
        require_explicit = policy.takeover_policy.get("require_explicit_approval")
    except (ValueError, TypeError):
        return _result(("发布运行缺少有效治理策略",))
    try:
        raw = json.loads(execution.get("evidence_json") or "{}")
    except (ValueError, TypeError, AttributeError):
        raw = {}
    raw = raw if isinstance(raw, Mapping) else {}
    run_id = execution["id"]
    if not con.execute(
        "SELECT 1 FROM audit_events WHERE task=? AND run=? AND kind='review' AND after_state=?",
        (task_row["id"], run_id, task_row["state"]),
    ).fetchone():
        return _result(("缺少本轮实际语义验收审计事件",))

    reasons = _release_execution_evidence(task_row, execution, raw, execution_kind)
    if reasons:
        return _result(reasons)
    return verify_release_gate(
        baseline=_snapshot_shas(execution.get("before_json")),
        after=_snapshot_shas(execution.get("after_json")),
        current=current, scope=scope,
        task_id=str(task_row["id"]), run_id=execution["id"],
        root=root, current_run_id=task_row.get("current_run"),
        semantic_approval=gov.get("semantic"),
        takeover_approval=raw.get("takeover_approval"),
        takeover_occurred=raw.get("takeover_occurred") is True,
        mode=mode, require_explicit=require_explicit,
        path_inspector=path_inspector)


def _release_execution_evidence(task_row, execution, raw, kind):
    """复查运行系统证据，不为发布补写审批或规格。"""
    def mapping(value):
        return value if isinstance(value, Mapping) else {}

    result = mapping(raw.get("delivery"))
    process = mapping(result.get("process"))
    engineering = mapping(result.get("engineering"))
    reasons = []
    if (process.get("status") != delivery.OK or process.get("started") is not True
            or type(process.get("exit_code")) is not int or process["exit_code"] != 0):
        reasons.append("缺少真实进程启动和成功退出证据")
    if any(mapping(result.get(key)).get("status") != status for key, status in (
        ("artifact", delivery.VALID), ("snapshot", delivery.OK), ("scope", delivery.OK)
    )):
        reasons.append("交付文件、快照或写入范围缺少有效证据")
    try:
        expected = json.loads(task_row["checks"])
    except (TypeError, ValueError, KeyError):
        expected = []
    observed = raw.get("engineering")
    if (engineering.get("status") != delivery.OK or validate_engineering_passed(engineering)
            or not isinstance(expected, list) or not expected or not isinstance(observed, list)
            or len(observed) != len(expected) or len(engineering["passed"]) != len(expected)
            or any(mapping(actual).get("argv") != argv or type(mapping(actual).get("exit_code")) is not int
                   or actual["exit_code"] != 0 for argv, actual in zip(expected, observed))):
        reasons.append("缺少与当前任务配置一致的通过测试记录")
    run_id = execution["id"]
    if kind == "local":
        local = mapping(raw.get("local_execution"))
        if (execution.get("agent") != "local" or local.get("source") != delegation.SOURCE_SYSTEM
                or local.get("verified") is not True or local.get("run_id") != run_id
                or local.get("task_id") != task_row["id"]):
            reasons.append("缺少独立确定性本地运行证据")
    elif kind == "agent":
        model, agent = execution["model"], execution["agent"]
        provider = model_policy.EXPECTED_PROVIDER.get(model, "")
        guard = raw.get("dispatch_guard")
        reasons.extend(validate_dispatch_guard(guard, task_id=task_row["id"], run_id=run_id,
                                               agent=agent, model=model, provider=provider))
        if mapping(guard).get("route_verified") is not True:
            reasons.append("发布运行的派工路线未核实")
        native = mapping(raw.get("native_identity"))
        identity = model_policy.verify_observed({"model": model, "provider": provider}, native)
        if (identity.status != "verified" or native.get("run_id") != run_id
                or native.get("native_source") != "native_trace"
                or not native.get("session_id") or native.get("mock") is True):
            reasons.append("缺少当前 run 的原生会话及实际模型证据")
    else:
        reasons.append("发布控制记录的执行类型无效")
    return reasons


def build_review_evidence(con, ident, execution, *, run_id, automatic=False):
    """从系统记录重建可信证据；不采用运行回执或客户端声明的 source/verified。

    A2a2：派工事实（automatic / route_verified / run_id）取自 run.evidence_json
    的系统 dispatch_guard 段；文件证据只记录相对 before 发生变化的产物
    （同哈希仅确认交付，不归为开发写入）。
    """
    try:
        raw = json.loads(execution["evidence_json"] or "{}")
    except (ValueError, TypeError, KeyError):
        raw = {}
    if not isinstance(raw, Mapping):
        raw = {}
    native = raw.get("native_identity")
    native = dict(native) if isinstance(native, Mapping) else {}
    sent = raw.get("delivery")
    sent = dict(sent) if isinstance(sent, Mapping) else {}
    try:
        after = json.loads(execution["after_json"] or "{}")
    except (ValueError, TypeError, KeyError):
        after = {}
    try:
        before = json.loads(execution["before_json"] or "{}")
    except (ValueError, TypeError, KeyError):
        before = {}

    # dispatch_guard 为系统写入的派工事实；缺失时保留按任务 auto_route 推导的旧行为。
    # 严格保留原始布尔值，字符串/伪造标记交由 check_dispatch 判为非法。
    guard = raw.get("dispatch_guard")
    guard = dict(guard) if isinstance(guard, Mapping) else {}
    guard_run_id = guard.get("run_id", run_id)
    guard_automatic = guard.get("automatic", automatic)
    guard_route_verified = guard.get("route_verified", False)

    # 语义审批只能由本机操作者本次 review 动作赋予，不读取客户端/回执声明。
    sem = set_semantic_approval(con, ident, run_id=run_id)

    proc = sent.get("process")
    proc = proc if isinstance(proc, Mapping) else {}
    artifact = sent.get("artifact")
    artifact = artifact if isinstance(artifact, Mapping) else {}
    engineering = sent.get("engineering")
    engineering = engineering if isinstance(engineering, Mapping) else {}
    scope = sent.get("scope")
    scope = scope if isinstance(scope, Mapping) else {}
    snapshot = sent.get("snapshot")
    snapshot = snapshot if isinstance(snapshot, Mapping) else {}
    passed = engineering.get("passed")
    launched = (proc.get("status") == delivery.OK and proc.get("started") is True
                and proc.get("exit_code") == 0)
    eng_ok = (engineering.get("status") == delivery.OK and isinstance(passed, (list, tuple))
              and len(passed) > 0 and all(item is True for item in passed))

    # 同哈希只确认交付，不归为开发写入；仅记录相对 before 发生变化的产物。
    files = []
    if artifact.get("status") == delivery.VALID:
        for path, info in (after.items() if isinstance(after, Mapping) else ()):
            sha = info.get("sha256") if isinstance(info, Mapping) else None
            if isinstance(path, str) and path and isinstance(sha, str) and len(sha) == 64:
                before_info = before.get(path) if isinstance(before, Mapping) else None
                if isinstance(before_info, Mapping):
                    before_sha = before_info.get("sha256")
                else:
                    before_sha = before_info
                if before_sha == sha:
                    continue
                files.append({
                    "source": delegation.SOURCE_SYSTEM, "verified": True,
                    "path": path, "sha256": sha,
                })

    takeover = raw.get("takeover")
    takeover_approval = raw.get("takeover_approval")
    takeover_approval = (dict(takeover_approval)
                         if isinstance(takeover_approval, Mapping) else None)
    mock = (native.get("mock") is True or native.get("is_mock") is True
            or native.get("source") == "mock" or sent.get("mock") is True
            or sent.get("is_mock") is True or sent.get("source") == "mock")

    return {
        "run_id": run_id,
        "attempts": execution["attempt"],
        "dispatch": {
            "source": delegation.SOURCE_SYSTEM, "verified": True,
            "delegated": True, "agent": execution["agent"], "model": execution["model"],
            "automatic": guard_automatic,
            "route_verified": guard_route_verified, "run_id": guard_run_id,
        },
        "native_launch": {
            "source": delegation.SOURCE_SYSTEM, "verified": True,
            "launched": launched, "run_id": run_id,
        },
        "model_identity": dict(native),
        "file_evidence": files,
        "engineering": {
            "source": delegation.SOURCE_SYSTEM, "verified": True,
            "passed": eng_ok, "run_id": run_id,
        },
        "engineering_passed": passed,
        "dispatch_guard": guard,
        "semantic_approval": sem,
        "scope_ok": scope.get("status") == delivery.OK,
        "snapshot_ok": snapshot.get("status") == delivery.OK,
        "takeover_occurred": raw.get("takeover_occurred") is True,
        "takeover": dict(takeover) if isinstance(takeover, Mapping) else {},
        "takeover_approval": takeover_approval,
        "takeover_swallowed": raw.get("takeover_swallowed") is True,
        "mock": mock,
    }


def governance_review(con, task_row, execution):
    """开发任务验收门：重建可信证据并调用 A1；返回 (ok, reasons)。

    历史任务、只读任务与显式测试角色不走产品验收门：保留原有非产品审查行为，
    贡献保持 UNKNOWN。受治理产品任务在 authoritative_review 之外叠加
    delegation.check_acceptance，严格拒绝 Mock、无原生启动、UNKNOWN、未派工。
    A2a2：派工事实取自 dispatch_guard，实际模型/Provider 须经 verify_observed
    严格核验，交付范围/快照须为 OK，且必须有相对 before 变化的产物。
    """
    gov = governance(con, task_row["id"])
    if gov["legacy"] or task_row.get("mode") == "read":
        return True, ()
    try:
        policy = delegation.policy_from(gov["policy"])
    except (ValueError, TypeError) as exc:
        return False, ("治理策略无效或未配置: %s" % exc,)
    if policy.execution_role == delegation.ROLE_TEST_EXECUTION:
        return True, ()

    run_id = execution["id"]
    evidence = build_review_evidence(
        con, task_row["id"], execution, run_id=run_id,
        automatic=bool(task_row.get("auto_route", False)))
    decision = delegation.check_acceptance(policy, evidence)
    reasons = list(decision.reasons)

    # A2d strict 产品路径：派工事实必须由系统写入、已核实、绑定本轮且类型严格；
    # 工程通过项逐项必须是布尔 True；接管仅由独立人工授权记录成立。
    if policy.mode == delegation.MODE_STRICT:
        reasons.extend(validate_dispatch_guard(
            evidence.get("dispatch_guard"),
            task_id=task_row["id"], run_id=run_id,
            agent=execution["agent"], model=execution["model"],
            provider=model_policy.EXPECTED_PROVIDER.get(execution["model"], "")))
        reasons.extend(validate_engineering_passed({"passed": evidence.get("engineering_passed")}))
    if evidence.get("takeover_occurred"):
        takeover = verify_takeover_approval(
            evidence.get("takeover_approval"),
            task_id=task_row["id"], run_id=run_id,
            mode=policy.mode,
            require_explicit=policy.takeover_policy.get("require_explicit_approval"))
        for why in takeover.reasons:
            reasons.append("接管授权无效: %s" % why)

    # 实际模型/Provider 必须与派工路线严格一致；不采信 status/credible 自称。
    # 先辨识 UNKNOWN / 错配，再由 verify_observed 判定来源是否可信。
    route = {
        "model": execution["model"],
        "provider": model_policy.EXPECTED_PROVIDER.get(execution["model"], ""),
    }
    observed = model_policy.verify_observed(route, evidence["model_identity"])
    if observed.status != "verified":
        reasons.append("模型身份观测核验失败: %s" % observed.reason)

    # 交付范围与最终快照必须都明确 OK。
    if not evidence.get("scope_ok"):
        reasons.append("交付范围未确认 OK")
    if not evidence.get("snapshot_ok"):
        reasons.append("快照未确认 OK")

    # 必须有相对 before 发生变化的产物；同哈希只确认交付，不归为开发写入。
    if not evidence["file_evidence"]:
        reasons.append("无可信变更产物证据（同哈希仅确认交付，不计开发写入）")

    # UNKNOWN 身份（类型不支持或未见真实响应）不得计入产品验收。
    native = evidence["model_identity"]
    if any(isinstance(native.get(key), str) and native[key].strip().upper() == "UNKNOWN"
           for key in ("model", "provider")):
        reasons.append("模型身份为 UNKNOWN（未观测到真实响应）")
    if native.get("run_id") != run_id:
        reasons.append("native_identity 未绑定本轮 run_id")
    if not reasons:
        set_contribution(con, task_row["id"], "accepted:%s" % run_id)
    return not reasons, tuple(reasons)
