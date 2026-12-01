"""P8 C1c 模型池守卫（收紧计费与真实身份判定）—— 单文件实现。

本模块只提供模型池固定表与两个纯函数：
    * choose_routes(task, routes, *, mode="strict", automatic=True)
    * verify_observed(route, observed)

固定表严格来自 docs/upgrade/MODEL_PROVIDER_MATRIX.md 的五条路线，
不做任何推断扩容。本文件不依赖任何外部模块。

设计约束（来自矩阵 + C1c 收紧要求）：
    - 仅接受固定表中的 (model_id, provider) 精确匹配。
    - 严禁自动派工选择 GPT 或池外路由。
    - 所有路线（自动/手动）必须先过三核心计费门禁：agent_supported /
      billing_verified / billing_authorized 必须是布尔 True，其它一律拒绝
      （"false"、1、"true"、None、未知模式等均不通过）。
    - strict 自动还额外要求 route_verified / fallback_locked 是布尔 True。
    - 观测核验只认 observed is True、verified is True，且来源为 native_trace
      或 system 原生读取器的内部证据；status/自称可信不能替代。先辨识 UNKNOWN，
      再核对模型/Provider，错配不可标通过。
    - 真实路由未标注 complexity/kind 时也按任务默认排序：复杂→DeepSeek Max，
      较难→GLM Max，普通→Flash，测试/文档→Hy4。
"""

from __future__ import annotations

from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

__all__ = [
    "SCHEMA_VERSION",
    "MODEL_PROVIDER_MATRIX",
    "MODEL_POOL",
    "MODEL_IDS",
    "EXPECTED_PROVIDER",
    "FREE_MODEL",
    "ALLOWED_AGENTS",
    "EVIDENCE_FLAGS",
    "CORE_EVIDENCE_FLAGS",
    "STRICT_EXTRA_FLAGS",
    "KNOWN_MODES",
    "CONTROLLED_HISTORY_ROUTE",
    "is_governance_mode",
    "TASK_MODEL_PREFERENCE",
    "CREDIBLE_SOURCES",
    "NON_CREDIBLE_SOURCES",
    "COMPLEXITY_ORDER",
    "ObservationResult",
    "choose_routes",
    "verify_observed",
    "TRUSTED_ROUTE_FIELDS",
    "trusted_route",
]

SCHEMA_VERSION = "1.0"

# ---------------------------------------------------------------------------
# 固定表：docs/upgrade/MODEL_PROVIDER_MATRIX.md 中的五个精确 ID / Provider
# ---------------------------------------------------------------------------
MODEL_PROVIDER_MATRIX: Tuple[Tuple[str, str], ...] = (
    ("workbuddy/deepseek-v4.1-flash", "workbuddy"),
    ("workbuddy/glm-5.3-flash", "workbuddy"),
    ("workbuddy/glm-5.4", "workbuddy"),
    ("workbuddy/kimi-k3.1-pro", "workbuddy"),
    ("workbuddy/hy4flash-free", "workbuddy"),
    ("trae-cn/deepseek-v4.1-flash-max", "trae-cn"),
    ("trae-cn/glm-5.3-flash-max", "trae-cn"),
)

MODEL_POOL = frozenset(MODEL_PROVIDER_MATRIX)
MODEL_IDS = frozenset(model_id for model_id, _ in MODEL_PROVIDER_MATRIX)
EXPECTED_PROVIDER: Dict[str, str] = dict(MODEL_PROVIDER_MATRIX)

# 历史已核验的免费路线（目录 prompt/completion 标价为 0）。
FREE_MODEL = "workbuddy/hy4flash-free"

