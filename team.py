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

from store import AGENTS, DATA, HOME, ROOT
from runtime_config import PORT, validate
from task_state import RUNNING

BASE = f"http://127.0.0.1:{PORT}"
client = build_opener(ProxyHandler({}))


def api(path, data=None):
    request = Request(BASE+path, data=json.dumps(data,ensure_ascii=False).encode() if data is not None else None,
                      headers={"Content-Type":"application/json","X-TeamDesk":"1"})
    with client.open(request,timeout=12) as reply:
        return json.load(reply)


def wait_summary(project, ident, timeout=120, interval=2, *, api_call=api,
                 sleep=time.sleep, clock=time.monotonic):
    """有界轮询单卡摘要；等待过程不输出，仅返回最终/超时结果。"""
    deadline = clock() + timeout
    while True:
        result = api_call("/api/task-summary?"+urlencode({"project": project, "id": ident}))
        now = clock()
        if result.get("state") != RUNNING or now >= deadline:
            break
        # 截短最后一次 sleep 使其恰好停在 deadline，不额外跨过一个完整间隔。
        # 唯一剩余误差是在途单次请求自身的耗时（由 api 的 timeout 限定）。
        sleep(min(interval, deadline - now))
    result = dict(result)
    result["wait"] = "timeout" if result.get("state") == RUNNING else "done"
    return result


