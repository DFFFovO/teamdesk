"""从本机 Codex app-server 的只读 RPC 获取订阅配额。"""
import json
import subprocess
import threading
import time

LOCK = threading.Lock()
cached = {}
STATUS = "等待额度刷新"
DECIDE = "待队长决定"


def parse(result):
    limits = (result.get("rateLimitsByLimitId") or {}).get("codex") or result.get("rateLimits") or {}
    windows = [w for w in (limits.get("primary"),limits.get("secondary")) if isinstance(w,dict)]
    short = next((w for w in windows if w.get("windowDurationMins")==300), None)
    if not short or not isinstance(short.get("usedPercent"),(float,int)):
        raise ValueError("未返回五小时额度")
    exhausted = [w for w in windows if (w.get("usedPercent") or 0)>=100]
    return dict(remaining=max(0,100-short["usedPercent"]), reset=short.get("resetsAt"),
                blocked=bool(exhausted), unblock=max((w.get("resetsAt") or 0 for w in exhausted),default=0))


def read(codex):
    def msg(i, method, params):
        return json.dumps(dict(id=i,method=method,params=params))+"\n"
    # 保持 stdin 打开直至收到响应；关闭过早会终止 app-server 尚未处理的请求。
    proc=subprocess.Popen([codex,"app-server","--listen","stdio://"],stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding="utf-8",
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    timer=threading.Timer(18,proc.kill)
    timer.start()
    try:
        proc.stdin.write(msg(1,"initialize",{"clientInfo":{"name":"teamdesk","version":"1.0"}}))
        proc.stdin.flush()
        for line in proc.stdout:
            item=json.loads(line)
            if item.get("id")==1:
                if "error" in item: break
                proc.stdin.write('{"method":"initialized"}\n'+msg(2,"account/rateLimits/read",{}))
                proc.stdin.flush()
            if item.get("id")==2:
                return parse(item.get("result",{}))
        raise ValueError("Codex 额度查询未完成")
    finally:
        timer.cancel()
        proc.kill(); proc.wait()
        proc.stdin.close(); proc.stdout.close()


def current(codex, refresh=False):
    with LOCK:
        if not refresh and time.time()-cached.get("checked",0)<45:
            return dict(cached)
        try:
            value=read(codex)
        except (OSError,ValueError,TypeError):
            value={"remaining":None,"reset":None,"blocked":False,"error":"未能读取五小时额度"}
        cached.update(value,checked=int(time.time()))
        return dict(cached)


def protected(t):
    if t["agent"]!="Codex": return False
    # 未识别的路由保守地按 GPT 管理。
    model=t["model"].lower().split("/")[-1]
    return not model.startswith(("claude-","gemini-","deepseek-","qwen-","qwen3","glm-"))


def restricted(q):
    return q["remaining"] is None or q["blocked"] or q["remaining"]<25
