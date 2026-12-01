# Project Memory 规范

项目可选使用 `.teamdesk/memory/{PROJECT,DECISIONS,CONTRACTS,PROGRESS,LESSONS}.md`。每个文件最多 6,000 字符。配套 JSON 记录版本哈希、作者来源、更新时间和 fact、claim、pending 状态。队长使用 `memory 项目 --section DECISIONS --file 决议.md --source 队长 --trust fact` 持久化已核验结论。

构建器默认最多加入 14,500 字符背景，优先级高的决策先加载。按任务读写类型与重试理由挑选契约和经验。运行记录保留条目来源、去重哈希、字符数和截断状态。旧项目 AGENTS.md 保持在项目根，隔离运行可复制并保护它。执行者提出的建议应保留为回执或 claim，队长决定是否写入记忆。