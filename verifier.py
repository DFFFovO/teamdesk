"""系统验收只消费可信卡片的工程命令。"""
import json
import os
import re
import shutil
import sys
import time

from artifacts import compare, snapshot, verify_run
from redaction import redact


def validate_checks(checks):
    if not isinstance(checks, list) or len(checks) > 12:
        raise ValueError("工程验收命令须为最多 12 条参数数组")
    for argv in checks:
        if (not isinstance(argv, list) or not 2 <= len(argv) <= 20
                or not isinstance(argv[0], str) or argv[0] not in {"python", "node"}
                or any(not isinstance(value, str) or not value or len(value) > 400
                       or re.search(r"[\x00-\x1f]", value) for value in argv)):
            raise ValueError("验收仅接受由队长配置的 Python 或 Node 参数数组")
    return checks


def verify_artifacts(root, task, before):
    after = snapshot(root, json.loads(task["outputs"]))
    accepted = [
        path for path, digest in json.loads(task["expected_hashes"]).items()
        if after.get(path) == before.get(path) and after.get(path, {}).get("sha256") == digest
    ]
    errors = verify_run(before, after, after, verified_unchanged=accepted)
    return after, {"changes": compare(before, after), "errors": errors, "verified_unchanged": accepted}


def verify_engineering(root, checks, execute):
    evidence = []
    for argv in validate_checks(checks):
        executable = sys.executable if argv[0] == "python" else shutil.which("node")
        detail = {"argv": argv, "exit_code": None, "elapsed_seconds": 0, "output": ""}
        evidence.append(detail)
        if not executable:
            detail["output"] = "执行程序不可用"
            break
        started = time.monotonic()
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        result = execute([executable, *argv[1:]], cwd=root, env=env)
        elapsed = time.monotonic() - started
        output = result.stdout[-3000:] + b"\n" + result.stderr[-3000:]
        detail.update(exit_code=result.returncode, elapsed_seconds=round(elapsed, 3),
                      output=redact(output.decode("utf-8", "replace").strip()))
        if result.returncode:
            break
    return evidence


def authoritative_review(root, task, execution):
    expected = json.loads(task["checks"])
    evidence = json.loads(execution["evidence_json"])
    observed = evidence.get("engineering", [])
    if len(observed) != len(expected) or any(
        actual["argv"] != argv or actual["exit_code"] != 0 for argv, actual in zip(expected, observed)
    ):
        return ["缺少本次通过的工程验收"]
    return verify_run(json.loads(execution["before_json"]), json.loads(execution["after_json"]),
                      snapshot(root, json.loads(task["outputs"])),
                      verified_unchanged=evidence.get("verified_unchanged", ()))
