"""native_workers 运行覆盖的单元测试。

仅通过注入 execute 捕获调用参数，不发起任何真实模型调用，也不读取凭据。
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import native_workers


class _Result:
    """execute 的最小返回值，模拟已完成的子进程结果。"""

    def __init__(self, stdout=b"ok", stderr=b"", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


class NativeWorkersOverlayTests(unittest.TestCase):
    def _run_dsh(self, model, message="ping", mode="write"):
        captured = {}

        def execute(args, cwd=None, env=None, stdin=None):
            captured["args"] = list(args)
            captured["cwd"] = cwd
            captured["env"] = dict(env or {})
            captured["stdin"] = stdin
            patches = [args[i + 1] for i, arg in enumerate(args) if arg == "--patch"]
            captured["patches"] = patches
            # 模型覆盖是最后一个 --patch，写入临时目录，须在 execute 内读取；
            # 第一个 --patch 是 dsh-auth.yml（YAML），按 JSON 解析会失败，故跳过。
            if len(patches) > 1:
                captured["overlay"] = json.loads(
                    Path(patches[-1]).read_text(encoding="utf-8")
                )
            return _Result()

        task = {"agent": native_workers.DSH, "mode": mode, "model": model}
        with mock.patch.object(
            native_workers, "harness", side_effect=lambda: ["dsh", "cli.js"]
        ):
            with tempfile.TemporaryDirectory() as root:
                summary, usage = native_workers.run_native(root, task, message, execute=execute)
        captured["summary"] = summary
        captured["usage"] = usage
        return captured

    def test_model_overlay_preserves_provider(self):
        captured = self._run_dsh("deepseek-chat")
        self.assertEqual(captured["args"].count("--patch"), 2)
        self.assertEqual(
            captured["overlay"],
            [{"id": "agent-default-model",
              "config": {"provider": "magpie", "model": "deepseek-chat"}}],
        )

    def test_runtime_args_and_params(self):
        captured = self._run_dsh("deepseek-chat", message="hello")
        args = captured["args"]
        self.assertEqual(args[:3], ["dsh", "cli.js", "--profile"])
        self.assertEqual(args[args.index("--profile") + 1], "headless")
        self.assertEqual(args[args.index("--permission-mode") + 1], "workspace-write")
        self.assertEqual(args[args.index("--approval-policy") + 1], "never")
        self.assertEqual(args[-1], "-")
        self.assertEqual(args.count("--patch"), 2)
        self.assertEqual(captured["patches"][0], str(native_workers.AUTH))
        self.assertEqual(captured["env"].get("ELECTRON_RUN_AS_NODE"), "1")
        self.assertEqual(captured["stdin"], b"hello")
        self.assertEqual(captured["summary"], "ok")

    def test_no_model_means_no_overlay(self):
        captured = self._run_dsh(None)
        self.assertEqual(captured["args"].count("--patch"), 1)
        self.assertEqual(captured["patches"], [str(native_workers.AUTH)])

    def test_read_mode_permission(self):
        captured = self._run_dsh("deepseek-chat", mode="read")
        args = captured["args"]
        self.assertEqual(args[args.index("--permission-mode") + 1], "read-only")


if __name__ == "__main__":
    unittest.main()
