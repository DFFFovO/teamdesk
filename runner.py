"""以后台进程执行真实 agent，保留交付摘要和 token 回执。"""
import json
import os
import shutil
import subprocess
import threading
import time
import tempfile
import uuid
import re
import quota
import native_workers
from pathlib import Path

from store import AGENTS, add_note, db, resource, task, created_projects, project
ACTIVE = {}
ACTIVE_LOCK = threading.Lock()
DISPATCH_LOCK = threading.RLock()

WB = Path(os.environ.get("TEAMDESK_WORKBUDDY", r"C:\WorkBuddy")) / "resources/app.asar.unpacked/cli"
WB_PLUGIN = Path.home() / ".workbuddy/plugins/marketplaces/codebuddy-plugins-official/plugins/docx"


def codex_bin():
    if path := shutil.which("codex.exe"):
        return path
    installed = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "WindowsApps"
    try:
        return str(next(installed.glob("OpenAI.Codex_*/app/resources/codex.exe")))
    except (OSError, StopIteration):
        return None


def agents():
    candidates = [bool(codex_bin()), bool(shutil.which("node") and (WB / "bin/codebuddy").is_file()
                                         and (WB / "product.json").is_file()), bool(native_workers.agy()), bool(native_workers.harness())]
    return [{"name": name, "ready": ok, "detail": "本机原生后台入口" if ok else
             "该应用暂不支持后台派工 · 未找到执行程序"}
            for i, (name, ok) in enumerate(zip(AGENTS, candidates))]


def prompt(root, t, notes):
    recent = [f"{n['kind']}：{n['body'][:900]}" for n in notes[-8:]]
    return "\n".join([
        "你是执行者，队长是 Codex。用简体中文工作。只在给定项目完成本任务。",
        "不要切换桌面窗口、使用用户正在操作的页面、启动其他 agent 或联系外部人员。"
        "不要改动项目管理目录。输入文件按需读取，只写列出的交付文件。"
        "如要接管桌面或变更项目方向，请在最终回复首先写 TEAM_QUESTION 并写明问题，然后停止。",
        "完成时简要列出实际完成内容、相对路径和验证结果。如果失败，首先写 TEAM_BLOCKED 并给出原因。",
        f"项目目录：{root}", f"任务 #{t['id']}：{t['title']}", t["brief"],
        "可读输入："+t["inputs"], "需交付："+t["outputs"],
        ("仅授权执行这一条已审查命令："+t["command"]) if t["command"] else "",
        "近期交接记录：", *recent])


def invocation(root, t, message):
    model = ["--model", t["model"]] if t["model"] else []
    env = os.environ.copy()
    if t["agent"] == "Codex":
        tail = ["resume",*model,t["session"],"-"] if t.get("session") else [*model,"-"]
        if t.get("session"):
            message="继续当前任务。先核对磁盘上已有的进度，跳过已完成步骤，避免重复执行有副作用的操作。\n"+message
        return ([codex_bin(), "exec", "--json", "--skip-git-repo-check", "-C", str(root),
                 "-s", "read-only" if t["mode"] == "read" else "workspace-write", *tail],
                message.encode("utf-8"), env)
    env.update(ACC_PRODUCT_CONFIG_PATH=str(WB / "product.json"),
               CODEBUDDY_CONFIG_DIR=str(Path.home() / ".workbuddy"))
    allowed = ["Read", "Skill"]
    available = ["Read", "Skill"]
    if t["mode"] == "write":
        available.extend(["Write", "Edit"])
        for output in json.loads(t["outputs"]):
            allowed.extend([f"Write(./{output})", f"Edit(./{output})"])
        if t["command"]:
            allowed.append("Bash("+t["command"]+")")
            available.append("Bash")
    plugin = ["--plugin-dir", str(WB_PLUGIN)] if WB_PLUGIN.is_dir() else []
    args = [shutil.which("node"), str(WB / "bin/codebuddy"), "-p", "--agent", "craft",
            "--output-format", "json", "--tools", ",".join(available), *plugin, *model,
            # 仅当任务带有已在 TeamDesk 建单时登记并通过 SHA-256 复核的单条命令时，
            # 才开启非交互命令执行授权（-y / bypassPermissions）；不能扩大到未登记命令。
            # 注意：acceptEdits 只放行文件编辑、不放行 Bash，与 -y 同时出现时 Bash 仍被拒，
            # 因此带命令的任务必须用 bypassPermissions；白名单约束保持不变：
            # --tools 限制可用工具，--allowedTools 仅放行唯一 Bash 命令（精确匹配语法 Bash(cmd)）。
            *(["--permission-mode", "bypassPermissions", "-y"]
              if t["mode"]=="write" and t["command"]
              else (["--permission-mode","acceptEdits"] if t["mode"]=="write" else [])),
            "--allowedTools", *allowed, "--", message]
    return args, None, env


