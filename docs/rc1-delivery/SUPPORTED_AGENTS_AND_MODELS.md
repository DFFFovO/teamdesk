# TeamDesk RC1 实际支持范围

- 当前真实可派工的非 GPT 模型为零。WorkBuddy 本机入口已发现，DeepSeek‑V4.1‑Flash、GLM‑5.3‑Flash、GLM‑5.4、Kimi‑K3.1‑Pro 为 Level 0。Hy4 有历史原生文件及测试证据，后续仅允许经核验的兜底调用。
- Magpie 的两个 WorkBuddy 账户分别具备历史余额快照。账户授权、实际 debit、硬额度封顶和禁回退没有齐备证据。账户及当前额度应在首次真实请求前重核。
- 回环额度接口本次识别两个 WorkBuddy 体验版标识，未识别付费标识。WorkBuddy 国内个人版定价表未将 CLI 访问纳入免费体验版权益。当前真实探针要求先核验可用账户的 CLI 权益。Magpie 对网关密钥提供精确模型和账户限制，费用统计为估算。[WorkBuddy 个人版定价](https://www.workbuddy.cn/docs/workbuddy/Pricing) · [Magpie 网关密钥参考](https://github.com/yetone/magpie/blob/main/docs/reference.md)
- Antigravity 本机入口已发现，暂无真实开发验收。DeepSeek Harness 已有 Provider 配置层证据，当前候选运行中原生执行入口无法确认。Codex 队长使用当前会话，候选的 Codex 后台执行保持禁用。
- 可用范围包括候选启动、隔离项目、任务管理、进度与阻断诊断。Level 1 假网关与 Level 2 的后端接口在离线替身中通过测试。Level 2、Level 3 的真实路线和真实外部工程演练仍待完成。

[当前分级矩阵](RC1_MODEL_PROVIDER_MATRIX.md)
