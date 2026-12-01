# -*- coding: utf-8 -*-
"""TeamDesk RC1 发布校验与封包。

信任模型：
1. 发布根目录由独立控制记录绑定。归因、语法检查和封包使用同一个目录。
2. 缺少 GATE_INPUT 直接失败关闭：不复制源 CSS、不报告成功、不做无配置回退。
3. GATE_INPUT 只作定位器（version / task_id / project_root / release_root）；
   任何 baseline / after / takeover / scope / semantic 等自述字段一律拒绝。
4. 工程根与任务库绑定到 TEAMDESK_ROOT 下已登记的 store.project()；任务态取
   真实中文 task_state.COMPLETE（"已完成"），运行态取 board review 动作要求的
   "review"，治理贡献必须精确等于 "accepted:<run-id>"。
5. 可信控制方使用固定目录 ~/.teamdesk-release-control 中的 authorization.json
   绑定已登记数据库、发布根、任务、run、冻结时间和基线摘要。启动环境提供的
   摘要仅用于交叉核对。正式验收须从可信工具副本运行。同账户写入仍依赖
   操作者对控制目录、受信工具及 SQLite 的保护。
6. 归因匹配真实运行 before/after 声明路径；整树独立比较中非声明路径必须保持
   原始摘要。真实新建文件的 before 快照为空不因此被拒绝（独立整树基线非空）。
7. 保留 store.release_gate_from_run 的系统接管与语义复验；读取文件内容前逐级
   拦截根目录及组件的符号链接/重解析点与管理目录。

probe-shape.json 仅作本轮真实验收的接口形状参考；发布判定一律重新读取 SQLite。

用法：
    python tools/finalize_release.py --gate <门输入.json>
    或设置 TEAMDESK_RELEASE_GATE 指向门输入。
    设置 TEAMDESK_RELEASE_BASELINE 和 TEAMDESK_RELEASE_BASELINE_SHA256。
    正式门通过后，可通过 TEAMDESK_RELEASE_ARTIFACT_DIR 指定树外封包目录。

本脚本不访问网络，不执行 git，不修改任何文档或源码，也不实际发版。
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

# 发布根目录由脚本自身位置推导：tools/finalize_release.py -> release 根 -> 项目根
TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
RELEASE_DIR = os.path.dirname(TOOLS_DIR)
PROJECT_ROOT = os.path.dirname(RELEASE_DIR)

# 发布归因守卫来自项目根目录；缺失时保持故障关闭（不提供回滚通过）。
for _candidate in (RELEASE_DIR, PROJECT_ROOT):
    if _candidate and _candidate not in sys.path:
        sys.path.insert(0, _candidate)
try:
    import release_governance
except ImportError:
    release_governance = None

try:
    import task_state as _task_state
    _COMPLETED_TASK_STATE = getattr(_task_state, "COMPLETE", "已完成")
except ImportError:
    _COMPLETED_TASK_STATE = "已完成"

# 目标文件与报告文件（均在 release 目录内）
TARGET_CSS = os.path.join(RELEASE_DIR, "web", "style.css")
TARGET_JS = os.path.join(RELEASE_DIR, "web", "app.js")
CONTROL_ROOT = Path.home() / ".teamdesk-release-control"
REPORT_PATH = None

# 源样式文件路径：优先取命令行参数，其次环境变量。
_ARGV = sys.argv[1:]
GATE_INPUT = None
if "--gate" in _ARGV:
    _idx = _ARGV.index("--gate")
    GATE_INPUT = _ARGV[_idx + 1] if _idx + 1 < len(_ARGV) else None
    _ARGV = _ARGV[:_idx] + _ARGV[_idx + 2:]
SOURCE_CSS = _ARGV[0] if _ARGV else os.environ.get("TEAMDESK_SOURCE_CSS")
if not GATE_INPUT:
    GATE_INPUT = os.environ.get("TEAMDESK_RELEASE_GATE")

# 发布包中禁止出现的文件名或目录名
FORBIDDEN_NAMES = {"__pycache__", "server.log", ".teamdesk"}

# A2e/P8.1 门输入：只接受定位字段；出现其它字段一律视为不可信外部声明。
_GATE_VERSION = "a2e"
_ALLOWED_GATE_KEYS = frozenset({"version", "task_id", "project_root", "release_root"})

# 独立整树基线信任锚：必须由受信启动环境提供，绝不从门配置读取。
_BASELINE_PATH_ENV = "TEAMDESK_RELEASE_BASELINE"
_BASELINE_SHA_ENV = "TEAMDESK_RELEASE_BASELINE_SHA256"

# board.py 的 review 动作要求 run.status == "review"；真实探针同轮验收亦为该值。
_ACCEPTED_RUN_STATUS = "review"

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def rel(path):
    """将路径转为仓库相对路径，用于报告输出。"""
    return os.path.relpath(os.path.abspath(path), PROJECT_ROOT).replace(os.sep, "/")


def compute_sha256(file_path):
    """计算指定文件的 SHA-256 哈希值（十六进制字符串）。"""
    sha256 = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


def _absolute_components(path):
    """把绝对路径拆成锚点组件与逐级组件（不解析符号链接）。"""
    abs_path = os.path.abspath(path)
    drive, tail = os.path.splitdrive(abs_path)
    anchor = drive + os.sep if drive else os.sep
    parts = [part for part in tail.replace(os.sep, "/").split("/")
             if part and part != "."]
    return anchor, parts


def inspect_absolute_path(abs_path, inspector):
    """逐级校验绝对路径自身及其所有组件；不改动相对路径语法规则。

    旧代码用 inspect_path_chain(root, ".") 校验绝对根，但 "." 被
    validate_path_syntax 明确禁止，导致正常目录一律被拒。本函数直接对绝对路径
    的每一级组件调用可信探针，检查符号链接/重解析点，绝不放宽相对路径规则。
    """
    if not isinstance(abs_path, str) or not abs_path.strip():
        return ("路径为空或非字符串",)
    if not os.path.isabs(abs_path):
        return ("路径不是绝对路径",)
    if not callable(inspector):
        return ("路径探针不可调用",)
    anchor, parts = _absolute_components(abs_path)
    probe = anchor
    reasons = []
    chain = [probe]
    for part in parts:
        probe = os.path.join(probe, part)
        chain.append(probe)
    for current in chain:
        try:
            info = inspector(current)
        except Exception as exc:
            return ("路径探针异常: %s" % exc,)
        if not isinstance(info, Mapping):
            return ("路径探针返回无效结果",)
        if info.get("is_link") is True or info.get("is_reparse") is True:
            reasons.append("路径含符号链接/重解析点: %s" % current)
    return tuple(reasons)


def sync_css(report_lines):
    """历史回滚候选流程：复制源 CSS 并校验哈希；P8.1 主流程不再调用。"""
    if not SOURCE_CSS:
        report_lines.append("源 CSS：未提供，跳过复制与哈希比较")
        return False
    if not os.path.isfile(SOURCE_CSS):
        report_lines.append("源 CSS：指定路径不存在（%s），跳过复制与哈希比较" % rel(SOURCE_CSS))
        return False
    os.makedirs(os.path.dirname(TARGET_CSS), exist_ok=True)
    shutil.copyfile(SOURCE_CSS, TARGET_CSS)
    src_hash = compute_sha256(SOURCE_CSS)
    dst_hash = compute_sha256(TARGET_CSS)
    if src_hash != dst_hash:
        raise RuntimeError("CSS 复制后哈希不一致：源 %s，目标 %s" % (src_hash, dst_hash))
    report_lines.append("源 CSS SHA-256：%s" % src_hash)
    report_lines.append("目标 CSS SHA-256：%s" % dst_hash)
    return True


def check_python_files(root, snapshot):
    """按已归因的文件清单编译源码，不在候选树写入字节码。"""
    py_files = [Path(root) / name for name in snapshot if name.endswith(".py")]
    for py_file in py_files:
        compile(py_file.read_bytes(), str(py_file), "exec", dont_inherit=True)
    return len(py_files)


def check_js(root):
    """调用 Node.js 对 app.js 执行语法检查（node --check）。"""
    target = Path(root) / "web/app.js"
    if not target.is_file():
        raise RuntimeError("发布包中缺少 app.js")
    result = subprocess.run(
        ["node", "--check", str(target)],
        capture_output=True,
        text=True,
        cwd=root,
    )
    if result.returncode != 0:
        raise RuntimeError("node --check 失败：%s" % (result.stderr or result.stdout).strip())


def check_forbidden_files(root):
    """检查发布包内是否存在禁止打包的文件或目录。"""
    problems = []
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames:
            if name in FORBIDDEN_NAMES or name in release_governance.MANAGEMENT_SEGMENTS:
                problems.append(os.path.relpath(os.path.join(dirpath, name), root))
        for name in filenames:
            if name in FORBIDDEN_NAMES or name.endswith(".pyc"):
                problems.append(os.path.relpath(os.path.join(dirpath, name), root))
    if problems:
        raise RuntimeError("发布包包含禁止文件：%s" % ", ".join(sorted(problems)))


def write_report(lines, root):
    """报告默认输出到终端。可选报告文件必须位于发布树外。"""
    text = "\n".join(lines) + "\n"
    if REPORT_PATH is None:
        print(text, end="")
        return
    path = Path(REPORT_PATH).resolve()
    if path.is_relative_to(Path(root).resolve()):
        raise RuntimeError("发布报告必须位于发布树外")
    path.write_text(text, encoding="utf-8")


def compute_snapshot(root, scope):
    """旧接口：仅扫描声明范围（P8.1 发布门不再使用，保留兼容性）。"""
    if release_governance is None:
        raise RuntimeError("发布归因模块不可用")
    root_abs = os.path.abspath(root)
    result = {}
    for raw in scope:
        if not isinstance(raw, str):
            raise RuntimeError("受控范围含非字符串路径: %r" % (raw,))
        why = release_governance.validate_path_syntax(raw)
        if why:
            raise RuntimeError("受控范围路径不安全(%s): %s" % (raw, "; ".join(why)))
        key = raw.replace("\\", "/")
        full = os.path.abspath(os.path.join(root_abs, *key.split("/")))
        if os.path.commonpath([root_abs, full]) != root_abs:
            raise RuntimeError("受控范围越出声明工作区: %s" % key)
        if not os.path.isfile(full):
            continue
        result[key] = compute_sha256(full)
    return result


def load_gate_config(path=None):
    """校验 P8.1 门输入，只返回定位信息，不携带任何自述字段。"""
    if release_governance is None:
        raise RuntimeError("发布归因模块不可用，拒绝发布通过")
    path = path or GATE_INPUT
    if not path or not os.path.isfile(path):
        raise RuntimeError("未找到发布门配置（无配置不通过）")
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    base = os.path.basename(abs_path)
    why = release_governance.inspect_path_chain(
        parent, base, release_governance.default_inspector)
    if why:
        raise RuntimeError("发布门配置路径不安全: %s" % "; ".join(why))
    try:
        with open(abs_path, "r", encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError) as exc:
        raise RuntimeError("发布门配置无效: %s" % exc)
    if not isinstance(cfg, Mapping):
        raise RuntimeError("发布门配置必须为 JSON 对象")
    if cfg.get("version") != _GATE_VERSION:
        raise RuntimeError("旧式门输入不受信，必须从已验收运行库读取")
    unknown = sorted(set(cfg) - _ALLOWED_GATE_KEYS)
    if unknown:
        raise RuntimeError("门输入含不可信自述字段: %s" % ", ".join(unknown))
    task_id = cfg.get("task_id")
    if isinstance(task_id, bool) or not isinstance(task_id, (str, int)) \
            or not str(task_id).strip():
        raise RuntimeError("门输入 task_id 无效")
    project_root = cfg.get("project_root")
    if not isinstance(project_root, str) or not project_root.strip():
        raise RuntimeError("门输入 project_root 无效")
    project_abs = os.path.abspath(project_root)
    why = inspect_absolute_path(project_abs, release_governance.default_inspector)
    if why:
        raise RuntimeError("项目根目录不安全: %s" % "; ".join(why))
    if not os.path.isdir(project_abs):
        raise RuntimeError("项目根目录不存在")
    release_root = cfg.get("release_root") or RELEASE_DIR
    if not isinstance(release_root, str) or not release_root.strip():
        raise RuntimeError("门输入 release_root 无效")
    release_abs = os.path.abspath(release_root)
    why = inspect_absolute_path(release_abs, release_governance.default_inspector)
    if why:
        raise RuntimeError("发布根目录不安全: %s" % "; ".join(why))
    if not os.path.isdir(release_abs):
        raise RuntimeError("发布根目录不存在")
    return str(task_id).strip(), project_abs, release_abs


def resolve_authoritative_project(project_root):
    """把门输入定位的工程根绑定到 TEAMDESK_ROOT 下已登记的 project()。"""
    try:
        import store
    except Exception as exc:
        raise RuntimeError("无法加载权威运行库: %s" % exc)
    teamdesk_root = Path(store.ROOT).resolve()
    root = Path(os.path.abspath(project_root)).resolve()
    if root.parent != teamdesk_root:
        raise RuntimeError("工程根不是 TEAMDESK_ROOT 的直属项目目录")
    try:
        registered = Path(store.project(root.name)).resolve()
    except ValueError as exc:
        raise RuntimeError("工程根不是已登记项目: %s" % exc)
    if registered != root:
        raise RuntimeError("工程根与已登记项目不一致")
    if root.name not in set(store.created_projects()):
        raise RuntimeError("工程根未登记接入任务库")
    db_path = Path(store.database_path(str(registered)))
    if not db_path.is_file():
        raise RuntimeError("已登记项目的任务库缺失")
    return str(registered), db_path


def controller_record(*, project, database, release, task_id, run_id, started, inspector):
    """读取固定控制目录的授权。环境变量不能改变信任锚或任务库身份。"""
    path = CONTROL_ROOT / "authorization.json"
    try:
        if inspect_absolute_path(str(path), inspector):
            raise RuntimeError("发布控制记录路径不安全")
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError("缺少或无法读取独立发布控制记录") from exc
    binding = {"version": _GATE_VERSION, "project_root": str(Path(project).resolve()),
               "database": str(Path(database).resolve()), "release_root": str(Path(release).resolve()),
               "task_id": task_id, "run_id": run_id}
    if not isinstance(record, Mapping) or any(record.get(k) != v for k, v in binding.items()):
        raise RuntimeError("独立发布控制记录与项目、数据库、发布树或本轮运行不一致")
    try:
        frozen_at = datetime.fromisoformat(record["frozen_at"])
        started_at = datetime.fromisoformat(started)
        if started_at.tzinfo is None:
            started_at = started_at.replace(tzinfo=timezone.utc)
        if frozen_at.tzinfo is None or frozen_at >= started_at:
            raise ValueError("基线未先于运行冻结")
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("缺少可信时间或基线未先于本轮运行冻结") from exc
    if (Path(project).resolve().is_relative_to(CONTROL_ROOT.resolve())
            or Path(release).resolve().is_relative_to(CONTROL_ROOT.resolve())
            or CONTROL_ROOT.resolve().is_relative_to(Path(project).resolve())
            or CONTROL_ROOT.resolve().is_relative_to(Path(release).resolve())):
        raise RuntimeError("独立发布控制目录必须位于候选与任务目录之外")
    return record


def load_independent_baseline(inspector=None, *, authority=None):
    """由独立控制记录固定基线摘要。环境摘要仅供交叉核对。"""
    if release_governance is None:
        raise RuntimeError("发布归因模块不可用，拒绝发布通过")
    path_raw = os.environ.get(_BASELINE_PATH_ENV, "").strip()
    digest = os.environ.get(_BASELINE_SHA_ENV, "").strip()
    if not path_raw or not digest:
        raise RuntimeError("缺少独立整树基线信任锚（基线文件与 SHA-256 必须由受信启动环境提供）")
    if not _SHA256_RE.match(digest):
        raise RuntimeError("基线锚定 SHA-256 格式无效")
    if not isinstance(authority, Mapping):
        raise RuntimeError("缺少独立整树基线控制记录")
    trusted = authority.get("baseline_sha256")
    if not isinstance(trusted, str) or not _SHA256_RE.fullmatch(trusted) or digest.lower() != trusted.lower():
        raise RuntimeError("基线摘要不符：启动参数与独立发布控制记录不一致")
    if not os.path.isabs(path_raw):
        raise RuntimeError("基线文件必须为绝对路径")
    baseline_path = os.path.abspath(path_raw)
    probe = inspector or release_governance.default_inspector
    why = inspect_absolute_path(baseline_path, probe)
    if why:
        raise RuntimeError("基线文件路径不安全: %s" % "; ".join(why))
    if not os.path.isfile(baseline_path):
        raise RuntimeError("基线文件不存在")
    try:
        payload = Path(baseline_path).read_bytes()
    except OSError as exc:
        raise RuntimeError("无法读取独立整树基线") from exc
    actual = hashlib.sha256(payload).hexdigest()
    if actual.lower() != digest.lower():
        raise RuntimeError("基线摘要不符（锚定 %s，实际 %s）" % (digest, actual))
    try:
        data = json.loads(payload)
    except (OSError, ValueError) as exc:
        raise RuntimeError("基线文件无效: %s" % exc)
    if not isinstance(data, Mapping) or not data:
        raise RuntimeError("独立整树基线为空或格式错误")
    baseline = {}
    for raw, value in data.items():
        if not isinstance(raw, str):
            raise RuntimeError("基线路径非字符串: %r" % (raw,))
        why = release_governance.validate_path_syntax(raw)
        if why:
            raise RuntimeError("基线路径不安全(%s): %s" % (raw, "; ".join(why)))
        key = raw.replace("\\", "/")
        if key in baseline:
            raise RuntimeError("基线路径重复: %s" % key)
        sha = value.get("sha256") if isinstance(value, Mapping) else value
        if not (isinstance(sha, str) and _SHA256_RE.match(sha)):
            raise RuntimeError("基线摘要无效: %s" % key)
        baseline[key] = sha.lower()
    return baseline


def compute_tree_snapshot(root, *, path_inspector=None):
    """完整扫描约定发布树；读取内容前逐级拦截链接/重解析点与管理目录。"""
    if release_governance is None:
        raise RuntimeError("发布归因模块不可用")
    inspector = path_inspector or release_governance.default_inspector
    root_abs = os.path.abspath(root)
    why = inspect_absolute_path(root_abs, inspector)
    if why:
        raise RuntimeError("发布根目录不安全: %s" % "; ".join(why))
    result = {}
    for dirpath, dirnames, filenames in os.walk(root_abs, followlinks=False):
        kept_dirs = []
        for name in dirnames:
            if (name in FORBIDDEN_NAMES
                    or name in release_governance.MANAGEMENT_SEGMENTS):
                continue
            rel_dir = os.path.relpath(
                os.path.join(dirpath, name), root_abs).replace(os.sep, "/")
            why = release_governance.inspect_path_chain(root_abs, rel_dir, inspector)
            if why:
                raise RuntimeError("发布目录含链接/重解析点(%s): %s"
                                   % (rel_dir, "; ".join(why)))
            kept_dirs.append(name)
        dirnames[:] = kept_dirs
        for name in filenames:
            if name in FORBIDDEN_NAMES or name.endswith(".pyc"):
                continue
            full = os.path.join(dirpath, name)
            rel_path = os.path.relpath(full, root_abs).replace(os.sep, "/")
            why = release_governance.inspect_path_chain(root_abs, rel_path, inspector)
            if why:
                raise RuntimeError("发布文件含链接/重解析点(%s): %s"
                                   % (rel_path, "; ".join(why)))
            if not os.path.isfile(full):
                continue
            result[rel_path] = compute_sha256(full)
    return result


def _declared_scope(task_row):
    """受控范围只取自受信任务声明的 outputs，不采信门输入。"""
    raw = task_row.get("outputs")
    try:
        data = json.loads(raw or "[]")
    except (ValueError, TypeError):
        raise RuntimeError("任务声明的输出范围无效")
    if not isinstance(data, list) or not data:
        raise RuntimeError("任务声明的输出范围为空")
    scope = []
    for item in data:
        if not isinstance(item, str) or not item.strip():
            raise RuntimeError("任务声明含无效路径")
        why = release_governance.validate_path_syntax(item)
        if why:
            raise RuntimeError("任务声明路径不安全(%s): %s"
                               % (item, "; ".join(why)))
        key = item.replace("\\", "/")
        if key not in scope:
            scope.append(key)
    return scope


def run_release_gate(report_lines, *, path_inspector=None):
    """从本机已验收运行库读取权威记录执行发布门；绝不采信门输入自述。"""
    if release_governance is None:
        raise RuntimeError("发布归因模块不可用，拒绝发布通过")
    try:
        import store
    except Exception as exc:
        raise RuntimeError("无法加载权威运行库: %s" % exc)

    task_id, project_root, release_root = load_gate_config()
    inspector = path_inspector or release_governance.default_inspector
    project_root, _db_path = resolve_authoritative_project(project_root)

    try:
        with store.db(project_root) as con:
            task_row = store.task(con, task_id)
            if task_row.get("state") != _COMPLETED_TASK_STATE:
                raise RuntimeError("任务未完成验收(state=%r)" % task_row.get("state"))
            run_id = task_row.get("current_run")
            if not isinstance(run_id, str) or not run_id.strip():
                raise RuntimeError("任务缺少当前运行")
            run_row = store.run_record(con, run_id)
            if not run_row:
                raise RuntimeError("当前运行记录缺失")
            if str(run_row.get("task")) != str(task_id):
                raise RuntimeError("任务与运行归属不一致")
            if (run_row.get("status") != _ACCEPTED_RUN_STATUS
                    or not run_row.get("ended")):
                raise RuntimeError("当前运行未验收完成(status=%r)" % run_row.get("status"))

            gov = store.governance(con, task_id)
            if gov.get("legacy") is True:
                raise RuntimeError("任务未纳入治理，拒绝发布通过")
            if gov.get("contribution") != "accepted:" + run_id:
                raise RuntimeError("治理贡献未与本轮验收精确绑定(accepted:<run-id>)")

            authority = controller_record(project=project_root, database=_db_path, release=release_root,
                                          task_id=task_id, run_id=run_id, started=run_row.get("started"),
                                          inspector=inspector)
            baseline = load_independent_baseline(inspector, authority=authority)
            scope = _declared_scope(task_row)
            current = compute_tree_snapshot(release_root, path_inspector=inspector)
            # 用独立整树基线替换运行自述 before_json（其中新建文件 sha 为空），
            # 再复用 release_gate_from_run 的系统接管与语义复验。
            execution = dict(run_row)
            execution["before_json"] = json.dumps(
                {key: {"sha256": value} for key, value in baseline.items()},
                ensure_ascii=False)
            result = store.release_gate_from_run(
                con, task_row, execution, scope=scope, root=release_root,
                current=current, path_inspector=inspector,
                execution_kind=authority.get("execution_kind", "agent"))
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError("读取权威运行库失败: %s" % exc)

    if not result.ok:
        raise RuntimeError("发布归因验收失败: %s" % "; ".join(result.reasons))
    report_lines.append(
        "发布归因验收：通过（权威运行库 task=%s run=%s，独立整树基线 %d 项，"
        "当前发布树 %d 项，受控范围 %d 项）"
        % (task_id, run_id, len(baseline), len(current), len(scope)))
    return release_root, current


def pack_verified_tree(root, approved_snapshot, output_dir, *, offline_preview=False):
    """逐字节核验 ZIP 条目和清单。整树在封包期间变化时不交接输出。"""
    root = Path(root).resolve(strict=True)
    output = Path(output_dir).resolve(strict=True)
    if output.is_relative_to(root) or root == output:
        raise RuntimeError("封包输出必须位于发布树之外")
    check_forbidden_files(root)
    if compute_tree_snapshot(root) != approved_snapshot:
        raise RuntimeError("封包根目录与批准的发布树不一致")
    names = ("TeamDesk-RC1-candidate.zip", "SOURCE_MANIFEST.json", "SHA256SUMS.txt")
    if any((output / name).exists() for name in names):
        raise RuntimeError("封包输出已存在，请使用空的目标目录")
    with TemporaryDirectory(dir=output) as temporary:
        scratch = Path(temporary)
        with ZipFile(scratch / names[0], "w", compression=ZIP_DEFLATED) as archive:
            for name, digest in sorted(approved_snapshot.items()):
                data = (root / name).read_bytes()
                if hashlib.sha256(data).hexdigest() != digest:
                    raise RuntimeError("封包期间文件变化：" + name)
                archive.writestr(name, data)
        with ZipFile(scratch / names[0]) as archive:
            entries = archive.infolist()
            actual = {entry.filename: hashlib.sha256(archive.read(entry)).hexdigest() for entry in entries}
        if len(entries) != len(approved_snapshot) or actual != approved_snapshot:
            raise RuntimeError("ZIP 与批准的源码清单不一致")
        manifest = {"algorithm": "SHA-256", "files": approved_snapshot}
        if offline_preview:
            manifest["status"] = "NO-GO"
            manifest["scope"] = "离线候选，正式发布门未放行"
        (scratch / names[1]).write_text(json.dumps(manifest,
                                                     sort_keys=True, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf-8")
        (scratch / names[2]).write_text("".join(f"{compute_sha256(scratch / name)}  {name}\n"
                                               for name in names[:2]), encoding="utf-8")
        check_forbidden_files(root)
        if compute_tree_snapshot(root) != approved_snapshot:
            raise RuntimeError("封包后发布树发生变化")
        for name in names:
            (scratch / name).rename(output / name)


def main():
    """脚本主流程：缺少门输入直接失败关闭，不复制、不报告成功。"""
    start_time = datetime.now()
    report_lines = []
    exit_code = 0
    root = RELEASE_DIR

    try:
        report_lines.append("执行时间：%s" % start_time.strftime("%Y-%m-%d %H:%M:%S"))

        if not GATE_INPUT:
            raise RuntimeError("未提供发布门输入（GATE_INPUT），故障关闭：不复制源 CSS、不报告成功")

        # 权威门必须先于任何 CSS 复制，禁止“先复制再绕过审批”。
        root, approved_snapshot = run_release_gate(report_lines)
        report_lines.append("发布根目录：%s" % rel(root))
        report_lines.append("源 CSS：权威发布门已启用，跳过复制以免绕过审批")

        py_count = check_python_files(root, approved_snapshot)
        report_lines.append("Python 编译检查：通过（共 %d 个 .py 文件）" % py_count)

        check_js(root)
        report_lines.append("JavaScript 检查：通过（node --check web/app.js）")

        check_forbidden_files(root)
        report_lines.append("禁止文件检查：通过（未发现 __pycache__、server.log、.teamdesk、*.pyc）")

        if compute_tree_snapshot(root) != approved_snapshot:
            raise RuntimeError("发布树在检查期间发生变化")
        output_dir = os.environ.get("TEAMDESK_RELEASE_ARTIFACT_DIR")
        if output_dir:
            pack_verified_tree(root, approved_snapshot, output_dir)
            report_lines.append("ZIP、源码清单与摘要：核验通过")
        report_lines.append("总体结果：全部通过")
    except Exception as exc:
        report_lines.append("总体结果：失败")
        report_lines.append("失败原因：%s" % exc)
        exit_code = 1
    finally:
        end_time = datetime.now()
        report_lines.append("结束时间：%s" % end_time.strftime("%Y-%m-%d %H:%M:%S"))
        report_lines.append("耗时：%.2f 秒" % (end_time - start_time).total_seconds())
        try:
            write_report(report_lines, root)
        except (OSError, RuntimeError) as exc:
            print("报告写入失败：%s" % exc)
            exit_code = 1

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
