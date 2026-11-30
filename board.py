"""同机看板和 CLI 共用的任务操作。"""
import hashlib
import json
import re
import quota

from runner import agents, dispatch, missing
from store import AGENTS, add_note, clean, created_projects, db, new_project, paths, project, resource, task


def snapshot(name=""):
    names = created_projects()
    name = name or (names[0] if names else "")
    result = dict(projects=names, project=name, agents=agents(), tasks=[],quota=dict(quota.cached))
    if not name:
        return result
    with db(project(name)) as con:
        notes = {}
        for row in con.execute("SELECT * FROM notes ORDER BY id"):
            notes.setdefault(row["task"], []).append(dict(row))
        for row in con.execute("SELECT * FROM tasks ORDER BY id DESC"):
            t = dict(row)
            for key in ("inputs", "outputs", "deps", "usage"):
                t[key] = json.loads(t[key])
            t["notes"] = notes.get(t["id"], [])
            result["tasks"].append(t)
    return result


def create_task(root, data):
    title, brief = clean(data.get("title", ""), 140), clean(data.get("brief", ""))
    agent, mode = data.get("agent"), data.get("mode", "read")
    model = clean(data.get("model", ""), 120)
    important = bool(data.get("important"))
    captain = bool(data.get("captain"))
    if important and (agent!="Codex" or not model):
        raise ValueError("重要任务请指定 Codex 及需要保持的模型名")
    if captain and agent!="Codex":
        raise ValueError("队长角色仅适用于 Codex")
    if not title or not brief or agent not in AGENTS or mode not in ("read", "write"):
        raise ValueError("请填写任务名、任务说明、执行者与权限")
    if model and not re.fullmatch(r"[\w][\w./:+-]*", model):
        raise ValueError("模型名含无效字符")
    ins, outs = paths(root, data.get("inputs", [])), paths(root, data.get("outputs", []))
    if outs and mode == "read":
        raise ValueError("声明交付文件时请选择项目写入权限")
    if agent == "WorkBuddy" and any(re.search(r"[(),*\[\]]", p) for p in outs):
        raise ValueError("WorkBuddy 输出路径不能含权限表达式符号")
    cmd = clean(data.get("command", ""), 200)
    digest = ""
    if cmd:
        if mode != "write" or agent != "WorkBuddy" or not re.fullmatch(r"(python [\w./-]+\.py|node [\w./-]+\.(cjs|mjs|js))", cmd):
            raise ValueError("审查命令限 WorkBuddy 写入任务，格式为 python 文件.py 或 node 文件.cjs")
        script = cmd.split(" ", 1)[1]
        if script not in ins:
            raise ValueError("请在输入中声明已审查的脚本")
        digest = hashlib.sha256(resource(root, script).read_bytes()).hexdigest()
    dependencies = data.get("deps", [])
    if not isinstance(dependencies, list) or len(dependencies) > 50:
        raise ValueError("依赖清单无效")
    deps = list(dict.fromkeys(int(n) for n in dependencies))
    with db(root, write=True) as con:
        for dep in deps:
            task(con, dep)
        ident = con.execute(
            "INSERT INTO tasks(title,brief,agent,model,mode,inputs,outputs,deps,state,command,script_hash) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (title,brief,agent,model,mode,json.dumps(ins,ensure_ascii=False),
            json.dumps(outs,ensure_ascii=False),json.dumps(deps),"待派工",cmd,digest)).lastrowid
        add_note(con, ident, "队长建单", brief)
        con.execute("UPDATE tasks SET important=?,captain=? WHERE id=?",(important,captain,ident))
    return ident


def change(data):
    action = data.get("action")
    if action == "project":
        return {"project": new_project(data["project"], data.get("adopt") is True)}
    root = project(data["project"])
    if action == "task":
        return {"id": create_task(root, data)}
    ident = int(data["id"])
    if action == "dispatch":
        dispatch(root, ident)
        return {"id": ident}
    if action == "assign":
        agent, model = data.get("agent"), clean(data.get("model", ""), 120)
        if agent not in AGENTS or (model and not re.fullmatch(r"[\w][\w./:+-]*", model)):
            raise ValueError("执行者或模型无效")
        with db(root, write=True) as con:
            t = task(con, ident)
            if t["state"] not in ("待派工","需处理",quota.STATUS,quota.DECIDE):
                raise ValueError("仅可调整待派工或需处理的任务")
            if (t["important"] and (agent!=t["agent"] or model!=t["model"])) or (t["captain"] and agent!="Codex"):
                raise ValueError("此任务已锁定队长身份或重要任务模型")
            if t["command"] and agent != "WorkBuddy":
                raise ValueError("此任务附有 WorkBuddy 专用的脚本授权")
            if agent == "WorkBuddy" and any(re.search(r"[(),*\[\]]",p) for p in json.loads(t["outputs"])):
                raise ValueError("交付路径不符合 WorkBuddy 权限表达式要求")
            con.execute("UPDATE tasks SET agent=?,model=?,state='待派工',retry_at=0,session=CASE WHEN agent=? AND model=? THEN session ELSE '' END WHERE id=?", (agent,model,agent,model,ident))
            add_note(con,ident,"调整派工",agent+" · "+(model or "应用默认模型"))
        return {"id":ident}
    text = clean(data.get("text", ""), 4000)
    if not text:
        raise ValueError("请填写说明")
    with db(root, write=True) as con:
        t = task(con, ident)
        if action == "note":
            add_note(con, ident, "留言", text)
            return {"id": ident}
        transitions = {"hold": ((quota.STATUS,quota.DECIDE,"待派工"),quota.DECIDE,"队长暂停"),
                       "answer": (("待答复",), "待派工", "队长答复"),
                       "review": (("待验收",), "已完成", "验收通过"),
                       "rework": (("待验收", "需处理", "已完成"), "待派工", "要求返工")}
        if action not in transitions:
            raise ValueError("未知操作")
        allowed, state, label = transitions[action]
        if t["state"] not in allowed:
            raise ValueError("任务状态已变化，请刷新")
        if action == "review" and (absent := missing(root,json.loads(t["outputs"]))):
            raise ValueError("无法验收，缺少交付文件："+"、".join(absent))
        add_note(con, ident, label, text)
        con.execute("UPDATE tasks SET state=? WHERE id=?", (state, ident))
    return {"id": ident}