def response(agent, stdout):
    if agent == "WorkBuddy":
        data = json.loads(stdout)
        events = data if isinstance(data, list) else [data]
        last = next(e for e in reversed(events) if e.get("type") == "result")
        reply, usage = last.get("result", ""), last.get("usage") or {}
        if last.get("is_error") or last.get("subtype") not in ("success", None):
            raise ValueError(str(reply)[:1600] or "WorkBuddy 返回错误")
    else:
        reply, usage = "", {}
        for line in stdout.splitlines():
            if not line.startswith("{"):
                continue
            event = json.loads(line)
            item = event.get("item") or {}
            if item.get("type") == "agent_message":
                reply = item.get("text", "")
            if event.get("type") == "turn.completed":
                usage = event.get("usage") or {}
            if event.get("type") == "turn.failed":
                raise ValueError(str(event.get("error", "Codex 执行失败"))[:1600])
    if not isinstance(reply, str) or not reply.strip():
        raise ValueError("没有收到执行者的最终回执")
    return reply.strip(), {k: v for k, v in usage.items() if "token" in k and isinstance(v, int)}


def missing(root, files):
    return [f for f in files if not resource(root, f).is_file() or resource(root, f).stat().st_size == 0]


class Pause(Exception):
    def __init__(self, depleted):
        self.depleted=depleted


def codex_run(root,t,args,stdin,env):
    key=(root,t["id"])
    final=[]; failures=[]
    with tempfile.TemporaryFile() as err:
        with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=err,cwd=root,env=env,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as proc:
            info={"process":proc,"paused":None,"task":t}
            with ACTIVE_LOCK: ACTIVE[key]=info
            try:
                proc.stdin.write(stdin); proc.stdin.close()
                for raw in proc.stdout:
                    try: event=json.loads(raw)
                    except ValueError: continue
                    kind=event.get("type")
                    if kind=="thread.started" and event.get("thread_id"):
                        sid=str(uuid.UUID(event["thread_id"]))
                        with db(root,write=True) as con:
                            con.execute("UPDATE tasks SET session=? WHERE id=?",(sid,t["id"]))
                    if kind in ("error","turn.failed"):
                        failures.append(json.dumps(event,ensure_ascii=False))
                    if kind in ("turn.completed","turn.failed") or (event.get("item") or {}).get("type")=="agent_message":
                        final.append(raw)
                code=proc.wait()
            finally:
                with ACTIVE_LOCK: ACTIVE.pop(key,None)
        err.seek(0,2); err.seek(max(0,err.tell()-16000)); detail=err.read().decode("utf-8","replace")
    errors=" ".join(failures[-3:])+" "+(detail if code else "")
    if info["paused"] is not None: raise Pause(info["paused"])
    if re.search(r"usage[_ ]limit[_ ](?:reached|exceeded)|hit your usage limit|usageLimitExceeded|usageLimitReached|five.hour quota|5.hour usage limit",errors,re.I):
        raise Pause(True)
    if code: raise ValueError(errors.strip()[-900:] or f"Codex 退出码 {code}")
    return response("Codex",b"".join(final).decode("utf-8","replace"))


