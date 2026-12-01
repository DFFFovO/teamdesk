"""P8 D1 / D1a 真实贡献统计纯函数。

仅做纯聚合，不访问 Web/DB、不写文件、不产生副作用，返回普通 dict。

输入
----
tasks: 可迭代的任务字典，字段只来自系统记录：
  - id: 任务标识
  - contribution_type: development / test / review / docs
  - actual_contributors: 明确角色和真实来源的列表，每项形如
        {"role": "developer", "source": "run:<run_id>", "scope": "..."}
  - takeover: 布尔或字典，表示明确的人工接管
  - semantic_status / semantic_accepted: 语义验收状态
runs: 可迭代的运行字典，字段只来自系统记录：
  - task_id, run_id
  - mock, native_launched
  - observed_model, observed_provider（或 provider / observed 字典）
  - model_verified, artifact_verified, tests_passed, semantic_accepted
  - receipt_status, fallback, direct_edit
  - usage: {"input_tokens":..., "cache_tokens":..., "output_tokens":...}
frozen_product_task_ids: 冻结的产品工作单元分母；None 时采用 P8 计划默认的
  A1、A2、B、C、D 五个单元。

统计口径（来自 P8_PLAN.md D 与 P8_EVIDENCE_CONTRACT.md）
----
- 分母为冻结的产品工作单元；每个单元最多入账一次。
- 开发分子要求：同一已验收任务 + 真实观测的 (observed_model,
  observed_provider) 与 model_policy 固定池条目精确匹配 + 模型经原生证据
  验证 + 真实产物（artifact_verified 且非直接编辑、非模型回退）+ 工程通过
  （tests_passed）+ 任务与 run 的语义验收。
- 系统证据字段只认布尔 True；字符串、数字、任意 dict 一律不算系统证据。
- 非字符串模型名、UNKNOWN Provider、池外非 GPT 模型、模型回退均排除。
- 贡献者必须带真实来源；无真实来源的贡献不可确认，归入 UNKNOWN 分组。
- 禁止 Mock / 冒烟 / 文档 / 只审查 / 未派工计入分子。
- 每个真实唯一 run 只算一次启动（按 run_id 去重，排除 mock）；D2b 起依系统
  started（严格布尔 True），进程退出码非 0 不抹掉"已启动"事实，started 缺失不伪造。
- 共同开发按单元计一次，保留每位实际作者及范围；两字段真实来源（source /
  source_kind）与实际执行者名（agent）原样保留，缺失归 UNKNOWN。
- D2b：新增按实际执行者聚合（真实启动 / 去重已验收开发 / 测试审查文档 /
  队长直接开发与接管单列）；用量只按系统 evidence，缺失不伪造 0。
- 失败回执但有可信产物与工程通过的 run 仍可计入（单列显示）。
- 接管、直接编辑、模型回退、未知字段均分类显示。
- Token 仅按输入/缓存/输出单列求和；禁止由 Token 推算额度或 Plus 扣减。

缺失字段及历史运行如实归入 UNKNOWN 分组；前端兼容没有 P8 字段的旧快照。
"""

from __future__ import annotations

from model_policy import MODEL_POOL

DEFAULT_PRODUCT_TASK_IDS = ("A1", "A2", "B", "C", "D")

_OK_RECEIPTS = frozenset({"ok", "success", "valid", "accepted", "passed"})
_FAILED_RECEIPTS = frozenset({"failed", "invalid", "error", "rejected", "bad", "expired"})
_UNKNOWN_TOKENS = frozenset({"", "unknown", "unverified", "none", "null", "n/a", "na", "-"})

__all__ = ["summarize"]


def _is_exact_true(value):
    """只接受布尔 True；字符串、数字、dict 等一律不构成系统证据。"""
    return value is True


def _is_unknown(value):
    """字段缺失或显式 UNKNOWN 视为未知。"""
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in _UNKNOWN_TOKENS
    return False


def _lower(value):
    return value.strip().lower() if isinstance(value, str) else ""