def start():
    try:
        api("/api/board")
        return
    except URLError:
        pass
    py = Path(sys.executable)
    if os.name == "nt" and py.with_name("pythonw.exe").is_file():
        py = py.with_name("pythonw.exe")
    logdir = DATA or HOME
    logdir.mkdir(parents=True, exist_ok=True)
    logpath = logdir / "server.log"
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
    sub.add_parser("doctor",help="检查程序位置、端口及执行入口")
    b=sub.add_parser("board",help="读取简短项目摘要")
    b.add_argument("project",nargs="?",default="")
    ws=sub.add_parser("wait-summary",help="有界等待单卡完成并输出一次紧凑摘要")
    ws.add_argument("project")
    ws.add_argument("id",type=int)
    ws.add_argument("--timeout",type=int,default=120,help="有界等待秒数")
    ws.add_argument("--interval",type=int,default=2,help="轮询间隔秒数")
    for action in ("project","task","show","dispatch","note","answer","review","rework","assign","wait","hold","cancel",
                   "pause-project","resume-project","schedule","approve","depend","budget","memory"):
        cmd=sub.add_parser(action)
        cmd.add_argument("project")
        if action=="project":
            cmd.add_argument("--adopt",action="store_true",help="接入已有目录")
        elif action=="task":
            cmd.add_argument("--title",required=True)
            cmd.add_argument("--brief",required=True)
            cmd.add_argument("--agent",choices=(*AGENTS,"auto"),required=True)
            cmd.add_argument("--model",default="")
            cmd.add_argument("--mode",choices=["read","write"],default="read")
            cmd.add_argument("--input",dest="inputs",action="append",default=[])
            cmd.add_argument("--output",dest="outputs",action="append",default=[])
            cmd.add_argument("--depends",dest="deps",action="append",type=int,default=[])
            cmd.add_argument("--read-scope",action="append",default=[])
            cmd.add_argument("--write-scope",action="append",default=[])
            cmd.add_argument("--priority",type=int,default=0)
            cmd.add_argument("--requires",dest="required_capabilities",action="append",default=[])
            cmd.add_argument("--max-tokens",type=int,default=0)
            cmd.add_argument("--isolated",action="store_true",help="在独占运行目录复制输入，复验后交接产物")
            cmd.add_argument("--check",action="append",type=json.loads,default=[],dest="checks",
                             metavar="JSON参数数组",help="队长预先授权的 Python 或 Node 验收参数")
            cmd.add_argument("--command",default="",help="已审查的单条脚本命令")
            cmd.add_argument("--important",action="store_true",help="固定 Codex 模型，等待额度恢复")
            cmd.add_argument("--captain",action="store_true",help="指定为 Codex 队长任务，可使用预留额度")
            cmd.add_argument("--timeout",type=int,default=600,help="进程超时秒数")
            cmd.add_argument("--idle-timeout",type=int,default=0,help="无输出超时秒数，0 表示关闭")
            cmd.add_argument("--retry-limit",type=int,default=1,help="一次交付的重试次数上限")
            cmd.add_argument("--expect-unchanged",action="append",default=[],
                             metavar="路径=SHA256",help="预授权无变化交付的可信 SHA-256")
            cmd.add_argument("--execution-role",choices=("development","test_execution"),default=None,
                             help="执行角色，默认 development")
            cmd.add_argument("--delegation-required",action=argparse.BooleanOptionalAction,default=None,
                             help="是否必须委派，默认 true")
            cmd.add_argument("--allowed-agent",dest="allowed_agents",action="append",default=None,
                             help="允许的 agent 独立白名单，可多次指定")
            cmd.add_argument("--allowed-model",dest="allowed_models",action="append",default=None,
                             help="允许的模型独立白名单，可多次指定")
            cmd.add_argument("--takeover-policy",default=None,metavar="JSON参数",
                             help="接管策略 JSON，例如 {\"require_explicit_approval\":true}")
            cmd.add_argument("--policy-mode",dest="policy_mode",default=None,
                             choices=("strict","balanced","performance_first"),
                             help="治理策略模式，默认 strict")
        elif action == "memory":
            cmd.add_argument("--section", choices=("PROJECT","DECISIONS","CONTRACTS","PROGRESS","LESSONS"))
            cmd.add_argument("--file",type=Path)
            cmd.add_argument("--source",default="队长")
            cmd.add_argument("--trust",choices=("fact","claim","pending"),default="pending")
        elif action == "schedule":
            cmd.add_argument("--enabled", action=argparse.BooleanOptionalAction, required=True)
        elif action not in ("pause-project", "resume-project"):
            cmd.add_argument("id",type=int)
            if action == "budget":
                cmd.add_argument("--max-tokens",type=int,required=True)
            if action == "depend":
                cmd.add_argument("--depends",dest="deps",action="append",type=int,default=[])
            if action=="assign":
                cmd.add_argument("--agent",choices=(*AGENTS,"auto"),required=True)
                cmd.add_argument("--model",default="")
            if action in ("note","answer","review","rework","hold"):
                cmd.add_argument("text")
            if action == "cancel":
                cmd.add_argument("text",nargs="?",default="")
    args=vars(p.parse_args())
    validate()
    if args["action"] == "doctor":
        from runner import agents

        print(json.dumps(dict(program=str(HOME), projects=str(ROOT),
                              data=str(DATA) if DATA else None, port=PORT, agents=agents()),
                         ensure_ascii=False, indent=2))
        return
    if args["action"] == "memory":
        source_file = args.pop("file")
        if source_file:
            if not args["section"]:
                raise ValueError("写入记忆需要指定 --section")
            if source_file.stat().st_size > 24000:
                raise ValueError("项目记忆文件超过预算")
            args["text"] = source_file.read_text(encoding="utf-8")
    if args["action"] == "task":
        expectations = args.pop("expect_unchanged")
        args["expected_hashes"] = dict(value.rsplit("=",1) for value in expectations)
        if args.get("takeover_policy") is not None:
            args["takeover_policy"] = json.loads(args["takeover_policy"])
        # 未显式给出的治理输入不下发，由 board 采用 strict 默认。
        for key in ("execution_role", "delegation_required", "allowed_agents",
                    "allowed_models", "takeover_policy", "policy_mode"):
            if args.get(key) is None:
                args.pop(key, None)
    if args["action"] in ("start","open"):
        start()
        if args["action"]=="open":
            webbrowser.open(BASE)
        print(BASE)
        return
    if args["action"] == "wait-summary":
        if not 1 <= args["timeout"] <= 3600 or not 1 <= args["interval"] <= 30:
            raise ValueError("等待参数无效")
        result = wait_summary(args["project"],args["id"],args["timeout"],args["interval"])
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return
    if args["action"] in ("board","show","wait"):
        state=api("/api/board?"+urlencode({"project":args["project"]}))
        if args["action"] in ("show","wait"):
            result=next((t for t in state["tasks"] if t["id"]==args["id"]),None)
            if not result:
                raise ValueError("任务不存在")
            if args["action"]=="wait":
                while result["state"]==RUNNING:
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