# ---------------------------------------------------------------------------
# P8 A2b 受控历史证据（系统事实，不是 catalog/config/request/receipt 声明）
# ---------------------------------------------------------------------------
# 来自 C2a native_identity 对 WorkBuddy 本轮隔离目录的历史原生观测：
# providerData.model == workbuddy/hy4flash-free 且 rawUsage.quota.model == hy4-flash。
# 这是系统构建的可信证据；仅此一条可用，且仅允许"明确的受控手工操作"，
# 不构成自动路由的 fallback_lock。所有字段都不是来自 catalog/请求/回执自述。
CONTROLLED_HISTORY_ROUTE: Dict[str, Any] = {
    "agent": "WorkBuddy",
    "model": FREE_MODEL,
    "provider": "workbuddy",
    "billing_source": "free",
    "capabilities": ("read", "write", "usage", "resume"),
    "route_verified": True,    # 历史原生观测已核实（source=native_trace）
    "fallback_locked": False,  # 无可靠 fallback lock：严格自动路由必须阻断
    "source": "native_trace",
    "observed": True,
    "verified": True,
}

# C3：程序内部可信候选路线的字段契约。仅用于「已验证适配器 / 测试」显式构造
# 并传给 router.governed_select(trusted_routes=...)；严禁由项目配置、HTTP
# 请求、Agent 回执或任意 catalog 填充以下可信布尔字段。
TRUSTED_ROUTE_FIELDS: Tuple[str, ...] = (
    "agent", "model", "provider", "billing_source", "capabilities",
    "agent_supported", "billing_verified", "billing_authorized",
    "route_verified", "fallback_locked", "source",
)


def trusted_route(model_id: str, *, agent: Any = "WorkBuddy",
                  provider: Any = None, capabilities: Any = None,
                  source: Any = "native_trace", fallback_locked: Any = False,
                  kind: Any = None, complexity: Any = None) -> Dict[str, Any]:
    """构造一条程序内部可信候选路线（仅供已验证适配器 / 测试显式传入）。

    可信布尔证据由调用方按系统事实显式给出；默认无回退锁（fallback_locked=False），
    因此自动派工默认仍会被守卫阻断。严禁把项目配置、HTTP 参数、Agent 回执
    自述或任意 catalog 的声明填入本函数产生的可信字段。
    """
    provider = provider if provider is not None else EXPECTED_PROVIDER.get(model_id)
    if provider is None:
        raise ValueError("未知模型（池外）: %s" % model_id)
    caps = capabilities if capabilities is not None else CONTROLLED_HISTORY_ROUTE["capabilities"]
    route: Dict[str, Any] = {
        "agent": agent,
        "model": model_id,
        "model_id": model_id,
        "provider": provider,
        "billing_source": "free",
        "capabilities": tuple(caps),
        "agent_supported": True,
        "billing_verified": True,
        "billing_authorized": True,
        "route_verified": True,
        "fallback_locked": fallback_locked,
        "source": source,
        "observed": True,
        "verified": True,
    }
    if kind is not None:
        route["kind"] = kind
    if complexity is not None:
        route["complexity"] = complexity
    return route


def is_governance_mode(mode: Any) -> bool:
    """治理模式只允许 strict / balanced / performance_first。"""
    return isinstance(mode, str) and mode.strip().lower() in KNOWN_MODES

ALLOWED_AGENTS = frozenset({"workbuddy", "antigravity", "deepseek-harness"})
AGENT_ALIASES = {
    "workbuddy": "workbuddy",
    "antigravity": "antigravity",
    "deepseek harness": "deepseek-harness",
    "deepseek-harness": "deepseek-harness",
    "deepseek_harness": "deepseek-harness",
    "dsh": "deepseek-harness",
}

# 证据字段。三核心对所有路线必填；两额外仅 strict 自动必填。
EVIDENCE_FLAGS: Tuple[str, ...] = (
    "agent_supported",
    "billing_verified",
    "billing_authorized",
    "route_verified",
    "fallback_locked",
)
CORE_EVIDENCE_FLAGS: Tuple[str, ...] = (
    "agent_supported",
    "billing_verified",
    "billing_authorized",
)
STRICT_EXTRA_FLAGS: Tuple[str, ...] = (
    "route_verified",
    "fallback_locked",
)

# P8 A2b：治理模式只允许 strict / balanced / performance_first（与 delegation 一致）。
# 其余模式一律视为未知并拒绝，防止配置/请求绕过开发任务治理门。
KNOWN_MODES = frozenset({
    "strict", "balanced", "performance_first",
})

