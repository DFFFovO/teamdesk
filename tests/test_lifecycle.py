import ctypes
import os
import subprocess
import sys
import threading
import time
import unittest
from ctypes import wintypes
from pathlib import Path
from unittest import mock

import lifecycle
from lifecycle import ProcessFailure, run_process


ROOT = Path(__file__).resolve().parents[1]
SLEEP = "import time; time.sleep(30)"
MIDDLE = f"""
import os
import subprocess
import sys
import time
leaf = subprocess.Popen([sys.executable, "-c", {SLEEP!r}])
print(os.getpid(), leaf.pid, flush=True)
time.sleep(30)
"""
TREE = f"""
import os
import subprocess
import sys
import time
middle = subprocess.Popen([sys.executable, "-c", {MIDDLE!r}], stdout=subprocess.PIPE)
descendants = middle.stdout.readline().decode().strip()
print(os.getpid(), descendants, flush=True)
if len(sys.argv) > 1:
    time.sleep(30)
"""


def python(code, *args):
    return [sys.executable, "-c", code, *args]


class LifecycleTests(unittest.TestCase):
    def test_result_preserves_bytes_lines_exit_code_and_environment(self):
        source = r"""
import os
import sys
import time
sys.stdout.buffer.write(b'\x00first\r\nsec')
sys.stdout.buffer.flush()
time.sleep(0.08)
data = sys.stdin.buffer.read()
assert data == bytes(range(256)) * 2048
sys.stdout.buffer.write(b'ond\nlast\xff')
sys.stderr.buffer.write(os.environ['LIFECYCLE_TEST'].encode('utf-8'))
sys.exit(17)
"""
        lines = []
        result = run_process(
            python(source), cwd=ROOT, env={**os.environ, "LIFECYCLE_TEST": "环境"},
            stdin=bytes(range(256)) * 2048, timeout=8, on_stdout=lines.append,
        )
        self.assertEqual(result.returncode, 17)
        self.assertEqual(result.stdout, b"\x00first\r\nsecond\nlast\xff")
        self.assertEqual(result.stderr, "环境".encode("utf-8"))
        self.assertEqual(lines, [b"\x00first\r\n", b"second\n", b"last\xff"])

    def test_start_error_and_prelaunch_cancel_have_distinct_reasons(self):
        command = [str(ROOT / "lifecycle-test-nonexistent.exe")]
        with self.assertRaises(ProcessFailure) as failed:
            run_process(command, cwd=ROOT)
        self.assertEqual(failed.exception.reason, "start_error")
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(ProcessFailure) as failed:
            run_process(command, cwd=ROOT, cancel=cancel)
        self.assertEqual(failed.exception.reason, "cancelled")

    def test_timeout_with_unread_stdin(self):
        started = time.monotonic()
        with self.assertRaises(ProcessFailure) as failed:
            run_process(python(SLEEP), cwd=ROOT, stdin=b"x" * 1024**2, timeout=0.35)
        self.assertEqual(failed.exception.reason, "timeout")
        self.assertLess(time.monotonic() - started, 5)

    def test_idle_timeout_and_disabled_default(self):
        with self.assertRaises(ProcessFailure) as failed:
            run_process(python(SLEEP), cwd=ROOT, timeout=5, idle_timeout=0.25)
        self.assertEqual(failed.exception.reason, "idle_timeout")
        result = run_process(
            python("import sys, time; assert not sys.stdin.buffer.read(); time.sleep(0.4)"),
            cwd=ROOT, timeout=5,
        )
        self.assertEqual(result.returncode, 0)

    def test_stderr_activity_resets_idle_deadline(self):
        source = """
import sys
import time
for _ in range(10):
    sys.stderr.buffer.write(b'.')
    sys.stderr.buffer.flush()
    time.sleep(0.1)
"""
        result = run_process(python(source), cwd=ROOT, timeout=5, idle_timeout=0.7)
        self.assertEqual(result.stderr, b"." * 10)

    def test_capture_is_bounded_without_stopping_stdout_callbacks(self):
        source = r"""
import sys
sys.stdout.buffer.write(b'a\n' * 100000)
sys.stderr.buffer.write(b'b' * 200000)
sys.stdout.buffer.write(b'done')
"""
        most_recent = None

        def record(line):
            nonlocal most_recent
            most_recent = line

        limit = 32 * 1024
        with mock.patch.object(lifecycle, "_CAPTURE_LIMIT", limit):
            result = run_process(python(source), cwd=ROOT, timeout=8, on_stdout=record)
        self.assertEqual(result.stdout, b"a\n" * (limit // 2))
        self.assertEqual(result.stderr, b"b" * limit)
        self.assertEqual(most_recent, b"done")

    def test_oversized_stdout_line_fails_explicitly(self):
        with mock.patch.object(lifecycle, "_CAPTURE_LIMIT", 1024):
            with self.assertRaises(ProcessFailure) as failed:
                run_process(
                    python("import sys; sys.stdout.buffer.write(b'x' * 4096)"),
                    cwd=ROOT, timeout=5, on_stdout=self.fail,
                )
        self.assertEqual(failed.exception.reason, "output_limit")

    def test_parent_exit_reclaims_descendants_holding_pipes(self):
        started = time.monotonic()
        result = run_process(python(TREE), cwd=ROOT, timeout=8)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(len(list(map(int, result.stdout.split()))), 3)
        self.assertLess(time.monotonic() - started, 5)

    def test_callback_exception_propagates(self):
        def reject_line(_):
            raise LookupError("回调测试")

        source = "import time; print('ready', flush=True); time.sleep(30)"
        with self.assertRaisesRegex(LookupError, "回调测试"):
            run_process(python(source), cwd=ROOT, timeout=5, on_stdout=reject_line)

    @unittest.skipUnless(os.name == "nt", "需要 Windows Job")
    def test_windows_cancel_reclaims_real_tree_without_killing_control(self):
        import _winapi

        control = subprocess.Popen(python(SLEEP), creationflags=_winapi.CREATE_NO_WINDOW)
        cancel = threading.Event()
        members = []
        process_terminate = 1

        def on_line(line):
            pids = list(map(int, line.split()))
            self.assertEqual(len(set(pids)), 3)
            self.assertNotIn(control.pid, pids)
            for pid in pids:
                handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE | process_terminate, False, pid)
                members.append(handle)
                self.assertEqual(_winapi.WaitForSingleObject(handle, 0), _winapi.WAIT_TIMEOUT)
            cancel.set()

        try:
            with self.assertRaises(ProcessFailure) as failed:
                run_process(python(TREE, "wait"), cwd=ROOT, timeout=8,
                            cancel=cancel, on_stdout=on_line)
            self.assertEqual(failed.exception.reason, "cancelled")
            self.assertEqual(len(members), 3)
            for handle in members:
                self.assertEqual(_winapi.WaitForSingleObject(handle, 1000), _winapi.WAIT_OBJECT_0)
            self.assertIsNone(control.poll())
        finally:
            for handle in members:
                try:
                    if _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT:
                        _winapi.TerminateProcess(handle, 1)
                finally:
                    _winapi.CloseHandle(handle)
            if control.poll() is None:
                control.kill()
            control.wait(timeout=5)

    @unittest.skipUnless(os.name == "nt", "需要 Windows Job")
    def test_windows_assignment_failure_kills_suspended_process_and_closes_handles(self):
        import _winapi

        create_process = _winapi.CreateProcess
        current_process = _winapi.GetCurrentProcess()
        handles = {}

        def record_start(*args):
            result = create_process(*args)
            handles["process"], handles["thread"] = result[:2]
            handles["observer"] = _winapi.DuplicateHandle(
                current_process, handles["process"], current_process, 0, False,
                _winapi.DUPLICATE_SAME_ACCESS,
            )
            return result

        try:
            with (
                mock.patch.object(_winapi, "CreateProcess", side_effect=record_start),
                mock.patch.object(lifecycle, "_assign_job", return_value=False) as assign,
                mock.patch.object(lifecycle, "_resume_thread") as resume,
                self.assertRaises(ProcessFailure) as failed,
            ):
                run_process(python(SLEEP), cwd=ROOT, stdin=b"input", timeout=5)
            self.assertEqual(failed.exception.reason, "start_error")
            resume.assert_not_called()
            self.assertEqual(_winapi.WaitForSingleObject(handles["observer"], 1000),
                             _winapi.WAIT_OBJECT_0)
            # Python 3.13 的 _winapi.WaitForSingleObject 对已关闭句柄会触发
            # 致命结构化异常 0xC0000008 直接终止进程。改用显式声明 argtypes/restype
            # 的 kernel32.WaitForSingleObject，安全断言 WAIT_FAILED 与最后一次错误。
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            wait_for_single_object = kernel32.WaitForSingleObject
            wait_for_single_object.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            wait_for_single_object.restype = wintypes.DWORD
            wait_failed = 0xFFFFFFFF
            error_invalid_handle = 6
            for handle in (handles["process"], handles["thread"], assign.call_args.args[0]):
                ctypes.set_last_error(0)
                try:
                    wait_result = wait_for_single_object(handle, 0)
                    last_error = ctypes.get_last_error()
                except OSError as exc:
                    # 64 位 Windows 会先把低值整数句柄转成指针再调用 Win32，
                    # 对已关闭句柄可能直接抛 NTSTATUS 0xC0000008。该值仍精确
                    # 表示无效句柄，不能与其它 OSError 混同。
                    self.assertEqual(exc.winerror, -1073741816)
                else:
                    self.assertEqual(wait_result, wait_failed)
                    self.assertEqual(last_error, error_invalid_handle)
        finally:
            if "observer" in handles:
                _winapi.CloseHandle(handles["observer"])

    @unittest.skipUnless(os.name == "nt", "需要 Windows 嵌套 Job")
    def test_windows_can_run_inside_an_existing_job(self):
        child = """
import _winapi
import sys
import lifecycle
before = lifecycle._kernel.IsProcessInJob
before.argtypes = [lifecycle.wintypes.HANDLE, lifecycle.wintypes.HANDLE,
                   lifecycle.ctypes.POINTER(lifecycle.wintypes.BOOL)]
current = _winapi.GetCurrentProcess()
in_job = lifecycle.wintypes.BOOL()
assert before(current, None, lifecycle.ctypes.byref(in_job)) and in_job.value
assert lifecycle.run_process([sys.executable, "-c", "pass"], cwd=".", timeout=5).returncode == 0
assert before(current, None, lifecycle.ctypes.byref(in_job)) and in_job.value
print("ok")
"""
        result = run_process(
            python(child), cwd=ROOT, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=8,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), b"ok")


if __name__ == "__main__":
    unittest.main()
