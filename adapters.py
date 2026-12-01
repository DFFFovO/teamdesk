"""本机 Agent 入口、可声明能力和原生结果处理。"""
import json
import math
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

import native_workers
from store import AGENTS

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
        try:
            data = json.loads(stdout)
            events = data if isinstance(data, list) else [data]
        except ValueError:
            events = []
            for line in stdout.splitlines():
                if line.lstrip().startswith("{"):
                    try:
                        events.append(json.loads(line))
                    except ValueError:
                        continue
        last = next((e for e in reversed(events) if isinstance(e, dict) and e.get("type") == "result"), None)
        if last is None:
            raise AgentFailure("invalid_result", "WorkBuddy 未返回可识别的 JSON result 事件")
        reply, usage = last.get("result", ""), last.get("usage") or {}
        if last.get("is_error") or last.get("subtype") not in ("success", None):
            raise classify_failure(str(reply)[:1600] or "WorkBuddy 返回错误")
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
                raise classify_failure(str(event.get("error", "Codex 执行失败"))[:1600])
    if not isinstance(reply, str) or not reply.strip():
        raise AgentFailure("invalid_result", "没有收到执行者的最终回执")
    return reply.strip(), {k: v for k, v in usage.items() if "token" in k and isinstance(v, int)}


class AgentFailure(ValueError):
    def __init__(self, category, message):
        super().__init__(message)
        self.category = category


def classify_failure(text):
    signatures = (
        ("quota_exhausted", r"usageLimit|hit your usage limit|(?:quota|rate.limit).*(?:exhausted|exceeded|reached)"),
        ("not_logged_in", r"not logged in|please (?:log|sign) in|authentication required|unauthorized"),
        ("model_unavailable", r"model.*(?:not found|unavailable|not supported)|unknown model"),
        ("incompatible", r"unknown (?:argument|option|flag)|unrecognized (?:argument|option)"),
    )
    return AgentFailure(next((state for state, pattern in signatures if re.search(pattern, text, re.I)),
                             "execution_error"), text)


@dataclass(frozen=True)
class Capabilities:
    native_resume: bool
    usage: bool
    read_scope: str
    write_scope: str


@dataclass(frozen=True)
class AgentResult:
    summary: str
    usage: dict
    native_identity: dict | None = None


@dataclass(frozen=True)
class Adapter:
    name: str
    probe: object
    capabilities: Capabilities

    def dispatch_blocker(self):
        """发现本机入口不授予模型额度、路由或文件隔离。"""
        return "未接入已核验的计费账户、回退锁及文件隔离执行后端"

    def health_check(self):
        try:
            found = bool(self.probe())
        except OSError:
            return {"name": self.name, "status": "unknown", "ready": False, "detail": "无法读取本机执行入口"}
        return {"name": self.name, "status": "blocked" if found else "not_installed", "ready": False,
                "installed": found, "detail": self.dispatch_blocker() if found else "未找到执行程序"}

    def execute(self, root, task, message, process, *, observe=None):
        if self.name in (native_workers.AG, native_workers.DSH):
            try:
                summary, usage = native_workers.run_native(root, task, message, execute=process)
            except ValueError as error:
                raise classify_failure(str(error)) from error
        else:
            argv, stdin, env = invocation(root, task, message)
            if self.name == "Codex":
                if observe is None:
                    raise ValueError("Codex 执行缺少会话与事件接收器")
                summary, usage = observe(argv, stdin, env, process)
            else:
                result = process(argv, cwd=root, env=env, stdin=stdin)
                if result.returncode:
                    details = result.stderr.decode("utf-8", "replace").strip().splitlines()
                    raise classify_failure(f"执行程序退出码 {result.returncode}。"
                                           + (details[-1][:500] if details else "请检查登录与模型设置"))
                summary, usage = response(self.name, result.stdout.decode("utf-8-sig", "replace"))
        return AgentResult(summary, usage)

    def resume(self, root, task, message, process, *, observe=None):
        if not self.capabilities.native_resume or not task.get("session"):
            raise AgentFailure("unsupported_resume", "执行入口不具备当前会话的原生恢复能力")
        return self.execute(root, task, message, process, observe=observe)

    def cancel(self, signal):
        # 原生入口统一使用任务进程控制器取消，取消完成状态由 runner 写入。
        signal.set()

    def get_usage(self, result):
        return result.usage if self.capabilities.usage else None


@dataclass(frozen=True)
class VerifiedRoute:
    """可信后端确认的 Level 1 探针及产品权限证据。"""

    model: str
    accounts: frozenset[str]
    probe_run_id: str
    expires_at: float
    billing_source: str
    no_overage: bool
    budget_locked: bool
    fallback_locked: bool
    isolated_io: bool
    automatic_allowed: bool = False
    cli_entitled: bool = False

    def usable(self):
        from model_policy import FREE_MODEL
        from tools.probe_admission import WORKBUDDY_MODELS

        return (self.model in WORKBUDDY_MODELS and type(self.accounts) is frozenset
                and bool(self.accounts) and all(isinstance(account, str) and account for account in self.accounts)
                and isinstance(self.probe_run_id, str) and bool(self.probe_run_id.strip())
                and type(self.expires_at) in (int, float) and math.isfinite(self.expires_at)
                and self.expires_at > time.time()
                and self.billing_source in {"free", "authorized_credits"}
                and (self.billing_source != "free" or self.model == FREE_MODEL)
                and self.no_overage is True and self.budget_locked is True
                and self.fallback_locked is True and self.isolated_io is True
                and type(self.automatic_allowed) is bool and self.cli_entitled is True)


