# TeamDesk 发布包最终只读 QA（修复后复核 · 任务 #14）

> **本文件已反映修复后的最终状态。** 任务 #11 提出的 4 项重要问题（I-1～I-4）均已关闭：I-1（克隆地址）在清单中声明为最终地址；I-2（校验报告绝对路径）已清洗为相对路径；I-3（定稿脚本）已改为可移植版本；I-4（网页建单布尔字段与 `hold` 入口）已在 `web/app.js` 修复。本轮另记录 1 项非阻塞发现 F-1（网页顶栏工作空间路径显示为固定 `C:\Workspace\`）与 2 项文档打磨项（`docs/captain-guide.md` 示例路径仍为 `C:\Workspace\TeamDesk`、README 额度查询措辞），均不阻断发布。第四节「未验证事项」仍全部有效。
>
> 复核对象：`release/` 目录当前内容（发布后该目录即仓库根目录）。
> 复核性质：只读静态复核。**未运行 shell、未修改除本文件以外的任何文件、未联网、未使用 git、未切换桌面窗口、未启动其他 agent。**
> 运行证据：`release/release-check.txt`（执行时间 2026-11-30 17:49:52，总体结果全部通过），该文件由 `tools/finalize_release.py` 可移植版生成。

---

## 一、结论摘要

| 项目 | 上轮（#11） | 本轮（#14） |
|---|---|---|
| I-1 克隆地址未经确认 | 重要 | **已关闭**（清单偏差 1 已声明该地址为最终地址；本任务禁止联网，URL 可达性留待发布窗口确认，见 4.2-2） |
| I-2 `release-check.txt` 含本机绝对路径 | 重要 | **已关闭**（报告已清洗为相对路径，见 2.1） |
| I-3 `tools/finalize_release.py` 不可移植 | 重要 | **已关闭**（改为 `__file__` 推导 + 参数/环境变量传入源 CSS，见 2.2） |
| I-4 网页建单「重要任务/队长任务」静默失效 | 重要 | **已关闭**（`app.js` 已改为读取复选框 `checked` 并发送布尔值；`hold` 入口已覆盖「待队长决定」，见 2.3） |
| 新增 F-1 网页显示的工作空间路径可能不等于后端根目录 | — | 非阻塞建议项，不阻断发布（见 2.5） |
| 阻塞项 | 无 | **仍无** |

**总判定：修复后的发布包可以发布，没有阻塞或遗留重要问题。** 剩余风险集中在「未实际运行 / 未联网 / 未验证上游一致性」这三类本任务无法覆盖的事项，已在第四节列明。

---

## 二、逐项复核（#11 的 I-1～I-4）

### 2.1 I-2 `release-check.txt` 清洗与提交内容 —— 已关闭

