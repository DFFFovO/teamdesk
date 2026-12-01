import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request


SOURCE = Path(__file__).resolve().parents[1]
WRAPPER = """
import runpy
import sys
from pathlib import Path
from unittest.mock import patch
root = Path(sys.argv[1])
sys.path.insert(0,str(root))
import adapters, runner, quota
def fake(root, task, message):
    code = "import os,time; from pathlib import Path; Path('worker.pid').write_text(str(os.getpid())); time.sleep(45)"
    return [sys.executable, "-B", "-c", code], None, None
with patch.object(quota,"current",return_value={"remaining":None}), \\
     patch.object(runner,"agents",return_value=[{"name":"WorkBuddy","ready":True}]), \\
     patch.object(adapters,"invocation",side_effect=fake):
    runpy.run_path(str(root/"server.py"),run_name="__main__")
"""


class RecoveryTest(unittest.TestCase):
    def test_unexpected_server_exit_releases_tasks_and_resources_after_restart(self):
        with tempfile.TemporaryDirectory(prefix="TeamDesk 服务 恢复 ") as directory:
            folder = Path(directory).resolve()
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
            settings = dict(os.environ, TEAMDESK_PORT=str(port), TEAMDESK_HOME=str(SOURCE),
                            TEAMDESK_ROOT=str(folder / "项目"), TEAMDESK_DATA=str(folder / "运行"),
                            PYTHONUTF8="1")
            base = f"http://127.0.0.1:{port}"

            def request(path, data=None):
                content = None if data is None else json.dumps(data).encode("utf-8")
                req = urllib.request.Request(base + path, data=content,
                                             headers={"Content-Type": "application/json", "X-TeamDesk": "1"})
                with urllib.request.urlopen(req, timeout=2) as response:
                    return json.load(response)

            def start(log):
                process = subprocess.Popen([sys.executable, "-B", "-c", WRAPPER, str(SOURCE)],
                                           env=settings, stdout=log, stderr=log)
                until = time.monotonic() + 12
                while time.monotonic() < until and process.poll() is None:
                    try:
                        request("/api/board")
                        return process
                    except OSError:
                        time.sleep(.05)
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
                self.fail("隔离看板未启动")

            with (folder / "recovery.log").open("wb") as log:
                process = start(log)
                child = None
                try:
                    root = folder / "项目" / "恢复测试"
                    request("/api/action", dict(action="project", project=root.name))
                    task_id = request("/api/action", dict(action="task", project=root.name,
                                      title="真实进程 Mock Agent", brief="服务终止演练", agent="WorkBuddy",
                                      mode="write", outputs=["worker.pid"],
                                      execution_role="test_execution"))["id"]
                    request("/api/action", dict(action="dispatch", project=root.name, id=task_id))
                    pidfile = root / "worker.pid"
                    until = time.monotonic() + 6
                    while not pidfile.exists() and time.monotonic() < until:
                        time.sleep(.05)
                    child = int(pidfile.read_text())
                    state = request("/api/board")
                    self.assertEqual(state["tasks"][0]["state"], "执行中")
                    self.assertEqual(len(state["locks"]), 1)
                    process.kill()
                    process.wait(timeout=8)
                    if os.name == "nt":
                        import _winapi
                        try:
                            handle = _winapi.OpenProcess(0x100000, False, child)
                        except OSError as error:
                            self.assertEqual(error.winerror, 87)
                        else:
                            try:
                                self.assertEqual(_winapi.WaitForSingleObject(handle, 5000), _winapi.WAIT_OBJECT_0)
                            finally:
                                _winapi.CloseHandle(handle)
                    process = start(log)
                    state = request("/api/board")
                    self.assertEqual(state["tasks"][0]["state"], "需处理")
                    self.assertEqual(state["tasks"][0]["runs"][0]["status"], "interrupted")
                    self.assertEqual(state["locks"], [])
                    self.assertTrue(any(event["kind"] == "recover" for event in state["events"]))
                finally:
                    if process.poll() is None:
                        process.terminate()
                    process.wait(timeout=8)
