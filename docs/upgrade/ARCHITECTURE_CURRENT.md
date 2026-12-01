# 当前架构

`team.py` 是 HTTP CLI 客户端，`web/` 是同一 API 的原生浏览器界面。两者经回环接口进入 `server.py`，后者负责 Host、Origin、固定请求头、静态资源和任务文件下载校验。

`board.py` 负责建单、读快照、题答和人工验收。SQLite 每项目一份 `.teamdesk/board.db`，有 `tasks`、`notes`。读事务使用 `BEGIN`，写事务使用 `BEGIN IMMEDIATE`，连接等锁 10 秒。启动时补旧列并将执行中任务转为需处理，无数据库版本门禁和独立运行表。

`runner.py` 使用进程锁与数据库事务做项目级串行派工。建单时依赖只能引用已有任务，派工时依赖需全部验收。任务以后台线程执行，捕获文本前缀、应用错误和用量后写库。`runner.py` 处理 Codex 和 WorkBuddy，`native_workers.py` 处理 Antigravity 和 DSH。

- Codex 通过 `codex exec --json` 及 `exec resume`，stdin 发送提示词，解析线程、最终消息与用量。
- WorkBuddy 经 Node 启动 Craft CLI，读写工具权限由其应用实施，附带脚本需队长审查并核对 SHA-256。
- Antigravity 使用 `agy --print --sandbox`，支持 plan 和 accept-edits 模式，读取 JSON 结果。
- DSH 使用桌面 Electron 自带 headless CLI 和原生账号组件覆盖文件，从 stdin 读入任务提示，默认使用文本回执。

`quota.py` 用 Codex app-server 的 `account/rateLimits/read` 查窗口，五小时剩余量用于 25% 保留策略。旧版由模型名前缀推断保护范围。每约 45 秒查额度及可续跑任务。

状态流由多个入口共同实现：待派工 → 执行中 → 待答复、需处理、待验收或额度等待。待验收经队长检查进入已完成。重派和返工通常回待派工，旧版 hold 进入待队长决定。各次执行靠派工次数与交接记录追溯。

回环服务默认端口 47631。旧版启动为 `python <程序目录>/team.py start`，使用 `TEAMDESK_ROOT`、`TEAMDESK_PORT` 选择实例。bootstrap 保留原程序与数据库即可回到原入口。候选迁移只对测试副本演练。
