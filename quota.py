"""从本机 Codex app-server 的只读 RPC 获取订阅配额。"""
import json
import os
import subprocess
import threading
import time
from task_state import DECISION as DECIDE, QUOTA as STATUS

LOCK = threading.Lock()
cached = {}


def parse(result):
    limits = (result.get("rateLimitsByLimitId") or {}).get("codex") or result.get("rateLimits") or {}
    windows = [w for w in (limits.get("primary"),limits.get("secondary")) if isinstance(w,dict)]
    short = next((w for w in windows if w.get("windowDurationMins")==300), None)
    if not short or not isinstance(short.get("usedPercent"),(float,int)):
        raise ValueError("未返回五小时额度")
    exhausted = [w for w in windows if (w.get("usedPercent") or 0)>=100]
    details = [
        {"minutes": window.get("windowDurationMins"),
         "remaining": max(0, 100 - window["usedPercent"]), "reset_time": window.get("resetsAt")}
        for window in windows if type(window.get("usedPercent")) in (float,int)
    ]
    return dict(remaining=max(0,100-short["usedPercent"]), reset=short.get("resetsAt"),
                blocked=bool(exhausted), unblock=max((w.get("resetsAt") or 0 for w in exhausted),default=0),
                quota_status="verified", quota_source="codex app-server", provider="openai", windows=details)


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
        account = {}
        for line in proc.stdout:
            item=json.loads(line)
            if item.get("id")==1:
                if "error" in item: break
                proc.stdin.write('{"method":"initialized"}\n'+msg(3,"account/read",{}))
                proc.stdin.flush()
            if item.get("id")==3:
                account = (item.get("result", {}).get("account") or {})
                proc.stdin.write(msg(2,"account/rateLimits/read",{}))
                proc.stdin.flush()
            if item.get("id")==2:
                return dict(parse(item.get("result",{})), account_type=account.get("type","unknown"),
                            plan=account.get("planType","unknown"))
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
            value={"remaining":None,"reset":None,"blocked":False,"quota_status":"unknown",
                   "quota_source":"codex app-server","provider":"openai","error":"未能读取五小时额度"}
        cached.clear()
        cached.update(value,checked=int(time.time()),reserve_threshold=reserve_threshold())
        return dict(cached)


def reserve_threshold():
    threshold = int(os.environ.get("TEAMDESK_RESERVE_PERCENT", 25))
    if not 0 <= threshold <= 100:
        raise ValueError("TEAMDESK_RESERVE_PERCENT 必须在 0 至 100 之间")
    return threshold


def protected(task):
    return task["agent"] == "Codex" and task.get("billing_source") != "free"


def restricted(value):
    return value.get("remaining") is None or value.get("blocked", False) or value["remaining"] < reserve_threshold()

def public_snapshot():
    value = dict(cached)
    if not value:
        return {"quota_status": "unknown", "reserve_threshold": reserve_threshold()}
    if value.get("quota_status") == "verified" and time.time() - value.get("checked", 0) > 120:
        value["quota_status"] = "stale"
    return value
