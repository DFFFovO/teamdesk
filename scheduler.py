"""SQLite 调度前置检查，事务由调用者管理。"""
import json
import os
from pathlib import Path

from store import resource
from task_state import CANCELLED, COMPLETE, FAILED, REWORK


def integer_setting(name, default, upper=64):
    value = int(os.environ.get(name, default))
    if not 1 <= value <= upper:
        raise ValueError(f"{name} 的范围为 1 至 {upper}")
    return value


def limits():
    maximum = integer_setting("TEAMDESK_MAX_CONCURRENCY", 16)
    workspace = integer_setting("TEAMDESK_PROJECT_CONCURRENCY", 1)
    raw = json.loads(os.environ.get("TEAMDESK_AGENT_CONCURRENCY", "{}"))
    if not isinstance(raw, dict) or any(type(value) is not int or not 1 <= value <= 64
                                       for value in raw.values()):
        raise ValueError("TEAMDESK_AGENT_CONCURRENCY 必须是执行者名称到限制的映射")
    return maximum, workspace, raw


def scope(root, task):
    """空范围代表旧任务的整个工程范围。"""
    inputs = list(dict.fromkeys(json.loads(task["inputs"]) + json.loads(task["read_scope"])))
    outputs = list(dict.fromkeys(json.loads(task["outputs"]) + json.loads(task["write_scope"])))
    readers = [resource(root, name) for name in inputs]
    writers = [resource(root, name) for name in outputs]
    if task.get("isolated") and (root / "AGENTS.md").is_file():
        readers.append(resource(root, "AGENTS.md"))
    if task["mode"] == "write" and not writers:
        writers.append(root)
    if not readers and task["mode"] == "read":
        readers.append(root)
    return [(path, "read") for path in readers] + [(path, "write") for path in writers]


def intersects(first, second):
    return first.is_relative_to(second) or second.is_relative_to(first)


def check_public(root, task, locks):
    if task["public_approved"]:
        return
    public = json.loads(os.environ.get("TEAMDESK_PUBLIC_FILES", "[]"))
    if not isinstance(public, list):
        raise ValueError("TEAMDESK_PUBLIC_FILES 必须是项目相对路径清单")
    paths = [resource(root, name) for name in public]
    if any(mode == "write" and any(intersects(path, reserved) for reserved in paths)
           for path, mode in locks):
        raise ValueError("写入范围包含待审批的公共文件")


def conflict(root, locks, existing):
    for path, mode in locks:
        for held in existing:
            if (mode == "write" or held["mode"] == "write") and intersects(path, Path(held["path"])):
                return f"资源锁冲突 {path.relative_to(root)}，占用运行 {held['run']}"
    return ""


def claim(con, root, task, run_id):
    locks = scope(root, task)
    check_public(root, task, locks)
    existing = list(con.execute("SELECT run, path, mode FROM resource_locks"))
    if reason := conflict(root, locks, existing):
        raise ValueError(reason)
    con.executemany("INSERT OR IGNORE INTO resource_locks(run,path,mode) VALUES(?,?,?)",
                    [(run_id, str(path), mode) for path, mode in locks])


def release(con, run_id):
    con.execute("DELETE FROM resource_locks WHERE run=?", (run_id,))


def validate_dependencies(graph):
    """通过迭代式入度检查识别缺失引用和循环。"""
    incoming = {ident: set(deps) for ident, deps in graph.items()}
    dependents = {ident: [] for ident in incoming}
    for ident, deps in incoming.items():
        for dep in deps:
            if dep not in incoming:
                raise ValueError(f"依赖任务 #{dep} 不存在")
            dependents[dep].append(ident)
    ready = [ident for ident, deps in incoming.items() if not deps]
    remaining = len(incoming)
    while ready:
        finished = ready.pop()
        remaining -= 1
        for ident in dependents[finished]:
            incoming[ident].remove(finished)
            if not incoming[ident]:
                ready.append(ident)
    if remaining:
        raise ValueError("检测到循环依赖")


def dependency_blocker(task, all_states):
    for dep in json.loads(task["deps"]):
        state = all_states.get(dep)
        if state != COMPLETE:
            if state in {FAILED, CANCELLED, REWORK}:
                return f"上游任务 #{dep} {state}，需要处理后重新验收"
            return f"上游任务 #{dep} 尚未验收"
    return ""
