"""对执行者回执进行纯解析与结构校验。"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any, Literal


MAX_RECEIPT_BYTES = 64 * 1024
STATUSES = frozenset({"completed", "question", "blocked", "failed"})
_REQUIRED_FIELDS = frozenset(
    {
        "schema_version",
        "task_id",
        "run_id",
        "agent",
        "model",
        "status",
        "summary",
        "artifacts",
        "verification",
        "questions",
        "risks",
        "next_actions",
    }
)
_FENCE = re.compile(r"\A```(?:json)?[ \t]*\r?\n(.*?)\r?\n```\s*\Z", re.IGNORECASE | re.DOTALL)
_MARKER_LINE = re.compile(r"^[ \t]*TEAM_RECEIPT(?=[ \t:：\r\n]|$)[ \t:：]*", re.MULTILINE)
_EMBEDDED_FENCE = re.compile(r"\A```json[ \t]*\r?\n(.*?)\r?\n```(?=\s|$)", re.IGNORECASE | re.DOTALL)
_LEGACY_MARKER = re.compile(r"\A(TEAM_QUESTION|TEAM_BLOCKED)\s*[:：]?\s*(.*)\Z", re.DOTALL)
_NATURAL_PREFIX = re.compile(
    r"\A(已完成|完成|有问题|遇到问题|问题|已阻塞|阻塞|受阻|失败|未完成)[：:]\s*(.*)\Z",
    re.DOTALL,
)


class ReceiptError(ValueError):
    """回执格式、大小或身份校验失败。"""


@dataclass(frozen=True)
class Receipt:
    status: Literal["completed", "question", "blocked", "failed"] | None
    summary: str
    artifacts: tuple[str, ...]
    verification: dict[str, Any] | None
    raw_kind: str
    claim: str | None = None
    task_id: str | None = None
    run_id: str | None = None
    agent: str | None = None
    model: str | None = None
    schema_version: str | None = None
    questions: tuple[str, ...] = ()
    risks: tuple[str, ...] = ()
    next_actions: tuple[str, ...] = ()


def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ReceiptError(f"JSON 字段重复：{key}")
        result[key] = value
    return result


def _validate_text(value: Any, field: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise ReceiptError(f"{field} 必须是{'字符串' if allow_empty else '非空字符串'}")
    return value


def validate_list(value, field):
    if not isinstance(value, list) or len(value) > 100 or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise ReceiptError(f"{field} 必须是至多 100 个非空字符串组成的数组")


def _parse_json(payload: str, *, raw_kind: str, expected: dict[str, str], conversions=None) -> Receipt:
    try:
        data = json.loads(payload, object_pairs_hook=_reject_duplicates)
    except ReceiptError:
        raise
    except (json.JSONDecodeError, TypeError, RecursionError) as exc:
        raise ReceiptError("回执不是有效 JSON") from exc
    if not isinstance(data, dict):
        raise ReceiptError("回执 JSON 顶层必须是对象")
    keys = frozenset(data)
    missing = _REQUIRED_FIELDS - keys
    extra = keys - _REQUIRED_FIELDS
    if missing or extra:
        details = []
        if missing:
            details.append("缺少字段：" + ", ".join(sorted(missing)))
        if extra:
            details.append("未知字段：" + ", ".join(sorted(extra)))
        raise ReceiptError("；".join(details))
    if data["schema_version"] != "1.0":
        raise ReceiptError("schema_version 必须为 '1.0'")
    if conversions is not None and type(data["task_id"]) is int and str(data["task_id"]) == expected["task_id"]:
        data["task_id"] = str(data["task_id"])
        conversions.append("task_id: int → str")
    for field in ("task_id", "run_id", "agent", "model"):
        value = _validate_text(data[field], field, allow_empty=(field == "model"))
        if value != expected[field]:
            raise ReceiptError(f"{field} 与本次运行不一致")
    status = data["status"]
    if not isinstance(status, str) or status not in STATUSES:
        raise ReceiptError("status 必须是 completed、question、blocked 或 failed")
    summary = _validate_text(data["summary"], "summary")
    for field in ("artifacts", "questions", "risks", "next_actions"):
        validate_list(data[field], field)
    verification = data["verification"]
    fields = {"commands", "evidence", "tests_passed", "tests_failed"}
    if not isinstance(verification, dict) or set(verification) != fields:
        raise ReceiptError("verification 必须包含 commands、evidence、tests_passed 和 tests_failed")
    if conversions is not None and isinstance(verification["evidence"], str) and verification["evidence"].strip():
        verification["evidence"] = [verification["evidence"]]
        conversions.append("verification.evidence: str → list[str]")
    validate_list(verification["commands"], "verification.commands")
    validate_list(verification["evidence"], "verification.evidence")
    for field in ("tests_passed", "tests_failed"):
        value = verification[field]
        if value is not None and (type(value) is not int or value < 0):
            raise ReceiptError(f"verification.{field} 必须是非负整数或 null")
    return Receipt(
        status=status,
        summary=summary,
        artifacts=tuple(data["artifacts"]),
        verification=verification,
        raw_kind=raw_kind,
        claim=summary,
        task_id=data["task_id"],
        run_id=data["run_id"],
        agent=data["agent"],
        model=data["model"],
        schema_version=data["schema_version"],
        questions=tuple(data["questions"]),
        risks=tuple(data["risks"]),
        next_actions=tuple(data["next_actions"]),
    )


def parse_receipt(text: str, *, task_id: str, run_id: str, agent: str, model: str) -> Receipt:
    """解析结构化回执或兼容旧版文本声明；此函数不执行任何副作用。"""
    return _parse_receipt(text, task_id=task_id, run_id=run_id, agent=agent, model=model)


def replay_structured_receipt(text: str, *, task_id: str, run_id: str, agent: str, model: str):
    """按指定运行重解析原始回执。转换仅用于复核，不更新任务或补充证据。"""
    conversions = []
    result = _parse_receipt(text, task_id=task_id, run_id=run_id, agent=agent, model=model,
                            conversions=conversions)
    return result, tuple(conversions)


def _parse_receipt(text, *, task_id, run_id, agent, model, conversions=None):
    if not isinstance(text, str):
        raise ReceiptError("回执必须是字符串")
    if len(text.encode("utf-8")) > MAX_RECEIPT_BYTES:
        raise ReceiptError(f"回执超过 {MAX_RECEIPT_BYTES} 字节上限")
    expected = {"task_id": task_id, "run_id": run_id, "agent": agent, "model": model}
    for field, value in expected.items():
        _validate_text(value, field, allow_empty=(field == "model"))

    stripped = text.strip()
    markers = list(_MARKER_LINE.finditer(stripped))
    if len(markers) > 1:
        raise ReceiptError("同一回执包含多个结构化标记")
    if markers:
        body = stripped[markers[0].end():].strip()
        fence = _EMBEDDED_FENCE.match(body)
        if fence:
            return _parse_json(fence.group(1), raw_kind="team_receipt_fenced_json", expected=expected,
                               conversions=conversions)
        return _parse_json(body, raw_kind="team_receipt_json", expected=expected, conversions=conversions)
    fence = _FENCE.fullmatch(stripped)
    if fence:
        return _parse_json(fence.group(1), raw_kind="fenced_json", expected=expected, conversions=conversions)
    if stripped.startswith("{"):
        return _parse_json(stripped, raw_kind="raw_json", expected=expected, conversions=conversions)

    if conversions is not None:
        raise ReceiptError("历史复核需要结构化回执")

    legacy = _LEGACY_MARKER.fullmatch(stripped)
    if legacy:
        status = "question" if legacy.group(1) == "TEAM_QUESTION" else "blocked"
        claim = legacy.group(2).strip()
        return Receipt(status, claim, (), None, "legacy_marker", claim=claim, **expected)
    natural = _NATURAL_PREFIX.fullmatch(stripped)
    if natural:
        prefix, claim = natural.groups()
        status = (
            "completed" if prefix in {"已完成", "完成"} else
            "question" if prefix in {"有问题", "遇到问题", "问题"} else
            "blocked" if prefix in {"已阻塞", "阻塞", "受阻"} else "failed"
        )
        claim = claim.strip()
        return Receipt(status, claim, (), None, "legacy_natural_prefix", claim=claim, **expected)
    if not stripped:
        raise ReceiptError("回执为空")
    return Receipt("completed", stripped, (), None, "legacy_text", claim=stripped, **expected)
