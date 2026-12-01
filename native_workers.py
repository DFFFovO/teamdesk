"""Antigravity 和 DeepSeek Harness 的原生后台入口。"""
import json
import os
import shutil
import tempfile
from pathlib import Path

AG = "Antigravity"
DSH = "DeepSeek Harness"
LOCAL = Path.home() / "AppData/Local"
AUTH = Path(__file__).with_name("dsh-auth.yml")


def agy():
    installed = LOCAL / "agy/bin/agy.exe"
    return str(installed) if installed.is_file() else shutil.which("agy.exe")


def harness():
    root = LOCAL / "Programs/DeepSeek Harness"
    exe = root / "DeepSeek Harness.exe"
    archive = root / "resources/app.asar"
    if exe.is_file() and archive.is_file() and AUTH.is_file():
        return [str(exe), "--expose-internals", str(archive / "dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js")]
    return None


def run_native(root, task, message, *, execute=None):
    if execute is None:
        from lifecycle import run_process

        execute = run_process
    env = os.environ.copy()
    stdin = None
    with tempfile.TemporaryDirectory(prefix="teamdesk-adapter-") as temporary:
        if task["agent"] == AG:
            binary = agy()
            if not binary:
                raise ValueError("未找到 Antigravity CLI")
            mode = "plan" if task["mode"] == "read" else "accept-edits"
            args = [binary,"--mode",mode,"--sandbox","--output-format","json"]
            if task["model"]:
                args.extend(["--model",task["model"]])
            args.extend(["--print",message])
        else:
            args = harness()
            if not args:
                raise ValueError("未找到 DeepSeek Harness 桌面运行时")
            env["ELECTRON_RUN_AS_NODE"]="1"
            args.extend(["--profile","headless","--patch",str(AUTH)])
            if task["model"]:
                # YAML 接受 JSON 数组；覆盖必须同时保留 provider，否则基础 profile 的
                # provider 被覆盖后启动报 $.provider missing required value。
                overlay=Path(temporary)/"model.yml"
                overlay.write_text(json.dumps([{"id":"agent-default-model","config":{"provider":"magpie","model":task["model"]}}]),encoding="utf-8")
                args.extend(["--patch",str(overlay)])
            mode="read-only" if task["mode"]=="read" else "workspace-write"
            args.extend(["--permission-mode",mode,"--approval-policy","never","-"])
            stdin=message.encode("utf-8")
        # DSH 将推理过程写入 stderr，只在失败时提取应用诊断。
        result = execute(args, cwd=root, env=env, stdin=stdin)
        output = result.stdout.decode("utf-8-sig", "replace").strip()
        data = {}
        if task["agent"] == AG and output:
            try:
                data = json.loads(output)
            except ValueError:
                pass
        if not isinstance(data, dict):
            raise ValueError("Antigravity 回执格式无效")
        if result.returncode or (task["agent"] == AG and data.get("status") != "SUCCESS"):
            lines = result.stderr[-8000:].decode("utf-8", "replace").splitlines()
            errors = [line for line in lines if line.startswith(("dsh: ", "Error:", "ERROR"))
                      and "reasoning:" not in line]
            detail = data.get("error") or (errors[-1] if errors else "请检查原生应用的登录、模型与权限")
            raise ValueError(f"{task['agent']} 执行失败（{result.returncode}）：{str(detail)[:600]}")
        summary=data.get("response","") if task["agent"]==AG else output
        if not isinstance(summary,str) or not summary.strip():
            raise ValueError("原生应用未返回任务结果")
        usage={k:v for k,v in (data.get("usage") or {}).items() if "token" in k and isinstance(v,int)}
        return summary.strip(),usage