# 任务类型 → 默认优先模型（真实路由未标注 complexity/kind 时生效）。
TASK_MODEL_PREFERENCE: Dict[str, Tuple[str, ...]] = {
    "deepseek_max": ("workbuddy/kimi-k3.1-pro", "workbuddy/glm-5.4", "trae-cn/deepseek-v4.1-flash-max"),
    "glm_max": ("workbuddy/glm-5.4", "workbuddy/kimi-k3.1-pro", "trae-cn/glm-5.3-flash-max"),
    "flash": ("workbuddy/deepseek-v4.1-flash", "workbuddy/glm-5.3-flash"),
    "hy4": ("workbuddy/hy4flash-free",),
}

# 排序用的复杂度序：flash 优先于 max；未知排最后。
COMPLEXITY_ORDER = {"flash": 0, "low": 0, "max": 1, "high": 1}

# 可信观测来源：native_trace 与 system 原生读取器的内部证据。
CREDIBLE_SOURCES = frozenset({
    "native_trace", "nativetrace", "native-trace",
    "native", "native_reader", "native-reader", "native_call", "native-call",
    "system", "system_reader", "system-reader", "system_trace", "system-trace",
    "system_native", "system-native", "system_native_reader", "system-native-reader",
})
NON_CREDIBLE_SOURCES = frozenset({
    "expected", "config", "configuration", "catalog", "directory", "assumed",
    "predicted", "static", "status", "claim", "self", "self_report",
    "self-report", "declared", "asserted", "reported", "unknown", "none",
    "null", "",
})

# UNKNOWN 占位符：出现这些即视为未知，不得用预期/配置补齐。
_UNKNOWN_TOKENS = frozenset({
    "", "unknown", "unverified", "none", "null", "n/a", "na", "-",
})


class ObservationResult(NamedTuple):
    """verify_observed 的返回结构（可按元组解包，也可按属性访问）。

    schema:
        status: str  # verified | model_mismatch | provider_mismatch | not_credible | unknown
        reason: str  # 人类可读的原因说明
    """
    status: str
    reason: str


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------
def _get(obj: Any, key: str, default: Any = None) -> Any:
    """同时兼容 dict 与对象属性的字段读取。"""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _model_id(route: Any) -> Optional[str]:
    """读取路线模型 ID（兼容 model_id / model / id）。"""
    for key in ("model_id", "model", "id"):
        value = _get(route, key)
        if value is not None:
            return str(value)
    return None


def _provider(route: Any) -> Optional[str]:
    value = _get(route, "provider")
    return None if value is None else str(value)


def _normalize_agent(agent: Any) -> Optional[str]:
    if agent is None:
        return None
    key = str(agent).strip().lower()
    return AGENT_ALIASES.get(key, key)


def _is_gpt(model_id: Optional[str], provider: Optional[str]) -> bool:
    mid = (model_id or "").lower()
    prov = (provider or "").lower()
    return (
        mid.startswith("gpt")
        or mid.startswith("openai/")
        or "/gpt" in mid
        or prov in {"openai", "azure", "azure-openai"}
    )


def _is_exact_true(value: Any) -> bool:
    """只接受布尔 True；1、"true"、"false"、None 等一律不是 True。"""
    return value is True


def _is_unknown_token(value: Any) -> bool:
    if value is None:
        return True
    return str(value).strip().lower() in _UNKNOWN_TOKENS


def _task_preference_key(task: Any) -> Optional[str]:
    """从任务的 kind / complexity 推导默认优先模型分组。"""
    kind = _get(task, "kind")
    cplx = _get(task, "complexity")
    k = "" if kind is None else str(kind).strip().lower()
    c = "" if cplx is None else str(cplx).strip().lower()

    # 测试/文档优先于复杂度判断。
    if (
        k in {"测试", "test", "testing", "文档", "doc", "docs",
              "documentation", "document"}
        or "测试" in k or "文档" in k
        or k.startswith("test") or k.startswith("doc")
    ):
        return "hy4"
    if c in {"复杂", "high", "hard", "max", "最高"} or "复杂" in c:
        return "deepseek_max"
    if c in {"较难", "medium", "mid", "moderate", "较高"} or "较难" in c:
        return "glm_max"
    if c in {"普通", "normal", "flash", "low", "easy", "简单", "一般"} or "普通" in c:
        return "flash"
    return None


