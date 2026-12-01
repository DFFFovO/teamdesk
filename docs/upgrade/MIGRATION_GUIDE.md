# 迁移指南

1. 保留当前 Windows 安装及旧库。等待原服务没有活动任务，停止对准备迁移的数据继续派工。
2. 用 `python tools/migrate_data.py <旧库> <新位置/备份.db>` 创建新的 SQLite 一致备份。核对任务数与交接数。
3. 从备份复制到隔离运行目录，用 `python tools/migrate_data.py <备份.db> <新位置/board.db> --migrate` 启用候选版本。两个命令均拒绝覆盖目标。
4. 使用不同 TEAMDESK_PORT 配置候选。旧目录结构可由 TEAMDESK_ROOT 延用，在给定 TEAMDESK_DATA 时为每工程使用 `projects/<项目名>/board.db`。
5. 检查原任务、依赖及交接并跑 `doctor`、`board` 与 CLI 冒烟。没有运行证据的旧待验收任务需重新运行，旧已完成卡保留历史记录。
6. 正式切换是独立操作。待用户授权并备份正式程序、配置和数据后执行。