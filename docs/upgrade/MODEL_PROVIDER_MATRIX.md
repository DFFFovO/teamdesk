# P8 模型与 Provider 兼容矩阵

来源为本机 Magpie 的只读 `GET /v1/models`。网关目录证明 ID、所属 Provider 及工具能力已发布。以下独立核对 Agent 原生证据、计费和回退。

- 深度求索 Flash · WorkBuddy。ID `workbuddy/deepseek-v4.1-flash`，Provider `workbuddy`，目录支持 tool call。目录 prompt、completion、cache-read 标价非零。WorkBuddy、Antigravity、DSH 的本轮原生兼容性和实际计费账户均 UNKNOWN。
- GLM Flash · WorkBuddy。ID `workbuddy/glm-5.3-flash`，Provider `workbuddy`，目录支持 tool call。目录标价非零。三个 Agent 的本轮原生兼容性和实际计费账户均 UNKNOWN。
- Hy4 Flash · WorkBuddy。ID `workbuddy/hy4flash-free`，Provider `workbuddy`，目录 prompt 与 completion 均为 0。上一轮 WorkBuddy 原生会话有 `quota.model=hy4-flash`，Antigravity 生成元数据有该 ID。两者真实请求经过 Magpie。DSH 原生兼容与计费 UNKNOWN。
- DeepSeek Max · Trae CN。ID `trae-cn/deepseek-v4.1-flash-max`，Provider `trae-cn`，目录支持 tool call。价格字段缺失。三个 Agent 的本轮原生兼容和计费均 UNKNOWN。
- GLM Max · Trae CN。ID `trae-cn/glm-5.3-flash-max`，Provider `trae-cn`，目录支持 tool call。价格字段缺失。三个 Agent 的本轮原生兼容和计费均 UNKNOWN。

五条路线的目录原生端点均列为 `/v1/chat/completions`。目录数据无法证明任一 CLI 永远不会回退。首次手工派工用历史已核验的免费路线，按原生 trace 核对实际调用。严格自动派工需要另外提供可信的原生兼容性、费用授权及回退限制证据。DSH 就绪仅表示入口发现。当前缺少 DSH 经此免费 Provider 执行的原生证据。

既有证据包括 `.workbuddy/traces/7952`、`.workbuddy/projects` 中 P0–P7 原生会话，及 `.gemini/antigravity-cli/log/cli-20261130_224546.log` 和对应 native 生成记录。不会用模型 ID 或配置代替真实调用证明。

## P8 本轮观察

- WorkBuddy 的实际响应记录显示 `providerData.model=workbuddy/hy4flash-free`，同一原生响应中有 `rawUsage.quota.model=hy4-flash`。实际响应与请求字段 `requestModelId` 分开取证。原生会话关联到已隔离的 TeamDesk 运行目录。路由 Provider 为 `workbuddy`。账单流水及账单账户 UNKNOWN。
- Antigravity #2 实际生成记录显示 Hy4 路线，作业为真实模型调用。两个声明的文件均缺失，开发通过数为 0。
- DSH #4 原生进程退出码 1，必需插件未激活。指定 Hy4 路线的兼容性、实际模型、Provider 与用量均 UNKNOWN。
- 其余四条只做过目录读取。标价非零的两条、缺少标价的两条均未调用。未核实强制回退锁，不能由 strict 自动派发。对有可核对响应的运行未见 GPT 响应。对无实际响应记录的运行无法判断回退。

候选 `router.governed_select` 的自动选择只接受程序内部提交的可信路线对象。该对象需通过五条精确 ID 和 Provider、操作权限、能力、费用授权、原生兼容性与可验证回退锁。未发现实际合格自动路线时阻断派工。44 项专项测试覆盖内部合成候选的高、中、常规和测试偏好，以及默认无合格路线的行为。五条路线的端到端可用性仍以各 Agent 原生生成证据为准。
