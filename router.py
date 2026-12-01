"""确定性执行者过滤、解释、评分与备用执行者选择。"""
from dataclasses import dataclass
from collections.abc import Mapping
import json
import os
from pathlib import Path

import quota
import model_policy


@dataclass(frozen=True)
class Selection:
    route: dict
    alternatives: tuple
    rejected: dict
    reasons: tuple
    # catalog 选择只是"预期路由"，不是已观测的实际响应；不得据此认定 fallback_locked。
    observed: bool = False


def catalog():
    path = os.environ.get("TEAMDESK_ROUTING_CONFIG")
    if not path:
        return [{"agent": "Codex", "model": "", "provider": "openai",
                 "billing_source": "subscription", "capabilities": ["read", "write", "usage", "resume"]}]
    with Path(path).open(encoding="utf-8") as source:
        data = json.load(source)
    if not isinstance(data, list) or len(data) > 100 or any(not isinstance(item, dict) for item in data):
        raise ValueError("路由配置必须是最多 100 条规则的 JSON 数组")
    for item in data:
        if not all(isinstance(item.get(key), str) for key in ("agent", "provider", "model", "billing_source")):
            raise ValueError("路由须明确 agent、provider、model 与 billing_source")
        capabilities = item.get("capabilities", [])
        if not isinstance(capabilities, list) or any(not isinstance(capability, str) for capability in capabilities):
            raise ValueError("路由能力必须是字符串数组")
        if type(item.get("weight", 0)) is not int or not -100 <= item.get("weight", 0) <= 100:
            raise ValueError("路由权重必须是 -100 至 100 的整数")
    return data


def _string_list(value, field):
    """把 store 的 TEXT 列解码为字符串列表并校验；绝不把字符串 set 成字符。

    返回 (列表或 None, 错误原因)。required_capabilities / outputs 在 store 中
    都是 JSON 文本；直接 set(json.loads(...)) 会把 JSON 字符串 "read,write"
    拆成字符集合，误判为能力已覆盖。
    """
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError) as exc:
            return None, "%s 不是有效 JSON: %s" % (field, exc)
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        if all(isinstance(item, str) and item.strip() for item in items):
            return items, ""
        return None, "%s 必须只含非空字符串" % field
    return None, "%s 必须是字符串列表" % field


def select(task, *, routes, health, quotas, loads, history=None):
    available, rejected = [], {}
    caps, cap_error = _string_list(
        task.get("required_capabilities", "[]"), "required_capabilities")
    if cap_error:
        raise ValueError("任务能力字段无效: " + cap_error)
    required = set(caps) | {task["mode"]}
    history = history or {}
    for route in routes:
        agent, model = route["agent"], route["model"]
        key = f"{agent}/{model or 'default'}"
        status = health.get(agent, {}).get("ready")
        billing = route["billing_source"]
        q = quotas.get(agent, {})
        reasons = []
        if not status:
            reasons.append("入口不可用")
        if not required <= set(route.get("capabilities", [])):
            reasons.append("能力不足")
        if billing not in {"free", "subscription"}:
            reasons.append("计费来源缺少自动派工授权")
        if billing == "subscription":
            if not q or q.get("quota_status") != "verified":
                reasons.append("订阅额度未知")
            elif agent == "Codex" and (q.get("account_type") != "chatgpt" or quota.restricted(q)):
                reasons.append("Codex 订阅身份或可用额度未达要求")
            elif q.get("blocked"):
                reasons.append("订阅窗口已耗尽")
        if loads.get(agent, {}).get("at_limit"):
            reasons.append("执行者并发已达上限")
        if reasons:
            rejected[key] = reasons
            continue
        previous = (agent, model) == (task.get("agent"), task.get("model")) and task.get("dispatch_reason") == "retry"
        statistics = history.get(agent, {})
        rate = statistics.get("success_rate", 0.5)
        duration = min(statistics.get("seconds", 0) / 300, 3)
        load = loads.get(agent, {}).get("count", 0)
        score = route.get("weight", 0) + rate * 10 - duration - load * 2 - (12 if previous else 0)
        explanation = (f"匹配能力 {', '.join(sorted(required))}", f"计费来源 {billing}",
                       f"评分 {score:g}，当前负载 {load}" + ("，降低上次执行者优先级" if previous else ""))
        available.append((score, key, route, explanation))
    if not available:
        message = "；".join(f"{key} {'、'.join(reason)}" for key, reason in sorted(rejected.items()))
        raise ValueError("无可派工路由" + (f" {message}" if message else "，路由目录为空"))
    available.sort(key=lambda item: (-item[0], item[1]))
    _, _, winner, reasons = available[0]
    # catalog provider / billing_source 只是配置声称，不作为已观测或 fallback_locked。
    return Selection(winner, tuple(item[2] for item in available[1:]), rejected, reasons,
                     observed=False)


