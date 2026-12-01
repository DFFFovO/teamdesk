"""P8 A1 委派守卫核心 —— 纯 Python 领域逻辑。

职责边界（仅判定 / 归因，不执行派工、不访问网络、不读取凭据、不改现有模块）：
  * policy_from(data)              解析并校验委派策略（默认 strict）。
  * check_dispatch(...)            判定一次派工是否被策略允许。
  * check_acceptance(policy, ev)   判定可信系统记录是否足以支持验收。
  * audit_changes(before, after, claims)  以 SHA-256 与可信归因审查交付变更。

信任模型：
  * 可信来源 TRUSTED_SOURCES = {system, captain_interface}；
  * 模型自述 model_self_report、mock 等一律不可信；
  * 队长接管必须同时满足：可信队长接口来源 + approved=True + 有依据(reason)
    + 显式授权(explicit=True，当策略要求时)；模型自述的接管永远无效。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional, Tuple


# ---------------------------------------------------------------------------
# 枚举与常量
# ---------------------------------------------------------------------------

MODE_STRICT = "strict"
MODE_BALANCED = "balanced"
MODE_PERFORMANCE_FIRST = "performance_first"
VALID_MODES = frozenset({MODE_STRICT, MODE_BALANCED, MODE_PERFORMANCE_FIRST})

ROLE_DEVELOPMENT = "development"          # 普通开发
ROLE_TEST_EXECUTION = "test_execution"    # 测试执行
VALID_EXECUTION_ROLES = frozenset({ROLE_DEVELOPMENT, ROLE_TEST_EXECUTION})

# 可信来源
SOURCE_SYSTEM = "system"                  # 可信系统记录（runner / API / 快照）
SOURCE_CAPTAIN = "captain_interface"      # 可信队长接管审批接口
SOURCE_MODEL_SELF = "model_self_report"   # 模型自述，永不可信
TRUSTED_SOURCES = frozenset({SOURCE_SYSTEM, SOURCE_CAPTAIN})

# GPT 识别（隐式 GPT / GPT Provider）
_GPT_SUBSTRINGS = ("gpt", "chatgpt", "davinci", "curie", "babbage")
_GPT_REASONING_PREFIXES = ("o1", "o3", "o4")
_GPT_PROVIDERS = frozenset({"openai", "azure", "azure_openai", "microsoft"})


def is_gpt_model(model: Any) -> bool:
    """判定模型标识是否属于 GPT 系（用于拦截隐式 GPT fallback）。"""
    if not isinstance(model, str) or not model.strip():
        return False
    name = model.strip().lower()
    if any(tok in name for tok in _GPT_SUBSTRINGS):
        return True
    for tok in _GPT_REASONING_PREFIXES:
        if name == tok or name.startswith(tok + "-") or name.startswith(tok + "_"):
            return True
    return False


def is_gpt_provider(provider: Any) -> bool:
    """判定 Provider 是否属于 GPT 系；空值视为无效（按 GPT 侧处理）。"""
    if not isinstance(provider, str) or not provider.strip():
        return True
    return provider.strip().lower() in _GPT_PROVIDERS


# ---------------------------------------------------------------------------
# 结果对象
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Decision:
    """check_dispatch / check_acceptance 的判定结果。

    ok:      是否通过；
    reasons: 全部拒绝原因（str 元组），通过时为空。
    """
    ok: bool
    reasons: Tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return self.ok


@dataclass(frozen=True)
class AuditResult:
    """audit_changes 的归因审查结果。

    ok:                       是否允许发布验收；
    unattributed:             无法归因的路径；
    untrusted_attribution:    归因来源不可信 / 归因不完整的路径；
    changed_after_acceptance: 验收后仍被更改的路径；
    reasons:                  全部拒绝原因。
    """
    ok: bool
    unattributed: Tuple[str, ...] = ()
    untrusted_attribution: Tuple[str, ...] = ()
    changed_after_acceptance: Tuple[str, ...] = ()
    reasons: Tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return self.ok


# ---------------------------------------------------------------------------
# 策略
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Policy:
    """已校验的委派策略。

    字段（供 A2 持久化 / API 接入时映射）：
      mode                   strict | balanced | performance_first
      execution_role         development | test_execution
      delegation_required    是否必须委派
      allowed_agents         允许的 agent 独立白名单（frozenset[str]）
      allowed_models         允许的模型独立白名单（frozenset[str]）
      takeover_policy        接管策略字典：require_explicit_approval(bool)、
                             trusted_interfaces(frozenset[str])
      run_id                 本轮 run_id（可选，给出时验收须一致）
      implicit_gpt_fallback  是否允许隐式 GPT fallback（恒为 False）
    """
    mode: str
    execution_role: str
    delegation_required: bool
    allowed_agents: frozenset
    allowed_models: frozenset
    takeover_policy: Mapping[str, Any]
    run_id: Optional[str] = None
    implicit_gpt_fallback: bool = False


def _clean_string_set(value: Any, field_name: str) -> frozenset:
    """校验并归一化字符串白名单，拒绝空串与非字符串项。"""
    if not isinstance(value, (list, tuple, set, frozenset)):
        raise ValueError("%s 必须是列表/集合" % field_name)
    out = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("%s 含空串或非字符串项" % field_name)
        out.add(item.strip())
    if not out:
        raise ValueError("%s 不可为空" % field_name)
    return frozenset(out)


def policy_from(data: Mapping[str, Any]) -> Policy:
    """解析并校验策略。默认 strict。

    A2 接入输入字段（data 中的键）：
      mode (str, 默认 "strict")            strict | balanced | performance_first
      execution_role (str, 默认 "development")
                                           development | test_execution
      delegation_required (bool, 默认 True)
      allowed_agents (list[str])           agent 独立白名单，非空字符串
      allowed_models (list[str])           模型独立白名单，非空字符串
      takeover_policy (dict, 可选)          require_explicit_approval(bool, 默认 True)、
                                           trusted_interfaces(list[str], 默认 [captain_interface])
      run_id (str, 可选)                    本轮 run_id
      implicit_gpt_fallback (bool, 默认 False)
                                           允许 True 即视为非法配置（P8 禁止隐式 GPT fallback）

    校验失败抛 ValueError，错误信息即拒绝原因。
    """
    if not isinstance(data, Mapping):
        raise ValueError("策略输入 data 必须是映射对象")

    mode = data.get("mode", MODE_STRICT)
    if mode not in VALID_MODES:
        raise ValueError("mode 非法: %r（允许 %s）" % (mode, sorted(VALID_MODES)))

    execution_role = data.get("execution_role", ROLE_DEVELOPMENT)
    if execution_role not in VALID_EXECUTION_ROLES:
        raise ValueError("execution_role 非法: %r" % (execution_role,))

    delegation_required = data.get("delegation_required", True)
    if not isinstance(delegation_required, bool):
        raise ValueError("delegation_required 必须为 bool")

    allowed_agents = _clean_string_set(
        data.get("allowed_agents", []), "allowed_agents")
    allowed_models = _clean_string_set(
        data.get("allowed_models", []), "allowed_models")

    implicit_gpt_fallback = data.get("implicit_gpt_fallback", False)
    if not isinstance(implicit_gpt_fallback, bool):
        raise ValueError("implicit_gpt_fallback 必须为 bool")
    if implicit_gpt_fallback:
        raise ValueError("禁止启用隐式 GPT fallback")

    raw_takeover = data.get("takeover_policy", {})
    if raw_takeover is None:
        raw_takeover = {}
    if not isinstance(raw_takeover, Mapping):
        raise ValueError("takeover_policy 必须是映射对象")
    require_explicit = raw_takeover.get("require_explicit_approval", True)
    if not isinstance(require_explicit, bool):
        raise ValueError("takeover_policy.require_explicit_approval 必须为 bool")
    trusted_interfaces = _clean_string_set(
        raw_takeover.get("trusted_interfaces", [SOURCE_CAPTAIN]),
        "takeover_policy.trusted_interfaces")
    # strict 下不允许放宽接管审批约束。
    if mode == MODE_STRICT:
        require_explicit = True
        trusted_interfaces = frozenset({SOURCE_CAPTAIN})
    takeover_policy = {
        "require_explicit_approval": require_explicit,
        "trusted_interfaces": frozenset(trusted_interfaces),
    }

    run_id = data.get("run_id")
    if run_id is not None and (not isinstance(run_id, str) or not run_id.strip()):
        raise ValueError("run_id 必须为非空字符串或省略")

    return Policy(
        mode=mode,
        execution_role=execution_role,
        delegation_required=delegation_required,
        allowed_agents=allowed_agents,
        allowed_models=allowed_models,
        takeover_policy=takeover_policy,
        run_id=run_id.strip() if isinstance(run_id, str) else None,
        implicit_gpt_fallback=False,
    )


# ---------------------------------------------------------------------------
# 派工守卫
# ---------------------------------------------------------------------------

def check_dispatch(policy: Policy, agent: Any, model: Any, *,
                   automatic: bool, route_verified: bool) -> Decision:
    """判定一次派工是否被策略允许。

    A2 接入输入字段：
      policy           由 policy_from 生成的 Policy
      agent (str)      被派工的 agent 标识，须在 allowed_agents 独立白名单
      model (str)      派工模型标识，须在 allowed_models 独立白名单
      automatic(bool)  是否自动派工
      route_verified(bool)
                       路由是否已核实（来自 C 模块原生身份）；自动派工必须为 True

    规则：
      * 自动派工必须 route_verified=True，且不得隐式回退到 GPT；
      * strict 普通开发 / 测试执行禁止空模型与 GPT 系模型（即使列入白名单）；
      * balanced / performance_first 下 GPT 仅在显式列入白名单且非自动派工时允许。
    """
    reasons = []

    if not isinstance(policy, Policy):
        return Decision(False, ("policy 必须由 policy_from 生成",))
    if not isinstance(automatic, bool) or not isinstance(route_verified, bool):
        return Decision(False, ("automatic / route_verified 必须为 bool",))

    if automatic and not route_verified:
        reasons.append("自动派工要求 route_verified=True（路由未核实）")

    if not isinstance(agent, str) or not agent.strip():
        reasons.append("agent 为空")
    elif agent.strip() not in policy.allowed_agents:
        reasons.append("agent 不在独立白名单: %s" % agent)

    model_ok = isinstance(model, str) and bool(model.strip())
    if not model_ok:
        reasons.append("model 为空（空模型禁止）")
    elif model.strip() not in policy.allowed_models:
        reasons.append("model 不在独立白名单: %s" % model)

    gpt = is_gpt_model(model)
    if gpt:
        if policy.mode == MODE_STRICT:
            reasons.append("strict 模式禁止 GPT 系模型（隐式 GPT fallback）")
        elif automatic:
            reasons.append("自动派工不得隐式回退到 GPT")
        elif not model_ok or model.strip() not in policy.allowed_models:
            reasons.append("GPT 模型需显式列入 allowed_models 才能授权")

    return Decision(ok=not reasons, reasons=tuple(reasons))


# ---------------------------------------------------------------------------
# 信任记录工具
# ---------------------------------------------------------------------------

def _record_ok(record: Any, *, require_verified: bool = True):
    """校验一条证据记录是否来自可信来源且已核实。返回 (bool, 原因)。"""
    if not isinstance(record, Mapping):
        return False, "记录缺失或非对象"
    if record.get("mock") is True or record.get("is_mock") is True:
        return False, "Mock 记录不可信"
    source = record.get("source")
    if source not in TRUSTED_SOURCES:
        return False, "来源不可信: %r" % (source,)
    if require_verified and record.get("verified") is not True:
        return False, "未标记 verified=True"
    return True, ""


def _is_mock(evidence: Mapping[str, Any]) -> bool:
    return (evidence.get("mock") is True
            or evidence.get("is_mock") is True
            or evidence.get("source") == "mock")


# ---------------------------------------------------------------------------
# 验收守卫
# ---------------------------------------------------------------------------

def check_acceptance(policy: Policy, evidence: Mapping[str, Any]) -> Decision:
    """判定可信系统记录是否足以支持验收。

    A2 接入输入字段（evidence 中的键）：
      run_id (str)             本轮 run_id，须与 policy.run_id 一致且各子记录一致
      attempts (int)           尝试次数，必须 > 0（同一任务多尝试只算一个单元）
      dispatch (dict)          派工记录：source/verified/delegated/agent/model/
                               automatic/route_verified
      native_launch (dict)     真实原生启动：source/verified/launched=True
      model_identity (dict)    真实模型身份：source/verified/model/provider/
                               observed=True（不得沿用预期模型）
      file_evidence (list[dict])
                              可信产物证据：每项含 source/verified/path/sha256
      engineering (dict)       工程通过：source/verified/passed=True
      semantic_approval (dict) 语义批准：source/verified/approved=True
      takeover_occurred (bool) 是否发生队长接管
      takeover (dict)          接管审批记录：source=captain_interface/verified/
                               approved/reason/explicit
      takeover_swallowed (bool)
                              是否被吞掉接管（为真则拒绝）

    拒绝：未派工、Mock、仅回执、无原生启动、无模型身份、无 run_id、
    attempts<=0、无可信产物证据、工程未过、语义未批、GPT 模型/Provider、
    未审批或模型自述的接管。
    """
    reasons = []

    if not isinstance(policy, Policy):
        return Decision(False, ("policy 必须由 policy_from 生成",))
    if not isinstance(evidence, Mapping):
        return Decision(False, ("evidence 必须为映射对象",))
    if _is_mock(evidence):
        reasons.append("Mock 证据永不计入有效委派")

    # 1) run_id 一致
    run_id = evidence.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip():
        reasons.append("缺少 run_id")
    else:
        if policy.run_id is not None and run_id != policy.run_id:
            reasons.append("run_id 与策略不一致: %s" % run_id)
        for key in ("dispatch", "native_launch", "model_identity",
                    "engineering", "semantic_approval", "takeover"):
            rec = evidence.get(key)
            if isinstance(rec, Mapping) and "run_id" in rec and rec["run_id"] != run_id:
                reasons.append("%s 的 run_id 不一致" % key)

    # 2) attempts > 0
    attempts = evidence.get("attempts")
    if not isinstance(attempts, int) or isinstance(attempts, bool) or attempts <= 0:
        reasons.append("attempts 必须 > 0")

    # 3) 派工 / 未派工
    dispatch = evidence.get("dispatch")
    if policy.delegation_required:
        ok, why = _record_ok(dispatch)
        if not ok:
            reasons.append("未派工或派工记录不可信: %s" % why)
        else:
            if dispatch.get("delegated") is not True:
                reasons.append("派工记录未确认 delegated=True")
            d = check_dispatch(
                policy, dispatch.get("agent"), dispatch.get("model"),
                automatic=dispatch.get("automatic", False),
                route_verified=dispatch.get("route_verified", False),
            )
            if not d.ok:
                reasons.append("派工不合规: %s" % "; ".join(d.reasons))

    # 4) 真实原生启动
    native = evidence.get("native_launch")
    ok, why = _record_ok(native)
    if not ok:
        reasons.append("无真实原生启动证据: %s" % why)
    elif native.get("launched") is not True:
        reasons.append("原生启动未确认 launched=True")

    # 5) 有效非 GPT 模型 / Provider 身份（真实观察值）
    ident = evidence.get("model_identity")
    ok, why = _record_ok(ident)
    if not ok:
        reasons.append("无模型身份证据: %s" % why)
    else:
        mdl = ident.get("model")
        prov = ident.get("provider")
        if not isinstance(mdl, str) or not mdl.strip():
            reasons.append("模型身份为空")
        elif is_gpt_model(mdl):
            reasons.append("模型身份为 GPT 系（要求非 GPT）")
        elif mdl.strip() not in policy.allowed_models:
            reasons.append("模型身份不在 allowed_models")
        if is_gpt_provider(prov):
            reasons.append("Provider 无效或为 GPT 系")
        if ident.get("observed") is not True:
            reasons.append("模型身份必须为真实观察值(observed=True)，不得沿用预期模型")

    # 6) 可信文件证据
    files = evidence.get("file_evidence")
    if not isinstance(files, (list, tuple)) or not files:
        reasons.append("无可信产物文件证据（仅回执无效）")
    else:
        for i, f in enumerate(files):
            ok, why = _record_ok(f)
            if not ok:
                reasons.append("file_evidence[%d] 不可信: %s" % (i, why))
                continue
            if not isinstance(f.get("path"), str) or not f["path"].strip():
                reasons.append("file_evidence[%d] 缺少 path" % i)
            sha = f.get("sha256")
            if not isinstance(sha, str) or len(sha) != 64:
                reasons.append("file_evidence[%d] sha256 无效" % i)

    # 7) 工程通过
    eng = evidence.get("engineering")
    ok, why = _record_ok(eng)
    if not ok:
        reasons.append("工程证据不可信: %s" % why)
    elif eng.get("passed") is not True:
        reasons.append("工程验证未通过")

    # 8) 语义批准
    sem = evidence.get("semantic_approval")
    ok, why = _record_ok(sem)
    if not ok:
        reasons.append("语义批准证据不可信: %s" % why)
    elif sem.get("approved") is not True:
        reasons.append("语义未批准")

    # 9) 队长接管：可信队长审批 vs 模型自述
    takeover = evidence.get("takeover")
    takeover_occurred = evidence.get("takeover_occurred")
    if takeover_occurred is None:
        takeover_occurred = isinstance(takeover, Mapping)
    if takeover_occurred:
        ok, why = _record_ok(takeover)
        if not ok:
            reasons.append("发生接管但无可信队长审批记录: %s" % why)
        else:
            if takeover.get("source") != SOURCE_CAPTAIN:
                reasons.append("接管审批必须来自可信队长接口 captain_interface")
            if takeover.get("source") not in policy.takeover_policy["trusted_interfaces"]:
                reasons.append("接管审批来源不在 trusted_interfaces")
            if takeover.get("approved") is not True:
                reasons.append("队长接管未获批准")
            if not (isinstance(takeover.get("reason"), str)
                    and takeover["reason"].strip()):
                reasons.append("接管审批缺少依据(reason)")
            if (policy.takeover_policy["require_explicit_approval"]
                    and takeover.get("explicit") is not True):
                reasons.append("接管需要显式授权(explicit=True)")
    if evidence.get("takeover_swallowed") is True:
        reasons.append("检测到吞掉队长接管的验收")

    return Decision(ok=not reasons, reasons=tuple(reasons))


# ---------------------------------------------------------------------------
# 变更归因审查
# ---------------------------------------------------------------------------

def audit_changes(before: Mapping[str, str], after: Mapping[str, str],
                  claims: Mapping[str, Any]) -> AuditResult:
    """以路径与 SHA-256 对照变更，并依可信验收归因。

    A2 接入输入字段：
      before (dict[str, str])   执行前快照：路径 -> SHA-256
      after (dict[str, str])    执行后快照：路径 -> SHA-256
      claims (dict[str, dict])  归因记录：路径 -> {
          source: system|captain_interface（可信验收来源）,
          verified: True,
          accepted_sha256: 验收时记录的 SHA-256,
          run_id: 可选，验收所在 run_id,
      }

    报告：无法归因(unattributed)、归因不可信/不完整(untrusted_attribution)、
    验收后更改(changed_after_acceptance)。任一类非空即拒绝发布验收。
    """
    before = before or {}
    after = after or {}
    claims = claims or {}
    if not isinstance(before, Mapping) or not isinstance(after, Mapping) \
            or not isinstance(claims, Mapping):
        return AuditResult(False, reasons=("快照与归因必须为映射对象",))

    unattributed = []
    untrusted = []
    changed_after = []
    reasons = []

    for path, sha in after.items():
        if before.get(path) == sha:
            continue  # 未变更，无需归因
        claim = claims.get(path)
        if not isinstance(claim, Mapping):
            unattributed.append(path)
            reasons.append("无法归因: %s" % path)
            continue
        ok, why = _record_ok(claim)
        if not ok:
            untrusted.append(path)
            reasons.append("归因不可信: %s (%s)" % (path, why))
            continue
        accepted = claim.get("accepted_sha256")
        if not isinstance(accepted, str) or len(accepted) != 64:
            untrusted.append(path)
            reasons.append("归因缺少有效 accepted_sha256: %s" % path)
            continue
        if accepted != sha:
            changed_after.append(path)
            reasons.append("验收后更改: %s" % path)

    ok = not (unattributed or untrusted or changed_after)
    return AuditResult(
        ok=ok,
        unattributed=tuple(unattributed),
        untrusted_attribution=tuple(untrusted),
        changed_after_acceptance=tuple(changed_after),
        reasons=tuple(reasons),
    )
