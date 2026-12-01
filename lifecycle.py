"""运行单个任务的进程树，并为输出、取消和清理设置边界。"""

import os
import signal
import subprocess
import time
from contextlib import ExitStack
from dataclasses import dataclass


_CHUNK_SIZE = 64 * 1024
_CAPTURE_LIMIT = 8 * 1024 * 1024
_POLL_INTERVAL = 0.02
_CLEANUP_TIMEOUT = 5
_DRAIN_TIMEOUT = 0.5


@dataclass(frozen=True)
class ProcessResult:
    returncode: int
    stdout: bytes
    stderr: bytes


class ProcessFailure(RuntimeError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


class _Output:
    def __init__(self, callback=None):
        self.capture = bytearray()
        self.line = bytearray()
        self.callback = callback
        self.eof = False

    def read(self, process, stream):
        if self.eof:
            return False
        data = process.read(stream)
        if data is None:
            return False
        if not data:
            self.eof = True
            return False

        remaining = _CAPTURE_LIMIT - len(self.capture)
        self.capture.extend(data[:remaining])
        if self.callback is not None:
            parts = data.split(b"\n")
            for part in parts[:-1]:
                self._append(part)
                self._append(b"\n")
                self.callback(bytes(self.line))
                self.line.clear()
            self._append(parts[-1])
        return True

    def _append(self, part):
        if len(self.line) + len(part) > _CAPTURE_LIMIT:
            raise ProcessFailure("output_limit")
        self.line.extend(part)

    def finish(self):
        if self.line and self.eof:
            self.callback(bytes(self.line))


class _PosixProcess:
    def __init__(self, argv, cwd, env, has_input, resources):
        self.process = subprocess.Popen(
            argv, cwd=cwd, env=env, start_new_session=True, bufsize=0,
            stdin=subprocess.PIPE if has_input else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.input = self.process.stdin
        self.outputs = (self.process.stdout, self.process.stderr)
        for stream in (*self.outputs, self.input):
            if stream is not None:
                resources.callback(stream.close)
        try:
            for stream in (*self.outputs, self.input):
                if stream is not None:
                    os.set_blocking(stream.fileno(), False)
        except BaseException:
            self.stop()
            raise

    def exited(self):
        # 保留主进程 PID，防止在向进程组发送信号前被复用。
        return os.waitid(
            os.P_PID, self.process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT,
        ) is not None

    def read(self, stream):
        try:
            return os.read(self.outputs[stream].fileno(), _CHUNK_SIZE)
        except BlockingIOError:
            return None

    def write(self, data):
        try:
            return os.write(self.input.fileno(), data)
        except BlockingIOError:
            return 0
        except BrokenPipeError:
            return None

    def close_stdin(self):
        if self.input is not None:
            self.input.close()
            self.input = None

    def stop(self):
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return self.process.wait(timeout=_CLEANUP_TIMEOUT)


if os.name == "nt":
    import _winapi
    import ctypes
    from ctypes import wintypes
    from uuid import uuid4

    _CREATE_SUSPENDED = 0x00000004
    _JOB_KILL_ON_CLOSE = 0x00002000
    _JOB_BASIC_ACCOUNTING = 1
    _JOB_EXTENDED_LIMITS = 9
    _PIPE_ACCESS_OUTBOUND = 2
    _PIPE_REJECT_REMOTE_CLIENTS = 8
    _ERROR_PIPE_NOT_CONNECTED = 233
    _PIPE_CLOSED = {_winapi.ERROR_BROKEN_PIPE, _winapi.ERROR_NO_DATA, _ERROR_PIPE_NOT_CONNECTED}

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("per_process_time", ctypes.c_longlong),
            ("per_job_time", ctypes.c_longlong),
            ("flags", wintypes.DWORD),
            ("minimum_working_set", ctypes.c_size_t),
            ("maximum_working_set", ctypes.c_size_t),
            ("active_process_limit", wintypes.DWORD),
            ("affinity", ctypes.c_size_t),
            ("priority", wintypes.DWORD),
            ("scheduling", wintypes.DWORD),
        ]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("basic", _BasicLimits),
            ("io_counters", ctypes.c_ulonglong * 6),
            ("memory_limits", ctypes.c_size_t * 4),
        ]

    class _JobAccounting(ctypes.Structure):
        _fields_ = [
            ("total_user_time", ctypes.c_longlong),
            ("total_kernel_time", ctypes.c_longlong),
            ("period_user_time", ctypes.c_longlong),
            ("period_kernel_time", ctypes.c_longlong),
            ("page_faults", wintypes.DWORD),
            ("total_processes", wintypes.DWORD),
            ("active_processes", wintypes.DWORD),
            ("terminated_processes", wintypes.DWORD),
        ]

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    def _bind(name, result, *arguments):
        function = getattr(_kernel, name)
        function.restype = result
        function.argtypes = arguments
        return function

    _create_job = _bind("CreateJobObjectW", wintypes.HANDLE, ctypes.c_void_p, wintypes.LPCWSTR)
    _set_job = _bind("SetInformationJobObject", wintypes.BOOL, wintypes.HANDLE,
                    ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    _query_job = _bind("QueryInformationJobObject", wintypes.BOOL, wintypes.HANDLE,
                      ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p)
    _assign_job = _bind("AssignProcessToJobObject", wintypes.BOOL, wintypes.HANDLE, wintypes.HANDLE)
    _terminate_job = _bind("TerminateJobObject", wintypes.BOOL, wintypes.HANDLE, wintypes.UINT)
    _resume_thread = _bind("ResumeThread", wintypes.DWORD, wintypes.HANDLE)

    def _check(result):
        if not result:
            raise ctypes.WinError(ctypes.get_last_error())
        return result

    class _WindowsProcess:
        def __init__(self, argv, cwd, env, has_input, resources):
            self.pending_write = None
            self.input_resources = ExitStack()
            resources.callback(self.close_stdin)
            self.job = _check(_create_job(None, None))
            resources.callback(_winapi.CloseHandle, self.job)
            limits = _ExtendedLimits()
            limits.basic.flags = _JOB_KILL_ON_CLOSE
            _check(_set_job(self.job, _JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)))

            with ExitStack() as child_handles:
                stdin = self._stdin_pipe(has_input, child_handles)
                stdout, stdout_writer = _winapi.CreatePipe(None, 0)
                resources.callback(_winapi.CloseHandle, stdout)
                child_handles.callback(_winapi.CloseHandle, stdout_writer)
                stderr, stderr_writer = _winapi.CreatePipe(None, 0)
                resources.callback(_winapi.CloseHandle, stderr)
                child_handles.callback(_winapi.CloseHandle, stderr_writer)
                self.outputs = (stdout, stderr)

                handles = [stdin, stdout_writer, stderr_writer]
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                startup = subprocess.STARTUPINFO(
                    dwFlags=_winapi.STARTF_USESTDHANDLES, hStdInput=stdin,
                    hStdOutput=stdout_writer, hStdError=stderr_writer,
                    lpAttributeList={"handle_list": handles},
                )
                command = subprocess.list2cmdline([os.fsdecode(arg) for arg in argv])
                self.process, thread, _, _ = _winapi.CreateProcess(
                    None, command, None, None, True, _CREATE_SUSPENDED | _winapi.CREATE_NO_WINDOW,
                    env, os.fsdecode(cwd) if cwd is not None else None, startup,
                )
                resources.callback(_winapi.CloseHandle, self.process)
                child_handles.callback(_winapi.CloseHandle, thread)
                try:
                    _check(_assign_job(self.job, self.process))
                    suspended = _resume_thread(thread)
                    if suspended == 0xFFFFFFFF:
                        raise ctypes.WinError(ctypes.get_last_error())
                    if suspended != 1:
                        raise OSError("主线程的暂停计数异常")
                except BaseException:
                    # 归属失败时进程仍处于暂停状态，直接终止它。
                    self._abort_start()
                    raise

        def _abort_start(self):
            try:
                if not self.exited():
                    _winapi.TerminateProcess(self.process, 1)
                status = _winapi.WaitForSingleObject(self.process, _CLEANUP_TIMEOUT * 1000)
                if status != _winapi.WAIT_OBJECT_0:
                    raise ProcessFailure("cleanup_error")
            except OSError as exc:
                if not self.exited():
                    raise ProcessFailure("cleanup_error") from exc

        def _stdin_pipe(self, has_input, child_handles):
            if not has_input:
                reader, writer = _winapi.CreatePipe(None, 0)
                child_handles.callback(_winapi.CloseHandle, reader)
                _winapi.CloseHandle(writer)
                return reader
            # 使用可取消的异步写入，子进程停读时仍能检查超时和取消。
            name = rf"\\.\pipe\teamdesk-stdin-{uuid4().hex}"
            self.input = _winapi.CreateNamedPipe(
                name, _PIPE_ACCESS_OUTBOUND | _winapi.FILE_FLAG_OVERLAPPED |
                _winapi.FILE_FLAG_FIRST_PIPE_INSTANCE, _PIPE_REJECT_REMOTE_CLIENTS,
                1, _CHUNK_SIZE, 0, 0, 0,
            )
            self.input_resources.callback(_winapi.CloseHandle, self.input)
            reader = _winapi.CreateFile(name, _winapi.GENERIC_READ, 0, 0, _winapi.OPEN_EXISTING, 0, 0)
            child_handles.callback(_winapi.CloseHandle, reader)
            return reader

        def exited(self):
            return _winapi.WaitForSingleObject(self.process, 0) == _winapi.WAIT_OBJECT_0

        def read(self, stream):
            handle = self.outputs[stream]
            try:
                available, _ = _winapi.PeekNamedPipe(handle)
                if available:
                    data, _ = _winapi.ReadFile(handle, min(available, _CHUNK_SIZE))
                    return data
            except OSError as exc:
                if exc.winerror in _PIPE_CLOSED:
                    return b""
                raise
            return None

        def write(self, data):
            try:
                if self.pending_write is None:
                    self.pending_write, _ = _winapi.WriteFile(self.input, bytes(data), overlapped=True)
                if _winapi.WaitForSingleObject(self.pending_write.event, 0) == _winapi.WAIT_TIMEOUT:
                    return 0
                operation = self.pending_write
                self.pending_write = None
                written, error = operation.GetOverlappedResult(False)
                if error in _PIPE_CLOSED:
                    return None
                if error:
                    raise ctypes.WinError(error)
                return written
            except OSError as exc:
                if exc.winerror in _PIPE_CLOSED:
                    return None
                raise

        def close_stdin(self):
            try:
                if self.pending_write is not None:
                    self.pending_write.cancel()
                    self.pending_write.GetOverlappedResult(True)
            finally:
                self.pending_write = None
                self.input_resources.close()

        def stop(self):
            _check(_terminate_job(self.job, 1))
            deadline = time.monotonic() + _CLEANUP_TIMEOUT
            accounting = _JobAccounting()
            while True:
                _check(_query_job(self.job, _JOB_BASIC_ACCOUNTING, ctypes.byref(accounting),
                                  ctypes.sizeof(accounting), None))
                if accounting.active_processes == 0 and self.exited():
                    return _winapi.GetExitCodeProcess(self.process)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ProcessFailure("cleanup_error")
                time.sleep(min(_POLL_INTERVAL, remaining))


