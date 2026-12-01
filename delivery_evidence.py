"""P8 B 交付证据与有界恢复策略（纯逻辑）。

只消费系统实测事实：工作进程退出码、SHA-256 快照、隔离目录范围、工程命令、
最终快照。回执中的自述只作为 claim 由 runner 另行保留，绝不参与本模块构造的
可信证据。本模块不读写文件、不访问数据库、不派工、不改动其他模块。
"""

from __future__ import annotations

# 可信状态取值
VALID = "valid"
INVALID = "invalid"
OK = "ok"
FAILED = "failed"
PENDING = "pending"
NOT_STARTED = "not_started"

# 失败类型（供有界恢复策略使用）
RECEIPT = "invalid_receipt"
STALE = "stale_artifact"
TEST = "test_failure"
QUOTA = "quota"
UNKNOWN = "unknown"
FAILURE_KINDS = (RECEIPT, STALE, TEST, QUOTA, UNKNOWN)

# 恢复动作
REVIEW = "review"
RETRY = "retry"
MANUAL = "manual"
WAIT = "wait"
BLOCKED = "blocked"

DEFAULT_RETRY_LIMIT = 2


def process_ok(started, exit_code) -> bool:
    """工作进程确实启动且退出码为 0 才成立。"""
    return bool(started) and exit_code == 0


def process_status(started, exit_code) -> str:
    if not started:
        return NOT_STARTED
    return OK if exit_code == 0 else FAILED


def artifact_status(errors) -> str:
    return VALID if not errors else INVALID


def engineering_status(checks, expected_count) -> str:
    if len(checks) != expected_count:
        return FAILED
    return OK if all(check.get("exit_code") == 0 for check in checks) else FAILED


def recovery_kind(*, receipt_invalid, artifact_ok, engineering_ok,
                  quota=False, exception=None) -> str:
    """把一次运行的实测结果归一为失败类型；纯函数。"""
    if quota:
        return QUOTA
    if receipt_invalid:
        return RECEIPT
    if not artifact_ok:
        return STALE
    if not engineering_ok:
        return TEST
    if exception:
        return UNKNOWN
    return ""


def next_action(kind, *, retries=0, limit=DEFAULT_RETRY_LIMIT) -> dict:
    """按失败类型与有界次数返回下一步动作；纯函数，无副作用。

    回执错误只记录待补回执并留人工决定（A2），不重写模块、不自动重跑；
    旧产物需人工确认来源；测试失败与未知错误可有限重试，达到上限转人工；
    额度进入等待，自动续跑层已有自身上限。
    """
    if not kind:
        return {"action": REVIEW, "reason": "trusted",
                "retry": False, "retries": 0, "limit": DEFAULT_RETRY_LIMIT}
    kind = kind if kind in FAILURE_KINDS else UNKNOWN
    retries = max(0, int(retries))
    limit = max(0, int(limit))
    if kind == RECEIPT:
        return {"action": MANUAL, "reason": "await_receipt",
                "retry": False, "retries": retries, "limit": limit}
    if kind == STALE:
        return {"action": MANUAL, "reason": "stale_artifact",
                "retry": False, "retries": retries, "limit": limit}
    if kind == QUOTA:
        return {"action": WAIT, "reason": "quota",
                "retry": retries < limit, "retries": retries, "limit": limit}
    retry = retries < limit
    reason = "test_failure" if kind == TEST else "unknown"
    return {"action": RETRY if retry else MANUAL, "reason": reason,
            "retry": retry, "retries": retries, "limit": limit}


def build_delivery_evidence(*, receipt_valid, process_started, exit_code,
                            artifact_errors, engineering, expected_checks,
                            snapshot_stable, scope_ok, scope_outside=(),
                            failure_kind="", retries=0,
                            limit=DEFAULT_RETRY_LIMIT) -> dict:
    """由系统实测事实构造交付证据；参数中不存在任何回执自述内容。"""
    errors = list(artifact_errors)
    checks = list(engineering)
    return {
        "receipt": {"status": VALID if receipt_valid else INVALID},
        "artifact": {"status": artifact_status(errors), "errors": errors},
        "process": {"status": process_status(process_started, exit_code),
                    "started": bool(process_started), "exit_code": exit_code},
        "engineering": {"status": engineering_status(checks, expected_checks),
                        "passed": [check.get("exit_code") == 0 for check in checks]},
        "semantic": {"status": PENDING},
        "snapshot": {"status": OK if snapshot_stable else FAILED},
        "scope": {"status": OK if scope_ok else FAILED, "outside": list(scope_outside)},
        "recovery": next_action(failure_kind, retries=retries, limit=limit),
    }


def review_summary(reason, *, invalid_result=False) -> str:
    """回执无效但产物可信时的摘要：明确待补回执或待核验。"""
    label = "执行者未返回有效回执" if invalid_result else f"回执校验失败：{reason}"
    return f"{label}；本轮产物已通过可信核验，待补回执、待核验（语义与审批留 A2）。"