def run(root, ident):
    usage = {}
    retry_at=0
    try:
        with db(root) as con:
            t = task(con, ident)
            notes = con.execute("SELECT kind,body FROM notes WHERE task=? ORDER BY id", (ident,)).fetchall()
        message=prompt(root, t, notes)
        if t["agent"] in (native_workers.AG,native_workers.DSH):
            summary,usage=native_workers.run_native(root,t,message)
        elif t["agent"]=="Codex":
            args,stdin,env=invocation(root,t,message)
            summary,usage=codex_run(root,t,args,stdin,env)
        else:
            args,stdin,env=invocation(root,t,message)
            proc = subprocess.run(args,cwd=root,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                  creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            if proc.returncode:
                error = proc.stderr.decode("utf-8", "replace").strip().splitlines()
                raise ValueError(f"执行程序退出码 {proc.returncode}。" + (error[-1][:500] if error else "请检查应用登录与模型设置。"))
            summary, usage = response(t["agent"], proc.stdout.decode("utf-8-sig", "replace"))
        state = "待验收"
        if summary.startswith("TEAM_QUESTION"):
            state, summary = "待答复", summary[len("TEAM_QUESTION"):].strip()
        elif summary.startswith("TEAM_BLOCKED"):
            state, summary = "需处理", summary[len("TEAM_BLOCKED"):].strip()
        elif absent := missing(root, json.loads(t["outputs"])):
            state, summary = "需处理", "缺少交付文件："+"、".join(absent)+"\n"+summary
    except Pause as exc:
        q=quota.current(codex_bin(),refresh=True)
        state=quota.STATUS if exc.depleted or t["important"] else quota.DECIDE
        retry_at=max(int(time.time())+60,q.get("unblock") or q.get("reset") or 0)
        summary="额度用尽，等待刷新。" if exc.depleted else "五小时额度低于 25%，已为队长预留。"
        with db(root) as con:
            if not task(con,ident)["session"]:
                state="需处理"; summary+=" 未取得会话编号，请队长检查后重派。"
    except Exception as exc:
        state, summary = "需处理", str(exc)
    with db(root, write=True) as con:
        con.execute("UPDATE tasks SET state=?,summary=?,usage=?,retry_at=? WHERE id=? AND state='执行中'",
                    (state, summary[:6000], json.dumps(usage), retry_at,ident))
        add_note(con, ident, "执行回执", summary[:4000])
        if usage:
            add_note(con, ident, "本次用量", json.dumps(usage))


def dispatch(root, ident, auto=False):
    with DISPATCH_LOCK:
        return _dispatch(root,ident,auto)


def _dispatch(root, ident, auto):
    with db(root) as con: initial=task(con,ident)
    q=quota.current(codex_bin()) if quota.protected(initial) else None
    with db(root, write=True) as con:
        t = task(con, ident)
        if t["state"] not in ((quota.STATUS,) if auto else ("待派工", "需处理",quota.DECIDE,quota.STATUS)):
            raise ValueError("当前状态不能派工")
        if (t["agent"],t["model"])!=(initial["agent"],initial["model"]):
            raise ValueError("执行配置已变化，请重新派工")
        if not next(a["ready"] for a in agents() if a["name"] == t["agent"]):
            raise ValueError("该应用暂不支持后台派工")
        if con.execute("SELECT 1 FROM tasks WHERE state='执行中'").fetchone():
            raise ValueError("本项目已有任务执行中，请稍后派工")
        for dep in json.loads(t["deps"]):
            if task(con, dep)["state"] != "已完成":
                raise ValueError(f"依赖任务 #{dep} 尚未验收")
        if absent := missing(root, json.loads(t["inputs"])):
            raise ValueError("输入文件不存在或为空："+"、".join(absent))
        if t["command"]:
            import hashlib
            script = resource(root, t["command"].split(" ", 1)[1])
            if hashlib.sha256(script.read_bytes()).hexdigest() != t["script_hash"]:
                raise ValueError("已审查脚本内容发生变化，请为新版本另建任务")
        if q and (q["blocked"] or (not t["captain"] and quota.restricted(q))):
            depleted=q["blocked"]
            state=quota.STATUS if depleted or t["important"] else quota.DECIDE
            summary="额度暂不可用或低于保留线，尚未启动本次会话"
            con.execute("UPDATE tasks SET state=?,retry_at=?,summary=? WHERE id=?",
                        (state,max(int(time.time())+60,q.get("unblock") or q.get("reset") or 0),summary,ident))
            add_note(con,ident,"额度守卫",summary)
            return
        con.execute("UPDATE tasks SET state='执行中', attempts=attempts+1 WHERE id=?", (ident,))
        add_note(con, ident, "派工", "新会话 · "+t["agent"]+" · "+(t["model"] or "应用默认模型"))
    try:
        threading.Thread(target=run, args=(root, ident), daemon=True).start()
    except RuntimeError:
        with db(root, write=True) as con:
            con.execute("UPDATE tasks SET state='需处理', summary='执行线程启动失败' WHERE id=?", (ident,))
        raise


def quota_tick():
    q=quota.current(codex_bin())
    if q["remaining"] is None: return
    if quota.restricted(q):
        with ACTIVE_LOCK:
            for info in ACTIVE.values():
                t=info["task"]
                proc=info["process"]
                if not quota.protected(t) or (t["captain"] and not q["blocked"]) or proc.poll() is not None: continue
                # 仅终止本服务登记的执行进程树，保留其磁盘会话以便恢复。
                result=subprocess.run(["taskkill","/PID",str(proc.pid),"/T","/F"],capture_output=True,
                                      creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),timeout=10)
                if not result.returncode: info["paused"]=q["blocked"]
    for name in created_projects():
        root=project(name)
        with db(root) as con:
            rows=con.execute("SELECT id,captain FROM tasks WHERE state=? AND retry_at<=? ORDER BY important DESC,id",
                             (quota.STATUS,int(time.time()))).fetchall()
        for row in rows:
            if q["blocked"] or (not row["captain"] and quota.restricted(q)): continue
            try: dispatch(root,row["id"],auto=True)
            except (ValueError,OSError): continue


def monitor():
    while True:
        try: quota_tick()
        except Exception as exc:
            print("额度监测暂缓：",type(exc).__name__,flush=True)
        time.sleep(45)
