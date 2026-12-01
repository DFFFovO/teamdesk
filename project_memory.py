"""项目 Markdown 记忆及来源索引，更新由队长操作。"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile

from redaction import redact

NAMES = ("PROJECT", "DECISIONS", "CONTRACTS", "PROGRESS", "LESSONS")
MAX_SECTION = 6000
TRUST = ("fact", "claim", "pending")


def directory(root):
    folder = root / ".teamdesk" / "memory"
    if folder.resolve() != folder:
        raise ValueError("项目记忆目录无效")
    return folder


def memory_file(root, name):
    if name not in NAMES:
        raise ValueError("未知项目记忆文件")
    file = directory(root) / f"{name}.md"
    if file.resolve() != file:
        raise ValueError("项目记忆路径无效")
    return file


def metadata_path(root, name):
    target = memory_file(root, name).with_suffix(".json")
    if target.resolve() != target:
        raise ValueError("项目记忆索引路径无效")
    return target


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_memory(root, name):
    file = memory_file(root, name)
    if not file.is_file():
        return None
    with file.open(encoding="utf-8") as source:
        text = source.read(MAX_SECTION + 1)
    if len(text) > MAX_SECTION:
        raise ValueError(f"{name} 超出项目记忆预算，请由队长整理")
    sha = digest(text)
    meta = {"source": "项目文件", "trust": "pending", "sha256": sha,
            "updated_at": datetime.fromtimestamp(file.stat().st_mtime, timezone.utc).isoformat()}
    sidecar = metadata_path(root, name)
    if sidecar.is_file() and sidecar.stat().st_size <= 4096:
        try:
            raw = json.loads(sidecar.read_text(encoding="utf-8"))
            if (raw.get("sha256") == sha and raw.get("trust") in TRUST
                    and isinstance(raw.get("source"), str) and isinstance(raw.get("updated_at"), str)):
                meta["source"] = redact(raw["source"])[:300]
                meta["trust"] = raw["trust"]
                meta["updated_at"] = raw["updated_at"]
        except (ValueError, AttributeError):
            pass
    return {"name": name, "text": redact(text), "metadata": meta}


def write_atomic(target, text):
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         delete=False, dir=target.parent) as output:
            pending = Path(output.name)
            output.write(text)
        pending.replace(target)
    finally:
        if pending and pending.exists():
            pending.unlink()


def save(root, name, content, *, source, trust):
    if trust not in TRUST or not isinstance(source, str) or not 1 <= len(source) <= 300:
        raise ValueError("需要有效记忆来源与可信度")
    if not isinstance(content, str) or not content.strip() or len(content) > MAX_SECTION:
        raise ValueError("项目记忆内容为空或超过预算")
    content = redact(content.replace("\r\n", "\n"))
    file = memory_file(root, name)
    previous = read_memory(root, name)
    sha = digest(content)
    if previous and previous["metadata"]["sha256"] == sha and previous["metadata"]["trust"] == trust:
        return previous["metadata"]
    meta = {"source": redact(source), "trust": trust, "sha256": sha,
            "updated_at": datetime.now(timezone.utc).isoformat()}
    write_atomic(file, content)
    write_atomic(metadata_path(root, name), json.dumps(meta, ensure_ascii=False))
    return meta