def _guard_reason(route: Any, *, mode: str, automatic: bool) -> Optional[str]:
    """返回拒绝原因；None 表示通过守卫。"""
    # 0) 模式/自动标志本身必须可辨识。
    if mode not in KNOWN_MODES or not isinstance(automatic, bool):
        return "unknown_mode"

    # 1) 三核心计费门禁：所有路线（自动/手动）都必须是布尔 True。
    bad_core = [flag for flag in CORE_EVIDENCE_FLAGS
                if not _is_exact_true(_get(route, flag))]
    if bad_core:
        return "evidence_not_true:" + ",".join(bad_core)

    # 2) strict 自动额外两证据必须是布尔 True。
    if mode == "strict" and automatic is True:
        bad_extra = [flag for flag in STRICT_EXTRA_FLAGS
                     if not _is_exact_true(_get(route, flag))]
        if bad_extra:
            return "evidence_missing:" + ",".join(bad_extra)

    model_id = _model_id(route)
    provider = _provider(route)

    # 3) GPT 与池外路由拒绝。
    if _is_gpt(model_id, provider):
        return "gpt_forbidden_automatic" if automatic else "gpt_forbidden"
    if model_id not in MODEL_IDS:
        return "out_of_pool_model"
    if EXPECTED_PROVIDER.get(model_id) != provider:
        return "provider_mismatch"

    # 4) Agent 白名单。
    if _normalize_agent(_get(route, "agent")) not in ALLOWED_AGENTS:
        return "agent_not_allowed"

    return None


def _sort_key(task: Any, route: Any):
    """排序键：显式标注优先匹配；未标注时按任务默认模型偏好排序。"""
    t_kind = _get(task, "kind")
    t_cplx = _get(task, "complexity")
    r_kind = _get(route, "kind")
    r_cplx = _get(route, "complexity")

    kind_match = 0 if (r_kind is not None and r_kind == t_kind) else 1
    cplx_match = 0 if (r_cplx is not None and r_cplx == t_cplx) else 1
    cplx_rank = COMPLEXITY_ORDER.get(str(r_cplx).strip().lower(), 99)

    pref_key = _task_preference_key(task)
    preferred = TASK_MODEL_PREFERENCE.get(pref_key, ()) if pref_key else ()
    mid = _model_id(route) or ""
    pref_rank = preferred.index(mid) if mid in preferred else len(preferred)

    annotated = (r_kind is not None) or (r_cplx is not None)
    if annotated:
        return (kind_match, cplx_match, cplx_rank, pref_rank, mid)
    # 真实路由未标注 complexity/kind：用 (1, 1, 99) 占位，任务默认偏好优先。
    return (1, 1, 99, pref_rank, mid)


# ---------------------------------------------------------------------------
# 公共 API
# ---------------------------------------------------------------------------
def choose_routes(task, routes, *, mode="strict", automatic=True):
    """在固定模型池内做受控改派，返回 (sorted_routes, rejected)。

    schema:
        输入:
            task: dict | object
                kind: str        # 任务类别，用于排序匹配
                complexity: str  # 任务复杂度（如 flash / max），用于排序匹配
            routes: Sequence[dict | object]，每条路线字段：
                model_id | model | id: str  # 必须与固定表精确匹配
                provider: str               # 必须与固定表一致
                agent: str                  # workbuddy | antigravity | deepseek-harness(DSH)
                kind: str                   # 路线类别（参与排序）
                complexity: str             # 路线复杂度（参与排序）
                agent_supported: bool       # 三核心门禁（所有路线必须是 True）
                billing_verified: bool      # 三核心门禁（所有路线必须是 True）
                billing_authorized: bool    # 三核心门禁（所有路线必须是 True）
                route_verified: bool        # strict 自动额外门禁（必须是 True）
                fallback_locked: bool       # strict 自动额外门禁（必须是 True）
            mode: str = "strict"     # 已知模式：strict/manual/loose/dev/normal/...
            automatic: bool = True   # 自动派工标志
        输出:
            (sorted_routes, rejected)
                sorted_routes: list        # 通过守卫并按 (kind, complexity) 排序的路线
                rejected: list[dict]       # {"route": <原路线>, "reason": <拒绝原因>}

    守卫规则：
        - 模式未知 / automatic 非布尔：拒绝。
        - 三核心计费证据对所有路线必须是布尔 True，否则拒绝（含 "false"）。
        - mode=="strict" 且 automatic 时，两额外证据必须是布尔 True。
        - 严禁 GPT 与池外路由；Agent 必须属于白名单。
    """
    accepted = []
    rejected = []
    for route in routes or ():
        reason = _guard_reason(route, mode=mode, automatic=automatic)
        if reason is None:
            accepted.append(route)
        else:
            rejected.append({"route": route, "reason": reason})

    sorted_routes = sorted(accepted, key=lambda r: _sort_key(task, r))
    return sorted_routes, rejected


