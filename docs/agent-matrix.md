# Agent 矩阵

以下内容基于本仓库代码（`runner.py`、`native_workers.py`）与当前 Windows 本机的实际入口整理，只描述已实现且经过验证的能力；未实现的能力如实标注。

## Codex（队长 + 执行者）

| 项目 | 说明 |
|---|---|
| 本机入口 | `codex.exe`（PATH 中查找，或 WindowsApps 下 `OpenAI.Codex_*/app/resources/codex.exe`），调用 `codex exec --json` |
| 后台派工 | 支持。stdin 传入提示词，解析 JSON 事件流；自动保存会话编号用于续跑 |
| 模型选择 | 建单/调整时填写模型名，经 `codex exec --model` 传入；留空用默认模型。模型名不以 `claude-`、`gemini-`、`deepseek-`、`qwen-`、`qwen3`、`glm-` 开头时视为 GPT 路由，受额度守卫约束 |
| 读写权限 | `-s read-only` / `-s workspace-write` 沙箱（项目目录级），由任务权限决定 |
| 技能沿用 | 使用 Codex 自身的本机配置与技能；`$teamdesk` 技能安装在 `%USERPROFILE%\.codex\skills`，只在对话内使用，不传给后台执行会话 |
| 已知限制 | 受五小时额度守卫约束（25% 预留、等待刷新）；`--important` 与 `--captain` 仅对 Codex 有效；会话恢复时提示词要求先核对磁盘进度；后台调用带 `--skip-git-repo-check` |

## WorkBuddy

| 项目 | 说明 |
|---|---|
| 本机入口 | 桌面版自带 CLI：`node <TEAMDESK_WORKBUDDY 或 C:\WorkBuddy>\resources\app.asar.unpacked\cli\bin\codebuddy -p --agent craft --output-format json`，需 Node.js 在 PATH |
| 后台派工 | 支持。单次运行，JSON 结果取最后一个 `result` 事件作为回执 |
| 模型选择 | 建单/调整时填写模型名，经 `--model` 传入；留空用应用默认模型 |
| 读写权限 | 基础工具 Read + Skill；写入任务经 `--allowedTools` 逐文件授权 Write/Edit 并启用 `--permission-mode acceptEdits`（项目级，非逐文件隔离） |
| 技能沿用 | 沿用 WorkBuddy 本机配置（`CODEBUDDY_CONFIG_DIR=%USERPROFILE%\.workbuddy`）与产品配置；自动挂载本机 docx 插件目录（存在时） |
| 脚本执行 | 仅写入任务可附一条已审查的 `python 文件.py` 或 `node 文件.cjs`；建单记录 SHA-256，派工前复查，脚本须列为输入 |
| 已知限制 | 交付路径不能含权限表达式符号 `( ) , * [ ]`；脚本实际访问范围受系统用户权限影响；应用未登录或模型未配置时执行失败 |

## Antigravity

| 项目 | 说明 |
|---|---|
| 本机入口 | 官方 CLI：`%LOCALAPPDATA%\agy\bin\agy.exe`（或 PATH 中的 `agy.exe`），`--print` 模式 |
| 后台派工 | 支持。`--output-format json`，回执取 JSON 的 `response` 字段 |
| 模型选择 | 填写该 CLI 已识别的模型 ID，经 `--model` 传入；留空用默认模型 |
| 读写权限 | 只读任务 `--mode plan`，写入任务 `--mode accept-edits`，均启用 `--sandbox` 终端沙箱 |
| 技能沿用 | 沿用 Antigravity 自身的本机账号与配置；不加载本仓库的 `skills/teamdesk` |
| 已知限制 | 回执要求 JSON 的 `status` 为 `SUCCESS`，否则视为失败；stdout 不是合法 JSON 时执行失败；token 只统计字段名含 `token` 的整数项 |

## DeepSeek Harness

| 项目 | 说明 |
|---|---|
| 本机入口 | 桌面版随包 headless 运行时：`%LOCALAPPDATA%\Programs\DeepSeek Harness\DeepSeek Harness.exe --expose-internals <app.asar>\dsh\...\cli.js`，配合 `ELECTRON_RUN_AS_NODE=1` |
| 后台派工 | 支持。`--profile headless`，提示词经 stdin 传入，回执为最终文本答复 |
| 模型选择 | 留空用原生默认设置；填写时把 `agent-default-model` 写成临时 YAML 覆盖文件，经第二个 `--patch` 传入，仅在本次运行有效（代码不校验该模型名是否为已接入的模型） |
| 读写权限 | `--permission-mode read-only / workspace-write`，`--approval-policy never`；需人工审批的操作会被直接拒绝，不会弹窗等待 |
| 技能沿用 | 使用桌面版自己的登录状态与配置；`--patch dsh-auth.yml` 只启用 `credentials`、`authorization`、`deepseek-account` 三个原生组件（文件缺失时该执行者显示为不可用）。不加载本仓库的 `skills/teamdesk`，该技能仅供 Codex 队长 |
| 已知限制 | 依赖桌面版安装路径与 app.asar 内部 CLI 结构，应用升级可能使入口失效；stdout 回执只包含最终文本答复，token 用量只在 Antigravity 的 JSON 分支解析，DSH 任务不记录用量；stderr 仅在失败时提取以 `dsh: `、`Error:`、`ERROR` 开头的行作为诊断 |

## 通用约束

- 四种入口的就绪状态由 `runner.agents()` 检测，显示在看板「执行成员」区域（每 5 秒随看板刷新）；未找到执行程序的应用不可派工，派工会报「该应用暂不支持后台派工」。
- 模型名仅允许 `[\w][\w./:+-]*` 格式；用量回执只保留字段名含 `token` 的整数项，各应用原始口径不同。实际是否记录用量见上表。
- 所有执行者收到统一的行为约束提示词（`runner.prompt()`）：只在给定项目工作、不切换桌面窗口、不改动项目管理目录、只写列出的交付文件；需要接管桌面或变更方向时以 `TEAM_QUESTION` 开头并停止，失败时以 `TEAM_BLOCKED` 开头说明原因。
- 只有 WorkBuddy 支持附带一条已审查的 `python 文件.py` / `node 文件.cjs` 命令；其余三种执行者建单时填命令会被拒绝。
- 额度守卫只作用于 Codex 的 GPT 路由任务；WorkBuddy、Antigravity、DeepSeek Harness 的用量由各自应用计量，TeamDesk 不拦截。
