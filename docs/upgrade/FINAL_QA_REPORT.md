# TeamDesk 自举候选最终 QA

## 验收结论

候选源码和 Skill 已交付，完成 P0 至 P7 的主要实现与 Windows 回归。完整 Mock 自举验收、真实浏览器、真实执行入口及隔离迁移回滚均有实测证据。本次不建议立即正式切换。需要先核对远端 HEAD、验证仍缺少现场证据的运行能力，并复核实际项目的数据和授权。

候选分支 `candidate/self-hosting` 起点 `13c56d999f4a83fd068ce36f774951b0b22c9343`，来自本机干净发布仓库。GitHub 公开首页可访问，Git 直连无法校验远端 HEAD。现有 47631 稳定程序、Skill 与已有库保留。47634 使用字节核对过的 bootstrap 副本，开发与候选试验分别使用不同数据库和目录。独立测试服务 47633 已停止并保留试验数据。没有 Git 推送、正式发布或正式切换。

## P0 修复

- 状态机。统一合法转换和同事务审计，增加独立暂停、取消、返工和失败状态。原版 hold 错误实测可复现。候选幂等暂停、非法验收和旧库迁移回归通过。
- 产物。每轮唯一 UUID 与 SHA-256 快照用于交付和返工追踪。实际拒绝旧文件、空文件、JSON 半成品和结束后替换。可信期望哈希允许本轮验证无变化。
- 生命周期。任务期限、可选静默检测、手工取消和有界重试已接入真实 Windows Job。真实子孙进程回收、独立对照进程、服务进程退出重启均验证通过。
- 安装发现。程序、项目和数据可分开。中文、空格与方括号目录下实测诊断、安装、升级和卸载。用户修改保留。隔离测试使用了 `-SkipUserEnv`。
- 会话。只有同 Agent、同模型、受支持渠道及合法 ID 可以按派工原因有界恢复。答复、返工、失败与改派重建上下文。真实额度耗尽后的原生恢复尚未验证。

## P1 至 P7

- P1 Adapter、结构化回执和 SQLite 迁移已接入同一 runner。回执身份、必填字段、未知状态及外部声明经过校验，保留旧文本兼容。
- P2 DAG、原子认领、SQLite 资源锁、并发容量、独占目录、任务取消和异常恢复已验证。Git Worktree 没有内置自动创建入口。
- P3 自动和手动路由、依据、备用执行者、订阅窗口、保留比例和任务预算已接入。生产默认只自动信任经验证的订阅或已配置授权的免费路线。
- P4 五类 Project Memory、来源及信任与最小上下文已实现。自举演练验证记忆跨执行者传递。
- P5 运行文件、可信工程命令、人工语义三层已接入。隔离目录的越权变更会阻止交付，共享目录实际访问依赖 Agent 沙箱。
- P6 九个引用逐项链接。静态校验和 WorkBuddy 文本前向推演通过检查。真实运行时的自动触发与系统级 Skill 注册未测试。
- P7 浏览器完成实际建项目、建单、项目暂停和恢复、取消。CLI、结构化日志与 SQLite 事件可追溯项目、任务和运行。

## 真实执行者及实际贡献

- Codex Plus。bootstrap #2 交付 Windows 进程管理及 12 项测试，#13 交付回执和 11 项原始测试。队长逐项复跑并对接最终协议。candidate #1 真实只读冒烟复述输入，与原文匹配后验收。运行 `03427dd3-762e-426e-9a92-270de3a5c769`，原生回执 63,687 输入、551 输出 token。
- WorkBuddy。bootstrap #1、#14、#15 分别写出路径与安装、9 项调度测试和 Skill 前向测试。旧 bootstrap 三次 JSON 解码失败，卡片保留需处理，队长分开复验实际文件。candidate #4 同一免费模型原生回执成功，输出与输入一致。运行 `4a4ce6b5-67f3-4d6d-930f-800003185347`，原生回执 19,577 输入、484 输出 token。
- Antigravity。bootstrap #1 首轮返回了用量，缺少声明文件。candidate #2 真实读取正确，嵌入的结构化回执字段不合法。队长将原卡记录为返工，增加了嵌入式回执拒绝回归。修正后 candidate #3 通过纯文本兼容方案复跑及验收，运行 `0169739d-a9c9-4eb8-905f-c24486607b2d`，原生报告合计 16,343 token。
- DeepSeek Harness。确认桌面应用 0.2.2.0 及本机原生入口可发现。当前账户配置里存在计费未核实的自定义线路，本轮没有调用模型。历史旧版看板记录也没有计入本轮候选验收。
- 队长。提供基线、接口与状态机，实现运行和模块集成、隔离调度、路由、上下文、验收、看板，并核对实际交付、测试、迁移及打包。

## 测试与证据