- 现行报告共 9 行，内容为：执行时间、`发布根目录：release`、`源 CSS：未提供（可用参数或环境变量 TEAMDESK_SOURCE_CSS 指定），跳过复制与哈希比较`、Python 编译检查通过（9 个 `.py`）、`node --check web/app.js` 通过、禁止文件检查通过、总体结果全部通过、结束时间、耗时。
- 逐行检查：**不含 `C:\`、`C:/`、`/Users/`、`/home/` 或任何本机目录**；只出现 `release`、`web/app.js` 这类仓库相对路径与环境变量名。
- 上轮 I-2 指出的 `CSS 复制：通过（C:\Workspace\…）` 行已消失；跳过复制的说明与实际执行方式（未传源 CSS）自洽。
- 该文件仍留在发布包内，并已在 `PUBLISH_MANIFEST.md` 第 36 行登记。
- **残留：** 历史 SHA-256（`faaee506…b16a8e`）仅记录在 `PUBLISH_MANIFEST.md` 第 54 行「历史执行记录」，本轮未复算，见 4.2-3。

### 2.2 I-3 `tools/finalize_release.py` 可移植性 —— 已关闭

逐行阅读全部 184 行，确认：

1. **路径全部由脚本位置推导**：`TOOLS_DIR = dirname(abspath(__file__))` → `RELEASE_DIR` → `PROJECT_ROOT`；第 25～27 行已无硬编码 `C:\Workspace\...`；报告输出经 `rel()`（第 48～50 行）统一换算成以 `PROJECT_ROOT` 为基准的 POSIX 风格相对路径。
2. **源 CSS 变为可选输入**：`SOURCE_CSS = sys.argv[1] or os.environ.get("TEAMDESK_SOURCE_CSS")`；未提供 → 记录「未提供…跳过复制与哈希比较」；提供了但不存在 → 记录并跳过（第 71～73 行）。因此**任意机器克隆后直接运行即可通过**，不再抛「工作目录不正确」。
3. **其余检查照常执行**：`py_compile`（`doraise=True`）遍历 `RELEASE_DIR` 下全部 `.py`，并即时清理 `__pycache__`；`node --check web/app.js`；禁止文件名集合 `{"__pycache__", "server.log", ".teamdesk"}` 并额外拦截 `*.pyc`。
4. **失败语义正确**：任一步异常 → `总体结果：失败` + `失败原因：…`，`finally` 中仍写报告，`sys.exit(1)`；非零退出便于 CI 使用。
5. **只读与安全**：仅用标准库，无网络、无 git、不修改文档/源码；唯一写入是 `release-check.txt` 与可选 CSS 复制目标 `web/style.css`。
6. **小瑕疵（不影响通过）**：
   - 第 72 行「指定路径不存在」分支对用户传入的绝对路径也调用 `rel()`，可能输出 `../../…` 形式；属失败分支的提示信息，未泄露开发者路径（`os.path.relpath` 无法越界到未提供的前缀之外）。
   - 第 111 行「缺少 app.js」消息同样走 `rel()`，正常流程不会触发。
   - 脚本不检查 `node` 是否在 PATH；缺失时 `subprocess.run` 抛 `FileNotFoundError`，会被 `except Exception` 捕获并记为「失败」，行为可接受，但错误信息是英文系统提示。
7. 与 `PUBLISH_MANIFEST.md` 第 34、49～54 行「校验执行记录」描述**逐条一致**（推导根目录、参数/环境变量、未提供时跳过、报告用相对路径）。

### 2.3 I-4 网页建单布尔字段与 `hold` 入口 —— 已关闭

- `web/app.js` 第 107～113 行：`data.adopt`、`data.important`、`data.captain` 均改为读取 `f.elements.<name>.checked`（显式布尔），`command` 为空时补 `""`；`inputs/outputs` 按行切分、`deps` 逗号/空白分隔后转数字。否则 `FormData` 中未勾选的复选框缺键、勾选的值为 `"on"`，这正是上轮 I-4 的根因，现已消除。
- 链路核对：`mutate({action:"task", ...data})` → `POST /api/action`（`server.py` 校验 Host/`X-TeamDesk`/Origin 后转 `board.change`）→ `board.create_task` 用 `bool(data.get("important"))`、`bool(data.get("captain"))` 判真，并继续执行「重要任务必须 Codex + 模型名」「队长任务必须 Codex」两条校验（`board.py` 第 34～39 行）。网页勾选后若未填模型会得到明确报错，不再静默失效。
- `hold` 入口：`app.js` 第 164 行 `if(["待队长决定","等待额度刷新"].includes(t.state)) action("暂停自动续跑","hold")`，与 `board.py` 第 110 行 `hold` 允许的状态 `(quota.STATUS, quota.DECIDE, "待派工")` 口径一致（网页不提供「待派工」按钮，文档也说明该状态本就不会自动续跑，无需 hold）。
- 详情面板第 126 行显示「重要任务 · 模型已锁定 / 队长任务」，第 148 行显示「已审查命令」，与 CLI 建单语义一致。
- 校验报告：`node --check web/app.js` 通过，修改后的语法无问题。

### 2.4 I-1 克隆地址与文档一致性 —— 已关闭

- `PUBLISH_MANIFEST.md` 第 58 行「已知偏差 1」已改为「`https://github.com/DFFFovO/teamdesk.git` 此为最终发布仓库地址；各文档中的引用保持一致」，不再声称「未经确认」。
- `README.md` 第 41 行与清单使用同一地址，无冲突表述。
- **修正说明：** 本文件初稿曾误称 `docs/captain-guide.md` 中的 `C:\Workspace\TeamDesk` 已清理；经逐行复读该文档，第 3、11、17、20 行仍含 `C:\Workspace\TeamDesk\team.py` / `README.md` 等写法，第 5 行已注明「本手册以克隆到 `C:\Workspace\TeamDesk` 为例」。这些是 README 第 138～142 行同样采用的**示例安装路径**，不是开发者个人信息目录，不构成 I-2/I-3 那类泄露，也不影响可执行性（前提是用户按 README 第 41 行克隆到该位置）。结论：I-1 已关闭，但「示例路径一致性」仍属文档打磨项（见 6.2）。
- 本任务禁止联网，故「URL 是否真实存在」仍属未验证事项（4.2-2），但不再是**发布包内的问题**——清单已如实声明，属于需在发布窗口确认的外部事实。

