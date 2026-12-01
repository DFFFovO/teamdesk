# P8 实际贡献

证据优先使用 TeamDesk 运行记录、原生 Agent 实际响应、成功文件写入调用、隔离目录 SHA-256、队长独立测试和语义审查。派工记录或文件存在均不能独立证明开发贡献。WorkBuddy 路线为 `workbuddy/hy4flash-free`，Provider `workbuddy`。Antigravity #2 有同模型生成证据。DSH #4 缺少模型调用证据。

| 卡 | 实际执行 | 真实写入 | 验收记录 |
|---|---|---|---|
| #1 A1 委派守卫 | WorkBuddy | `delegation.py`、`tests/test_delegation_policy.py` | 原生会话 `117fb914-97c4-455b-b106-3481d991e6bb`。逐字节合入，独立通过。原卡回执失败。 |
| #2 C1 模型策略 | Antigravity | 两个声明交付均缺失 | 有真实调用，无开发交付。 |
| #3 B 回执与产物 | WorkBuddy | `runner.py`、`delivery_evidence.py`、`tests/test_delivery_evidence.py` | 原生会话 `9546233c-ded4-4339-bd9b-cac8354e0bc1`。与 #6 合并通过。 |
| #4 C1a 模型策略 | DeepSeek Harness | 无 | 原生启动失败，必需插件未激活。实际模型及用量 UNKNOWN。 |
| #5 D1 贡献统计 | WorkBuddy | `contribution.py`、`tests/test_contribution.py` | 15 项测试通过。池外、未知 Provider 和证据类型缺陷待返工。 |
| #6 B1 取消测试 | WorkBuddy | `tests/test_delivery_evidence.py` | 仅回归测试修正，随 B 通过。原生会话 `4dd8d813-1fd6-4812-90b3-56cf3d79994e`，原卡回执失败。 |
| #7 E Skill | WorkBuddy | 主 Skill 加六份引用 | 7 个文件原生写入成功、SHA-256 匹配，候选按需加载检查通过。原生会话 `ee64cdd9-3d5f-4885-85ef-2e061934e20b`。 |
| #8 C1b 模型策略 | WorkBuddy | `model_policy.py` 初稿 | 未合入，有费用判定缺陷。 |
| #9 C2 原生身份 | WorkBuddy | `native_identity.py`、`tests/test_native_identity.py` 初稿 | 有失败测试，未合入。 |
| #10 A2a 持久化与验收 | WorkBuddy | `store.py`、`board.py`、`team.py`、`tests/test_p8_governance_store.py` | 真实写入，存在导入及兼容性问题，初稿未合入。 |
| #11 C1c 模型策略 | WorkBuddy | `model_policy.py` | 独立通过 16 项断言，字节一致交接给后续集成。C 仍需接入。 |
| #12 C2a 原生身份 | WorkBuddy | 无 | 有原生模型用量，未写声明的文件。 |
| #13 A2b 派工守卫 | WorkBuddy | `runner.py`、`router.py`、`model_policy.py`、`tests/test_p8_dispatch_guard.py` | 23 项专门测试通过，原样交接至集成分支。实际数据库的 JSON 能力字段以及运行证据的格式仍需要修复。 |
| #14 C2b 原生身份 | WorkBuddy | `native_identity.py` | 识别真实 #1 会话，UUID 子串反例失败，未合入。 |
| #15 A2a1 持久化与验收 | WorkBuddy | `store.py`、`board.py`、`team.py`、`tests/test_p8_governance_store.py` | 16 项独立测试通过，交接至集成分支。旧建单兼容性仍未通过。 |
| #16 A2c 接管与发布归因 | WorkBuddy | `release_governance.py`、`tests/test_release_governance.py` | 14 项专项通过。需要路径边界修复和发布工具接入。 |
| #17 D1a 贡献统计 | WorkBuddy | `contribution.py`、`tests/test_contribution.py` | 25 项独立测试通过，原样合入。看板接入另验。 |
| #18 C2c UUID 边界 | WorkBuddy | `native_identity.py` | 修正 UUID 精确匹配。队长补原生 `input_text` 事件名称映射一行后，合成与已有真实会话均通过。 |
| #19 D2 贡献看板 | WorkBuddy | `board.py`、`web/app.js`、`web/index.html`、`tests/test_p8_contribution_board.py` | 初版显示通过，实际归因和项目分母由 #26 修正。 |
| #20 A2a2 建单与派工证据 | WorkBuddy | `board.py`、`store.py`、`tests/test_p8_governance_store.py` | 23 项专项通过。默认候选白名单恢复正常建单，实际派工仍由守卫判断。 |
| #21 A2b1 正常入口边界 | WorkBuddy | `runner.py`、`router.py`、`tests/test_p8_dispatch_guard.py` | 35 项专项通过，真实探针的原生证据、交付和语义验收走通。 |
| #22 E1 Mock 夹具 | WorkBuddy | `tests/test_candidate_cycle.py`、`tests/test_delivery_evidence.py`、`tests/test_parallel_dispatch.py`、`tests/test_recovery.py`、`tests/test_runner_integration.py` | 只为原有 Mock 场景标记非产品角色，全部原始测试标准保留。 |
| #23 C3 模型选路接入 | WorkBuddy | `router.py`、`model_policy.py`、`tests/test_p8_dispatch_guard.py` | 44 项专项通过。多候选偏好仅用合成证据验证。 |
| #24 A2d 发布验收初稿 | WorkBuddy | `store.py`、`tools/finalize_release.py`、`tests/test_p8_release_gate.py` | 任务验收集成通过。发布入口初稿信任外部 JSON 自述，安排 #28 替换。 |
| #25 A2c1 发布路径 | WorkBuddy | `release_governance.py`、`tests/test_release_governance.py` | 19 项专项测试通过。 |
| #26 D2a 真实数据接线 | WorkBuddy | `board.py`、`web/app.js`、`tests/test_p8_contribution_board.py` | 接入真实探针记录后得到 1/2。专项有 1 项来源字段映射失败，另卡纠正。 |
| #27 D2b 来源保留 | WorkBuddy | `contribution.py` | 限时任务只交付一个文件，保留来源和 Agent 后，现有 40 项看板及聚合测试通过。 |
| #28 A2e 权威发布入口 | WorkBuddy | `tools/finalize_release.py`、`tests/test_p8_release_gate.py` | 39 项测试中 11 项错误，隔离保留，未合入。 |
| #29 D2c 按 Agent 汇总 | WorkBuddy | `contribution.py`、`web/app.js` | 40 项专项通过。实际探针库汇总为 WorkBuddy 1 次真实启动、1 项开发交付。 |

