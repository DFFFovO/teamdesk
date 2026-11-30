# 队长手册

这是一套在本机运行的工作台。双击同目录的 `open-board.cmd`，或在 Codex 对话里让队长执行 `python C:\Workspace\TeamDesk\team.py start`。看板地址为 http://127.0.0.1:47631。关闭浏览器后，服务继续在本次 Windows 登录会话内运行。下次登录后再次启动即可。

> 本手册以克隆到 `C:\Workspace\TeamDesk` 为例，项目目录因此位于 `C:\Workspace` 下。项目根目录由 `team.py` 所在目录的父级决定，可用环境变量 `TEAMDESK_ROOT` 覆盖；端口默认 47631，可用 `TEAMDESK_PORT` 覆盖。

## 在新对话里接手

给 Codex 一句话即可开始：

> 请作为队长接手 C:\Workspace 下的项目。先读 C:\Workspace\TeamDesk\README.md，用 team.py board 查看任务，再按需读取具体任务和文件。和我确认大方向后派工，执行问题由你答复，最后检查产物再验收。

每个项目占用一个文件夹。新项目有一份项目级 AGENTS.md。接入已有项目时保留原有说明。项目内的 .teamdesk/board.db 保存任务、依赖、问答、运行摘要和各次可用的 token 回执。应用自己的账号、技能和聊天历史沿用各自的本机配置。模型名留空时使用应用默认值。

## 队长命令

以下 PowerShell 示例中的任务编号以实际返回为准。看板应已启动（双击 `open-board.cmd` 或运行 `python C:\Workspace\TeamDesk\team.py open`），并在看板「执行成员」中确认目标执行者显示为可用。派工前把任务声明的输入文件（示例中的 `方案.md`）放进项目目录，输入文件缺失或为空时 `dispatch` 会直接报错。

```powershell
$team = 'C:\Workspace\TeamDesk\team.py'
python $team project '数据库作业'
python $team task '数据库作业' --title '检查实验设计' --agent Codex --brief '阅读方案，列出需要验证的假设' --input '方案.md'
python $team dispatch '数据库作业' 1
python $team wait '数据库作业' 1
python $team show '数据库作业' 1
python $team review '数据库作业' 1 '已检查假设与作业要求一致'
```

使用 `project 名称 --adopt` 接入已有目录。用 `task --help` 查看输入、交付路径、依赖、模型和权限参数。任务可声明多个 `--input`、`--output` 和 `--depends`。写文件需指定 `--mode write`。用 `assign 项目 编号 --agent WorkBuddy --model 模型名` 调整待派任务（仅限「待派工」「需处理」「等待额度刷新」「待队长决定」），用 `answer 项目 编号 说明` 回复问题，用 `rework 项目 编号 原因` 指明返工原因，用 `hold 项目 编号 原因` 把「等待额度刷新」「待队长决定」的任务转回「待派工」并暂停自动续跑（「待派工」的任务本就不会自动续跑，无需 hold）。hold 之后任务停在「待派工」，需要队长再次 `dispatch` 才会执行。答复或返工后由队长再次派发。每次派工启动新会话，发送任务说明、路径和最近八条交接记录；Codex 在额度恢复续跑时使用原会话编号。

| 命令 | 作用 | 允许的起始状态 |
|---|---|---|
| `project 名称 [--adopt]` | 新建或接入项目目录 | — |
| `task 项目 --title --brief --agent [--mode] …` | 建单，返回编号 | — |
| `dispatch 项目 编号` | 后台派工 | 待派工、需处理、待队长决定、等待额度刷新 |
| `wait 项目 编号` / `show 项目 编号` | 等待结束 / 读取详情 | — |
| `assign 项目 编号 --agent --model` | 调整执行者与模型，并把状态改回「待派工」；若换了执行者或模型，旧会话编号清空 | 待派工、需处理、待队长决定、等待额度刷新 |
| `answer 项目 编号 说明` | 答复执行者 | 待答复 |
| `review 项目 编号 依据` | 验收，要求交付文件存在且非空 | 待验收 |
| `rework 项目 编号 原因` | 要求返工 | 待验收、需处理、已完成 |
| `hold 项目 编号 原因` | 暂停自动续跑并把任务转回「待派工」，需再次 `dispatch` 才会执行 | 等待额度刷新、待队长决定 |
| `note 项目 编号 文字` | 追加留言 | 任意 |
| `board [项目]` / `start` / `open` | 摘要 / 启动服务 / 打开看板 | — |

