"""任务状态及操作规则，共供 CLI、看板和执行器使用。"""

PENDING = "待派工"
RUNNING = "执行中"
QUESTION = "待答复"
BLOCKED = "需处理"
PAUSED = "已暂停"
QUOTA = "等待额度刷新"
DECISION = "待队长决定"
REVIEW = "待验收"
REWORK = "待返工"
COMPLETE = "已完成"
FAILED = "执行失败"
CANCELLED = "已取消"

STATES = (PENDING, RUNNING, QUESTION, BLOCKED, PAUSED, QUOTA, DECISION,
          REVIEW, REWORK, COMPLETE, FAILED, CANCELLED)
DISPATCHABLE = (PENDING, BLOCKED, PAUSED, QUOTA, DECISION, REWORK, FAILED)
ASSIGNABLE = DISPATCHABLE
HOLDABLE = (PENDING, QUOTA, DECISION, REWORK, PAUSED)
REWORKABLE = (REVIEW, BLOCKED, FAILED, COMPLETE, REWORK)
CANCELLABLE = (*DISPATCHABLE, RUNNING, QUESTION, REVIEW, CANCELLED)

TRANSITIONS = {
    "dispatch": (DISPATCHABLE, RUNNING),
    "auto_dispatch": ((QUOTA,), RUNNING),
    "dispatch_quota": (DISPATCHABLE, QUOTA),
    "dispatch_decision": (DISPATCHABLE, DECISION),
    "route_blocked": (DISPATCHABLE, BLOCKED),
    "run_quota": ((RUNNING,), QUOTA),
    "run_decision": ((RUNNING,), DECISION),
    "run_question": ((RUNNING,), QUESTION),
    "run_blocked": ((RUNNING,), BLOCKED),
    "run_review": ((RUNNING,), REVIEW),
    "run_failed": ((RUNNING,), FAILED),
    "run_cancelled": ((RUNNING,), CANCELLED),
    "recover": ((RUNNING,), BLOCKED),
    "assign": (ASSIGNABLE, PENDING),
    "hold": (HOLDABLE, PAUSED),
    "answer": ((QUESTION,), PENDING),
    "review": ((REVIEW, COMPLETE), COMPLETE),
    "rework": (REWORKABLE, REWORK),
    "cancel": (CANCELLABLE, CANCELLED),
}

UPDATABLE = {
    "agent", "model", "summary", "usage", "attempts", "session", "retry_at",
    "current_run", "dispatch_reason", "resume_count", "retries",
    "auto_route", "billing_source", "route_decision", "max_tokens",
}


def transition(con, task, action, *, fields=None, note=None):
    """在当前写事务中同时记录状态更新和注记，拒绝过期状态。"""
    try:
        allowed, target = TRANSITIONS[action]
    except KeyError:
        raise ValueError("未知状态操作") from None
    state = task["state"]
    if state not in allowed:
        raise ValueError("任务状态已变化，请刷新")
    fields = {} if fields is None else fields
    if not fields.keys() <= UPDATABLE:
        raise ValueError("状态更新含未授权字段")
    assignments = {key: value for key, value in fields.items() if task.get(key) != value}
    if target != state:
        assignments["state"] = target
    if assignments:
        columns = ", ".join(f"{key}=?" for key in assignments)
        result = con.execute(f"UPDATE tasks SET {columns} WHERE id=? AND state=?",
                             (*assignments.values(), task["id"], state))
        if result.rowcount != 1:
            raise ValueError("任务状态已变化，请刷新")
        con.execute(
            "INSERT INTO audit_events(task,run,kind,before_state,after_state) VALUES(?,?,?,?,?)",
            (task["id"], fields.get("current_run", task.get("current_run", "")), action, state, target),
        )
        if note:
            con.execute("INSERT INTO notes(task,kind,body) VALUES(?,?,?)",
                        (task["id"], *note))
    return target