def verify_observed(route, observed):
    """核验一条观测是否为同一模型/Provider 的实际可信观测。

    schema:
        输入:
            route: dict | object  # 路线（读取 model_id/model 与 provider）
            observed: dict | object | None，字段：
                model | model_id: str   # 实际被调用的模型 ID
                provider: str           # 实际 Provider
                status: str             # verified | unknown | unverified | ...
                source: str             # native_trace / system 原生读取器 等
                observed: bool          # 必须严格为 True
                verified: bool          # 必须严格为 True
                credible: bool          # 仅作参考，不能单独作为通过依据
        输出:
            ObservationResult(status, reason)
                status ∈ {verified, model_mismatch, provider_mismatch, not_credible, unknown}

    规则：observed is True 且 verified is True 且来源为 native_trace / system
    原生读取器内部证据才可能通过；status/自称可信不能替代。先辨识 UNKNOWN
    （缺失或 unknown 占位符），不得用预期补齐；再核对模型/Provider，错配
    一律不可标通过。
    """
    r_model = _model_id(route)
    r_provider = _provider(route)

    if observed is None or (isinstance(observed, dict) and not observed):
        return ObservationResult("unknown", "缺少观测数据；不得用预期/配置代替真实调用观测")

    o_model = None
    for key in ("model", "model_id"):
        value = _get(observed, key)
        if value is not None:
            o_model = value
            break
    o_provider = _get(observed, "provider")
    o_status = str(_get(observed, "status", "") or "").strip().lower()
    o_source = str(_get(observed, "source", "") or "").strip().lower()
    observed_flag = _get(observed, "observed")
    verified_flag = _get(observed, "verified")

    # 1) 必须真实发生过观测，且观测被标记为已核验（严格布尔 True）。
    if observed_flag is not True:
        return ObservationResult("unknown", "observed 不是布尔 True；未发生实际观测，不得用预期补齐")
    if verified_flag is not True:
        return ObservationResult("unknown", "verified 不是布尔 True；观测未标记为已核验")

    # 2) 先辨识 UNKNOWN：状态、模型或 Provider 的 unknown 占位符/缺失。
    if (
        o_status in {"unknown", "unverified", "none", "null"}
        or _is_unknown_token(o_model)
        or _is_unknown_token(o_provider)
    ):
        return ObservationResult("unknown", "观测标记为 UNKNOWN 或缺少 model/provider；不得用预期/配置补齐")

    o_model = str(o_model)
    o_provider = str(o_provider)

    # 3) 再核对模型和 Provider，错配不可标通过。
    if o_model != r_model:
        return ObservationResult("model_mismatch", f"观测模型 {o_model} 与路线模型 {r_model} 不一致")
    if o_provider != r_provider:
        return ObservationResult("provider_mismatch", f"观测 Provider {o_provider} 与路线 Provider {r_provider} 不一致")

    # 4) 来源必须是 native_trace 或 system 原生读取器的内部证据。
    #    status / credible 自称不得替代。
    if o_source in NON_CREDIBLE_SOURCES or o_source not in CREDIBLE_SOURCES:
        return ObservationResult("not_credible", f"观测来源 {o_source!r} 不是 native_trace/system 原生读取器的内部证据")

    return ObservationResult("verified", "同一模型/Provider 的实际可信原生观测")