def _is_gpt(model, provider):
    """非 GPT 授权池判定：模型名含 gpt 或 provider 为 openai 即视为 GPT。"""
    return "gpt" in _lower(model) or "openai" in _lower(provider)


def _run_model_info(run):
    """从真实观测字段取 (model, provider)；非字符串或 UNKNOWN 一律视为未知。"""
    observed = run.get("observed")
    if not isinstance(observed, dict):
        observed = {}
    model = run.get("observed_model")
    if _is_unknown(model):
        model = observed.get("model")
    if _is_unknown(model):
        model = None
    provider = run.get("provider")
    if _is_unknown(provider):
        provider = observed.get("provider")
    if _is_unknown(provider):
        provider = run.get("observed_provider")
    if _is_unknown(provider):
        provider = None
    # 只接受字符串；数字、dict、bool 等一律不是真实模型/Provider 证据。
    if model is not None and not isinstance(model, str):
        model = None
    if provider is not None and not isinstance(provider, str):
        provider = None
    return model, provider


def _is_smoke(run):
    if _is_exact_true(run.get("smoke")):
        return True
    if _lower(run.get("test_mode")) == "smoke":
        return True
    return _lower(run.get("tests_passed")) == "smoke"


def _receipt_class(run):
    status = run.get("receipt_status")
    if _is_unknown(status):
        return "unknown"
    s = _lower(status)
    if s in _OK_RECEIPTS:
        return "ok"
    if s in _FAILED_RECEIPTS:
        return "failed"
    return "unknown"


def _task_acceptance(task, task_runs):
    """返回 accepted / rejected / unknown 三态。"""
    status = task.get("semantic_status")
    if status is None:
        status = task.get("semantic_accepted")
    if not _is_unknown(status):
        if isinstance(status, str):
            s = _lower(status)
            if s in {"accepted", "true", "yes", "1", "ok"}:
                return "accepted"
            if s in {"rejected", "false", "no", "0"}:
                return "rejected"
            return "unknown"
        if _is_exact_true(status):
            return "accepted"
        if status is False:
            return "rejected"
        return "unknown"
    # 任务未显式标注时，从关联 run 的语义验收推断（严格布尔 True）。
    values = [r.get("semantic_accepted") for r in task_runs if r.get("semantic_accepted") is not None]
    if any(_is_exact_true(v) for v in values):
        return "accepted"
    if values and all(not _is_exact_true(v) for v in values):
        return "rejected"
    return "unknown"


def _task_takeover(task):
    tv = task.get("takeover")
    if isinstance(tv, dict):
        if not tv:
            return False
        for key in ("active", "approved", "taken_over", "accepted"):
            if key in tv:
                return _is_exact_true(tv[key])
        # 任意 dict 不构成系统证据，不得据此判定接管。
        return False
    return _is_exact_true(tv)


def _contributors(task):
    raw = task.get("actual_contributors") or []
    if not isinstance(raw, (list, tuple)):
        return []
    out = []
    for c in raw:
        if not isinstance(c, dict):
            out.append({"role": None, "source": str(c), "source_kind": None,
                        "agent": None, "scope": None})
            continue
        role = c.get("role")
        source = c.get("source")
        source_kind = c.get("source_kind")
        agent = c.get("agent")
        scope = c.get("scope", c.get("range"))
        # D2b：保留两字段真实来源（source / source_kind）与实际执行者名，
        # 不凭空补齐；缺失一律 None，交给 UNKNOWN 分组。
        out.append({
            "role": None if _is_unknown(role) else role,
            "source": None if _is_unknown(source) else source,
            "source_kind": None if _is_unknown(source_kind) else source_kind,
            "agent": None if _is_unknown(agent) else agent,
            "scope": None if _is_unknown(scope) else scope,
        })
    return out


def _run_agent(run):
    """实际执行者名只取系统 agent 字段；缺失/UNKNOWN 归 UNKNOWN 分组。"""
    agent = run.get("agent") if isinstance(run, dict) else None
    if isinstance(agent, str) and not _is_unknown(agent):
        return agent.strip()
    return "UNKNOWN"


