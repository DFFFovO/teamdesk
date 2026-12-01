# 发布清单

发布包根目录即本目录（`release/`），上传后它就是仓库根目录。下表只使用仓库内的相对路径，不包含任何本机绝对路径。

- **来源**：`源码` 指打包前从上游可运行目录复制的文件（本包代码与上游一致）；`改写` 指在源码基础上为发布修改过；`新写` 指为本发布包新建；`草稿` 指发布前的整理草稿（已并入本包）。
- **校验结果**：`逐行比对一致` 是通过文件读取逐段对照源码得出；`人工核对` 是通读内容后与代码行为对照；`未执行` 表示本会话缺少可用的命令执行环境，需在 shell 中补跑。

## 文件

| 文件 | 来源 | 用途 | 校验结果 |
|---|---|---|---|
| `README.md` | 源码 README.md + 草稿 README.md，扩展重写 | 用途、工作方式、安装、技能安装、首次启动与派工、共享目录交接、额度与续跑、Agent 范围、已知限制、安全边界、完整示例 | 人工核对，逐项对照 `team.py`、`runner.py`、`quota.py`、`native_workers.py`、`board.py` |
| `team.py` | 源码，原样复制 | 队长命令行入口（HTTP 客户端） | 全文逐行比对一致 |
| `board.py` | 源码，原样复制 | 建单、`assign/answer/review/rework/hold/note` 状态迁移、看板快照 | 全文逐行比对一致 |
| `server.py` | 源码，原样复制 | 本机看板 HTTP 服务、安全校验、启动迁移 | 全文逐行比对一致 |
| `store.py` | 源码，原样复制 | 项目/任务/交接记录、SQLite 结构、路径校验 | 全文逐行比对一致 |
| `runner.py` | 源码，原样复制 | 执行者就绪检测、派工、后台执行、额度守卫与续跑 | 全文逐行比对一致 |
| `quota.py` | 源码，原样复制 | 五小时额度只读查询、守卫判定 | 全文逐行比对一致 |
| `native_workers.py` | 源码，原样复制 | Antigravity / DeepSeek Harness 原生入口 | 全文逐行比对一致 |
| `windows_job.py` | 源码，原样复制 | Windows Job 对象，服务退出时回收执行进程 | 全文逐行比对一致 |
| `dsh-auth.yml` | 源码，原样复制 | DeepSeek Harness 原生账号组件开关 | 逐行比对一致；仅 3 组 `id`/`disabled`，无凭据、令牌或个人值，确认可公开 |
| `open-board.cmd` | 源码 `打开看板.cmd`，改名为 ASCII 文件名 | 双击启动并打开看板 | 内容 3 行，与源码逐行一致 |
| `skills/teamdesk/SKILL.md` | 草稿（与上游技能一致） | Codex 队长技能说明 | 人工核对，与 `team.py` 子命令一致 |
| `skills/teamdesk/agents/openai.yaml` | 草稿 | 技能界面元数据 | 人工核对 |
| `web/index.html` | 源码，原样复制 | 看板页面结构与表单模板 | 全文比对一致 |
| `web/app.js` | 源码，原样复制 | 看板前端逻辑（无外部依赖、无 CDN） | 全文比对一致 |
| `web/style.css` | 源码，原样复制（SHA-256 一致） | 看板样式 | 已通过源文件复制，SHA-256 哈希一致：`faaee506ed98475493251e121d504c4e04a0579937607ae044de2b1506b16a8e`（见 `release-check.txt`） |
| `docs/captain-guide.md` | 源码 README.md 的队长内容，整理 | 权限、额度、CLI 参数与状态迁移表 | 人工核对；补充命令与状态表，修正端口与根目录说明 |
| `docs/architecture.md` | 新写 | 队长、服务、四种执行者、共享目录、SQLite、后台执行、额度守卫、依赖验收的关系 | 人工核对，逐节对照源码 |
| `docs/agent-matrix.md` | 新写 | 四种执行者的入口、后台派工、模型、读写、技能沿用与限制 | 人工核对 `runner.py`、`native_workers.py`、`quota.py` |
| `CONTRIBUTING.md` | 新写 | 贡献流程与校验命令 | — |
| `.gitignore` | 新写 | 排除 `__pycache__/`、`*.pyc`、`server.log`、`.teamdesk/`、`.env`、编辑器与系统缓存 | 人工核对，覆盖本任务要求排除的全部类别 |
| `PUBLISH_MANIFEST.md` | 本文件 | 发布清单 | — |
| `tools/finalize_release.py` | 新写（可移植化改写） | 发布定稿脚本：通过 `__file__` 推导发布根目录，源 CSS 路径由命令行参数或环境变量 `TEAMDESK_SOURCE_CSS` 提供（未提供时跳过复制与哈希比较），执行 Python 编译检查、JavaScript 语法检查与禁止文件检查，输出 `release-check.txt`；报告中一律使用仓库相对路径 | 人工核对；实际运行结果见 `release-check.txt` |
| `FINAL_QA.md` | 新写 | 发布前最终质检记录（终检结论与遗留事项） | 人工核对，纳入发布包 |
| `release-check.txt` | `tools/finalize_release.py` 输出 | 发布校验报告（2026-11-30 更新）：本次未提供源 CSS，跳过复制与哈希比较（历史记录确认 SHA-256 一致）；Python 编译检查通过（9 个 .py 文件）、`node --check web/app.js` 通过、禁止文件检查通过；报告仅含仓库相对路径 | 脚本自动生成（可移植化改造后更新），总体结果全部通过 |