def _route_key(route):
    """候选路线的稳定标识，仅用于拒绝原因文本。"""
    if not isinstance(route, Mapping):
        return repr(route)
    agent = str(route.get("agent") or "")
    model = route.get("model")
    if model is None:
        model = route.get("model_id") or route.get("id") or ""
    return "%s/%s" % (agent, str(model) or "default")


def _route_model(route):
    """兼容 choose_routes 的 model_id / model / id 三种键。"""
    for key in ("model", "model_id", "id"):
        value = route.get(key)
        if value is not None:
            return str(value)
    return ""


def _controlled_fields(mode, automatic):
    """手工明确指定路线：只从受控历史证据构建系统字段。"""
    hist = model_policy.CONTROLLED_HISTORY_ROUTE
    return {
        "agent": hist["agent"],
        "model": hist["model"],
        "provider": hist["provider"],
        "billing_source": hist["billing_source"],
        "capabilities": list(hist["capabilities"]),
        "route_verified": hist["route_verified"],
        "fallback_locked": hist["fallback_locked"],
        "evidence_source": hist["source"],
        "automatic": bool(automatic),
        "mode": mode,
    }


def _trusted_route_fields(route, mode):
    """把程序内部可信路线转成 runner 可消费的系统字段；缺字段即不可构建。"""
    if not isinstance(route, Mapping):
        return None
    needed = ("agent", "provider", "billing_source", "capabilities",
              "route_verified", "fallback_locked", "source")
    if any(key not in route for key in needed):
        return None
    model = _route_model(route)
    agent = str(route["agent"]).strip()
    if not agent or not model:
        return None
    caps, error = _string_list(route["capabilities"], "capabilities")
    if error or not caps:
        return None
    return {
        "agent": agent,
        "model": model,
        "provider": route["provider"],
        "billing_source": route["billing_source"],
        "capabilities": caps,
        "route_verified": route["route_verified"],
        "fallback_locked": route["fallback_locked"],
        "evidence_source": route["source"],
        "automatic": True,
        "mode": mode,
    }


def _manual_route_reasons(task, required, allowed_agents, allowed_models):
    """手工路线：保留权限 / 能力 / 成本检查与受控证据精确匹配。"""
    hist = model_policy.CONTROLLED_HISTORY_ROUTE
    reasons = []
    agent = str(task.get("agent") or "").strip()
    model = str(task.get("model") or "").strip()
    if agent not in allowed_agents:
        reasons.append("agent 不在治理白名单: %s" % agent)
    if model not in allowed_models:
        reasons.append("model 不在治理白名单: %s" % model)
    if (agent, model) != (hist["agent"], hist["model"]):
        reasons.append("非受控路线：仅 WorkBuddy + Hy4 零价历史证据用于明确手工操作")
    if required is not None:
        missing = required - set(hist["capabilities"])
        if missing:
            reasons.append("任务能力超出受控证据: %s" % ",".join(sorted(missing)))
    if hist["billing_source"] != "free":
        reasons.append("费用不是受控零价证据")
    return reasons


def _automatic_route_reasons(route, required, allowed_agents, allowed_models, *, automatic=True):
    """在 choose_routes 之后对自动候选再施加独立白名单 / 能力 / 费用 / 回退证据门。"""
    reasons = []
    if not isinstance(route, Mapping):
        return ["自动候选不是映射对象"]
    agent = str(route.get("agent") or "").strip()
    model = _route_model(route)
    if agent not in allowed_agents:
        reasons.append("自动候选 agent 不在独立白名单: %s" % agent)
    if model not in allowed_models:
        reasons.append("自动候选 model 不在独立白名单: %s" % model)
    caps, error = _string_list(route.get("capabilities", "[]"), "capabilities")
    if error or not caps:
        reasons.append("自动候选能力字段无效: %s" % (error or "空能力"))
    elif required is not None:
        missing = required - set(caps)
        if missing:
            reasons.append("自动候选能力不足: %s" % ",".join(sorted(missing)))
    # 健康能力：agent_supported 为布尔 True（choose_routes 亦校验），能力覆盖见上。
    if route.get("agent_supported") is not True:
        reasons.append("自动候选健康证据缺失(agent_supported)")
    if route.get("route_verified") is not True:
        reasons.append("自动候选路由未核实(route_verified)")
    billing = route.get("billing_source")
    if billing != "free" and not (billing == "authorized_credits"
                                  and route.get("no_overage") is True
                                  and route.get("budget_locked") is True):
        reasons.append("候选缺少受控免费或已授权的封顶积分证据")
    # 回退证据必须为严格布尔 True；默认受控历史 fallback_locked=False 故一律阻断。
    if automatic and route.get("fallback_locked") is not True:
        reasons.append("自动候选缺少布尔回退证据(fallback_locked)")
    if automatic and "automatic_allowed" in route and route["automatic_allowed"] is not True:
        reasons.append("候选未获准自动派工")
    return reasons


