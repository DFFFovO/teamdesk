"""可选的独占运行工作区与受控产物交接。"""
import json
from pathlib import Path
import shutil
import tempfile

from artifacts import snapshot
import store


def run_dir(root, run_id):
    path = store.database_path(root).parent / "runs" / run_id
    if path.resolve() != path:
        raise ValueError("运行目录包含重解析路径")
    return path


def controlled_files(root, task):
    """真实后端只接收逐项声明的普通文件，拒绝整目录、账户数据和运行记录。"""
    readers = json.loads(task["inputs"]) + json.loads(task["read_scope"])
    writers = json.loads(task["outputs"])
    names = {}
    for name in readers + writers:
        path = store.resource(root, name)
        parts = tuple(part.casefold() for part in path.relative_to(root).parts)
        if (any(part.startswith(".") for part in parts)
                or any(part in {"credentials", "secrets", "private", "sessions", "logs"} for part in parts)
                or path.suffix.casefold() in {".db", ".sqlite", ".sqlite3", ".log", ".jsonl", ".pem", ".pfx", ".key"}
                or path.is_dir() or (path.exists() and not path.is_file())):
            raise ValueError(f"外部工作区只能包含明确授权的普通文件：{name}")
        if name in readers and (not path.is_file() and name not in writers):
            raise ValueError(f"已声明的可读文件不存在：{name}")
        key = "/".join(parts)
        if key in names and names[key] != name:
            raise ValueError("外部工作区包含大小写冲突的路径")
        names[key] = name
    return tuple(sorted(names.values()))


def declared_files(root, task, *, controlled=False):
    if controlled:
        return controlled_files(root, task)
    chosen = set(json.loads(task["inputs"]) + json.loads(task["outputs"]))
    if (root / "AGENTS.md").is_file():
        chosen.add("AGENTS.md")
    for name in json.loads(task["read_scope"]):
        path = store.resource(root, name)
        if path.is_dir():
            for entry in path.rglob("*"):
                relative = entry.relative_to(root).as_posix()
                if any(part.startswith(".") for part in Path(relative).parts):
                    continue
                if store.resource(root, relative).is_file():
                    chosen.add(relative)
        else:
            chosen.add(name)
    return chosen


def stage(root, task, run_id, *, controlled=False):
    workspace = run_dir(root, run_id) / "workspace"
    workspace.mkdir(parents=True, exist_ok=False)
    for name in declared_files(root, task, controlled=controlled):
        source = store.resource(root, name)
        if source.is_file():
            target = store.resource(workspace, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    return workspace


def inventory(root):
    paths = []
    for entry in root.rglob("*"):
        relative = entry.relative_to(root).as_posix()
        if entry.is_symlink() or entry.resolve() != entry:
            raise ValueError(f"运行工作区包含链接 {relative}")
        if entry.is_file():
            paths.append(relative)
    return snapshot(root, paths)


def verify_scope(workspace, original, outputs):
    current = inventory(workspace)
    expected = set(outputs)
    return [name for name in original.keys() | current.keys()
            if name not in expected and original.get(name) != current.get(name)]


def handoff(root, workspace, before, expected):
    if snapshot(root, expected) != before:
        raise ValueError("共享工作区的交付路径在执行期间发生变化")
    if snapshot(workspace, expected) != expected:
        raise ValueError("隔离产物在交接前发生变化")
    undo = []
    try:
        for name in expected:
            source = store.resource(workspace, name)
            target = store.resource(root, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            exists = target.is_file()
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as holder:
                pending = Path(holder.name)
            backup = None
            try:
                shutil.copy2(source, pending)
                if exists:
                    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as previous:
                        backup = Path(previous.name)
                    shutil.copy2(target, backup)
                pending.replace(target)
                undo.append((target, backup))
            except BaseException:
                if backup:
                    backup.unlink(missing_ok=True)
                raise
            finally:
                pending.unlink(missing_ok=True)
    except BaseException:
        for target, backup in reversed(undo):
            if backup:
                backup.replace(target)
            else:
                target.unlink(missing_ok=True)
        raise
    else:
        for _, backup in undo:
            if backup:
                backup.unlink(missing_ok=True)
