"""TeamDesk 运行时路径与端口发现（只读、无写入副作用）。

本模块只做“发现”和“校验”，不创建目录、不写文件、不联网。导入本模块不会
改变任何工程内文件，也不会新建或迁移 ``.teamdesk/board.db``。

与 store.py 的关系（配置分离由 store 集成，本模块不修改 store.py）：

通过 board_path() 为每个项目选择独立任务库。显式 DATA 下使用
DATA/projects/<项目名>/board.db，默认沿用工程内 .teamdesk/board.db。

环境变量（均为可选，路径支持中文与空格，全程使用 pathlib，不做 shell 拼接）：

- ``TEAMDESK_HOME``：程序入口目录。仅当该目录同时含 ``team.py`` 与
  ``server.py`` 时才被接受，否则回退到本模块所在目录。
- ``TEAMDESK_ROOT``：项目根，默认 ``HOME.parent``。
- ``TEAMDESK_DATA``：运行数据目录。默认空（None），表示沿用工程内
  ``.teamdesk/board.db``。
- ``TEAMDESK_PORT``：看板端口，默认 47631，合法范围 1..65535。

``validate()`` 对当前发现结果做最终校验：端口越界、路径非绝对等均抛
``ValueError``；合法时返回配置摘要字典。校验过程同样不写任何文件。
"""
import os
from pathlib import Path

DEFAULT_PORT = 47631
PORT_MIN = 1
PORT_MAX = 65535

# 传统工程内管理目录名：任务库位于 <工程>/.teamdesk/board.db。
# DATA 为 None 时保持该位置不变，因此不会改动既有工程数据。
LEGACY_DATA = Path(".teamdesk")

# 程序入口存在的必要文件，用于判定一个 TEAMDESK_HOME 是否可用。
ENTRY_FILES = ("team.py", "server.py")


def discover_home(env=None):
    """发现程序目录 HOME。

    优先使用环境变量 ``TEAMDESK_HOME``，但仅当该目录确实存在且同时含
    ``team.py`` 与 ``server.py`` 时才接受；否则回退到本模块所在目录
    （模块相对位置推导）。``env`` 可传入映射以便独立测试。
    """
    env = os.environ if env is None else env
    module_dir = Path(__file__).resolve().parent
    raw = str(env.get("TEAMDESK_HOME", "") or "").strip()
    if raw:
        candidate = Path(raw).expanduser().resolve()
        if (candidate.is_dir()
                and all((candidate / name).is_file() for name in ENTRY_FILES)):
            return candidate
    return module_dir


def discover_root(home, env=None):
    """发现项目根 ROOT：优先 ``TEAMDESK_ROOT``，默认 ``home.parent``。"""
    env = os.environ if env is None else env
    raw = str(env.get("TEAMDESK_ROOT", "") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return Path(home).expanduser().resolve().parent


def discover_data(env=None):
    """发现运行数据目录 DATA：优先 ``TEAMDESK_DATA``，默认 None。

    None 表示“沿用工程内 .teamdesk/board.db”，由 store 保持原有行为。
    """
    env = os.environ if env is None else env
    raw = str(env.get("TEAMDESK_DATA", "") or "").strip()
    if not raw:
        return None
    return Path(raw).expanduser().resolve()


def discover_port(env=None):
    """发现端口：优先 ``TEAMDESK_PORT``，默认 47631，解析失败返回 None。

    范围校验交给 ``validate()``，以便导入本模块时绝不抛异常。
    """
    env = os.environ if env is None else env
    raw = str(env.get("TEAMDESK_PORT", DEFAULT_PORT)).strip()
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


# 模块级常量（导入时计算一次，计算过程不写文件、不联网）。
HOME = discover_home()
ROOT = discover_root(HOME)
DATA = discover_data()
PORT = discover_port()


def board_path(project_root, data=None):
    """返回工程实际使用的任务库路径，供 store 集成时选用。

    ``data`` 为 None 时取模块常量 DATA；仍为 None 则使用
    ``<工程>/LEGACY_DATA/board.db``，即不改变既有工程内库位置。
    """
    resolved = DATA if data is None else data
    if resolved is not None:
        return Path(resolved) / "projects" / Path(project_root).name / "board.db"
    return Path(project_root) / LEGACY_DATA / "board.db"


def validate():
    """校验发现结果；非法配置抛 ValueError，合法返回配置摘要字典。

    校验项：端口必须是 1..65535 的整数；HOME/ROOT/DATA 必须是绝对路径。
    本函数只读，不创建目录、不写文件。
    """
    if PORT is None or not (PORT_MIN <= PORT <= PORT_MAX):
        raise ValueError(
            "TEAMDESK_PORT 必须在 %d..%d 之间，当前值：%r" % (PORT_MIN, PORT_MAX, PORT))
    for name, path in (("HOME", HOME), ("ROOT", ROOT), ("DATA", DATA)):
        if path is not None and (not isinstance(path, Path) or not path.is_absolute()):
            raise ValueError("%s 必须是绝对目录路径，当前值：%r" % (name, path))
    return {
        "HOME": str(HOME),
        "ROOT": str(ROOT),
        "DATA": str(DATA) if DATA is not None else None,
        "PORT": PORT,
    }
