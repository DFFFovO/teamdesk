# 路由配置

队长可选择具体执行者和模型，或用 `--agent auto`。重新 `assign` 可覆盖路由。自动模式从环境变量 `TEAMDESK_ROUTING_CONFIG` 指向的可信 JSON 数组读取可用线路，每项提供 `agent`、`provider`、`model`、`billing_source` 和 `capabilities`，可选 `weight`。

默认候选是经 Codex app-server 验明的订阅。已授权的免费路线可由本机用户加入配置。计费身份未知、能力不满足、额度拦截和 Agent 满载都会在选择理由呈现。备用线路按得分排序。真实已验收状态进入历史成功率，时长来自任务运行。重试降低上一次失败路线的优先级。