- 现有版本 Python/Node 静态检查通过，旧仓库没有发现单元用例。候选运行 `python -B -m unittest discover -s tests -q`，86 项全部通过。最终一轮耗时约 21 秒。Python 38 个源文件语法检查、`node --check web/app.js`、`git diff --check` 和 Skill 静态校验通过。
- Windows 真进程测试与 Mock Agent 测试分别运行。Mock 自举包含三个不冲突任务同时执行、重叠写入拒绝、超时、自动备用接管、记忆、独占交接、可信工程验收和队长最终确认。Mock 结果没有进入上述原生 Agent 验收记录。
- 隔离服务异常终止后回收 Mock Windows 进程，重启保存 interrupted 证据、释放锁。旧 SQLite 数据演练从 Schema 0 迁移至 5，完整性检查通过，1 个任务与 2 条交接保留，源库 SHA-256 不变。同一备份恢复的 Schema 0 副本经旧看板模块读取成功。
- 迁移首轮发现工具未设置 SQLite Row 映射，修复后重新迁移并校验。回滚首次读取在限制沙箱下无法探测 DSH，改用桌面账户运行旧版只读接口后通过。更早失败及修复分别见各阶段报告。
- 基准三轮、每轮三个相同 Mock，旧版总耗时中位数 2.148 秒，候选 0.887 秒，峰值并行从 1 到 3。候选包含运行与审计，SQLite 大小从 12,288 到 53,248 字节。真实多 Agent 总时间、真实费用及恢复 RTO 未测量，详见性能报告。

## 未完成的现场验证与切换条件

- 核对 GitHub 远端 HEAD 与当前候选基线的差异，合并需要保留的远端更新后再跑回归。
- 在核实 DSH 计费身份后完成实际候选运行。进一步验证 Codex 真实额度恢复、Linux 进程分支和 Skill 原生自动触发。当前未做工作账户真实数据迁移。
- 原生沙箱与共享目录权限需要按实际应用复查。同步备份正式程序、Skill、运行配置与数据库，再演练一次正式回滚。
- 运行目录中的 47632 初始失败探针副本曾因沙箱身份权限无法结束，端口未用于验收和派工。稳定 47631、派工 47634、候选验证 47633 互相独立。
- 远端核对与上述现场验收完成后，再由用户决定是否正式切换。

## 变更文件

以下清单由候选分支相对本地基线的 Git 状态生成。源码打包排除运行数据、日志、缓存、用户配置和 Git 元数据。

- `adapters.py`
- `artifacts.py`
- `board.py`
- `CHANGELOG.md`
- `context_builder.py`
- `docs/captain-guide.md`
- `docs/upgrade/AGENT_ADAPTER_SPEC.md`
- `docs/upgrade/ARCHITECTURE_CURRENT.md`
- `docs/upgrade/ARCHITECTURE_TARGET.md`
- `docs/upgrade/BASELINE_AUDIT.md`
- `docs/upgrade/DATABASE_MIGRATION.md`
- `docs/upgrade/FINAL_QA_REPORT.md`
- `docs/upgrade/MIGRATION_GUIDE.md`
- `docs/upgrade/P0_STABILITY_REPORT.md`
- `docs/upgrade/P1_ADAPTER_REPORT.md`
- `docs/upgrade/P2_SCHEDULER_REPORT.md`
- `docs/upgrade/P3_ROUTER_REPORT.md`
- `docs/upgrade/P4_CONTEXT_REPORT.md`
- `docs/upgrade/P5_VERIFIER_REPORT.md`
- `docs/upgrade/P6_FORWARD_TEST.md`
- `docs/upgrade/P6_SKILL_REPORT.md`
- `docs/upgrade/P7_OBSERVABILITY_REPORT.md`
- `docs/upgrade/PERFORMANCE_REPORT.md`
- `docs/upgrade/PROJECT_MEMORY_SPEC.md`
- `docs/upgrade/QUOTA_POLICY.md`
- `docs/upgrade/RECEIPT_PROTOCOL.md`
- `docs/upgrade/RESOURCE_LOCK_SPEC.md`
- `docs/upgrade/ROLLBACK_GUIDE.md`
- `docs/upgrade/ROUTING_POLICY.md`
- `docs/upgrade/SCHEDULER_SPEC.md`
- `docs/upgrade/TASK_BOARD.md`
- `docs/upgrade/UPGRADE_PLAN.md`
- `docs/upgrade/VERIFICATION_SPEC.md`
- `instance_lock.py`
- `lifecycle.py`
- `native_workers.py`
- `project_memory.py`
- `quota.py`
- `README.md`
- `receipt.py`
- `redaction.py`
- `router.py`
- `run_workspace.py`
- `runner.py`
- `runtime_config.py`
- `scheduler.py`
- `server.py`
- `session_policy.py`
- `skills/teamdesk/references/context-management.md`
- `skills/teamdesk/references/permissions.md`
- `skills/teamdesk/references/quota-management.md`
- `skills/teamdesk/references/recovery.md`
- `skills/teamdesk/references/review-rules.md`
- `skills/teamdesk/references/routing.md`
- `skills/teamdesk/references/scheduling.md`
- `skills/teamdesk/references/self-hosting.md`
- `skills/teamdesk/references/task-decomposition.md`
- `skills/teamdesk/SKILL.md`
- `store.py`
- `task_state.py`
- `team.py`
- `tests/test_artifacts.py`
- `tests/test_candidate_cycle.py`
- `tests/test_lifecycle.py`
- `tests/test_parallel_dispatch.py`
- `tests/test_receipt_protocol.py`
- `tests/test_recovery.py`
- `tests/test_runner_integration.py`
- `tests/test_runtime_config.py`
- `tests/test_scheduler.py`
- `tests/test_session_policy.py`
- `tests/test_skill_contract.py`
- `tests/test_task_state.py`
- `tools/benchmark_dispatch.py`
- `tools/migrate_data.py`
- `tools/teamdesk-install.ps1`
- `verifier.py`
- `web/app.js`
- `web/index.html`
