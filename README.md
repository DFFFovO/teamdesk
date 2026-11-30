# TeamDesk 团队派工

TeamDesk 是一套在本机 Windows 上运行的团队工作台。用户在 Codex 聊天里以 `$teamdesk` 技能担任队长，把一个共享项目拆成任务卡，后台派工给 Codex、WorkBuddy、Antigravity 或 DeepSeek Harness 四种执行者；每个项目对应工作空间根目录（默认 `C:\Workspace`）下的一个目录，执行者通过项目内的文件交接成果，队长核对实际文件后验收。看板地址为 `http://127.0.0.1:47631`，也可在浏览器里直接建项目、建单、答复和验收。

## 用途

- 把一项较大的工作拆成若干张有明确输入、交付和验收条件的任务卡。
- 在同一台电脑上按需把任务交给不同的 agent 应用，不必手动切换窗口、复制提示词或来回搬运文件。
- 留下一份可追溯的看板：每张卡的状态、回执、问答、用量和验收依据都在本机 SQLite 中。

## 工作方式

- 每个项目占用一个文件夹，项目内的 `.teamdesk/board.db`（SQLite）保存任务、依赖、问答、交接记录和 token 用量回执。该目录是管理数据，提示词要求执行者不改动它，看板的路径校验也把它排除在任务资源之外，但操作系统层面没有对其单独隔离。
- 队长（Codex）用 `team.py` 命令建单、派工、答复、验收；执行者在后台进程里运行，回执写回任务卡。
- 任务声明输入路径、交付路径、依赖任务和权限（只读 / 写入）。派工前系统核对输入存在、依赖已验收；验收前核对交付文件存在且非空。
- 每次派工启动新会话，提示词包含任务说明、路径清单和最近八条交接记录；上一步的成果通过项目文件传给下一步。Codex 任务在额度恢复续跑时会携带原会话编号（`codex exec resume`），其余执行者每次派工都是全新会话。

## Windows 安装前置条件

1. Windows 10/11，Python 3.11 或更新版本（`python --version` 确认，且 `python` 需在 PATH 中，`open-board.cmd` 与生成的 `AGENTS.md` 都直接调用 `python`）。
2. Git（用于克隆本仓库）。
3. 按需安装并登录要使用的 agent 应用：
   - Codex（提供 `codex.exe`：在 PATH 中，或位于 `%ProgramFiles%\WindowsApps\OpenAI.Codex_*/app/resources/codex.exe`）；
   - WorkBuddy 桌面版（默认装在 `C:\WorkBuddy`，可用环境变量 `TEAMDESK_WORKBUDDY` 指定其他位置）+ Node.js（`node` 在 PATH 中）；
   - Antigravity（提供 `agy.exe`：`%LOCALAPPDATA%\agy\bin\agy.exe` 或 PATH 中）；
   - DeepSeek Harness 桌面版（默认装在 `%LOCALAPPDATA%\Programs\DeepSeek Harness`，自带 headless 运行时），并需保留本仓库根目录的 `dsh-auth.yml`（缺失时该成员显示为不可用）。
   - 未安装的应用会在看板「执行成员」里显示为不可用，不影响其余成员。

4. 就绪验证（PowerShell，确认各依赖可用后再启动）：

```powershell
git --version      # 前置条件 2
python --version   # 前置条件 1
node --version     # 使用 WorkBuddy 时必需
codex --version    # 使用 Codex 时必需；不在 PATH 时确认 WindowsApps 路径下的 codex.exe
```

执行成员是否就绪以看板为准：启动服务后打开 `http://127.0.0.1:47631` 查看「执行成员」，各成员显示为可用即表示对应入口已就绪；未安装的应用或缺 `dsh-auth.yml` 的 DeepSeek Harness 会显示为不可用。

```powershell
git clone https://github.com/DFFFovO/teamdesk.git C:\Workspace\TeamDesk
Set-Location C:\Workspace\TeamDesk
```

克隆到 `C:\Workspace\TeamDesk` 时，项目目录默认建在 `C:\Workspace` 下（取 `team.py` 所在目录的父级）。如果克隆到别处，项目会建在其父目录下；想固定到某个工作空间，设置环境变量 `TEAMDESK_ROOT`。

## 技能安装

```powershell
$dest = Join-Path $env:USERPROFILE '.codex\skills\teamdesk'
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item -LiteralPath '.\skills\teamdesk\*' -Destination $dest -Recurse -Force
```

安装后在 Codex 输入框键入 `$teamdesk`；若当前聊天未列出技能，新开一个聊天即可。

注意：`Copy-Item` 的目标是 `$skills\teamdesk`（技能目录本身），并把源目录内容（`skills\teamdesk\*`）复制进去。不要直接把整个 `skills\teamdesk` 目录复制到一个已存在的同名目录下，否则会形成 `teamdesk\teamdesk` 嵌套导致技能无法被识别。重复安装时 `-Force` 会覆盖旧文件；请只从本仓库的 `skills\teamdesk` 安装，覆盖前可自行核对 `SKILL.md` 内容。

## 首次启动

