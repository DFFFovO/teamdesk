"""文件快照、运行交付变更与复验。"""
import hashlib
import json
import os
import stat

from store import resource


def snapshot(root, paths):
    return {name: file_snapshot(root, name) for name in paths}


def file_snapshot(root, name):
    invalid = dict(kind="invalid", bytes=0, sha256="")
    try:
        path = resource(root, name)
        entry = path.lstat()
    except FileNotFoundError:
        return dict(kind="missing", bytes=0, sha256="")
    except (ValueError, OSError):
        return invalid
    if not stat.S_ISREG(entry.st_mode) or entry.st_size == 0:
        return invalid
    try:
        hasher = hashlib.sha256()
        with path.open("rb") as source:
            opened = os.fstat(source.fileno())
            if identity(entry) != identity(opened):
                return invalid
            if path.suffix.lower() == ".json":
                if entry.st_size > 32 * 1024 * 1024:
                    return invalid
                payload = source.read(32 * 1024 * 1024 + 1)
                json.loads(payload, parse_constant=reject_constant)
                hasher.update(payload)
                byte_count = len(payload)
            else:
                byte_count = 0
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    hasher.update(block)
                    byte_count += len(block)
            if byte_count != opened.st_size or identity(opened) != identity(os.fstat(source.fileno())):
                return invalid
        if identity(opened) != identity(path.lstat()) or resource(root, name) != path:
            return invalid
    except (OSError, ValueError, UnicodeError, RecursionError):
        return invalid
    return dict(kind="file", bytes=byte_count, sha256=hasher.hexdigest())


def identity(entry):
    return entry.st_dev, entry.st_ino, entry.st_mode, entry.st_size, entry.st_mtime_ns


def reject_constant(value):
    raise ValueError(f"非法 JSON 常量 {value}")


def compare(before, after):
    """按路径记录新增、修改、删除、未变化及损坏。"""
    changes = {}
    for path in dict.fromkeys((*before, *after)):
        old, new = before.get(path, {}), after.get(path, {})
        if new.get("kind") == "invalid":
            change = "invalid"
        elif new.get("kind") != "file":
            change = "deleted" if old.get("kind") == "file" else "missing"
        elif old == new:
            change = "unchanged"
        else:
            change = "modified" if old.get("kind") == "file" else "created"
        changes[path] = change
    return changes


def verify_run(before, after, current, *, verified_unchanged=()):
    """只有系统实测允许的路径才能接受同哈希交付。"""
    authorized = set(verified_unchanged)
    errors = []
    for path, change in compare(before, after).items():
        if change in {"deleted", "missing", "invalid"}:
            errors.append(f"{path}：交付缺失、为空或无效")
        elif current.get(path) != after.get(path):
            errors.append(f"{path}：交付在执行结束后发生变化")
        elif change == "unchanged" and path not in authorized:
            errors.append(f"{path}：与派工前相同，缺少本轮验证")
    return errors