「重要任务」（`--important --model 模型名`）只能指定 Codex 且有模型名；「队长任务」（`--captain`）只能指定 Codex。重要任务与队长任务在执行者或模型上被锁定，`assign` 不能更改；带 WorkBuddy 脚本授权的任务也不能改派给其他执行者。`assign` 修改模型后任务回到「待派工」，需要再次 `dispatch`。

## 执行边界

- Codex 使用本机 codex exec 及其 read-only 或 workspace-write 沙箱。项目写入是项目级授权，任务清单用来指明应写的文件。
- WorkBuddy 使用桌面应用内的 Craft 执行程序、产品配置和本机插件。基础工具为 Read 和 Skill，写入任务额外声明可写的文件。若任务需要运行脚本，队长先审查并列入输入，再明确填写一条 python 或 node 命令。系统在建单时记录 SHA-256，派工前再次核对。脚本实际能访问的范围受系统用户权限影响。
- 看板的路径校验限制看板自身的文件操作。文件清单、任务提示与应用的实际权限分别生效。后台启动使用隐藏进程，不向桌面发送鼠标键盘。需要接管桌面的任务由执行者留言等候。
- 四种执行者的脚本命令只有 WorkBuddy 写入任务支持：建单时脚本须列为输入，并在 `--command` 中给出 `python 文件.py` 或 `node 文件.cjs/.mjs/.js`；其余执行者建单时带命令会被拒绝。
- 看板没有「取消执行中任务」的操作：`hold` 只处理等待队列中的任务，执行中的任务只能等其结束，或让服务退出（Job 对象会终止其派生的进程树）。
- 同一项目同时执行一张任务卡；不同项目可独立工作。依赖需全部验收通过才可派工。程序退出后先检查交付文件是否存在且非空，再由队长检查内容。看板退出时回收其执行进程；重启后中断的任务标记为「需处理」。
- WorkBuddy 安装位置默认为 C:\WorkBuddy，可用 TEAMDESK_WORKBUDDY 设置安装根目录。服务仅监听本机，同一 Windows 账户下的本地程序属于同一信任范围。
- Antigravity 使用 Google 官方 agy.exe 的 print 模式。分析任务选 plan，交付文件选 accept-edits，均启用终端沙箱。模型栏可填写该 CLI 已识别的模型 ID。成功回执中的 token 计数写入任务记录。
- DeepSeek Harness 使用桌面应用随包的 headless 运行时。单次运行叠加 dsh-auth.yml，使用原生账号组件。权限随任务选择 read-only 或 workspace-write，审批策略为 never，遇到需人工批准的操作会拒绝。模型留空使用原生默认设置；填写时通过临时配置指定 agent-default-model 的模型名。默认文本回执只提供最终答复。
- 用量由各应用返回，输入、输出、缓存字段保留原始口径。多个会话共用文件可以减少重复输入，实际费用由各应用计费。

## Codex 额度与续跑

服务约每 45 秒通过本机 Codex app-server 查询五小时窗口。普通 GPT 执行任务在剩余量低于 25% 时暂停，队长可继续等待、调整模型或改派。将协调任务标记为「Codex 队长任务」可使用保留额度。指定模型并选中「重要任务」后，服务锁定该模型并等待恢复。确认为账户额度耗尽时，受管任务进入「等待额度刷新」。服务按返回的重置时间复查，配额可用且依赖满足时使用已保存的会话编号续跑。其他限制窗口仍耗尽时继续等待。已完成的工具操作可能留在磁盘，恢复指令会要求核对已有产物。无法读取额度时，暂缓新的普通 GPT 任务。

队长 CLI 的建单参数为 `--important --model 模型名` 和 `--captain`。运行 `hold 项目 编号 原因` 可暂停自动续跑。调度范围为本工作台启动的会话；单独打开的 Codex 桌面聊天由桌面本身管理。工作台服务运行时才能监测，重新启动后会读取持久化等待队列。轮询间隔内可能继续产生用量，25% 是调度阈值。额度达标但未耗尽时，普通任务进入「待队长决定」，需要队长决定等待、换模型或改派；`assign` 改模型后任务回到「待派工」，需再次 `dispatch`。Codex 任务是唯一会自动续跑的：只有「等待额度刷新」状态且到达 `retry_at` 才会被 `monitor` 重新派发。

WorkBuddy 的写入模式使用其项目级 acceptEdits；任务列出的交付路径用于派工和验收，该模式本身不是操作系统的逐文件隔离。

## 代码入口

队长入口在 team.py，请求处理在 server.py，任务状态在 board.py，派工与配额管理在 runner.py。Antigravity 与 DeepSeek Harness 的执行适配在 native_workers.py，看板资源在 web 目录。