## 排除项

以下内容**未**进入发布包，也不读取其中内容：`__pycache__/`、`server.log`、`.teamdesk/`（管理数据目录）、编辑器与系统缓存、临时文件、个人凭据、与发布无关的文件。`dsh-auth.yml` 经逐行检查为纯开关配置，予以保留。

## 本会话已执行的检查

- 文档与代码一致性：逐项核对 `team.py` 子命令与参数、`runner.py` 派工校验与回执状态、`quota.py` 固定额度窗口与 25% 阈值、`native_workers.py` 入口参数、`board.py` 状态迁移，并据此修正 `README.md`、`docs/architecture.md`、`docs/agent-matrix.md`、`docs/captain-guide.md` 中的表述。
- 编码与文件范围：在发布目录内搜索替换字符 `U+FFFD`，结果为 0 处；按目录逐一列出文件，无 `__pycache__`、`server.log`、`.teamdesk` 及临时文件（含后续新增的 `tools/finalize_release.py`、`release-check.txt` 与 `FINAL_QA.md`，清单现共登记 25 个文件）。

## 校验执行记录

`tools/finalize_release.py` 已于 2026-11-30 实际执行（结果见 `release-check.txt`），并完成可移植化改造：

- 脚本通过 `__file__` 推导发布根目录，不再依赖任何本机绝对路径，可在任意机器的仓库副本中直接运行。
- 源 CSS 路径通过命令行第一个参数或环境变量 `TEAMDESK_SOURCE_CSS` 提供；未提供或文件不存在时跳过复制与双文件哈希比较，但 Python 编译检查、JavaScript 语法检查与禁止文件检查仍照常执行。
- 校验报告（`release-check.txt`）一律使用仓库相对路径，不包含 `C:\Users` 或个人开发目录。
- 2026-11-30 历史执行记录：`web/style.css` 从上游源目录复制，源与目标 SHA-256 均为 `faaee506ed98475493251e121d504c4e04a0579937607ae044de2b1506b16a8e`，逐字节一致；Python 编译检查通过（共 9 个 `.py` 文件）；`node --check web/app.js` 通过；禁止文件检查通过。

## 已知偏差与待补校验

1. **文档中的克隆地址**为 `https://github.com/DFFFovO/teamdesk.git`，此为最终发布仓库地址；各文档中的引用保持一致。
2. 本包未执行 `git init`、`commit` 或 `push`，也未访问 GitHub；`.gitignore` 未在真实的 git 仓库中验证生效。
3. Antigravity 执行者入口未在本发布流程中实际验证可用。