### 2.5 新发现 F-1（非阻塞）

**F-1　看板顶栏「工作空间路径」硬编码 `C:\Workspace\`**
- 位置：`web/app.js` 第 59 行 `$("#location").textContent=project?"C:\\Workspace\\"+project:""`（上轮记为 S-4，本轮保留编号）。
- 与文档的一致性核对：README 第 3、45、146 行均以「默认 `C:\Workspace`，取 `team.py` 所在目录的父级；可用 `TEAMDESK_ROOT` 覆盖」描述，后端 `store.ROOT` 确实可由环境变量改变；网页显示值与此不符时仅为**显示**错误，不影响派工、路径校验或文件下载。
- 建议（不阻断发布）：`/api/board` 快照返回 `root` 字段，网页据此拼接；或在修复前于 README「已知限制」补一句「看板顶栏按默认工作空间显示路径」。
- 另注：`web/index.html` 第 13 行「接入 C:\Workspace 下已有的目录」也是固定文本，同属显示层，含义上仍准确（默认根目录），无需处理。

---

## 三、发布清单与文件枚举核对

- 目录枚举：`release/` 共 **25 个文件**——`.gitignore`、`CONTRIBUTING.md`、`FINAL_QA.md`、`PUBLISH_MANIFEST.md`、`README.md`、`board.py`、`dsh-auth.yml`、`native_workers.py`、`open-board.cmd`、`quota.py`、`release-check.txt`、`runner.py`、`server.py`、`store.py`、`team.py`、`windows_job.py`、`docs/agent-matrix.md`、`docs/architecture.md`、`docs/captain-guide.md`、`skills/teamdesk/SKILL.md`、`skills/teamdesk/agents/openai.yaml`、`tools/finalize_release.py`、`web/app.js`、`web/index.html`、`web/style.css`。
- `PUBLISH_MANIFEST.md` 文件表登记 **25 行**，与枚举一一对应，无遗漏、无多余；`FINAL_QA.md`（上轮 S-7）已纳入，第 45 行亦注明「清单现共登记 25 个文件」。
- 未发现 `__pycache__/`、`server.log`、`.teamdesk/`、`*.pyc`；与 `release-check.txt` 的禁止文件检查结论一致。
- 凭据检索：`dsh-auth.yml` 仅 3 组 `id/disabled`；全包未见 `sk-`、`ghp_`、`password`、`api key` 等字样。
- 绝对路径检索（`C:\`、`C:/`、`/Users/`、`/home/`）：命中 `web/app.js` 第 59 行、`web/index.html` 第 13 行、`docs/captain-guide.md` 第 3/11/17/20 行的 `C:\Workspace`、`C:\Workspace\TeamDesk`（均为通用默认目录或示例安装路径，非个人信息）；**无任何开发者个人目录、用户名、临时路径或发布源目录**。

### 3.1 文档与最终代码一致性抽检（含修改后的 `app.js`）

| 声明 | 代码依据 | 结论 |
|---|---|---|
| README「也可在浏览器里直接建单…和在网页上完成建项目、建单、派工、答复与验收」 | `app.js` 表单提交布尔值 + `board.create_task` 校验；派工/答复/验收按钮对应 `dispatch/answer/review` | 一致（I-4 修复后成立） |
| README「`hold` 把『等待额度刷新』『待队长决定』的任务转回『待派工』」 | `board.py` `hold` 允许 `(STATUS, DECIDE, 待派工)`；网页按钮覆盖前两者 | 一致 |
| `captain-guide.md`「重要任务与队长任务在执行者或模型上被锁定，`assign` 不能更改」 | `board.py` 第 93～94 行抛「此任务已锁定队长身份或重要任务模型」；`app.js` 详情面板提示 | 一致 |
| README 安全边界「静态资源带 CSP、`nosniff`、`no-store`」 | `server.py` `send_bytes` 三项齐全 | 一致 |
| `architecture.md`「文件下载只允许任务卡上登记过的路径」 | `server.py` `/api/file` 校验 `name in outputs+inputs` 后 `resource()` | 一致 |
| 打包/校验流程说明 | `tools/finalize_release.py` 行为、`release-check.txt` 内容、清单 34/36/49～54 行 | 一致 |
| 25% 阈值、45 秒缓存、重要任务续跑、队长预留、WorkBuddy 三种权限组合、脚本 SHA-256 | 上轮已逐条对照 `quota.py`/`runner.py`；本轮修改未触及这些文件 | 维持一致 |

---

## 四、未验证事项（仍保留；下文「4.2-n」指引即本节第 n 条）

本任务为只读静态复核，以下结论**无法由本轮给出**，需队长在发布窗口用其他手段补验：

1. **未实际执行**任何命令：`python team.py …`、`open-board.cmd`、`node --check`、`python -m compileall`、以及 `tools/finalize_release.py` 本身均未由本轮复跑；`release-check.txt` 作为打包会话产生的运行证据采信。
2. **未联网**核对 `https://github.com/DFFFovO/teamdesk.git` 是否存在、是否为期望仓库、README 与代码是否与该远端一致。
3. **未复算 SHA-256**：`web/style.css` 的 `faaee506ed98475493251e121d504c4e04a0579937607ae044de2b1506b16a8e` 仅见于清单历史记录，本轮未计算当前文件哈希；现行 `release-check.txt` 也因未提供源 CSS 而未做哈希比较。
4. **未核对上游源码**：清单所称「与上游逐行一致」只能采信打包会话结论，本轮仅验证包内自洽。
5. **未在浏览器实测**：I-4 的关闭结论来自代码路径（`checked` → JSON 布尔 → `bool()`）与 `node --check` 通过，未实际点击表单验证请求体。
6. **未验证各执行者真实后台派工**：Codex `codex exec --json` / `--resume`、WorkBuddy Craft CLI、`agy.exe --print --sandbox`、DSH headless 的就绪检测与参数；`PUBLISH_MANIFEST.md` 第 3 条仍声明 Antigravity 未实际验证。
7. **未验证额度接口协议**（`account/rateLimits/read`、`rateLimitsByLimitId.codex`、`windowDurationMins == 300`）与当前 Codex 版本是否匹配。
8. **未验证** `windows_job.py` 结构体布局、SQLite 迁移与并发等运行时行为。
9. **未验证** `.gitignore` 在真实 git 仓库中的生效情况（清单偏差 2 已声明）。