def run_process(argv, *, cwd, env=None, stdin=None, timeout=1800, idle_timeout=None,
                cancel=None, on_stdout=None):
    """返回退出码及两路输出各自的前 8 MiB。

    stdin 接收字节，None 使子进程读到 EOF。静默计时由 stdout 或 stderr
    的新字节刷新。stdout 回调在调用线程收到包含换行符的完整字节行，
    以及 EOF 前没有换行符的末行。回调应及时返回。

    超时、取消、静默和启动错误的 reason 分别为 timeout、cancelled、
    idle_timeout 和 start_error。单行超过回调缓冲区时报 output_limit。
    """
    if cancel is not None and cancel.is_set():
        raise ProcessFailure("cancelled")
    if not argv or isinstance(argv, (str, bytes, os.PathLike)):
        raise ProcessFailure("start_error")
    data = memoryview(stdin if stdin is not None else b"").cast("B")
    started = time.monotonic()
    deadline = started + timeout if timeout is not None else float("inf")
    stdout = _Output(on_stdout)
    stderr = _Output()

    with ExitStack() as resources:
        process_type = _WindowsProcess if os.name == "nt" else _PosixProcess
        try:
            process = process_type(argv, cwd, env, bool(data), resources)
        except (OSError, TypeError, ValueError) as exc:
            raise ProcessFailure("start_error") from exc

        def read_outputs():
            stdout_read = stdout.read(process, 0)
            stderr_read = stderr.read(process, 1)
            return stdout_read or stderr_read

        try:
            offset = 0
            last_output = started
            while True:
                if cancel is not None and cancel.is_set():
                    raise ProcessFailure("cancelled")
                if time.monotonic() >= deadline:
                    raise ProcessFailure("timeout")
                if process.exited():
                    break
                written = 0
                if offset < len(data):
                    written = process.write(data[offset:offset + _CHUNK_SIZE])
                    offset = len(data) if written is None else offset + written
                    if offset == len(data):
                        process.close_stdin()
                if read_outputs():
                    last_output = time.monotonic()
                    continue
                now = time.monotonic()
                idle_deadline = last_output + idle_timeout if idle_timeout is not None else float("inf")
                if now >= idle_deadline:
                    raise ProcessFailure("idle_timeout")
                if not written:
                    delay = max(0, min(_POLL_INTERVAL, deadline - now, idle_deadline - now))
                    if cancel is None:
                        time.sleep(delay)
                    else:
                        cancel.wait(delay)
        finally:
            try:
                returncode = process.stop()
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ProcessFailure("cleanup_error") from exc

        # 先回收树，再限时读取退出前已写入管道的内容。
        process.close_stdin()
        drain_deadline = time.monotonic() + _DRAIN_TIMEOUT
        while not (stdout.eof and stderr.eof) and time.monotonic() < drain_deadline:
            if not read_outputs() and not (stdout.eof and stderr.eof):
                time.sleep(_POLL_INTERVAL)
        stdout.finish()
        return ProcessResult(returncode, bytes(stdout.capture), bytes(stderr.capture))
