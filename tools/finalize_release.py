# -*- coding: utf-8 -*-
"""TeamDesk 发布包收尾校验脚本（可移植版）。

功能概述：
1. 通过本文件位置（__file__）推导发布根目录：本脚本位于 release/tools/，
   其上两级即项目根目录，release 目录为其下的 release/。不依赖任何本机绝对路径，
   在任何机器上克隆仓库后均可直接运行。
2. 源样式 CSS 路径通过命令行第一个参数或环境变量 TEAMDESK_SOURCE_CSS 提供；
   未提供或文件不存在时，跳过复制与双文件哈希比较，并在报告中说明。
3. 对 release 目录内所有 .py 文件执行编译检查，并在检查后清理产生的 __pycache__ 缓存。
4. 调用 Node.js 对 release/web/app.js 执行 node --check 语法检查。
5. 检查发布包不得包含 __pycache__、server.log、.teamdesk、*.pyc。
6. 将各步骤结果写入 release/release-check.txt，报告中一律使用仓库相对路径；
   任一步失败同样写入失败原因并以非零状态退出。

用法：
    python tools/finalize_release.py [源CSS路径]
    或设置环境变量 TEAMDESK_SOURCE_CSS 后直接运行。

本脚本仅使用 Python 标准库，不访问网络，不执行 git，不修改任何文档或源码。
"""

import hashlib
import os
import py_compile
import shutil
import subprocess
import sys
from datetime import datetime

# 发布根目录由脚本自身位置推导：release/tools/finalize_release.py
TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
RELEASE_DIR = os.path.dirname(TOOLS_DIR)                      # release/
PROJECT_ROOT = os.path.dirname(RELEASE_DIR)                   # 仓库工作根目录

# 目标文件与报告文件（均在 release 目录内）
TARGET_CSS = os.path.join(RELEASE_DIR, "web", "style.css")
TARGET_JS = os.path.join(RELEASE_DIR, "web", "app.js")
REPORT_PATH = os.path.join(RELEASE_DIR, "release-check.txt")

# 源样式文件路径：优先取命令行参数，其次环境变量
SOURCE_CSS = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("TEAMDESK_SOURCE_CSS")

# 发布包中禁止出现的文件名或目录名
FORBIDDEN_NAMES = {"__pycache__", "server.log", ".teamdesk"}


def rel(path):
    """将路径转为仓库相对路径，用于报告输出。"""
    return os.path.relpath(os.path.abspath(path), PROJECT_ROOT).replace(os.sep, "/")


def compute_sha256(file_path):
    """计算指定文件的 SHA-256 哈希值（十六进制字符串）。"""
    sha256 = hashlib.sha256()
    with open(file_path, "rb") as f:
        # 分块读取，避免大文件占用过多内存
        for chunk in iter(lambda: f.read(65536), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


def sync_css(report_lines):
    """若提供了源 CSS 且文件存在，则复制并校验哈希；否则跳过。

    返回 True 表示执行了复制与哈希比较，False 表示跳过。
    """
    if not SOURCE_CSS:
        report_lines.append("源 CSS：未提供（可用参数或环境变量 TEAMDESK_SOURCE_CSS 指定），跳过复制与哈希比较")
        return False
    if not os.path.isfile(SOURCE_CSS):
        report_lines.append("源 CSS：指定路径不存在（%s），跳过复制与哈希比较" % rel(SOURCE_CSS))
        return False
    os.makedirs(os.path.dirname(TARGET_CSS), exist_ok=True)
    shutil.copyfile(SOURCE_CSS, TARGET_CSS)
    report_lines.append("CSS 复制：通过（%s -> %s）" % (rel(SOURCE_CSS), rel(TARGET_CSS)))

    src_hash = compute_sha256(SOURCE_CSS)
    dst_hash = compute_sha256(TARGET_CSS)
    report_lines.append("源 CSS SHA-256：%s" % src_hash)
    report_lines.append("目标 CSS SHA-256：%s" % dst_hash)
    if src_hash != dst_hash:
        raise RuntimeError("CSS 复制后哈希不一致：源 %s，目标 %s" % (src_hash, dst_hash))
    report_lines.append("CSS 哈希校验：通过")
    return True


def check_python_files():
    """对 release 目录内所有 .py 文件执行编译检查。

    返回检查的文件数量；编译失败时抛出异常。
    检查完成后清理编译过程中产生的 __pycache__ 目录。
    """
    py_files = []
    for dirpath, dirnames, filenames in os.walk(RELEASE_DIR):
        for name in filenames:
            if name.endswith(".py"):
                py_files.append(os.path.join(dirpath, name))
    for py_file in py_files:
        # doraise=True 使语法错误直接抛出异常
        py_compile.compile(py_file, doraise=True)
        # 立即清理该文件编译时产生的缓存目录，避免残留
        cache_dir = os.path.join(os.path.dirname(py_file), "__pycache__")
        if os.path.isdir(cache_dir):
            shutil.rmtree(cache_dir, ignore_errors=True)
    return len(py_files)


def check_js():
    """调用 Node.js 对 app.js 执行语法检查（node --check）。"""
    if not os.path.isfile(TARGET_JS):
        raise RuntimeError("发布包中缺少 app.js：%s" % rel(TARGET_JS))
    result = subprocess.run(
        ["node", "--check", TARGET_JS],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
    )
    if result.returncode != 0:
        raise RuntimeError("node --check 失败：%s" % (result.stderr or result.stdout).strip())


def check_forbidden_files():
    """检查发布包内是否存在禁止打包的文件或目录。"""
    problems = []
    for dirpath, dirnames, filenames in os.walk(RELEASE_DIR):
        for name in dirnames:
            if name in FORBIDDEN_NAMES:
                problems.append(os.path.relpath(os.path.join(dirpath, name), RELEASE_DIR))
        for name in filenames:
            if name in FORBIDDEN_NAMES or name.endswith(".pyc"):
                problems.append(os.path.relpath(os.path.join(dirpath, name), RELEASE_DIR))
    if problems:
        raise RuntimeError("发布包包含禁止文件：%s" % ", ".join(sorted(problems)))


def write_report(lines):
    """将结果行写入发布包校验报告文件。"""
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    """脚本主流程：依次执行各校验步骤并记录结果。"""
    start_time = datetime.now()
    report_lines = []
    exit_code = 0

    try:
        report_lines.append("执行时间：%s" % start_time.strftime("%Y-%m-%d %H:%M:%S"))
        report_lines.append("发布根目录：%s" % rel(RELEASE_DIR))

        # 步骤 1：复制源 CSS（可选）并校验哈希
        sync_css(report_lines)

        # 步骤 2：Python 编译检查
        py_count = check_python_files()
        report_lines.append("Python 编译检查：通过（共 %d 个 .py 文件）" % py_count)

        # 步骤 3：JavaScript 语法检查
        check_js()
        report_lines.append("JavaScript 检查：通过（node --check web/app.js）")

        # 步骤 4：禁止文件检查
        check_forbidden_files()
        report_lines.append("禁止文件检查：通过（未发现 __pycache__、server.log、.teamdesk、*.pyc）")

        report_lines.append("总体结果：全部通过")
    except Exception as exc:
        # 任一步失败：记录失败原因，并以非零状态退出
        report_lines.append("总体结果：失败")
        report_lines.append("失败原因：%s" % exc)
        exit_code = 1
    finally:
        end_time = datetime.now()
        report_lines.append("结束时间：%s" % end_time.strftime("%Y-%m-%d %H:%M:%S"))
        report_lines.append("耗时：%.2f 秒" % (end_time - start_time).total_seconds())
        write_report(report_lines)

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
