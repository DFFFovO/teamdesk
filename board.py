"""同机看板和 CLI 共用的任务操作。"""
import hashlib
import json
import re
from pathlib import Path
import contribution
import delegation
import model_policy
import task_state as states
import scheduler
import project_memory
import verifier
from redaction import redact

from runner import agents, cancel, dispatch
from store import (
    AGENTS, add_note, clean, created_projects, db, governance_review, new_project,
    paths, project, public_governance_summary, resource, run_record, save_governance,
    task, validate_governance,
)


# P8 D2a 贡献统计只读接入。
# 只取系统快照事实：任务状态、治理审批、run 记录与 run.evidence_json 的原生证据；
# 不采信客户端/回执自述。新字段缺失时保持 UNKNOWN，交给 contribution.summarize，
# 绝不制造成功。
_CONTRIBUTION_ROLES = {
    "development": "development",
    "test_execution": "test",
    "test": "test",
    "docs": "docs",
    "documentation": "docs",
    "review": "review",
}


def _contribution_type(gov):
    role = gov.get("execution_role")
    if not isinstance(role, str):
        return None
    return _CONTRIBUTION_ROLES.get(role.strip().lower())


def _accepted_run_id(gov):
    value = gov.get("contribution")
    if isinstance(value, str) and value.startswith("accepted:"):
        return value.split(":", 1)[1]
    return None


def _is_done_state(value):
    """只认明确的完成态（系统状态常量或快照中的 DONE 值）。"""
    candidates = {"DONE", "done", "已完成", "completed", "COMPLETE"}
    for name in ("DONE", "COMPLETE", "completed", "done"):
        candidate = getattr(states, name, None)
        if candidate is not None:
            candidates.add(candidate)
    return value in candidates


def _is_governed_development(task_id, gov):
    """通用项目分母：已纳入治理（非 legacy）的真实 development 数值 ID。"""
    return (type(task_id) is int and gov.get("legacy") is not True
            and _contribution_type(gov) == "development")


def _normalize_path(path):
    return str(path).strip().replace("\\", "/").lstrip("./")


def _controlled_paths(task, fields):
    """受控路径来自任务声明的输出/写入范围与系统记录的交付范围。"""
    result = set()
    for key in ("outputs", "write_scope"):
        for item in task.get(key) or []:
            if isinstance(item, str) and _normalize_path(item):
                result.add(_normalize_path(item))
    for item in fields.get("scope_paths") or []:
        if isinstance(item, str) and _normalize_path(item):
            result.add(_normalize_path(item))
    return result


def _path_in_scope(path, controlled):
    normalized = _normalize_path(path)
    if not normalized:
        return False
    return any(normalized == base or normalized.startswith(base.rstrip("/") + "/")
               for base in controlled)