双击 `open-board.cmd`（打开看板），或在任意终端运行 `python team.py open`。脚本会先检查服务是否已在运行，未运行则以无窗口方式拉起 `server.py`（日志写入根目录 `server.log`）并用默认浏览器打开看板。关闭浏览器后服务继续在本次 Windows 登录会话内运行；下次登录重新启动即可。看板只监听本机回环地址。`python team.py start` 只启动服务、不打开浏览器。

安装后的自检（可选，PowerShell 在仓库目录运行）：

```powershell
python -m compileall -q .
node --check web/app.js
```

## 首次派工

首次派工前先完成两件事：

1. **启动服务**：双击 `open-board.cmd`（或在终端运行 `python team.py open`），看板应能在 `http://127.0.0.1:47631` 打开，并在「执行成员」中确认目标执行者（示例为 Codex）显示为可用。
2. **准备输入文件**：把任务声明的输入文件（示例中的 `方案.md`）放进项目目录 `C:\Workspace\数据库作业\`；输入文件缺失或为空时 `dispatch` 会直接报错。

队长入口是 `team.py`（PowerShell 示例，任务编号以实际返回为准）：

```powershell
$team = 'C:\Workspace\TeamDesk\team.py'
python $team project '数据库作业'
python $team task '数据库作业' --title '检查实验设计' --agent Codex --brief '阅读方案，列出需要验证的假设' --input '方案.md'
python $team dispatch '数据库作业' 1
python $team wait '数据库作业' 1
python $team show '数据库作业' 1
python $team review '数据库作业' 1 '已检查假设与作业要求一致'
```

- 建单参数见 `task --help`：可声明多个 `--input`、`--output`、`--depends`，写文件需 `--mode write`；Codex 可加 `--model`、`--important`、`--captain`。
- `assign 项目 编号 --agent WorkBuddy --model 模型名` 调整「待派工」或「需处理」等未开始任务；`answer 项目 编号 说明` 答复执行者提问；`rework 项目 编号 原因` 要求返工；`hold 项目 编号 原因` 把「等待额度刷新」「待队长决定」的任务转回「待派工」并暂停 Codex 的自动续跑（「待派工」的任务本就不会自动续跑，无需 hold）。hold 之后任务停在「待派工」，不会自动恢复，需要队长再次 `dispatch` 才会执行。答复、返工或调整后由队长再次派发。
- `dispatch` 在本项目已有任务执行中、依赖未验收或输入文件缺失时会报错；`wait` 等到任务离开「执行中」后打印状态、回执与用量。
- 也可以完全在看板网页上完成建项目、建单、派工、答复与验收。

## 共享目录交接

所有执行者使用同一项目里的相对路径。上一步的交付文件就是下一步的输入文件：下游任务用 `--depends 上游编号 --input 上游交付路径` 接入，上游验收前下游无法派工。派工前系统检查输入存在且非空，验收前检查交付存在且非空，内容仍由队长人工核对。项目根目录的 `AGENTS.md` 约定协作规则，新项目自动生成，接入已有目录（`project 名称 --adopt`）时保留原有说明。

看板任务详情里可下载任务卡登记的输入与交付文件；执行者之间不直接通信，只通过项目文件和任务卡上的交接记录传递上下文。

## 额度与续跑

服务运行时每 45 秒通过本机 Codex app-server 的只读接口查询五小时窗口额度，结果缓存 45 秒。普通 GPT 执行任务在剩余量低于 25% 时暂停，25% 为队长预留额度；确认为账户额度耗尽时，受管任务进入「等待额度刷新」，服务按返回的重置时间复查，配额可用且依赖满足后用已保存的会话编号自动续跑，恢复指令会要求先核对磁盘上已有的进度。未到 25% 而非耗尽时，普通任务进入「待队长决定」，由队长等待、调整模型或改派。指定模型并勾选「重要任务」可锁定模型等待恢复；仅真正的协调任务可标记「Codex 队长任务」以使用预留额度。`hold 项目 编号 原因` 暂停自动续跑。调度范围仅限本工作台启动的会话；单独打开的桌面聊天由各应用自行管理。运行中被守卫终止的任务，回执会说明原因，已完成的工具操作可能留在磁盘。

## Agent 支持范围

| 执行者 | 后台入口 | 权限 |
|---|---|---|
| Codex | `codex exec --json`（续跑用 `codex exec resume`） | read-only / workspace-write 沙箱；受额度守卫 |
| WorkBuddy | 桌面版自带 CLI（Craft，经 Node） | Read + Skill；写入任务按文件授权 Write/Edit；可选一条已审查的 python/node 命令 |
| Antigravity | `agy.exe --print --sandbox` | plan / accept-edits，启用终端沙箱 |
| DeepSeek Harness | 桌面版 headless 运行时（需 `dsh-auth.yml`） | read-only / workspace-write，审批策略 never |

详见 [docs/agent-matrix.md](docs/agent-matrix.md)。

## 已知限制

- 仅支持 Windows（`windows_job.py` 依赖 Win32 Job 对象，`open-board.cmd` 为批处理）；同一项目同时只执行一张任务卡，不同项目可并行。
- 看板不提供用户认证，仅适合个人本机使用，不要转发到局域网或公网。
- 25% 是调度阈值，轮询间隔（45 秒）内仍可能产生用量；无法读取额度时暂缓新的普通 GPT 任务。额度守卫只覆盖 Codex 的 GPT 路由任务。
- 执行中的任务无法单独取消，只能等其结束或让服务退出（服务退出会终止其启动的进程树）。
- WorkBuddy 的写入模式使用其项目级 acceptEdits，不是操作系统的逐文件隔离；交付路径不能含 `( ) , * [ ]`。
- 只有 WorkBuddy 支持附带的脚本命令；DeepSeek Harness 与 Antigravity 的用量依赖各自返回值，DSH 任务不记录 token 用量。
- 各应用界面或 CLI 升级可能改变入口参数，需相应更新 `runner.py` / `native_workers.py`。
- 服务退出时回收其启动的执行进程；重启后中断的任务标记为「需处理」，已完成的工具操作可能留在磁盘。

## 安全边界

- 看板仅监听 `127.0.0.1`，校验 Host、请求头 `X-TeamDesk` 与 Origin；静态资源带 CSP。
- 看板的路径校验把文件操作限制在项目目录内，`.teamdesk` 管理目录不作为资源。文件清单、任务提示与应用的实际沙箱权限分别生效：Write/Edit 白名单、临时模型配置参数等约束依赖各应用自身的 CLI 行为，不属于操作系统级强制。
- 看板静态资源只从 `web/` 读取固定三个文件，响应带 `default-src 'self'` 的 CSP、`nosniff` 和 `Cache-Control: no-store`；任务文件只能通过登记过的路径下载。
- 看板没有登录，访问控制依赖回环地址与 Host/Origin 校验；不要用反向代理或端口转发把它暴露出去。
- 后台执行使用隐藏进程，不向桌面发送鼠标键盘；需要接管桌面的任务由执行者留言（TEAM_QUESTION）等候。
- WorkBuddy 脚本授权：队长先审查脚本并列为输入，建单记录 SHA-256 指纹，派工前复查，脚本变更后需重新建任务；脚本实际能访问的范围受系统用户权限影响。
- 同一 Windows 账户下的本地程序属于同一信任范围；各 agent 将项目上下文发送给各自配置的模型服务，请按资料敏感度分配任务。

## 从建项目到验收的完整示例

场景：让 WorkBuddy 根据已有的实验数据写一份报告。以下假设仓库克隆在 `C:\Workspace\TeamDesk`，并在 PowerShell 中先执行：

```powershell
Set-Location C:\Workspace\TeamDesk
$team = (Resolve-Path .\team.py).Path
```

1. **启动看板**：双击 `open-board.cmd`，浏览器打开 `http://127.0.0.1:47631`，「执行成员」中 WorkBuddy 应为可用。
2. **建项目**：在 Codex 聊天输入 `$teamdesk`，说「在 C:\Workspace 下新建『季度报告』项目」。队长执行 `python $team project '季度报告'`，生成 `C:\Workspace\季度报告\` 与项目级 `AGENTS.md`。
3. **放入输入**：把 `数据.csv` 复制到 `C:\Workspace\季度报告\`。
4. **建单**：告诉队长「让 WorkBuddy 根据 数据.csv 写 报告.md，写清结论依据」。队长执行：
   ```powershell
   python $team task '季度报告' --title '撰写季度报告' --agent WorkBuddy --mode write --brief '阅读 数据.csv，写出结论与依据' --input '数据.csv' --output '报告.md'
   ```
   返回的任务编号记为 `$id`（示例为 1）。声明了 `--output` 必须同时 `--mode write`。
5. **派工**：`python $team dispatch '季度报告' 1`。WorkBuddy 在后台新会话中执行，工具白名单为 Read/Skill，并针对 `报告.md` 授权 Write/Edit（写入模式整体使用项目级 acceptEdits）。
6. **跟进**：执行者有疑问时任务转为「待答复」，队长用 `answer` 答复后重新派工；完成则转为「待验收」，回执记录在任务卡（WorkBuddy 的 token 用量取自其 JSON 回执）。
7. **验收**：队长核对 `C:\Workspace\季度报告\报告.md` 内容后执行 `python $team review '季度报告' 1 '结论与数据一致'`。验收前系统会再次检查交付文件存在且非空。不合格用 `rework` 写明原因，任务回到「待派工」，队长修正后重新派工。

## 项目入口

- [Codex 技能](skills/teamdesk/SKILL.md) 定义队长如何接手项目和验收任务。
- [队长手册](docs/captain-guide.md) 说明权限、模型、额度、后台运行与 CLI 参数。
- [架构说明](docs/architecture.md) 说明各组件如何协作。
- [贡献指南](CONTRIBUTING.md) 与[发布清单](PUBLISH_MANIFEST.md)。
- `team.py` 是命令行入口，`server.py` 是看板服务，[web](web) 提供独立看板界面。