class VerifiedWorkBuddy:
    """由可信启动方接入。项目配置、任务 API 和普通模型回执均不能安装后端。"""

    name = "WorkBuddy"
    capabilities = Capabilities(False, True, "isolation", "isolation")

    def __init__(self, backend):
        self.backend = backend

    def _routes(self):
        return [route for route in self.backend.verified_routes()
                if isinstance(route, VerifiedRoute) and route.usable()]

    def trusted_routes(self):
        return [
            {"agent": self.name, "model": route.model, "provider": "workbuddy",
             "billing_source": route.billing_source, "capabilities": ("read", "write", "usage", "tools"),
             "agent_supported": True, "billing_verified": True, "billing_authorized": True,
             "route_verified": True, "fallback_locked": True, "automatic_allowed": route.automatic_allowed,
             "no_overage": True, "budget_locked": True, "source": "native_trace"}
            for route in self._routes()
        ]

    def health_check(self):
        try:
            verified = self.trusted_routes()
        except (OSError, ValueError):
            return {"name": self.name, "installed": True, "ready": False, "status": "blocked",
                    "detail": "无法读取受控后端的有效路线"}
        return {"name": self.name, "installed": True, "ready": bool(verified),
                "status": "verified" if verified else "blocked",
                "detail": ("候选符合当前已验收路线" if verified else "缺少有效的已验收路线"),
                "models": [route["model"] for route in verified]}

    def check_task(self, task, gov):
        from delegation import ROLE_DEVELOPMENT

        if (task["mode"] != "write" or task["isolated"] != 1 or task.get("command")
                or not json.loads(task["checks"]) or not json.loads(task["outputs"])
                or not isinstance(gov, dict) or gov.get("legacy")
                or (gov.get("policy") or {}).get("execution_role") != ROLE_DEVELOPMENT):
            raise ValueError("受控后端需要非历史开发任务、隔离空间、明确交付和独立验收命令")

    def execute(self, root, task, message, process, *, observe=None):
        from tools.probe_admission import ProbeObservation, _check_grant
        from run_workspace import controlled_files

        routes = [route for route in self._routes() if route.model == task["model"]]
        if len(routes) != 1:
            raise AgentFailure("route_blocked", "不存在唯一有效的本轮已验证路线")
        route = routes[0]
        automatic = json.loads(task["route_decision"]).get("automatic") is True
        if automatic and route.automatic_allowed is not True:
            raise AgentFailure("route_blocked", "此路线未获准自动派工")
        grant = self.backend.reserve(route.model, provider="workbuddy")
        try:
            _check_grant(grant, route.model)
        except ValueError as exc:
            raise AgentFailure("route_blocked", str(exc)) from exc
        if (not grant.accounts.issubset(route.accounts)
                or grant.expires_at > route.expires_at
                or (route.billing_source == "free" and grant.spending_limit != 0)):
            raise AgentFailure("route_blocked", "本轮扣减账户、预算或期限超出已验证路线")

        inputs = tuple(name for name in controlled_files(root, task) if (root / name).is_file())
        outputs = tuple(json.loads(task["outputs"]))
        run_id = task["current_run"]
        result = self.backend.execute_product(root, grant=grant, task_id=str(task["id"]), run_id=run_id,
                                              read_files=inputs, write_files=outputs, message=message,
                                              process=process)
        if (not isinstance(result, ProbeObservation) or result.run_id != run_id or result.model != route.model
                or result.provider != "workbuddy" or result.account not in grant.accounts
                or type(result.request_count) is not int or not 0 < result.request_count <= grant.request_limit
                or type(result.spent) is not int or not 0 <= result.spent <= grant.spending_limit
                or not isinstance(result.native_trace_id, str) or not result.native_trace_id.strip()
                or not set(result.written_files).issubset(outputs) or not result.written_files):
            raise AgentFailure("route_blocked", "原生身份、费用或产物范围不匹配")
        identity = {"source": "system", "native_source": "native_trace", "verified": True,
                    "observed": True, "run_id": run_id, "session_id": result.native_trace_id,
                    "model": result.model, "provider": result.provider, "account": result.account,
                    "request_count": result.request_count, "spent": result.spent}
        return AgentResult(result.receipt, {}, identity)

    def run_check(self, root, argv, process):
        return self.backend.run_check(root, argv=argv, process=process)

    cancel = Adapter.cancel
    get_usage = Adapter.get_usage


registry = {
    "Codex": Adapter("Codex", codex_bin, Capabilities(True, True, "sandbox", "sandbox")),
    "WorkBuddy": Adapter("WorkBuddy", lambda: shutil.which("node") and (WB / "bin/codebuddy").is_file()
                         and (WB / "product.json").is_file(),
                         Capabilities(False, True, "native_tools", "native_tools")),
    native_workers.AG: Adapter(native_workers.AG, native_workers.agy,
                               Capabilities(False, True, "plan", "native_sandbox")),
    native_workers.DSH: Adapter(native_workers.DSH, native_workers.harness,
                                Capabilities(False, False, "sandbox", "sandbox")),
}


def agents():
    return [registry[name].health_check() for name in AGENTS]