def _int_value(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _run_contribution_fields(task_id, run, accepted_run_id):
    """把 run.evidence_json 折叠成 contribution.summarize 需要的可信字段。

    receipt_status 只取 delivery.receipt.status；usage 优先取 evidence.usage
    的标准字段（含 cache_read_tokens），旧快照字段仅作兼容。fallback 以实际
    观测错配或系统回退标记判定；观测未知时留空，绝不确认“无回退”。
    """
    evidence = run.get("evidence")
    evidence = evidence if isinstance(evidence, dict) else {}
    native = evidence.get("native_identity")
    native = native if isinstance(native, dict) else {}
    delivery = evidence.get("delivery")
    delivery = delivery if isinstance(delivery, dict) else {}
    proc = delivery.get("process")
    proc = proc if isinstance(proc, dict) else {}
    engineering = delivery.get("engineering")
    engineering = engineering if isinstance(engineering, dict) else {}
    artifact = delivery.get("artifact")
    artifact = artifact if isinstance(artifact, dict) else {}
    scope = delivery.get("scope")
    scope = scope if isinstance(scope, dict) else {}
    snapshot = delivery.get("snapshot")
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    receipt = delivery.get("receipt")
    receipt = receipt if isinstance(receipt, dict) else {}

    model = native.get("model")
    provider = native.get("provider")
    run_id = run.get("id")
    dispatched = run.get("model") if isinstance(run.get("model"), str) else ""

    mock = any(flag is True for flag in (
        native.get("mock"), native.get("is_mock"), delivery.get("mock"),
        delivery.get("is_mock"), native.get("source") == "mock",
        delivery.get("source") == "mock",
    ))
    launched = (proc.get("status") == "ok" and proc.get("started") is True
                and proc.get("exit_code") == 0)

    # 模型身份：必须本轮原生观测 + 已核验 + run_id 绑定 + 可信来源 +
    # verify_observed 与派工路线一致；错配同时记为真实 fallback。
    model_verified = False
    mismatch = False
    if (native.get("observed") is True and native.get("verified") is True
            and native.get("run_id") == run_id
            and isinstance(model, str) and isinstance(provider, str)
            and isinstance(native.get("source"), str)
            and native["source"].strip().lower() in model_policy.CREDIBLE_SOURCES):
        route = {"model": dispatched,
                 "provider": model_policy.EXPECTED_PROVIDER.get(dispatched, "")}
        try:
            observed = model_policy.verify_observed(route, native)
            model_verified = observed.status == "verified"
            mismatch = observed.status in ("model_mismatch", "provider_mismatch")
        except (TypeError, ValueError):
            model_verified = False

    passed = engineering.get("passed")
    tests_passed = (engineering.get("status") == "ok"
                    and isinstance(passed, (list, tuple))
                    and len(passed) > 0 and all(value is True for value in passed))

    explicit_fallback = any(flag is True for flag in (
        native.get("fallback"), native.get("model_fallback"),
        delivery.get("fallback"), delivery.get("model_fallback"),
    ))
    fallback = None
    if explicit_fallback or mismatch:
        fallback = True
    elif model_verified:
        fallback = False  # 可信观测与派工路线一致，确认无回退
    # 其余情况（观测缺失/未核验/来源不可信）留 UNKNOWN，不确认“无回退”。

    direct_edit = (native.get("direct_edit") is True or delivery.get("direct_edit") is True)

    changes = evidence.get("changes")
    if not isinstance(changes, dict):
        changes = delivery.get("changes")
    changes = changes if isinstance(changes, dict) else {}
    unchanged = {"unchanged", "same", "none", "null", "missing"}
    changed_paths = [str(path) for path, kind in changes.items()
                     if str(kind).strip().lower() not in unchanged]

    scope_paths = []
    for item in (scope.get("paths") or scope.get("files") or []):
        if isinstance(item, str):
            scope_paths.append(item)

    # 产物有效要求真实变更，不只是同哈希交付确认。
    artifact_verified = (artifact.get("status") == "valid" and bool(changed_paths))
    scope_ok = scope.get("status") == "ok"
    snapshot_ok = snapshot.get("status") == "ok"

    usage_in = evidence.get("usage")
    usage_in = usage_in if isinstance(usage_in, dict) else {}

    def pick_usage(keys):
        for key in keys:
            number = _int_value(usage_in.get(key, native.get(key, delivery.get(key))))
            if number is not None:
                return number
        return None

    usage = {}
    for field, keys in (
        ("input_tokens", ("input_tokens", "prompt_tokens", "input")),
        ("cache_tokens", ("cache_tokens", "cache_read_tokens", "cached_tokens", "cache")),
        ("output_tokens", ("output_tokens", "completion_tokens", "output")),
    ):
        number = pick_usage(keys)
        if number is not None:
            usage[field] = number

    fields = {
        "task_id": task_id,
        "run_id": run_id,
        "agent": run.get("agent"),
        "mock": mock,
        "started": proc.get("started") is True,
        "native_launched": launched,
        "observed_model": model,
        "observed_provider": provider,
        "model_verified": model_verified,
        "artifact_verified": artifact_verified,
        "tests_passed": tests_passed,
        "fallback": fallback,
        "direct_edit": direct_edit,
        "usage": usage,
        "scope_ok": scope_ok,
        "snapshot_ok": snapshot_ok,
        "changed_paths": changed_paths,
        "scope_paths": scope_paths,
    }
    # 语义验收只认治理记录里本机审批绑定的那一个 run；其余 run 保持缺失 -> UNKNOWN。
    if accepted_run_id:
        fields["semantic_accepted"] = run.get("id") == accepted_run_id
    receipt_status = receipt.get("status")
    if not isinstance(receipt_status, str) or not receipt_status.strip():
        # 旧快照兼容；新口径优先 delivery.receipt.status。
        receipt_status = delivery.get("receipt_status", native.get("receipt_status"))
    if isinstance(receipt_status, str) and receipt_status.strip():
        fields["receipt_status"] = receipt_status.strip()
    return fields


def _trusted_contributor(task, gov, accepted_run_id, runs, run_fields):
    """仅在系统事实齐备时构造可信来源；不采信客户端自述的贡献者。"""
    if accepted_run_id is None:
        return None
    if task.get("current_run") != accepted_run_id:
        return None
    if not _is_done_state(task.get("state")):
        return None
    if gov.get("legacy") is True or _contribution_type(gov) != "development":
        return None
    fields, run = None, None
    for item, folded in zip(runs, run_fields):
        if item.get("id") == accepted_run_id:
            fields, run = folded, item
            break
    if fields is None or run is None:
        return None
    if (fields.get("mock") is True or fields.get("native_launched") is not True
            or fields.get("model_verified") is not True
            or fields.get("artifact_verified") is not True
            or fields.get("tests_passed") is not True
            or fields.get("scope_ok") is not True
            or fields.get("semantic_accepted") is not True
            or fields.get("fallback") is not False
            or fields.get("direct_edit") is True):
        return None
    controlled = _controlled_paths(task, fields)
    changed = [path for path in fields.get("changed_paths") or []
               if _path_in_scope(path, controlled)]
    if not changed:
        return None
    agent = run.get("agent")
    if not isinstance(agent, str) or not agent.strip():
        return None
    return {
        "role": "executor",
        "source": "run:" + str(accepted_run_id),
        "source_kind": "system",
        "agent": agent.strip(),
        "scope": ", ".join(changed),
    }


def build_contribution_summary(tasks):
    """从系统快照的治理与 run 证据汇总贡献，不访问 DB、不采信回执自述。"""
    task_inputs = []
    run_inputs = []
    project_ids = []
    for t in tasks or []:
        if not isinstance(t, dict):
            continue
        gov = t.get("governance")
        gov = gov if isinstance(gov, dict) else {}
        tid = t.get("id")
        accepted = _accepted_run_id(gov)
        runs = [run for run in (t.get("runs") or []) if isinstance(run, dict)]
        folded = [_run_contribution_fields(tid, run, accepted) for run in runs]
        run_inputs.extend(folded)

        task_input = {"id": tid, "contribution_type": _contribution_type(gov)}
        if accepted:
            task_input["semantic_status"] = "accepted"
        contributor = _trusted_contributor(t, gov, accepted, runs, folded)
        if contributor:
            task_input["actual_contributors"] = [contributor]
        task_inputs.append(task_input)
        if _is_governed_development(tid, gov):
            project_ids.append(tid)

    if project_ids:
        summary = contribution.summarize(
            task_inputs, run_inputs, frozen_product_task_ids=project_ids)
        summary["denominator"]["source"] = "project_snapshot"
        summary["denominator"]["label"] = "当前项目统计（已纳入治理的 development 数值任务）"
    else:
        summary = contribution.summarize(task_inputs, run_inputs)

    # 冻结 A1–D 仅作本轮审计独立对照，不并入当前项目统计，也不伪造。
    audit = contribution.summarize(
        task_inputs, run_inputs,
        frozen_product_task_ids=list(contribution.DEFAULT_PRODUCT_TASK_IDS))
    audit["denominator"]["source"] = "p8_default"
    summary["frozen_audit"] = audit
    return summary


def snapshot(name=""):
    names = created_projects()
    name = name or (names[0] if names else "")
    from quota import public_snapshot

    root = project(name) if name else None
    result = dict(projects=names, project=name, project_path=str(root) if root else "",
                  agents=agents(), tasks=[], quota=public_snapshot(), states={
                      "dispatchable": states.DISPATCHABLE, "assignable": states.ASSIGNABLE,
                      "holdable": states.HOLDABLE, "reworkable": states.REWORKABLE,
                      "cancellable": states.CANCELLABLE,
                  })
    if not name:
        result["contribution_summary"] = build_contribution_summary(result["tasks"])
        return result
    with db(root) as con:
        result["events"] = [dict(item, project_id=name) for item in con.execute(
            "SELECT * FROM audit_events ORDER BY id DESC LIMIT 100"
        )]
        result["schedule"] = dict(con.execute("SELECT paused,automatic FROM schedule_config WHERE id=1").fetchone())
        result["limits"] = scheduler.limits()
        result["locks"] = [dict(item) for item in con.execute("SELECT run,path,mode FROM resource_locks")]
        all_states = dict(con.execute("SELECT id,state FROM tasks"))
        notes = {}
        for row in con.execute("SELECT * FROM notes ORDER BY id"):
            notes.setdefault(row["task"], []).append(dict(row))
        for row in con.execute("SELECT * FROM tasks ORDER BY id DESC"):
            t = dict(row)
            t["resource_blocker"] = ""
            if t["state"] in states.DISPATCHABLE and result["locks"]:
                try:
                    t["resource_blocker"] = scheduler.conflict(root, scheduler.scope(root, t), result["locks"])
                except (OSError, ValueError) as error:
                    t["resource_blocker"] = str(error)
            for key in ("inputs", "outputs", "deps", "usage", "read_scope", "write_scope",
                        "required_capabilities", "route_decision", "checks"):
                t[key] = json.loads(t[key])
            t["notes"] = notes.get(t["id"], [])
            t["dependency_blocker"] = current_blocker(t, all_states)
            t["runs"] = [dict(history) for history in con.execute(
                "SELECT id,attempt,agent,model,status,reason,started,ended,evidence_json "
                "FROM runs WHERE task=? ORDER BY attempt DESC LIMIT 20", (t["id"],)
            )]
            for history in t["runs"]:
                history["evidence"] = json.loads(history.pop("evidence_json"))
            # 公开给后续 D 的治理/贡献摘要；旧任务贡献为 UNKNOWN。
            t["governance"] = public_governance_summary(con, t["id"])
            result["tasks"].append(t)
        result["progress"] = {
            "total": len(result["tasks"]),
            "running": sum(t["state"] == states.RUNNING for t in result["tasks"]),
            "completed": sum(t["state"] == states.COMPLETE for t in result["tasks"]),
            "attention": sum(t["state"] in {states.QUESTION, states.REVIEW, states.BLOCKED,
                                          states.FAILED, states.DECISION} for t in result["tasks"]),
        }
        result["locks"] = [dict(lock, path=str(Path(lock["path"]).relative_to(root))) for lock in result["locks"]]
    result["contribution_summary"] = build_contribution_summary(result["tasks"])
    return result


def current_blocker(task_row, all_states):
    if task_row["state"] not in states.DISPATCHABLE:
        return ""
    return scheduler.dependency_blocker({"deps": json.dumps(task_row["deps"])}, all_states)


def _default_allowed_agents(agent):
    """默认执行者白名单：三个非 GPT 执行者；显式指定则收窄为该执行者。"""
    non_gpt = [name for name in AGENTS if name != "Codex"]
    return [agent] if agent in non_gpt else non_gpt


def _default_allowed_models(model):
    """默认模型白名单：model_policy 固定五条候选；显式指定则收窄为该模型。"""
    return [model] if model else list(model_policy.MODEL_IDS)


def create_task(root, data):
    title, brief = redact(clean(data.get("title", ""), 140)), redact(clean(data.get("brief", "")))
    agent, mode = data.get("agent"), data.get("mode", "read")
    model = clean(data.get("model", ""), 120)
    important = bool(data.get("important"))
    captain = bool(data.get("captain"))
    if important and (agent!="Codex" or not model):
        raise ValueError("重要任务请指定 Codex 及需要保持的模型名")
    if captain and agent!="Codex":
        raise ValueError("队长角色仅适用于 Codex")
    auto_route = agent == "auto"
    capabilities = data.get("required_capabilities", [])
    max_tokens = data.get("max_tokens", 0)
    if (not isinstance(capabilities, list) or len(capabilities) > 20
            or any(not isinstance(item, str) or not re.fullmatch(r"[a-z][a-z_-]{0,39}", item)
                   for item in capabilities)):
        raise ValueError("能力要求必须是英文标识数组")
    if type(max_tokens) is not int or not 0 <= max_tokens <= 1_000_000_000:
        raise ValueError("Token 预算无效")
    if auto_route and model:
        raise ValueError("自动路由由配置选择模型")
    if not title or not brief or agent not in (*AGENTS, "auto") or mode not in ("read", "write"):
        raise ValueError("请填写任务名、任务说明、执行者与权限")
    if model and not re.fullmatch(r"[\w][\w./:+-]*", model):
        raise ValueError("模型名含无效字符")
    ins, outs = paths(root, data.get("inputs", [])), paths(root, data.get("outputs", []))
    readers = paths(root, data.get("read_scope", []))
    writers = paths(root, data.get("write_scope", []))
    if writers and any(not any(resource(root, out).is_relative_to(resource(root, writer)) for writer in writers)
                       for out in outs):
        raise ValueError("交付文件超出声明的写入范围")
    checks = verifier.validate_checks(data.get("checks", []))
    isolated = data.get("isolated") is True
    priority = data.get("priority", 0)
    if type(priority) is not int or not -100 <= priority <= 100:
        raise ValueError("优先级须为 -100 至 100 的整数")
    if (outs or writers) and mode == "read":
        raise ValueError("声明交付文件时请选择项目写入权限")
    if agent == "WorkBuddy" and any(re.search(r"[(),*\[\]]", p) for p in outs):
        raise ValueError("WorkBuddy 输出路径不能含权限表达式符号")
    cmd = clean(data.get("command", ""), 200)
    digest = ""
    if cmd:
        if mode != "write" or agent != "WorkBuddy" or not re.fullmatch(r"(python [\w./-]+\.py|node [\w./-]+\.(cjs|mjs|js))", cmd):
            raise ValueError("审查命令限 WorkBuddy 写入任务，格式为 python 文件.py 或 node 文件.cjs")
        script = cmd.split(" ", 1)[1]
        if script not in ins:
            raise ValueError("请在输入中声明已审查的脚本")
        digest = hashlib.sha256(resource(root, script).read_bytes()).hexdigest()
    dependencies = data.get("deps", [])
    if not isinstance(dependencies, list) or len(dependencies) > 50:
        raise ValueError("依赖清单无效")
    deps = list(dict.fromkeys(int(n) for n in dependencies))
    limits = [data.get("timeout", 600), data.get("idle_timeout", 0), data.get("retry_limit", 1)]
    timeout, idle_timeout, retry_limit = limits
    if (any(type(value) is not int for value in limits) or not 1 <= timeout <= 86400
            or not 0 <= idle_timeout < timeout or not 0 <= retry_limit <= 5):
        raise ValueError("任务时限、静默阈值或重试限制无效")
    expectations = data.get("expected_hashes", {})
    if not isinstance(expectations, dict) or any(
        name not in outs or not isinstance(digest, str) or not re.fullmatch("[0-9a-fA-F]{64}", digest)
        for name, digest in expectations.items()
    ):
        raise ValueError("无变化验收必须声明交付路径和可信的预期 SHA-256")
    hashes = json.dumps({name: digest.lower() for name, digest in expectations.items()})

    # A2a2：写任务默认 strict 治理。手动指定明确候选可收窄白名单；否则回退到
    # 固定的三个非 GPT 执行者与 model_policy 固定五条候选，避免无显式 model/auto
    # 建单报空白名单。未提供或非法候选仍由 validate_governance 阻断，绝不写入
    # 天生不可判定的占位策略。
    policy_dict = None
    if mode == "write":
        raw_policy = {
            "execution_role": data.get("execution_role", delegation.ROLE_DEVELOPMENT),
            "delegation_required": data.get("delegation_required", True),
            "allowed_agents": data.get("allowed_agents") or _default_allowed_agents(agent),
            "allowed_models": data.get("allowed_models") or _default_allowed_models(model),
            "takeover_policy": data.get("takeover_policy", {}),
        }
        if "policy_mode" in data:
            raw_policy["mode"] = data["policy_mode"]
        # legacy 不来自客户端：仅以默认 legacy=False 写入新任务。
        policy_dict = validate_governance(raw_policy)

    with db(root, write=True) as con:
        for dep in deps:
            task(con, dep)
        ident = con.execute(
            "INSERT INTO tasks(title,brief,agent,model,mode,inputs,outputs,deps,state,command,script_hash) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (title,brief,agent,model,mode,json.dumps(ins,ensure_ascii=False),
            json.dumps(outs,ensure_ascii=False),json.dumps(deps),states.PENDING,cmd,digest)).lastrowid
        add_note(con, ident, "队长建单", brief)
        con.execute("UPDATE tasks SET important=?,captain=?,timeout=?,idle_timeout=?,retry_limit=?,expected_hashes=?,"
                                        "read_scope=?,write_scope=?,priority=?,auto_route=?,required_capabilities=?,max_tokens=?,"
                    "checks=?,isolated=? WHERE id=?",
                    (important,captain,timeout,idle_timeout,retry_limit,hashes,json.dumps(readers),
                     json.dumps(writers),priority,auto_route,json.dumps(capabilities),max_tokens,
                     json.dumps(checks, ensure_ascii=False),isolated,ident))
        if policy_dict is not None:
            save_governance(con, ident, policy_dict)
    return ident


