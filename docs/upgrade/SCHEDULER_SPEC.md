# DAG 调度规范

卡片持有项目归属、目标、输入、制品、依赖、Agent、能力、读写范围、期限、预算、优先级和状态。队长用 `depend` 更新可派工卡的依赖，程序用入度检查拒绝循环。依赖只在上游处于已完成时满足。

配置 `TEAMDESK_MAX_CONCURRENCY`、`TEAMDESK_PROJECT_CONCURRENCY`、`TEAMDESK_AGENT_CONCURRENCY` 控制全局、项目、执行者容量。全局默认 16，项目默认 1。Agent 上限支持按执行者名称映射的 JSON 对象。未设置的 Agent 服从全局上限。

`schedule 项目 --enabled` 启用自动派工，按优先级与任务 ID 排序。暂停项目停止新增派工，运行可单独取消。实例以数据目录锁和项目根锁保护数据库恢复与认领。上游的验收与资源状态可用 `show` 和看板追踪。对于运行失败，自动路由可在重试预算内尝试备用执行者。