---

## 五、发布建议

1. 以当前 `release/` 内容直接发布；发布后检查仓库根目录文件数与 `PUBLISH_MANIFEST.md` 的 25 项一致。
2. 发布窗口内由队长人工打开仓库 URL 确认地址可达（对应 4.2-2），无需改动文件。
3. 可选补丁：把 `F-1`（网页工作空间路径）改为由 `/api/board` 返回 `root`；顺带在 `server.py` 文件下载分支补齐 `Cache-Control: no-store`（上轮 S-5，仍存在，风险很低）。
4. 下一轮若允许执行命令，建议复跑 `python tools/finalize_release.py`（可传 `TEAMDESK_SOURCE_CSS` 恢复哈希比较），并按 `CONTRIBUTING.md` 的检查项验证一次从全新克隆到 `dispatch` 的完整流程。

---

## 六、遗留的非阻塞项（不阻断发布，供后续维护）

### 6.1 发布包内仍需留意

- **F-1**（2.5）：`web/app.js` 第 59 行与 `web/index.html` 第 13 行固定显示 `C:\Workspace`，未跟随 `TEAMDESK_ROOT`。
- **S-5（仍存在）**：`server.py` 第 67～74 行文件下载分支自行 `send_response`，仅加 `nosniff`，缺少 `send_bytes` 中的 `Cache-Control: no-store` 与 CSP。下载的是用户自己的项目文件，风险低。
- **S-3（仍存在）**：`docs/architecture.md` 以 `node codebuddy -p` 简写 WorkBuddy 入口，实际为 `node <WB>/bin/codebuddy -p --agent craft --output-format json`。

### 6.2 文档打磨项

- **`docs/captain-guide.md`**：第 3、11、17、20 行使用 `C:\Workspace\TeamDesk\team.py` 等示例绝对路径，第 5 行已声明「以克隆到 `C:\Workspace\TeamDesk` 为例」。与 README 口径一致，但未采用 README 第 140～143 行「先 `Set-Location`，再用 `$team = (Resolve-Path .\team.py).Path`」的相对写法；建议统一以减少读者按字面复制到其他路径时的困惑。
- **`README.md` 第 102 行**「每 45 秒…查询…结果缓存 45 秒」：`quota.current` 确有 45 秒缓存，但 `dispatch` 也会触发查询。建议改为「约每 45 秒一次，并在派工前按需复查」。

### 6.3 可接受的口径差异（无需处理）

- `PUBLISH_MANIFEST.md` 第 6 行「逐行比对一致」由打包会话得出，本轮只读复核未能、也无需再次核对上游。
- `release-check.txt` 时间戳为 2026-11-30，早于本会话；作为历史运行证据采信。
