"""Codex 队长在现有桌面对话中使用的命令行入口。"""
import argparse
import json
import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from store import AGENTS, HOME

BASE = "http://127.0.0.1:"+os.environ.get("TEAMDESK_PORT","47631")
client = build_opener(ProxyHandler({}))


def api(path, data=None):
    request = Request(BASE+path, data=json.dumps(data,ensure_ascii=False).encode() if data is not None else None,
                      headers={"Content-Type":"application/json","X-TeamDesk":"1"})
    with client.open(request,timeout=12) as reply:
        return json.load(reply)


def start():
    try:
        api("/api/board")
        return
    except URLError:
        pass
    py = Path(sys.executable)
    if os.name == "nt" and py.with_name("pythonw.exe").is_file():
        py = py.with_name("pythonw.exe")
    logpath = HOME / "server.log"
    with logpath.open("ab") as log:
        proc = subprocess.Popen([str(py),str(HOME/"server.py")],cwd=HOME,stdin=subprocess.DEVNULL,
                                stdout=log,stderr=log,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    for _ in range(50):
        try:
            api("/api/board")
            return
        except URLError:
            if proc.poll() is not None:
                break
            time.sleep(.15)
    raise ValueError("看板未启动，请查看 "+str(logpath))


def main():
    p = argparse.ArgumentParser(description="团队工作台 · 队长入口")
    sub = p.add_subparsers(dest="action",required=True)
    sub.add_parser("start",help="后台启动服务")
    sub.add_parser("open",help="用默认浏览器打开看板")
    b=sub.add_parser("board",help="读取简短项目摘要")
    b.add_argument("project",nargs="?",default="")
    for action in ("project","task","show","dispatch","note","answer","review","rework","assign","wait","hold"):
        cmd=sub.add_parser(action)
        cmd.add_argument("project")
        if action=="project":
            cmd.add_argument("--adopt",action="store_true",help="接入已有目录")
        elif action=="task":
            cmd.add_argument("--title",required=True)
            cmd.add_argument("--brief",required=True)
            cmd.add_argument("--agent",choices=AGENTS,required=True)
            cmd.add_argument("--model",default="")
            cmd.add_argument("--mode",choices=["read","write"],default="read")
            cmd.add_argument("--input",dest="inputs",action="append",default=[])
            cmd.add_argument("--output",dest="outputs",action="append",default=[])
            cmd.add_argument("--depends",dest="deps",action="append",type=int,default=[])
            cmd.add_argument("--command",default="",help="已审查的单条脚本命令")
            cmd.add_argument("--important",action="store_true",help="固定 Codex 模型，等待额度恢复")
            cmd.add_argument("--captain",action="store_true",help="指定为 Codex 队长任务，可使用预留额度")
        else:
            cmd.add_argument("id",type=int)
            if action=="assign":
                cmd.add_argument("--agent",choices=AGENTS,required=True)
                cmd.add_argument("--model",default="")
            if action in ("note","answer","review","rework","hold"):
                cmd.add_argument("text")
    args=vars(p.parse_args())
    if args["action"] in ("start","open"):
        start()
        if args["action"]=="open":
            webbrowser.open(BASE)
        print(BASE)
        return
    if args["action"] in ("board","show","wait"):
        state=api("/api/board?"+urlencode({"project":args["project"]}))
        if args["action"] in ("show","wait"):
            result=next((t for t in state["tasks"] if t["id"]==args["id"]),None)
            if not result:
                raise ValueError("任务不存在")
            if args["action"]=="wait":
                while result["state"]=="执行中":
                    time.sleep(2)
                    state=api("/api/board?"+urlencode({"project":args["project"]}))
                    result=next(t for t in state["tasks"] if t["id"]==args["id"])
                result={k:result[k] for k in ("id","state","summary","usage")}
        else:
            result={"projects":state["projects"],"project":state["project"],"quota":state.get("quota"),
                    "tasks":[{k:t[k] for k in ("id","title","state","agent")} for t in state["tasks"]]}
    else:
        result=api("/api/action",args)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    try:
        main()
    except HTTPError as exc:
        print(json.load(exc).get("error",str(exc)),file=sys.stderr)
        sys.exit(1)
    except (URLError,ValueError,OSError) as exc:
        print(f"操作未完成：{exc}",file=sys.stderr)
        sys.exit(1)
