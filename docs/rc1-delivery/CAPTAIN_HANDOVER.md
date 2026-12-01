# TeamDesk RC1 队长交接（路线预检阻断）

## 恢复点

- `work/rc1/projects/teamdesk-rc1` 是从 P8.1 ZIP 校验提取的候选工作树。`work/rc1/control/P81_FROZEN_TREE.json` 是冻结清单，`work/rc1/control/RC1_SCOPE.json` 记录项目、版本、基线、任务、范围和实际 run。
- 旧项目历史库只读查验。RC1 看板使用 47639，数据根 `work/rc1/data`。合成探针使用独立 47640，数据根 `work/rc1/probes/data`。两套实例均已停止，任务库无活动 run。恢复时以原 `TEAMDESK_HOME` 配置启动旧候选引擎，并使用对应的 `TEAMDESK_ROOT`、`TEAMDESK_DATA` 和隔离端口。
- A #1、B #2、C #3 尚未启动。D #4 运行一次，状态需处理。先用 `wait-summary` 读取该单卡，原生运行记录与 SHA 见 [真实贡献](RC1_REAL_CONTRIBUTION_REPORT.md)。探针 #1 已完成代码与测试，回执无效，保持待验收。

## 接续顺序

持续目标已明确授权最小本地接管。先读 [本地修复验收](RC1_FINAL_REPORT.md)、[分级准入](RC1_MODEL_PROVIDER_MATRIX.md) 和 work/rc1/control/PROVIDER_KNOWLEDGE.md。探针、解析、调度、发布门已产生本地改动。Hy4 的历史响应已只读复核并记录转换，原始 run 仍待验收。下一步核验批准的 WorkBuddy 账户与实际网关和隔离执行能力，然后优先验证 DeepSeek；阶段 0 和历史 Hy4 探针无需重跑。

1. 用户已批准在五个指定 WorkBuddy 模型范围内传输最少必要源码。`work/rc1/control/RC1_ALLOWED_FILES.json` 记录待用的窄范围和共享文件顺序。原卡清单输入为 34–37 个文件，未按新授权直接复用。Trae CN Max 排除在本轮授权之外。
2. 五条路线均已完成 Level 0，当前均不可发起 Level 1。恢复需取得具备适用 CLI 权益的已授权账号、实际积分封顶与耗尽拒绝、无额外计费、端到端无未授权回退和 OS 文件隔离证据。当前未连接到 Docker 引擎。首个独立合成探针负责取得原生模型、读写、测试、回执及指纹。历史 Hy4 原始产物和回执已按原样保留，确定性复验通过，run 仍待验收。[逐路线预检](RC1_MODEL_PROVIDER_MATRIX.md)
3. 核验每张卡的工作树差异、真实模型、工程结果和语义审批。自动启动路线尚无回退锁，保持手工受控。P0 修复、整树复验和包核验完成后更新七份报告，提交用户审批。

当前仅有 NO-GO 离线候选，没有发布门放行记录。看板、构建和运行数据留在候选源码树外。

本次继续入口为 work/rc1/control/RC1_PROGRESS.json。340 项 Windows 测试中 338 通过、2 跳过。118 个文件的离线 ZIP、SOURCE_MANIFEST.json 和 SHA256SUMS.txt 已交叉验证。真实运行等待具备 CLI 权益的现有账户授权、真实费用边界与隔离后端。Magpie 可限制短期密钥的模型和账户，金额估算不能证明费用封顶。外部工程契约在 work/rc1/external-rehearsal/CONTRACT.md。旧 D 运行和历史 Hy4 探针保留。

外部工程已通过候选看板接入为“库存报告演练”。使用 work/rc1/rehearsal-board/projects 和 work/rc1/rehearsal-board/data，端口 47639。任务 1 解析、任务 2 汇总，任务 3 依赖 1 和 2。三张卡均待派工，调度关闭，无 run。启动前置检查和重启恢复证据见 work/rc1/control/REHEARSAL_PREP.json。恢复时保留原卡及任务库。真实路线验证通过后按现有依赖派工。
