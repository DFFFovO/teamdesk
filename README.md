# TeamDesk

TeamDesk 是面向个人开发者的本地多 Agent 调度工作台。队长可通过 CLI、回环看板及 Codex Skill 为 Codex、WorkBuddy、Antigravity 和 DeepSeek Harness 拆解、派工、跟进和验收共享项目。

## 开始

RC1 离线候选仅支持本地看板、建单与验收流程演练。当前执行后端没有通过账户、费用、回退和文件隔离核验，原生派工保持禁用。使用隔离端口和独立数据目录验证候选。

使用 Windows 10/11 和 Python 3.11 或更高版本。按需安装且登录对应原生 Agent。WorkBuddy 还需 Node.js。克隆到任意路径，在程序目录运行：

```powershell
python team.py doctor
python team.py start
python team.py board
```

看板默认 [127.0.0.1:47631](http://127.0.0.1:47631)。也可用 `python team.py open` 或 `open-board.cmd` 打开。环境变量 `TEAMDESK_HOME` 供 Skill 发现入口，`TEAMDESK_ROOT` 选择项目工作区，`TEAMDESK_DATA` 选择独立运行目录，`TEAMDESK_PORT` 选择回环端口。默认每项目继续使用 `.teamdesk/board.db`。程序、项目、独立数据可以位于不同目录。

安装 Skill 使用 `tools/teamdesk-install.ps1 -Mode Doctor` 检测，再按需选择 Install、Upgrade 或 Uninstall。脚本保留用户改写的已登记文件，并拒绝覆盖来源不明的已有 Skill。隔离测试使用 `-SkillTarget` 和 `-SkipUserEnv`。

## 派工和验收

```powershell
python team.py project 示例
python team.py task 示例 --title "核对实验数据" --brief "读取并核对原始数据" --agent Codex --timeout 120
python team.py dispatch 示例 1
python team.py wait-summary 示例 1
python team.py review 示例 1 "已核对回执与实验记录"
```

任务可声明输入输出、依赖、读取及写入范围、时限、重试、优先级、能力、预算、隔离模式和工程验收。查看 `python team.py task --help` 获取实际参数。只有队长语义验收会标记完成。候选区分待派工、执行中、待答复、需处理、暂停、额度等待、待队长决定、待验收、返工、完成、失败与取消。

每项目默认串行。明确工作边界后可配置并行上限，开启自动队列。资源锁负责事务和调度，原生执行者权限负责访问限制。自动路由依赖明确的免费或已验证订阅计费来源。任务级预算基于已返回用量，无法获取时报告未知。独占运行目录可复验并交接声明产物。

## 文档与验证

- [队长手册](docs/captain-guide.md)
- [候选架构](docs/upgrade/ARCHITECTURE_TARGET.md)
- [Agent Adapter](docs/upgrade/AGENT_ADAPTER_SPEC.md)
- [迁移](docs/upgrade/MIGRATION_GUIDE.md)和[回滚](docs/upgrade/ROLLBACK_GUIDE.md)
- [最终 QA 与剩余风险](docs/upgrade/FINAL_QA_REPORT.md)

```powershell
python -B -m unittest discover -s tests -v
node --check web/app.js
```
