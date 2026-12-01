# 贡献指南

## 语言与风格

- 所有说明、交接记录、提交信息和代码注释使用简体中文。
- 遵循现有代码风格：单文件职责清晰、无外部依赖（仅 Python 标准库）、web 端原生 HTML/CSS/JavaScript。

## 开发环境

1. Windows 10/11，Python 3.11+。
2. 克隆仓库到任意目录；服务默认以 `team.py` 所在目录的父级作为工作空间根（可用 `TEAMDESK_ROOT` 覆盖），端口默认 47631（可用 `TEAMDESK_PORT` 覆盖）。

## 修改流程

1. 修改前先运行 `python team.py open` 确认当前版本可用，作为回归基准；改动派工、额度或权限相关代码时，先停掉正在执行的任务。
2. Python 改动后运行语法检查：`python -m compileall -q .`（或 `python -m py_compile team.py board.py server.py store.py runner.py quota.py native_workers.py windows_job.py`）。
3. web 改动后运行 JavaScript 语法检查：`node --check web/app.js`。
4. 检查文档与代码一致：新增或修改 `team.py` 参数、`board.py` 状态迁移、`runner.py` 派工校验时，同步更新 `README.md`、`docs/captain-guide.md`、`docs/architecture.md`、`docs/agent-matrix.md` 与 `PUBLISH_MANIFEST.md`。
5. 涉及派工、额度、权限的改动，用一个测试项目走完「建项目 → 建单 → 派工 → 验收」全流程再提交。
6. 不要提交：`.teamdesk/`、`server.log`、`__pycache__/`、个人凭据或任何项目实际数据（`.gitignore` 已覆盖，提交前仍请用 `git status` 复查）。

## 安全相关改动

- 看板的 Host / `X-TeamDesk` / Origin 校验、CSP、路径校验（`store.resource`）与 Job 对象回收是关键防线，修改时说明理由并补充验证步骤。
- `dsh-auth.yml` 只能包含组件开关；不要在其中写入令牌、密钥或个人账号信息。

## 提交规范

- 一次提交只做一件事，说明写清「改了什么、为什么」。
- 文档与代码同步更新：改入口参数必须同步 README、docs/captain-guide.md、docs/agent-matrix.md 与 PUBLISH_MANIFEST.md。

## 报告问题

描述包含：复现步骤、看板上任务卡的状态与回执、`server.log` 中相关片段（注意先去除敏感信息）。
