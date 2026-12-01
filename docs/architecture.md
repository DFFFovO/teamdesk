# 架构说明

TeamDesk 是单机、单用户的任务编排系统：一个队长、一个看板服务、四种执行者，通过共享项目目录和 SQLite 任务库协作。

## 总体关系

```
用户（Codex 对话或浏览器）
  ├─ Codex 队长：$teamdesk 技能 → python team.py …（HTTP 客户端）
  └─ 浏览器：http://127.0.0.1:47631（web/）
              │ HTTP（Host / X-TeamDesk / Origin 校验）
              ▼
      TeamDesk 服务：server.py（路由与安全）
                    board.py（建单、状态迁移、快照）
                    runner.py（派工、后台线程、额度续跑）
                    quota.py（五小时额度只读查询）
        │ 读写                         │ 启动执行进程
        ▼                              ▼
  项目/.teamdesk/board.db       Codex        (codex exec --json)
  （SQLite：tasks + notes）      WorkBuddy    (node codebuddy -p)
        │                       Antigravity  (agy --print, 沙箱)
        │ 回执/用量写回           DeepSeek Harness (headless, dsh-auth.yml)
        ▼                              │
  共享项目目录 C:\Workspace\<项目> ◄───┘
  （执行者之间唯一的交接媒介；.teamdesk 不参与交接）
```

## 队长

队长由 Codex 承担，通过 `$teamdesk` 技能或 `team.py` 命令行操作看板：建项目、建任务卡、派工、答复提问、验收或要求返工。队长在自己的对话里运行，是本系统里改变任务状态的角色；看板网页是同等的操作入口，由同一位用户点击。后台执行者只能回执。执行者遇到歧义时以 `TEAM_QUESTION` 开头留言，任务转「待答复」；失败时以 `TEAM_BLOCKED` 开头，任务转「需处理」，由队长决定下一步。任务状态与允许的迁移由 `board.change()` 统一校验。

## TeamDesk 服务

`server.py` 启动一个仅监听 `127.0.0.1` 的线程化 HTTP 服务（端口默认 47631，可用 `TEAMDESK_PORT` 覆盖），提供看板静态页面（`web/` 下的 `index.html`、`app.js`、`style.css`）、状态接口 `/api/board`、操作接口 `/api/action` 和任务文件下载 `/api/file`。请求校验 Host、`X-TeamDesk` 头与 Origin，静态响应带 CSP 与 `nosniff`，文件下载只允许任务卡上登记过的路径。Windows 上服务进程被装入 Job 对象（`windows_job.py`，`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`），退出时回收所有派生的执行进程；重启后把中断的「执行中」任务标记为「需处理」。

`team.py` 是同一服务的命令行客户端，只通过 HTTP 访问 `127.0.0.1:47631`，因此看板必须先启动。`team.py start` 用 `pythonw.exe` 后台拉起 `server.py`，日志写入根目录 `server.log`。

## 四种执行者

- **Codex**：`codex exec --json`，read-only 或 workspace-write 沙箱；额度受守卫管理。
- **WorkBuddy**：桌面版自带 CLI（Craft，经 Node 启动），工具白名单 Read/Skill；写入任务按交付文件逐个授权 Write/Edit，可选一条 SHA-256 复核过的 python/node 命令。
- **Antigravity**：官方 `agy.exe --print`，plan / accept-edits 模式，终端沙箱，JSON 输出。
- **DeepSeek Harness**：桌面版随包 headless 运行时（以 `ELECTRON_RUN_AS_NODE=1` 调用 app.asar 内的 `cli.js`），`--profile headless`，stdin 传入提示词；`--permission-mode` 为 read-only / workspace-write，`--approval-policy never`，叠加 `dsh-auth.yml` 启用原生账号组件。

四种入口的就绪检测在 `runner.agents()`；适配逻辑分别在 `runner.invocation()`（Codex、WorkBuddy）和 `native_workers.run_native()`（Antigravity、DeepSeek Harness）。同一项目同时只执行一张任务卡，不同项目可并行。

任务卡没有独立的「取消」或「停止执行」操作：`hold 项目 编号 原因` 只对「等待额度刷新」「待队长决定」「待派工」生效，把它们转回「待派工」并暂停自动续跑；执行中的任务只能等其自然结束，或让看板服务退出（Job 对象会终止其派生的执行进程树，重启后该任务标记为「需处理」）。

## 共享项目目录

每个项目是工作空间根目录（默认 `team.py` 所在目录的父级，即克隆到 `C:\Workspace\TeamDesk` 时的 `C:\Workspace`；可用环境变量 `TEAMDESK_ROOT` 覆盖）下的一个普通文件夹，是执行者之间唯一的交接媒介：上一步的交付文件即下一步的输入文件。任务卡声明相对路径清单，派工前核对输入存在且非空，验收前核对交付存在且非空；内容质量由队长人工核对。`.teamdesk` 管理目录被路径校验排除，不进入交接。

