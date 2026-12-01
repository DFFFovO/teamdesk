"""P8 A2c 发布治理：接管授权验证与发布归因验收门（纯判定模块）。

边界与信任模型：
  * 本模块只在交付后做验证，不拦截 Codex 原生编辑；工作区直接编辑只能靠
    快照对照与归因事后发现，不能实时阻断。
  * CLI 调用不等于人类确认；任何确认必须来自经独立授权通道入库的可信记录。
  * 证据记录由程序重建对象，客户端自述的 source / verified 不直接采信。
  * 模型 / HTTP 自述与受信操作者确认严格分离，前者永不作为授权依据。
  * 程序只验证已入库的授权记录，无记录即阻塞，不制造授权。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Callable, FrozenSet, Mapping, Optional, Sequence, Tuple

import delegation
from delegation import AuditResult


# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

OP_ADD = "add"
OP_MODIFY = "modify"
OP_DELETE = "delete"
VALID_OPERATIONS = frozenset({OP_ADD, OP_MODIFY, OP_DELETE})

# 管理目录：永不作为发布对象
MANAGEMENT_SEGMENTS = frozenset({
    ".workbuddy", ".codebuddy", ".git", ".svn", ".hg",
    "__pycache__", "node_modules", ".venv", "venv", ".tox",
    ".mypy_cache", ".pytest_cache", ".idea", ".vscode",
})

# 独立授权通道（审批记录必须引用其中之一）
TRUSTED_AUTHORIZATION_CHANNELS = frozenset({
    delegation.SOURCE_CAPTAIN,
    "human_approval",
    "approval_ticket",
    "independent_authorization_channel",
})

# 受信操作者确认通道
TRUSTED_CONFIRMATION_SOURCES = frozenset({
    delegation.SOURCE_CAPTAIN,
    "human_operator",
    "operator_interface",
})

# 模型 / HTTP 自述：分离、永不视为人类确认
SELF_REPORT_SOURCES = frozenset({
    delegation.SOURCE_MODEL_SELF,
    "http_self_report",
    "model",
    "http",
    "mock",
})

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


# ---------------------------------------------------------------------------
# 结果对象
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class GovernanceResult:
    ok: bool
    reasons: Tuple[str, ...] = ()
    audit: Optional[AuditResult] = None

    def __bool__(self) -> bool:
        return self.ok


def _result(reasons: Sequence[str], audit: Optional[AuditResult] = None) -> GovernanceResult:
    return GovernanceResult(ok=not reasons, reasons=tuple(reasons), audit=audit)


# ---------------------------------------------------------------------------
# 路径安全
# ---------------------------------------------------------------------------

def canonical_path_key(path: str) -> str:
    """同一物理路径的比较键：统一斜线、大小写与组件末尾点/空格。"""
    return "/".join(
        seg.rstrip(" .").lower()
        for seg in path.replace("\\", "/").split("/")
    )


def validate_path_syntax(path: Any) -> Tuple[str, ...]:
    """纯文本校验：非字符串、穿越、管理目录及非规范拼写一律拒绝。

    本函数绝不触碰磁盘；只有它返回空元组时，调用方才允许探测该路径。
    """
    if not isinstance(path, str) or not path.strip():
        return ("路径为空或非字符串",)
    reasons = []
    if path != path.strip():
        reasons.append("路径含首尾空白")
    normalized = path.replace("\\", "/")
    if normalized.startswith("/"):
        reasons.append("路径为绝对路径")
    if ":" in normalized:
        reasons.append("路径含盘符或 NTFS ADS 分隔符")
    segments = normalized.split("/")
    effective = [seg.rstrip(" .") for seg in segments]
    if any(seg != eff for seg, eff in zip(segments, effective)):
        reasons.append("路径组件含末尾点/空格")
    if any(seg == ".." for seg in effective):
        reasons.append("路径穿越(..)")
    if any(seg == "" for seg in segments):
        reasons.append("路径含空段")
    if any(seg.lower() in MANAGEMENT_SEGMENTS for seg in effective):
        reasons.append("路径指向管理目录")
    return tuple(reasons)


def default_inspector(full_path: str) -> Mapping[str, Any]:
    """真实文件系统探针：报告存在性与符号链接 / Windows 重解析点。"""
    info = {"exists": False, "is_link": False, "is_reparse": False}
    try:
        st = os.lstat(full_path)
    except (OSError, ValueError):
        return info
    info["exists"] = True
    try:
        info["is_link"] = os.path.islink(full_path)
    except OSError:
        pass
    attrs = getattr(st, "st_file_attributes", 0) or 0
    reparse_flag = getattr(os, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    if attrs & reparse_flag:
        info["is_reparse"] = True
    return info


def inspect_path_chain(root: str, rel_path: str,
                       inspector: Callable[[str], Mapping[str, Any]]) -> Tuple[str, ...]:
    """先验证文本路径，再逐级探测 root 自身及其组件上的链接/重解析点。"""
    if validate_path_syntax(rel_path):
        return ("文本路径非法，跳过磁盘探测",)
    if not callable(inspector):
        return ("路径探针不可调用",)

    def probe(full_path: str):
        try:
            info = inspector(full_path)
        except Exception as exc:
            return None, "路径探针异常: %s" % exc
        if not isinstance(info, Mapping):
            return None, "路径探针返回无效结果"
        return info, None

    root_info, error = probe(root)
    if error:
        return (error,)
    if root_info.get("is_link") is True or root_info.get("is_reparse") is True:
        return ("根目录为符号链接/重解析点",)

    current = root
    for seg in rel_path.replace("\\", "/").split("/"):
        if seg in ("", "."):
            continue
        current = os.path.join(current, seg)
        info, error = probe(current)
        if error:
            return (error,)
        if info.get("is_link") is True or info.get("is_reparse") is True:
            return ("路径含符号链接/重解析点: %s" % rel_path,)
    return ()


# ---------------------------------------------------------------------------
# 清单与归因对象（由程序重建，不直接采信调用方字典）
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ManifestEntry:
    path: str
    operation: str


@dataclass(frozen=True)
class SourceBinding:
    task_id: str
    run_id: str
    digest: str
    human_semantic: str
    source: str
    verified: bool
    accepted: bool

    def to_claim(self) -> Mapping[str, Any]:
        return {
            "source": self.source,
            "verified": self.verified,
            "accepted_sha256": self.digest,
            "run_id": self.run_id,
        }


def binding_from(data: Mapping[str, Any]) -> SourceBinding:
    """由可信来源记录重建归因对象。"""
    if not isinstance(data, Mapping):
        raise ValueError("归因记录必须为映射对象")
    return SourceBinding(
        task_id=data.get("task_id"),
        run_id=data.get("run_id"),
        digest=data.get("digest"),
        human_semantic=data.get("human_semantic"),
        source=data.get("source"),
        verified=data.get("verified"),
        accepted=data.get("accepted"),
    )


def _binding_key(binding: SourceBinding) -> Tuple[Any, ...]:
    return (binding.task_id, binding.run_id, binding.digest,
            binding.human_semantic, binding.source,
            binding.verified, binding.accepted)


def validate_binding(binding: SourceBinding, task_id: str, run_id: str) -> Tuple[str, ...]:
    reasons = []
    if not isinstance(binding.task_id, str) or not binding.task_id.strip():
        reasons.append("缺少 task_id")
    elif binding.task_id != task_id:
        reasons.append("task_id 不匹配")
    if not isinstance(binding.run_id, str) or not binding.run_id.strip():
        reasons.append("缺少 run_id")
    elif binding.run_id != run_id:
        reasons.append("run_id 不匹配")
    if not (isinstance(binding.digest, str) and _SHA256_RE.match(binding.digest)):
        reasons.append("digest 非有效 SHA256")
    if not (isinstance(binding.human_semantic, str) and binding.human_semantic.strip()):
        reasons.append("缺少人类语义记录")
    if binding.source not in delegation.TRUSTED_SOURCES:
        reasons.append("来源未验收: %r" % (binding.source,))
    if binding.verified is not True:
        reasons.append("归因未标记 verified=True")
    if binding.accepted is not True:
        reasons.append("归因未标记 accepted=True")
    return tuple(reasons)


# ---------------------------------------------------------------------------
# 发布验收门
# ---------------------------------------------------------------------------

def verify_release(
    *,
    root: str,
    manifest: Sequence[ManifestEntry],
    baseline: Mapping[str, str],
    current: Mapping[str, str],
    bindings: Mapping[str, Sequence[SourceBinding]],
    task_id: str,
    run_id: str,
    path_inspector: Optional[Callable[[str], Mapping[str, Any]]] = None,
) -> GovernanceResult:
    """在受控清单范围内逐项比较可信基线与当前 SHA-256 并核对可信归因。

    路径先做纯文本校验，只有合法相对路径才允许交给探针逐级探测磁盘；
    同一物理路径的不同拼写统一为比较键，越界/重解析点/拼写冲突均阻断。
    删除因不在当前快照中由本函数单独核验。
    """
    reasons: list = []
    inspector = path_inspector or default_inspector

    if not isinstance(root, str) or not root.strip():
        reasons.append("root 无效")
    if not isinstance(task_id, str) or not task_id.strip():
        reasons.append("task_id 无效")
    if not isinstance(run_id, str) or not run_id.strip():
        reasons.append("run_id 无效")
    if not isinstance(manifest, (list, tuple)) or not manifest:
        reasons.append("发布清单为空或类型错误")
        manifest = ()
    if not (isinstance(baseline, Mapping) and isinstance(current, Mapping)
            and isinstance(bindings, Mapping)):
        reasons.append("快照/归因输入必须为映射对象")
        return _result(reasons)
    if not callable(inspector):
        reasons.append("路径探针不可调用")
    if reasons:
        return _result(reasons)

    spellings: dict = {}   # 规范键 -> (来源, 原始拼写)

    def note_spelling(key: str, raw: str, label: str) -> None:
        prev = spellings.get(key)
        if prev is None:
            spellings[key] = (label, raw)
        elif prev[1] != raw:
            reasons.append("路径拼写冲突(%s vs %s): %s 与 %s" % (
                prev[0], label, prev[1], raw))

    # 1) 清单路径：先文本校验，再探测磁盘；统一拼写键
    scope: dict = {}       # 规范键 -> (原始路径, 操作)
    for entry in manifest:
        if not isinstance(entry, ManifestEntry):
            reasons.append("清单项必须由 ManifestEntry 构造")
            continue
        path = entry.path
        syntax = validate_path_syntax(path)
        if syntax:
            for why in syntax:
                reasons.append("清单路径不安全(%s): %s" % (path, why))
            continue  # 非法路径绝不探测磁盘
        key = canonical_path_key(path)
        note_spelling(key, path, "清单")
        if key in scope:
            reasons.append("清单路径重复: %s" % path)
            continue
        for why in inspect_path_chain(root, path, inspector):
            reasons.append("清单路径物理不安全(%s): %s" % (path, why))
        if entry.operation not in VALID_OPERATIONS:
            reasons.append("清单操作非法: %s" % (entry.operation,))
        scope[key] = (path, entry.operation)

    # 2) 快照键：同样先文本校验，再探测磁盘，并统一拼写键
    mapped: dict = {}
    for label, snapshot in (("基线", baseline), ("当前", current)):
        bucket: dict = {}
        for path, sha in snapshot.items():
            if not isinstance(path, str):
                reasons.append("%s路径非字符串: %r" % (label, path))
                continue
            syntax = validate_path_syntax(path)
            if syntax:
                for why in syntax:
                    reasons.append("%s路径不安全(%s): %s" % (label, path, why))
                continue
            key = canonical_path_key(path)
            note_spelling(key, path, label)
            for why in inspect_path_chain(root, path, inspector):
                reasons.append("%s路径物理不安全(%s): %s" % (label, path, why))
            if not (isinstance(sha, str) and _SHA256_RE.match(sha)):
                reasons.append("%s SHA256 无效: %s" % (label, path))
            bucket[key] = sha
        mapped[label] = bucket
    base, curr = mapped["基线"], mapped["当前"]

    # 3) 清单外变更一律拒绝（新增/修改/删除都不可忽略）
    originals = {key: raw for key, (raw, _) in scope.items()}
    for key, sha in curr.items():
        if key in scope:
            continue
        raw = originals.get(key, key)
        if key not in base:
            reasons.append("未登记新增: %s" % raw)
        elif base[key] != sha:
            reasons.append("越界修改: %s" % raw)
    for key in base:
        if key not in scope and key not in curr:
            reasons.append("越界删除: %s" % originals.get(key, key))

    # 4) 归因校验与冲突拒绝
    claims: dict = {}
    for path, bindings_for_path in bindings.items():
        if not isinstance(path, str):
            reasons.append("归因路径非字符串: %r" % (path,))
            continue
        syntax = validate_path_syntax(path)
        if syntax:
            for why in syntax:
                reasons.append("归因路径不安全(%s): %s" % (path, why))
            continue
        key = canonical_path_key(path)
        note_spelling(key, path, "归因")
        if not isinstance(bindings_for_path, (list, tuple)) or not bindings_for_path:
            reasons.append("归因缺失: %s" % path)
            continue
        normalized = []
        for raw in bindings_for_path:
            if not isinstance(raw, SourceBinding):
                reasons.append("归因记录必须由 binding_from 构造: %s" % path)
                continue
            for why in validate_binding(raw, task_id, run_id):
                reasons.append("归因无效(%s): %s" % (path, why))
            normalized.append(raw)
        if not normalized:
            continue
        first = normalized[0]
        for other in normalized[1:]:
            if _binding_key(other) != _binding_key(first):
                reasons.append("归因冲突: %s" % path)
                break
        if key in claims:
            reasons.append("归因路径重复: %s" % path)
        claims[key] = first.to_claim()

    # 5) 操作语义校验
    for key, (path, operation) in scope.items():
        in_baseline = key in base
        in_current = key in curr
        if operation == OP_ADD:
            if in_baseline:
                reasons.append("新增项已存在于基线: %s" % path)
            if not in_current:
                reasons.append("新增项未落地: %s" % path)
            if key not in claims:
                reasons.append("新增未归因: %s" % path)
        elif operation == OP_MODIFY:
            if not in_baseline:
                reasons.append("修改项基线缺失: %s" % path)
            if not in_current:
                reasons.append("修改项当前缺失: %s" % path)
        elif operation == OP_DELETE:
            if not in_baseline:
                reasons.append("删除项基线缺失: %s" % path)
            if in_current:
                reasons.append("删除项仍存在: %s" % path)
            if key not in claims:
                reasons.append("删除未归因: %s" % path)
            elif key in base and claims[key].get("accepted_sha256") != base[key]:
                reasons.append("删除验收摘要与基线不符: %s" % path)

    # 6) 委托 delegation.audit_changes 做逐项 SHA-256 与可信归因对照
    before = {key: base[key] for key in scope if key in base}
    after = {}
    for key, (path, operation) in scope.items():
        if key not in curr or operation == OP_DELETE:
            continue
        if base.get(key) == curr[key]:
            continue
        after[key] = curr[key]
    audit = delegation.audit_changes(before, after, claims)
    reasons.extend(audit.reasons)

    return _result(reasons, audit)


# ---------------------------------------------------------------------------
# 接管审批验证对象
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TakeoverApproval:
    task_id: Any
    run_id: Any
    authorization_channel_ref: Any
    reason: Any
    scope: Any
    approved: Any
    explicit_confirmation: Any
    confirmation_source: Any
    verified: Any


def takeover_approval_from(data: Mapping[str, Any]) -> TakeoverApproval:
    """由独立授权通道入库的记录重建接管审批验证对象。"""
    if not isinstance(data, Mapping):
        raise ValueError("接管审批记录必须为映射对象")
    scope = data.get("scope")
    if isinstance(scope, (list, tuple, set, frozenset)):
        scope = frozenset(scope)
    return TakeoverApproval(
        task_id=data.get("task_id"),
        run_id=data.get("run_id"),
        authorization_channel_ref=data.get("authorization_channel_ref"),
        reason=data.get("reason"),
        scope=scope,
        approved=data.get("approved"),
        explicit_confirmation=data.get("explicit_confirmation"),
        confirmation_source=data.get("confirmation_source"),
        verified=data.get("verified"),
    )


def verify_takeover(
    approval: Any,
    *,
    expected_task_id: str,
    expected_run_id: Optional[str] = None,
    mode: str = delegation.MODE_STRICT,
    require_explicit: Optional[bool] = None,
) -> GovernanceResult:
    """验证接管审批记录；不制造授权，无有效记录即阻塞。

    受信操作者确认与模型/HTTP 自述分离：后者永不构成用户显式确认。
    strict 模式强制要求用户显式确认；CLI 调用本身不作为确认依据。
    """
    reasons: list = []
    if isinstance(approval, Mapping):
        try:
            approval = takeover_approval_from(approval)
        except ValueError as exc:
            return _result([str(exc)])
    if not isinstance(approval, TakeoverApproval):
        return _result(["接管审批必须由 takeover_approval_from 构造"])

    if mode not in delegation.VALID_MODES:
        reasons.append("mode 非法: %r" % (mode,))
    if not isinstance(expected_task_id, str) or not expected_task_id.strip():
        reasons.append("expected_task_id 无效")

    if not (isinstance(approval.task_id, str) and approval.task_id.strip()):
        reasons.append("接管审批缺少 task_id")
    elif approval.task_id != expected_task_id:
        reasons.append("接管审批 task_id 不匹配")

    if approval.run_id is not None:
        if not (isinstance(approval.run_id, str) and approval.run_id.strip()):
            reasons.append("接管审批 run_id 无效")
        elif expected_run_id is not None and approval.run_id != expected_run_id:
            reasons.append("接管审批 run_id 不匹配")
    elif expected_run_id is not None:
        reasons.append("接管审批缺少 run_id")

    channel = approval.authorization_channel_ref
    if not (isinstance(channel, str) and channel.strip()):
        reasons.append("缺少授权通道引用")
    elif channel not in TRUSTED_AUTHORIZATION_CHANNELS:
        reasons.append("授权通道引用不受信: %s" % channel)

    if not (isinstance(approval.reason, str) and approval.reason.strip()):
        reasons.append("接管审批缺少理由")

    if not isinstance(approval.scope, frozenset) or not approval.scope:
        reasons.append("接管许可范围缺失")
    else:
        for item in approval.scope:
            if not (isinstance(item, str) and item.strip()):
                reasons.append("许可范围含无效项")

    if approval.approved is not True:
        reasons.append("接管未获批准")
    if approval.verified is not True:
        reasons.append("接管审批记录未核实")

    source = approval.confirmation_source
    if isinstance(source, str) and source in SELF_REPORT_SOURCES:
        reasons.append("模型/HTTP 自述不能作为用户确认")
    elif not (isinstance(source, str) and source.strip()):
        reasons.append("缺少确认来源")
    elif source not in TRUSTED_CONFIRMATION_SOURCES:
        reasons.append("确认来源不受信: %s" % source)

    explicit_required = True if mode == delegation.MODE_STRICT else (
        require_explicit if require_explicit is not None else True)
    if explicit_required and approval.explicit_confirmation is not True:
        reasons.append("strict 接管必须用户显式确认")

    return _result(reasons)


__all__ = [
    "ManifestEntry", "SourceBinding", "TakeoverApproval", "GovernanceResult",
    "binding_from", "takeover_approval_from", "validate_path_syntax",
    "canonical_path_key", "default_inspector", "inspect_path_chain",
    "verify_release", "verify_takeover",
    "OP_ADD", "OP_MODIFY", "OP_DELETE",
]
