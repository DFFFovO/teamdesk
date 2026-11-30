"""共享项目、任务与交接记录。"""
import contextlib
import os
import re
import sqlite3
from pathlib import Path

HOME = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("TEAMDESK_ROOT", str(HOME.parent))).resolve()
META = ".teamdesk"
AGENTS = ("Codex", "WorkBuddy", "Antigravity", "DeepSeek Harness")
STATES = ("待派工", "执行中", "待答复", "待验收", "已完成", "需处理")


def clean(value, limit=8000):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("文本格式或长度超出限制")
    return value.strip()


def component(value):
    value = clean(value, 100)
    if (not value or value.startswith(".") or value.endswith((".", " "))
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', value)
            or Path(value).is_reserved() or value.upper().split(".")[0] in {"CON", "PRN", "AUX", "NUL"}):
        raise ValueError("请使用有效的 Windows 文件或目录名")
    return value


def project(name):
    name = component(name)
    path = ROOT / name
    if path.resolve() == HOME or path.resolve() != path or path.resolve().parent != ROOT:
        raise ValueError("该目录不可用作项目")
    return path


def resource(root, value):
    value = clean(value, 400).replace("\\", "/")
    parts = value.split("/")
    for part in parts:
        # 任务仅通过普通项目文件交接，管理目录与重解析点不作为资源。
        if component(part) != part:
            raise ValueError("文件路径无效")
    path = root.joinpath(*parts)
    if path.resolve() != path or not path.resolve().is_relative_to(root):
        raise ValueError("文件必须位于当前项目中")
    return path


def paths(root, values):
    if not isinstance(values, list) or len(values) > 40:
        raise ValueError("文件清单格式错误")
    result = []
    for value in values:
        name = resource(root, value).relative_to(root).as_posix()
        if name.casefold() not in [item.casefold() for item in result]:
            result.append(name)
    return result


def created_projects():
    return sorted(p.name for p in ROOT.iterdir() if p.is_dir() and p.resolve() == p
                  and p != HOME and (p / META / "board.db").is_file())


SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks(
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, brief TEXT NOT NULL, agent TEXT NOT NULL,
 model TEXT NOT NULL, mode TEXT NOT NULL, inputs TEXT NOT NULL, outputs TEXT NOT NULL,
 deps TEXT NOT NULL, state TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '',
 command TEXT NOT NULL DEFAULT '', script_hash TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0,
 important INTEGER NOT NULL DEFAULT 0, captain INTEGER NOT NULL DEFAULT 0, session TEXT NOT NULL DEFAULT '',
 retry_at INTEGER NOT NULL DEFAULT 0,
 usage TEXT NOT NULL DEFAULT '{}', created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, task INTEGER NOT NULL,
 kind TEXT NOT NULL, body TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
"""


@contextlib.contextmanager
def db(root, *, initialize=False, write=False):
    folder = root / META
    file = folder / "board.db"
    if folder.resolve() != folder or file.resolve() != file:
        raise ValueError("项目管理目录无效")
    if not initialize and not file.is_file():
        raise ValueError("项目尚未接入")
    con = sqlite3.connect(file, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        if initialize:
            con.executescript(SCHEMA)
        con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield con
        con.commit()
    finally:
        con.close()


def new_project(name, adopt=False):
    root = project(name)
    existed = root.exists()
    if existed and not adopt:
        raise ValueError("目录已存在。如要使用已有项目，请勾选接入已有目录")
    if not existed and adopt:
        raise ValueError("要接入的目录不存在")
    if not existed:
        root.mkdir()
    folder = root / META
    if folder.exists():
        raise ValueError("该项目已接入，或其管理目录已被占用")
    folder.mkdir()
    with db(root, initialize=True):
        pass
    if not existed:
        (root / "AGENTS.md").write_text(
            f"# 项目协作\n\n工作根目录为本文件所在目录。共用项目中的文件，按任务指定路径交付。"
            f"遇到需求歧义时向队长提问。\n\n队长通过以下本地命令访问看板：\n\n"
            f'`python "{HOME / "team.py"}" board "{root.name}"`\n\n'
            f'使用 `python "{HOME / "team.py"}" --help` 查看派工与验收命令。'
            "所有说明、交接和代码注释使用简体中文。\n", encoding="utf-8")
    return root.name


def task(con, ident):
    row = con.execute("SELECT * FROM tasks WHERE id=?", (int(ident),)).fetchone()
    if not row:
        raise ValueError("任务不存在")
    return dict(row)


def add_note(con, ident, kind, body):
    con.execute("INSERT INTO notes(task,kind,body) VALUES(?,?,?)", (ident, kind, body))


def migrate(root):
    with db(root,write=True) as con:
        cols={r["name"] for r in con.execute("PRAGMA table_info(tasks)")}
        for name,definition in (("important","INTEGER NOT NULL DEFAULT 0"),("captain","INTEGER NOT NULL DEFAULT 0"),
                                ("session","TEXT NOT NULL DEFAULT ''"),("retry_at","INTEGER NOT NULL DEFAULT 0")):
            if name not in cols:
                con.execute(f"ALTER TABLE tasks ADD COLUMN {name} {definition}")
