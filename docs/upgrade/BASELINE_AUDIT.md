# 阶段零基线审查

## 来源与运行隔离

- 源仓库 `DFFFovO/teamdesk` 的公开首页可读。本机发布仓库在 `C:\Workspace\teamdesk-release\release`，`main` 工作树干净，唯一可见提交为 `13c56d999f4a83fd068ce36f774951b0b22c9343`，无 HEAD 标签。Git 直连 GitHub 失败，远端 HEAD 未核实。候选分支 `candidate/self-hosting` 从此本机只读来源独立克隆。
- 已安装版本在 `C:\Workspace\TeamDesk`，目录无 Git 元数据。八个核心 Python 模块与本机发布仓库哈希一致。两处 README 和 `web/app.js` 版本有差异，candidate 以仓库版本为准。
- 既有服务运行于 47631。自举使用相同核心与静态资源的独立 bootstrap 副本，12 个文件逐一核对 SHA-256，端口 47634。开发任务使用新的 candidate 看板数据库。隔离测试端口预留 47633，测试项目与日志放在 `work/candidate-runtime`。既有项目和数据库未移入候选环境。
- 快照只返回 CLI 是否可发现。以桌面账户运行的隔离 bootstrap 能发现 Codex、WorkBuddy、Antigravity 和 DeepSeek Harness。Python 3.13.11，Node 24.15.0，Codex CLI 0.171.0-alpha.13.2，WorkBuddy CLI 2.115.0，Antigravity 1.5.20，DeepSeek Harness 桌面 0.2.2.0。沙箱账户读取 DSH 入口会失败，因此隔离 bootstrap 使用桌面账户运行。
- 既有看板存在四种执行者先前完成的任务，属于历史证据。本次登录、计费、模型及执行验证按实际派工另记。隔离 bootstrap 曾读到 Codex 五小时窗口剩余 90%。原服务快照可同时含剩余数与残留错误，源码更新缓存时未清理失败字段。每周窗口和订阅身份另核对。

## 现有测试基线

- Python 编译检查退出码 0，覆盖八个核心顶层文件和 `tools`。
- `node --check web/app.js` 退出码 0。
- `python -m unittest discover -v` 退出码 5，发现 0 项测试。现有 `FINAL_QA.md` 是历史静态报告，`release-check.txt` 是历史语法检查记录。

## P0 源码复核

1. `board.change()` 中 `hold` 实际转入 `quota.DECIDE`。README、架构说明与队长手册写的是转入待派工。其他状态更新分散在人工操作、后台派工、额度和启动恢复。
2. `runner.run()` 和 `board.change(review)` 使用 `runner.missing()`，只判路径、文件存在和非空。无运行标识、文件内容基线、交付来源记录和回执指纹。
3. 非 Codex 通过阻塞式 `subprocess.run` 启动。Codex 特殊额度场景能按 PID 处理在册进程，服务级 Windows Job 管理整体后代。缺少任务级超时、取消以及可靠的运行结果分类。
4. `TEAMDESK_ROOT` 与 `TEAMDESK_PORT` 已可配置，`store.HOME` 随脚本位置推导。安装 Skill 固定入口，README 的 `Copy-Item -LiteralPath` 带 `*`，看板路径也固定。服务日志写入程序目录。
5. `runner.invocation()` 依赖非空 session 字段决定 Codex 是否恢复。答复、返工和同执行者重派可能保留会话字段。其他执行者每轮重建上下文，只携带约八条历史。


补充核对确认本机订阅为 ChatGPT Plus。首次独立核对五小时剩余 89%、每周剩余 67%。旧行为探针也从暂存卡验证原版 hold 转入待队长决定，预存非空文件可在无本轮证据时通过验收。
