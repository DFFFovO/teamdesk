"""仅监听本机的团队看板。"""
import contextlib
import json
import mimetypes
import os
import socket
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit
import model_policy
import task_state as states
from redaction import redact

from board import change, snapshot
from runtime_config import PORT, validate
from store import DATA, HOME, ROOT, created_projects, db, end_run, project, resource, run_record, task, migrate

STATIC = HOME / "web"


# ---------------------------------------------------------------------------
# P8.1 单卡紧凑摘要。
# 只读「该项目该任务 + 本轮 run」，不调用 snapshot、不遍历全部任务、不读会话日志。
# 实际身份只认系统观测并核对本轮 run-id；缺证据一律 UNKNOWN。
# 所有自由文本走既有 redact 边界，长度统一设上限。
# ---------------------------------------------------------------------------
_SUMMARY_TEXT = 200
_SUMMARY_FILES = 12
_SUMMARY_EVIDENCE = 240
_SUMMARY_JSON_BYTES = 200000


def _summary_json(raw, limit=_SUMMARY_JSON_BYTES):
    if not isinstance(raw, str) or len(raw) > limit:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _summary_text(value, limit=_SUMMARY_TEXT):
    if not isinstance(value, str):
        return ""
    return redact(value.strip())[:limit]


def _native_verified(native, run_id):
    """原生观测须来源可信、绑定本轮、observed/verified 严格 True 且模型有效。"""
    if not isinstance(native, dict) or native.get("run_id") != run_id:
        return False
    if native.get("observed") is not True or native.get("verified") is not True:
        return False
    source = native.get("source")
    if not isinstance(source, str) or source.strip().lower() not in model_policy.CREDIBLE_SOURCES:
        return False
    model = native.get("model")
    return isinstance(model, str) and bool(model.strip()) and model.strip().upper() != "UNKNOWN"


def _process_started(evidence):
    """本轮真实工作进程是否确已启动；只认系统交付证据里的布尔 True。"""
    delivery = evidence.get("delivery")
    delivery = delivery if isinstance(delivery, dict) else {}
    process = delivery.get("process")
    process = process if isinstance(process, dict) else {}
    return process.get("started") is True


def _observed_identity(run, run_id, evidence):
    """实际执行者/模型只认本轮系统事实；证据不足一律 UNKNOWN（fail closed）。

    agent 取本轮 runs 记录（系统派工事实），但仅当本轮有真实进程启动或
    原生观测已核验时才可报告；model 取同轮 native_identity 的已核验原生
    观测，且必须 observed/verified 为布尔 True、来源可信、run_id 与本轮
    一致、模型非 UNKNOWN 占位符。二者皆无证据时不伪造身份。
    """
    unknown = {"agent": "UNKNOWN", "model": "UNKNOWN"}
    if not run or run.get("id") != run_id:
        return unknown
    native = evidence.get("native_identity")
    native_ok = _native_verified(native, run_id)
    if not (native_ok or _process_started(evidence)):
        return unknown
    agent = _summary_text(run.get("agent"), 40) or "UNKNOWN"
    model = _summary_text(native.get("model"), 80) if native_ok else "UNKNOWN"
    return {"agent": agent, "model": model}


def _changed_files(before, after):
    """系统快照相对 before 实际变化的文件；同哈希仅交付确认，不计入。"""
    files = []
    for path, info in (after.items() if isinstance(after, dict) else ()):
        if not isinstance(path, str) or not path:
            continue
        sha = info.get("sha256") if isinstance(info, dict) else info
        if not isinstance(sha, str):
            continue
        previous = before.get(path) if isinstance(before, dict) else None
        previous_sha = previous.get("sha256") if isinstance(previous, dict) else previous
        if previous_sha == sha:
            continue
        name = _summary_text(path.replace("\\", "/"), 120)
        if name and name not in files:
            files.append(name)
        if len(files) >= _SUMMARY_FILES:
            break
    return files


def _summary_tests(evidence):
    delivery = evidence.get("delivery")
    delivery = delivery if isinstance(delivery, dict) else {}
    engineering = delivery.get("engineering")
    engineering = engineering if isinstance(engineering, dict) else {}
    passed = engineering.get("passed")
    # 与 store.validate_engineering_passed 一致：逐项必须是布尔 True，truthy 不算。
    if (engineering.get("status") == "ok" and isinstance(passed, (list, tuple))
            and passed and all(item is True for item in passed)):
        return f"通过 {len(passed)}/{len(passed)}"
    if engineering.get("status") == "failed":
        return "未通过"
    return "UNKNOWN"


def _summary_leftovers(state, evidence):
    if state == states.COMPLETE:
        return "无遗留"
    for candidate, label in ((states.REVIEW, "待队长验收"), (states.REWORK, "待返工"),
                             (states.QUESTION, "待队长答复"), (states.BLOCKED, "需处理")):
        if state == candidate:
            return label
    delivery = evidence.get("delivery")
    delivery = delivery if isinstance(delivery, dict) else {}
    recovery = delivery.get("recovery")
    recovery = recovery if isinstance(recovery, dict) else {}
    if recovery.get("action") in ("manual", "blocked"):
        reason = _summary_text(recovery.get("reason"), 40)
        return "需人工处理：" + reason if reason else "需人工处理"
    return "见任务状态"


