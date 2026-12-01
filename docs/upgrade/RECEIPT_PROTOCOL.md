# 结构化回执 1.0

结构化回执支持 `TEAM_RECEIPT` 后单个 JSON 对象、完整 JSON 围栏或原始 JSON。最高 64 KiB，拒绝重复键、意外字段、缺失字段和身份不匹配。任务 ID 使用十进制字符串，运行 ID 使用系统发出的 UUID。Agent 和模型使用本次配置；模型由应用默认值确定时配置字段为空字符串。

字段包括 `schema_version`、`task_id`、`run_id`、`agent`、`model`、`status`、`summary`、`artifacts`、`verification`、`questions`、`risks`、`next_actions`。`status` 只接受 completed、question、blocked、failed。`verification` 含 commands、evidence、tests_passed、tests_failed。计数为非负整数或 null，其余集合为字符串数组。

旧 TEAM_QUESTION、TEAM_BLOCKED 及普通文本仍可解析。解析结果仅作执行者声明。系统独立校验运行、产物和依赖，验收成功由队长提交。回执命令不会进入命令执行器。
