"""为单次运行选择项目背景，来源保留在执行记录中。"""
import hashlib
import json

import project_memory
from redaction import redact

BUDGET = 14500
NOTE_KINDS = {"队长答复", "要求返工", "服务恢复", "执行回执", "验收通过"}


def select_context(root, task, notes, upstream=(), *, budget=BUDGET):
    sections = ["PROJECT", "DECISIONS"]
    if task["mode"] == "write" or any(
        name.endswith((".py", ".js", ".ts")) for name in json.loads(task.get("inputs", "[]"))
    ):
        sections.append("CONTRACTS")
    if task.get("dispatch_reason") in {"retry", "rework", "reassigned", "continue", "quota_reset"}:
        sections.append("LESSONS")
    sections.append("PROGRESS")
    picked, evidence = [], []
    seen, remaining = set(), budget

    def include(kind, source, value):
        nonlocal remaining
        text = redact(value).strip()
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if not text or sha in seen or not remaining:
            return
        seen.add(sha)
        admitted = text[:remaining]
        picked.append({"kind": kind, "source": source, "text": admitted})
        evidence.append({"kind": kind, "source": source, "sha256": sha,
                         "characters": len(admitted), "truncated": len(admitted) < len(text)})
        remaining -= len(admitted)

    for name in sections:
        try:
            entry = project_memory.read_memory(root, name)
        except (OSError, ValueError, UnicodeError):
            evidence.append({"kind": "memory", "source": name, "status": "unreadable"})
            continue
        if entry:
            # 保留来源和证据属性，项目文件内容仍只作为任务背景。
            include("memory", f"{name}/{entry['metadata']['trust']}", entry["text"])
        if name == "CONTRACTS":
            for dependency in upstream:
                include("upstream", f"任务 #{dependency['id']}", dependency["summary"][:1000])
    if "CONTRACTS" not in sections:
        for dependency in upstream:
            include("upstream", f"任务 #{dependency['id']}", dependency["summary"][:1000])
    filtered = [record for record in notes if record["kind"] in NOTE_KINDS]
    for record in filtered[-8:]:
        include("handoff", record["kind"], record["body"][:900])
    return json.dumps(picked, ensure_ascii=False), evidence