def build_task_summary(name, ident, row, run, root):
    """把单任务与（可能缺失的）本轮 run 折叠成紧凑摘要。"""
    run_id = row.get("current_run") or ""
    bound = run if (run and run.get("id") == run_id and run.get("task") == row["id"]) else None
    evidence = _summary_json(bound.get("evidence_json")) if bound else {}
    identity = _observed_identity(bound, run_id, evidence)
    before = _summary_json(bound.get("before_json")) if bound else {}
    after = _summary_json(bound.get("after_json")) if bound else {}
    return {
        "task_id": int(row["id"]),
        "project": name,
        "state": row.get("state", ""),
        "run_id": run_id,
        "agent": identity["agent"],
        "model": identity["model"],
        "files": _changed_files(before, after),
        "changes": _summary_text(row.get("summary")) or "无摘要记录",
        "tests": _summary_tests(evidence),
        "leftovers": _summary_leftovers(row.get("state", ""), evidence),
        "evidence": _summary_text(
            f"项目={name} 任务={ident} 运行={run_id} 路径={root}", _SUMMARY_EVIDENCE),
    }


def task_summary(name, ident):
    """按项目名 + 任务号读取单卡摘要；旧库/缺记录一律 fail closed 为 UNKNOWN。"""
    root = project(name)
    with db(root) as con:
        row = task(con, ident)
        run = None
        current = row.get("current_run") or ""
        if current:
            try:
                run = run_record(con, current)
            except sqlite3.OperationalError:
                run = None  # 旧库尚无 runs 表
    return build_task_summary(name, ident, row, run, root)


class LocalServer(ThreadingHTTPServer):
    def server_bind(self):
        if os.name == "nt":
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_bytes(self, status, content, kind, attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        if attachment:
            self.send_header("Content-Disposition","attachment; filename*=UTF-8''"+quote(attachment))
        self.end_headers()
        self.wfile.write(content)

    def json(self, status, value):
        self.send_bytes(status,json.dumps(value,ensure_ascii=False).encode(),"application/json; charset=utf-8")

    def allowed(self):
        return self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def do_GET(self):
        if not self.allowed():
            return self.json(403,{"error":"仅限本机访问"})
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        try:
            if url.path == "/api/board":
                self.json(200,snapshot(query.get("project",[""])[0]))
            elif url.path == "/api/task-summary":
                self.json(200,task_summary(query.get("project",[""])[0],
                                           int(query.get("id",["0"])[0])))
            elif url.path == "/api/file":
                root = project(query["project"][0])
                name = query["path"][0]
                with db(root) as con:
                    t = task(con,query["id"][0])
                if name not in json.loads(t["outputs"])+json.loads(t["inputs"]):
                    raise ValueError("此文件未登记在任务中")
                path = resource(root,name)
                if not path.is_file():
                    raise ValueError("文件尚未生成")
                # 流式下载，避免大型 PPT 或数据文件常驻内存。
                import shutil
                with path.open("rb") as file:
                    self.send_response(200)
                    self.send_header("Content-Type","application/octet-stream")
                    self.send_header("Content-Disposition","attachment; filename*=UTF-8''"+quote(path.name))
                    self.send_header("Content-Length",str(os.fstat(file.fileno()).st_size))
                    self.send_header("X-Content-Type-Options","nosniff")
                    self.end_headers()
                    shutil.copyfileobj(file,self.wfile)
            elif url.path in ("/","/app.js","/style.css"):
                path = STATIC / ("index.html" if url.path=="/" else url.path[1:])
                self.send_bytes(200,path.read_bytes(),(mimetypes.guess_type(path.name)[0] or "text/plain")+"; charset=utf-8")
            else:
                self.json(404,{"error":"找不到页面"})
        except (ValueError,KeyError,OSError,sqlite3.Error) as exc:
            self.json(400,{"error":str(exc)})

    def do_POST(self):
        if (not self.allowed() or self.path != "/api/action" or self.headers.get("X-TeamDesk") != "1"
                or self.headers.get("Origin","") not in ("","http://"+self.headers["Host"])):
            return self.json(403,{"error":"请求来源无效"})
        try:
            length = int(self.headers.get("Content-Length","0"))
            if length <= 0 or length > 65536:
                raise ValueError("请求长度无效")
            data=json.loads(self.rfile.read(length))
            if not isinstance(data,dict):
                raise ValueError("请求格式无效")
            self.json(200,change(data))
        except (KeyError, ValueError, OSError, TypeError, sqlite3.Error) as exc:
            self.json(400,{"error":str(exc)})


def serve():
    if os.name == "nt":
        from windows_job import own_children
        job = own_children()
    server = LocalServer(("127.0.0.1", PORT), Handler)
    ROOT.mkdir(parents=True, exist_ok=True)
    for name in created_projects():
        migrate(project(name))
        with db(project(name),write=True) as con:
            for row in con.execute("SELECT * FROM tasks WHERE state=?", (states.RUNNING,)).fetchall():
                end_run(con,row["current_run"],"interrupted",{},{})
                states.transition(con,dict(row),"recover",
                                  fields=dict(summary="服务中断，请检查现有产物后重新派工",
                                              dispatch_reason="retry", session="", resume_count=0),
                                  note=("服务恢复","上次执行中断，请检查现有产物"))
    import threading
    from runner import monitor
    threading.Thread(target=monitor,daemon=True).start()
    server.serve_forever()

if __name__ == "__main__":
    from instance_lock import exclusive

    validate()
    with contextlib.ExitStack() as guards:
        guards.enter_context(exclusive(ROOT))
        if DATA and DATA != ROOT:
            guards.enter_context(exclusive(DATA))
        serve()