def change(data):
    action = data.get("action")
    if action == "project":
        return {"project": new_project(data["project"], data.get("adopt") is True)}
    root = project(data["project"])
    if action == "task":
        return {"id": create_task(root, data)}
    if action == "memory":
        with db(root, write=bool(data.get("text"))) as con:
            section = data.get("section")
            if "text" in data:
                metadata = project_memory.save(root, section, data["text"],
                                               source=data.get("source", "队长"),
                                               trust=data.get("trust", "pending"))
                return {"section": section, "metadata": metadata}
            sections = [section] if section else project_memory.NAMES
            return {"sections": [project_memory.read_memory(root, name) for name in sections]}
    if action in ("pause-project", "resume-project", "schedule"):
        with db(root, write=True) as con:
            if action == "schedule":
                con.execute("UPDATE schedule_config SET automatic=? WHERE id=1", (data.get("enabled") is True,))
            else:
                con.execute("UPDATE schedule_config SET paused=? WHERE id=1", (action == "pause-project",))
        return {"project": root.name}
    ident = int(data["id"])
    if action in ("approve", "depend", "budget"):
        with db(root, write=True) as con:
            t = task(con, ident)
            if t["state"] not in states.DISPATCHABLE:
                raise ValueError("只能修改尚可派工的任务")
            if action == "approve":
                con.execute("UPDATE tasks SET public_approved=1 WHERE id=?", (ident,))
                add_note(con, ident, "公共文件审批", "队长批准写入任务声明范围内的公共文件")
            elif action == "budget":
                maximum = data.get("max_tokens")
                if type(maximum) is not int or not 0 <= maximum <= 1_000_000_000:
                    raise ValueError("Token 预算无效")
                con.execute("UPDATE tasks SET max_tokens=? WHERE id=?", (maximum, ident))
                add_note(con, ident, "调整预算", str(maximum))
            else:
                dependencies = data.get("deps")
                if (not isinstance(dependencies, list) or len(dependencies) > 50
                        or any(type(dep) is not int for dep in dependencies)):
                    raise ValueError("依赖清单无效")
                graph = {row["id"]: json.loads(row["deps"]) for row in con.execute("SELECT id,deps FROM tasks")}
                graph[ident] = list(dict.fromkeys(dependencies))
                scheduler.validate_dependencies(graph)
                con.execute("UPDATE tasks SET deps=? WHERE id=?", (json.dumps(graph[ident]), ident))
                add_note(con, ident, "调整依赖", json.dumps(graph[ident]))
        return {"id": ident}
    if action == "dispatch":
        dispatch(root, ident)
        return {"id": ident}
    if action == "cancel":
        text = clean(data.get("text", ""), 4000) or "队长取消任务"
        cancel(root, ident, text)
        return {"id": ident}
    if action == "assign":
        agent, model = data.get("agent"), clean(data.get("model", ""), 120)
        if agent not in (*AGENTS, "auto") or (agent == "auto" and model) or (model and not re.fullmatch(r"[\w][\w./:+-]*", model)):
            raise ValueError("执行者或模型无效")
        with db(root, write=True) as con:
            t = task(con, ident)
            if t["state"] not in states.ASSIGNABLE:
                raise ValueError("仅可调整待派工或需处理的任务")
            if (t["important"] and (agent!=t["agent"] or model!=t["model"])) or (t["captain"] and agent!="Codex"):
                raise ValueError("此任务已锁定队长身份或重要任务模型")
            if t["command"] and agent != "WorkBuddy":
                raise ValueError("此任务附有 WorkBuddy 专用的脚本授权")
            if agent == "WorkBuddy" and any(re.search(r"[(),*\[\]]",p) for p in json.loads(t["outputs"])):
                raise ValueError("交付路径不符合 WorkBuddy 权限表达式要求")
            fields = dict(agent=agent, model=model, retry_at=0, auto_route=int(agent == "auto"),
                          billing_source="unknown", route_decision="{}")
            if (agent, model) != (t["agent"], t["model"]):
                fields.update(session="", resume_count=0, dispatch_reason="reassigned")
            states.transition(con,t,"assign",fields=fields,
                              note=("调整派工",agent+" · "+(model or "应用默认模型")))
        return {"id":ident}
    text = redact(clean(data.get("text", ""), 4000))
    if not text:
        raise ValueError("请填写说明")
    with db(root, write=True) as con:
        t = task(con, ident)
        if action == "note":
            add_note(con, ident, "留言", text)
            return {"id": ident}
        labels = {"hold": "队长暂停", "answer": "队长答复",
                  "review": "验收通过", "rework": "要求返工"}
        if action not in labels:
            raise ValueError("未知操作")
        if action == "review" and t["state"] == states.REVIEW:
            current_states = dict(con.execute("SELECT id,state FROM tasks"))
            if blocker := scheduler.dependency_blocker(t, current_states):
                raise ValueError(blocker)
            execution = run_record(con, t["current_run"])
            if not execution or execution["task"] != ident or execution["status"] != "review":
                raise ValueError("缺少本轮有效执行记录，请返工后重新派工")
            errors = verifier.authoritative_review(root, t, execution)
            if errors:
                raise ValueError("无法验收："+"、".join(errors))
            # A2a：开发任务端重建可信证据并叠加 A1 验收门；旧任务、只读任务与
            # 显式测试角色不受影响。治理失败时异常回滚，不落库语义审批或贡献。
            ok, reasons = governance_review(con, t, execution)
            if not ok:
                raise ValueError("治理验收未通过："+"、".join(reasons))
        fields = {"retry_at": 0} if action in ("hold","answer","rework") else {}
        if action in ("answer", "rework"):
            fields.update(session="", resume_count=0, dispatch_reason=action)
        if action == "rework":
            fields["retries"] = 0
        states.transition(con,t,action,fields=fields,note=(labels[action],text))
    return {"id": ident}