队长的已知写入为计划、接口契约、审计报告及核验工具。隔离诊断副本的单行导入调整用于定位后续测试失败。候选源码的队长集成差异为 `native_identity.py` 中一行 `input_text` 事件兼容映射。交接前后 SHA-256 分别为 `faeccb0561803dd0143ff60f99d3029ddc2b6aa3369cef528b0600570bc87548` 和 `3338f5230032fd25ce07ef3aa922bcdc054af03c2753c8be3e78638e04bec0b7`。未经授权接管为 0。

候选还包含队长在 `store.py` 的一行工程验收字段映射，以及 `tests/test_p8_governance_store.py` 的正向系统派工记录夹具。WorkBuddy 仍是两个实现文件的主写者。原生交付、队长集成与独立 QA 分别记账。

五个产品单元的统计分母始终为 A1、A2、B、C、D。E、QA 测试、Mock、只读审查以及多个子卡的重复贡献不进入分子。真实模型未匹配或工作包未通过验收的部分不计完成。原生缓存输入属于输入的一部分。输入、缓存命中与输出分别报告，缺失的账单或用量保持 UNKNOWN。

12 月 1 日 11:01 的记录显示，WorkBuddy 有 27 次已退出运行，合计 17,376,505 输入、15,555,968 缓存命中输入、764,046 输出 Token。逐响应按 WorkBuddy `providerData.messageId` 去重，候选 QA 探针单列。Antigravity #2 有 14,640 输入、12,288 缓存命中输入、6,815 输出，合计 21,455 Token。DSH #4 用量 UNKNOWN。

Codex 主会话的 P8 时间窗增量为 66,723,657 输入、66,200,704 缓存命中输入、141,096 输出。采样窗口从 P8 开始前最近的计数点 11 月 30 日 23:23:02，到 12 月 1 日 11:01:18，独立 Auto Review 和平台账单未纳入。主会话仍承担发卡、逐轮复核、缺陷归因及反复集成，长上下文的缓存输入占约 99.2%。产品代码分工已改变，记录的总 Token 仍集中在队长。账单金额及 Plus 扣减 UNKNOWN。

队长另接入 `board.py` 的 `started` 字段，保留失败退出的真实启动。发布入口未通过期间，队长移除 `tools/finalize_release.py` 接受外部自述的路径，新增强制阻断，并将对应测试改为验证伪造输入不得通过。没有以队长实现代替权威发布入口的返工。