def governed_select(task, policy_data, *, automatic, trusted_routes=None, selection_automatic=None):
    """治理开发任务的受控选路（纯函数，不读 catalog/配置/网络/凭据/回执）。

    手工（automatic=False）保留明确指定路线：只消费委托策略白名单与
    model_policy 中的受控历史证据（WorkBuddy + Hy4，fallback_locked=False）。

    自动（automatic=True）接入 model_policy.choose_routes：候选只能来自显式
    传入的程序内部 trusted_routes（已验证适配器 / 测试），经模型/Provider 兼容、
    布尔费用与回退证据、独立白名单、健康能力校验后按高/中/常规/测试排序；
    默认无 trusted_routes 时一律阻断，零调度。绝不把 catalog provider、请求、
    回执自述、配置声明或任务里的自述布尔字段当作已观测 / fallback_locked。

    trusted_routes 不得从项目配置、HTTP、Agent 回执或任意 catalog 读取。

    返回 (fields, reasons)：通过时 fields 为系统构建的可信路由字段 dict，
    reasons 为空；阻断时 fields 为空，reasons 为拒绝原因元组。
    """
    block_reasons = []
    t = task if isinstance(task, Mapping) else {}
    p = policy_data if isinstance(policy_data, Mapping) else {}
    legacy_selection = selection_automatic is None
    selection_automatic = automatic if legacy_selection else selection_automatic

    mode = p.get("mode", "strict")
    if not model_policy.is_governance_mode(mode):
        block_reasons.append("治理模式只允许 strict/balanced/performance_first: %r" % (mode,))

    # 严格开发必须先具备隔离独占工作区与独占交付路径，再允许 add_run/claim/启动进程；
    # 否则身份未知时产物已写入共享项目，无法撤回。历史/只读/测试角色不走此门。
    isolated = t.get("isolated")
    if isolated is not True and isolated != 1:
        block_reasons.append("strict 开发必须使用隔离独占工作区（isolated=1）")
    outputs, out_error = _string_list(t.get("outputs", "[]"), "outputs")
    if out_error or not outputs:
        block_reasons.append("strict 开发必须声明独占交付路径（outputs 非空）")

    allowed_agents = set(p.get("allowed_agents") or ())
    allowed_models = set(p.get("allowed_models") or ())

    # store 存的是 JSON 文本，必须先解码为列表再校验；非法文本明确阻断，
    # 绝不静默当作空能力，也绝不把字符串拆成字符集合。
    caps, cap_error = _string_list(
        t.get("required_capabilities") or "[]", "required_capabilities")
    required = None
    if cap_error:
        block_reasons.append("任务能力字段无效: " + cap_error)
    else:
        required = set(caps)
        task_mode = t.get("mode")
        if task_mode:
            required.add(str(task_mode))

    if not automatic and not selection_automatic and (legacy_selection or trusted_routes is None):
        reasons = block_reasons + _manual_route_reasons(
            t, required, allowed_agents, allowed_models)
        if reasons:
            return {}, tuple(reasons)
        return _controlled_fields(mode, automatic=False), ()

    # 自动派工：只消费显式传入的程序内部 trusted_routes。
    rejected_reasons = []
    qualified = None
    if not trusted_routes:
        if mode == "strict":
            rejected_reasons.append("strict 自动派工缺少可靠 fallback_lock")
        rejected_reasons.append(
            "自动派工一律阻断：当前无可靠 fallback lock，仅允许明确受控手工操作")
    elif isinstance(trusted_routes, Mapping):
        rejected_reasons.append("trusted_routes 必须是路线序列")
    else:
        routes = trusted_routes if selection_automatic else [
            route for route in trusted_routes if isinstance(route, Mapping)
            and route.get("agent") == t.get("agent") and _route_model(route) == t.get("model")]
        accepted, rejected = model_policy.choose_routes(
            t, routes, mode=mode, automatic=automatic)
        if selection_automatic and not legacy_selection:
            accepted.sort(key=lambda route: _route_model(route) == model_policy.FREE_MODEL)
        for item in rejected:
            rejected_reasons.append("自动候选被拒 %s: %s" % (
                _route_key(item.get("route")), item.get("reason")))
        # accepted 已由 choose_routes 按高/中/常规/测试偏好排序，取首个全合格候选。
        for route in accepted:
            route_reasons = _automatic_route_reasons(
                route, required, allowed_agents, allowed_models, automatic=automatic)
            if route_reasons:
                rejected_reasons.extend(
                    "%s %s" % (_route_key(route), r) for r in route_reasons)
                continue
            built = _trusted_route_fields(route, mode)
            if built is None:
                rejected_reasons.append(
                    "自动候选缺少系统字段: %s" % _route_key(route))
                continue
            qualified = built
            break

    if qualified is not None and not block_reasons:
        return dict(qualified, automatic=automatic), ()
    reasons = block_reasons + rejected_reasons
    if not reasons:
        reasons = ("无合格自动候选，零调度",)
    return {}, tuple(reasons)