## SQLite 任务库

每个项目一份 `.teamdesk/board.db`。`tasks` 表保存标题、说明、执行者、模型、权限、输入/输出/依赖清单、状态、回执摘要、已审查命令与指纹、派工次数、重要任务/队长标记、会话编号、重试时间、用量和创建时间；`notes` 表按任务记录交接（建单、派工、执行回执、本次用量、答复、验收、返工、留言、暂停）。所有状态迁移集中在 `board.change()` 校验。每次派工写入「派工」记录，执行结束写「执行回执」与 token 用量。数据库以 `BEGIN IMMEDIATE` 写入、10 秒等锁超时，`.teamdesk` 目录本身不作为任务资源，也不会被复制进发布包。服务启动时对已接入项目执行列迁移（`store.migrate`），并读取持久化的等待队列继续自动续跑。

## 后台执行

派工（`runner.dispatch`）先按执行者与模型决定是否查询额度，再在库内校验：任务当前状态允许派工（自动续跑只接受「等待额度刷新」）、执行者与模型自建单以来未变、入口就绪、本项目没有其他「执行中」任务、依赖全部「已完成」、输入文件存在且非空、已审查脚本的 SHA-256 与建单记录一致、额度未被守卫拦截。全部通过后把任务置为「执行中」、派工次数加一，写「派工」记录，并在守护线程里启动执行进程。

执行细节：Codex 以 stdin 传入提示词（含任务说明、路径和最近八条交接），解析 `codex exec --json` 事件流，在 `thread.started` 时保存会话编号；WorkBuddy、Antigravity、DeepSeek Harness 通过各自 CLI/headless 入口执行。回执以 `TEAM_QUESTION` / `TEAM_BLOCKED` 前缀驱动状态转移，交付缺失时自动转「需处理」，其余转「待验收」。写回状态时带 `state='执行中'` 条件，避免覆盖队长在此期间的手工操作。后台进程使用 `CREATE_NO_WINDOW`，不向桌面发送鼠标键盘。

## 额度守卫

`quota.py` 经本机 Codex app-server 的只读 RPC（`account/rateLimits/read`，18 秒超时）读取五小时窗口用量，结果缓存 45 秒；`runner.monitor()` 每 45 秒调用一次。

守卫只作用于「受保护任务」：执行者为 Codex，且模型名（取最后一段、转小写后）不以 `claude-`、`gemini-`、`deepseek-`、`qwen-`、`qwen3`、`glm-` 开头（未填模型按 GPT 保守管理）。判定规则：

- 剩余额度 `None`（读取失败）或任一窗口已耗尽，或五小时窗口剩余低于 25%（队长预留线）时，普通任务不派工。
- 派工前被拦：若剩余额度读取失败或任一窗口耗尽，任务进入「等待额度刷新」；否则（五小时窗口低于 25% 且未耗尽）进入「待队长决定」，但重要任务仍进「等待额度刷新」。`retry_at` 取当前时间加 60 秒与重置时间（或解锁时间）中较晚者。
- 执行中被拦：`monitor` 每轮对受保护任务检查缓存额度，低于预留线时用 `taskkill /T /F` 终止该任务进程树并记录暂停（只处理本服务登记的进程）；回执按「是否确认耗尽、是否重要任务」决定是「等待额度刷新」还是「待队长决定」；未取得 Codex 会话编号时转「需处理」，请队长检查后重派。
- 到重置时间后，`monitor` 对「等待额度刷新」且 `retry_at` 已到的任务自动续跑（`dispatch(..., auto=True)`），Codex 用已保存会话 `codex exec resume` 并要求先核对磁盘进度；依赖不满足或额度仍不足时跳过。
- 队长任务（`--captain`）绕过预留线限制，但窗口真正耗尽时仍等待；「重要任务」（`--important`，必须指定 Codex 模型）锁定模型并等待刷新。

无法读取额度时保守暂缓新的普通 GPT 任务。WorkBuddy、Antigravity、DeepSeek Harness 不经过此守卫。

## 依赖验收

任务可声明依赖（`deps`）。建单时校验依赖任务存在；派工前检查所有依赖为「已完成」，保证上游交付已验收且文件在盘；验收（`review`）前检查交付文件存在且非空；派工结束时若交付文件缺失或为空，任务自动转「需处理」而不是「待验收」。由此形成「建单 → 派工 → 执行 → 待验收 → 验收 → 下游派工」的链式流程，多条任务链可在不同项目并行，但同一项目同时只执行一张任务卡。

## 凭据与信任边界

- `dsh-auth.yml` 只包含三个 `id`/`disabled` 开关，不含令牌、密钥或个人值。
- 本系统不保存任何应用的账号凭据：各应用沿用自己在本机的登录状态。
- 看板只监听回环地址，凭 Host、`X-TeamDesk` 与 Origin 校验抵御其他网页的跨站请求；它不提供用户认证，安全依赖「仅本机单用户」的前提。
