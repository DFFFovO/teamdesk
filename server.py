"""仅监听本机的团队看板。"""
import json
import mimetypes
import os
import socket
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

from board import change, snapshot
from store import HOME, ROOT, add_note, created_projects, db, project, resource, task, migrate

PORT = int(os.environ.get("TEAMDESK_PORT", "47631"))
STATIC = HOME / "web"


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


if __name__ == "__main__":
    if os.name == "nt":
        from windows_job import own_children
        job = own_children()
    server = LocalServer(("127.0.0.1", PORT), Handler)
    ROOT.mkdir(parents=True, exist_ok=True)
    for name in created_projects():
        migrate(project(name))
        with db(project(name),write=True) as con:
            for row in con.execute("SELECT id FROM tasks WHERE state='执行中'").fetchall():
                con.execute("UPDATE tasks SET state='需处理',summary='服务中断，请检查现有产物后重新派工' WHERE id=?", (row[0],))
                add_note(con,row[0],"服务恢复","上次执行中断，请检查现有产物")
    import threading
    from runner import monitor
    threading.Thread(target=monitor,daemon=True).start()
    server.serve_forever()