def _run_started(run):
    """真实启动只依系统 started（严格布尔 True）；进程退出码不参与判定。

    进程退出 1 属"已启动但失败"，不得自动当作未启动。兼容直接聚合调用：
    未提供 started 时接受 native_launched 作为已启动的系统证据。
    """
    return _is_exact_true(run.get("started")) or _is_exact_true(run.get("native_launched"))


def _has_real_source(task):
    """至少一位实际贡献者带真实来源（非空且非 UNKNOWN 的字符串）。"""
    for c in _contributors(task):
        source = c.get("source")
        if isinstance(source, str) and not _is_unknown(source):
            return True
    return False


def _usage_pick(usage, keys):
    for key in keys:
        if key not in usage:
            continue
        value = usage[key]
        if value is None or isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, str):
            try:
                return int(value.strip())
            except ValueError:
                continue
    return None


def _usage_triplet(run):
    usage = run.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    return (
        _usage_pick(usage, ("input_tokens", "input", "prompt_tokens")),
        _usage_pick(usage, ("cache_tokens", "cache", "cache_read_tokens", "cached_tokens")),
        _usage_pick(usage, ("output_tokens", "output", "completion_tokens")),
    )


def _sum_usage(run_list):
    total = {"input_tokens": 0, "cache_tokens": 0, "output_tokens": 0}
    for run in run_list:
        inp, cache, out = _usage_triplet(run)
        if inp is not None:
            total["input_tokens"] += inp
        if cache is not None:
            total["cache_tokens"] += cache
        if out is not None:
            total["output_tokens"] += out
    return total


def _run_qualifies(run):
    """判断单个 run 是否满足开发分子证据要求，返回 (bool, 首要原因)。"""
    if _is_exact_true(run.get("mock")):
        return False, "mock"
    if _is_smoke(run):
        return False, "smoke"
    if _is_unknown(run.get("run_id")):
        return False, "missing_run_id"
    if not _is_exact_true(run.get("native_launched")):
        return False, "native_not_launched"
    if not _is_exact_true(run.get("model_verified")):
        return False, "model_unverified"
    model, provider = _run_model_info(run)
    if model is None:
        return False, "model_unknown"
    if provider is None:
        return False, "provider_unknown"
    if _is_gpt(model, provider):
        return False, "gpt_model_or_provider"
    # D1a：observed_model / observed_provider 必须与固定池条目精确匹配，
    # 池外非 GPT 模型同样排除。
    if (model, provider) not in MODEL_POOL:
        return False, "model_out_of_pool"
    if not _is_exact_true(run.get("artifact_verified")):
        return False, "artifact_unverified"
    if _is_exact_true(run.get("direct_edit")):
        return False, "direct_edit"
    # D1a：模型回退一律排除，即使其余证据齐备。
    if _is_exact_true(run.get("fallback")):
        return False, "model_fallback"
    if not _is_exact_true(run.get("tests_passed")):
        return False, "tests_not_passed"
    if not _is_exact_true(run.get("semantic_accepted")):
        return False, "semantic_not_accepted"
    return True, None


