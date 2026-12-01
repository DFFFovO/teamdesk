# P1 Adapter 与结构化回执

目前候选 CLI、HTTP 和四种原生入口仍通过统一 runner 管理。Adapter 统一了入口探针、能力、运行、取消、会话恢复、原生用量与错误分类。SQLite 迁移、运行及审计数据具备事务边界。

Codex Plus 执行者通过 bootstrap #13 交付回执解析与协议测试，队长独立复跑 11 项原始测试。集成时按用户指定字段调整 verification 与 questions、risks、next_actions，并恢复已有普通文本回执兼容。自述信息与程序实测的证据分别保存。

原生健康检查只证实入口可读，账户、模型和用量需原生数据或真实运行支持。备用路由和非 Codex 真实恢复待后续验证。