def summarize(tasks, runs, *, frozen_product_task_ids=None):
    """聚合真实贡献统计，返回普通 dict（JSON 可序列化）。"""
    tasks = list(tasks or [])
    runs = list(runs or [])

    if frozen_product_task_ids is None:
        denominator = list(DEFAULT_PRODUCT_TASK_IDS)
        denominator_source = "p8_default"
    else:
        denominator = list(frozen_product_task_ids)
        denominator_source = "frozen"

    tasks_by_id = {}
    for task in tasks:
        if not isinstance(task, dict):
            continue
        tid = task.get("id")
        if tid is not None and tid not in tasks_by_id:
            tasks_by_id[tid] = task

    runs_by_task = {}
    for run in runs:
        if not isinstance(run, dict):
            continue
        runs_by_task.setdefault(run.get("task_id"), []).append(run)

    # 每个真实唯一 run 只算一次启动；mock、缺失 run_id、未 started 不计。
    # 只依系统 started（进程退出 1 仍视为已启动），不采信回执自述。
    real_run_ids = set()
    for run in runs:
        if not isinstance(run, dict) or _is_exact_true(run.get("mock")):
            continue
        rid = run.get("run_id")
        if not _is_unknown(rid) and _run_started(run):
            real_run_ids.add(rid)

    # Token 三列独立求和，禁止额度/Plus 推算。
    token_totals = {"input_tokens": 0, "cache_tokens": 0, "output_tokens": 0}
    unknown_usage_runs = 0
    for run in runs:
        if not isinstance(run, dict):
            continue
        inp, cache, out = _usage_triplet(run)
        if inp is None and cache is None and out is None:
            unknown_usage_runs += 1
        if inp is not None:
            token_totals["input_tokens"] += inp
        if cache is not None:
            token_totals["cache_tokens"] += cache
        if out is not None:
            token_totals["output_tokens"] += out

    development_successes = []
    co_development = []
    takeovers = []
    direct_edits = []
    receipt_errors_but_valid = []
    model_fallbacks = []
    unknown = []
    excluded = []
    non_product_tasks = []
    counted_ids = set()

    # 任务级分类：接管与非产品单元。
    for task in tasks:
        if not isinstance(task, dict):
            continue
        tid = task.get("id")
        if tid not in denominator:
            non_product_tasks.append({
                "task_id": tid,
                "contribution_type": task.get("contribution_type"),
                "reason": "not_in_frozen_denominator",
            })
        if _task_takeover(task):
            takeovers.append({
                "task_id": tid,
                "takeover": task.get("takeover"),
                "contributors": _contributors(task),
                "semantic_status": task.get("semantic_status", task.get("semantic_accepted")),
                "counted_as_valid_delegation": False,
            })

    # run 级分类：未知字段、直接编辑、回退、失败回执、排除原因。
    for run in runs:
        if not isinstance(run, dict):
            continue
        base = {"task_id": run.get("task_id"), "run_id": run.get("run_id")}
        qualifies, reason = _run_qualifies(run)
        model, provider = _run_model_info(run)

        missing = []
        if _is_unknown(run.get("run_id")):
            missing.append("run_id")
        if model is None:
            missing.append("observed_model")
        if provider is None:
            missing.append("provider")
        for field in ("model_verified", "artifact_verified", "tests_passed",
                      "semantic_accepted", "receipt_status"):
            if _is_unknown(run.get(field)):
                missing.append(field)
        if missing:
            unknown.append({
                **base,
                "reason": "missing_observation_fields",
                "fields": missing,
            })

        if _is_exact_true(run.get("direct_edit")):
            direct_edits.append({
                **base,
                "reason": "direct_workspace_edit",
                "invalidates_acceptance": True,
            })

        if _is_exact_true(run.get("fallback")):
            model_fallbacks.append({
                **base,
                "observed_model": model,
                "provider": provider,
                "fallback_to_gpt": _is_gpt(model, provider),
                "blocked_from_numerator": not qualifies,
            })

        if _receipt_class(run) == "failed":
            receipt_errors_but_valid.append({
                **base,
                "receipt_status": run.get("receipt_status"),
                "other_evidence_valid": qualifies,
            })

        if not qualifies:
            excluded.append({**base, "reason": reason})

    # 分母逐个评估；每单元最多入账一次。
    for tid in denominator:
        task = tasks_by_id.get(tid)
        if task is None:
            unknown.append({"task_id": tid, "reason": "product_task_missing"})
            continue

        ctype = _lower(task.get("contribution_type"))
        if _task_takeover(task):
            # 真实接管单列，不计为有效委派。
            continue
        if ctype != "development":
            excluded.append({
                "task_id": tid,
                "contribution_type": task.get("contribution_type"),
                "reason": "contribution_type_not_development",
            })
            continue

        task_runs = runs_by_task.get(tid, [])
        dedup = {}
        for run in task_runs:
            rid = run.get("run_id")
            key = rid if not _is_unknown(rid) else ("_anon", id(run))
            dedup.setdefault(key, run)
        task_runs = list(dedup.values())

        acceptance = _task_acceptance(task, task_runs)
        if acceptance == "unknown":
            unknown.append({
                "task_id": tid,
                "reason": "semantic_acceptance_unknown",
                "semantic_status": task.get("semantic_status", task.get("semantic_accepted")),
            })
            continue
        if acceptance == "rejected":
            excluded.append({
                "task_id": tid,
                "contribution_type": task.get("contribution_type"),
                "reason": "semantic_not_accepted",
            })
            continue

        # D1a：贡献者无真实来源则不可确认，保留在 UNKNOWN 分组。
        if not _has_real_source(task):
            unknown.append({
                "task_id": tid,
                "reason": "contributor_source_unknown",
            })
            continue

        qualifying = [run for run in task_runs if _run_qualifies(run)[0]]
        if not qualifying or tid in counted_ids:
            continue
        counted_ids.add(tid)

        contributors = _contributors(task)
        run_ids = []
        seen_rids = set()
        for run in qualifying:
            rid = run.get("run_id")
            if rid not in seen_rids:
                seen_rids.add(rid)
                run_ids.append(rid)

        first_model, first_provider = _run_model_info(qualifying[0])
        unit = {
            "task_id": tid,
            "contribution_type": "development",
            "accepted": True,
            "contributing_runs": run_ids,
            "contributors": contributors,
            "co_developed": len(contributors) > 1 or len(run_ids) > 1,
            "observed_model": first_model,
            "provider": first_provider,
            "model_verified": True,
            "native_launched": True,
            "artifact_verified": True,
            "tests_passed": True,
            "semantic_accepted": True,
            "receipt_statuses": [run.get("receipt_status") for run in qualifying],
            "fallback": any(_is_exact_true(run.get("fallback")) for run in qualifying),
            "usage": _sum_usage(qualifying),
        }
        development_successes.append(unit)
        if unit["co_developed"]:
            co_development.append({
                "task_id": tid,
                "contributors": contributors,
                "contributing_runs": run_ids,
                "counted_once": True,
            })

    # D2c：按实际 Agent 聚合各维度计数（复用上面已经算好的结果，不重复判定证据）。
    # 真实启动按 run_id 去重；开发交付按 task+agent 去重；
    # 非产品与接管凭已有可信证据（agent + 真实 source）分列；无证据一律归 UNKNOWN。
    run_agent_by_id = {}
    for run in runs:
        if not isinstance(run, dict):
            continue
        rid = run.get("run_id")
        if not _is_unknown(rid) and rid in real_run_ids and rid not in run_agent_by_id:
            run_agent_by_id[rid] = _run_agent(run)

    def _bucket():
        return {"real_starts": 0, "development_deliveries": 0,
                "non_product": 0, "takeovers": 0, "unknown": 0}

    def _agent_of(value):
        """实际执行者名只接受非 UNKNOWN 字符串，否则归 UNKNOWN。"""
        return value if isinstance(value, str) and not _is_unknown(value) else "UNKNOWN"

    def _trusted_agents(contributors):
        """按可信证据取执行者集合：agent 名存在且贡献者带真实来源；无证据归 UNKNOWN。"""
        found = set()
        for contributor in contributors or []:
            if not isinstance(contributor, dict):
                continue
            agent = contributor.get("agent")
            source = contributor.get("source")
            if (isinstance(agent, str) and not _is_unknown(agent)
                    and isinstance(source, str) and not _is_unknown(source)):
                found.add(agent)
        return found or {"UNKNOWN"}

    agents = {}

    def _bump(name, dimension):
        agents.setdefault(name, _bucket())[dimension] += 1

    # 真实启动：以 run_id 去重后的集合为准，逐 run 取其实际执行者。
    for rid in real_run_ids:
        _bump(_agent_of(run_agent_by_id.get(rid)), "real_starts")

    # 开发交付：已验收单元内，按 (task_id, agent) 去重各计一次。
    delivery_keys = set()
    for unit in development_successes:
        tid = unit.get("task_id")
        for contributor in unit.get("contributors", []):
            agent = _agent_of(contributor.get("agent") if isinstance(contributor, dict) else None)
            key = (tid, agent)
            if key in delivery_keys:
                continue
            delivery_keys.add(key)
            _bump(agent, "development_deliveries")

    # 非产品任务：从任务的贡献者按可信证据分列，无证据归 UNKNOWN。
    for entry in non_product_tasks:
        task = tasks_by_id.get(entry.get("task_id"))
        contributors = _contributors(task) if isinstance(task, dict) else []
        for agent in _trusted_agents(contributors):
            _bump(agent, "non_product")

    # 接管：沿用已生成的 takeovers 贡献者，按可信证据分列。
    for entry in takeovers:
        for agent in _trusted_agents(entry.get("contributors", [])):
            _bump(agent, "takeovers")

    # 无证据条目：沿用已分类的 unknown 汇总到 UNKNOWN 执行者。
    for _ in unknown:
        _bump("UNKNOWN", "unknown")

    agent_metrics = {
        "schema_version": "1.0",
        "note": "按实际 Agent 聚合：真实启动按 run_id 去重，开发交付按 task+agent 去重，非产品与接管凭可信证据分列，无证据归 UNKNOWN。",
        "agents": agents,
        "totals": {
            "real_starts": sum(v["real_starts"] for v in agents.values()),
            "development_deliveries": sum(v["development_deliveries"] for v in agents.values()),
            "non_product": sum(v["non_product"] for v in agents.values()),
            "takeovers": sum(v["takeovers"] for v in agents.values()),
            "unknown": sum(v["unknown"] for v in agents.values()),
        },
    }

    total = len(denominator)
    success_count = len(development_successes)
    rate = round(success_count / total, 4) if total else 0.0

    return {
        "schema_version": "1.0",
        "denominator": {
            "source": denominator_source,
            "frozen_product_task_ids": denominator,
            "count": total,
        },
        "metrics": {
            "product_units_total": total,
            "development_success_count": success_count,
            "development_success_rate": rate,
            "meets_70_percent": rate >= 0.70,
            "real_run_starts": len(real_run_ids),
            "runs_seen": len(runs),
        },
        "development_successes": development_successes,
        "categories": {
            "co_development": co_development,
            "takeovers": takeovers,
            "direct_edits": direct_edits,
            "receipt_errors_but_valid": receipt_errors_but_valid,
            "model_fallbacks": model_fallbacks,
            "unknown": unknown,
            "excluded": excluded,
            "non_product_tasks": non_product_tasks,
        },
        "agent_metrics": agent_metrics,
        "token_usage": {
            **token_totals,
            "unknown_usage_runs": unknown_usage_runs,
            "note": "仅按输入/缓存/输出单列求和；不推导额度或 Plus 扣减。",
        },
        "billing": {
            "status": "UNKNOWN",
            "note": "禁止由 Token 推算 Plus 扣减；需系统计费记录方可确认。",
        },
        "notes": [
            "开发分子：已验收任务 + 真实观测模型/Provider 精确命中固定池 + 原生证据 + 真实产物 + 工程通过；每单元仅计一次。",
            "系统证据字段只认布尔 True；字符串、数字、任意 dict、UNKNOWN Provider 与非字符串模型名均不计入。",
            "池外非 GPT 模型、模型回退一律排除；每个真实唯一 run 按 run_id 去重后计一次启动。",
            "无真实来源的贡献不可确认并归入 UNKNOWN；失败回执但有可信产物与工程通过者计入并单列。",
            "接管、直接编辑、模型回退、未知字段均分类显示，不推算额度。",
            "D2c：按实际 Agent 聚合仅复用上述已判定证据；真实启动按 run_id 去重、开发交付按 task+agent 去重，非产品与接管凭可信证据分列，无证据归 UNKNOWN。",
        ],
    }
