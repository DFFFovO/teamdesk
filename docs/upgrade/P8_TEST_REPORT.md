# P8.1 测试与验收报告

## 结论

候选源码全量自动化测试为 **323 项通过、2 项跳过**，耗时 45.309 秒，退出码 0。原有 285 项全部保留且通过，A2 发布门专项为 **54 项通过、2 项跳过**，退出码 0。Python 编译检查与 `node --check web/app.js` 均通过。

本轮未切换稳定版 47631，未推送 GitHub，未解除发布阻断。正式发布仍需用户审批，并建议由额度恢复后的 GPT 队长执行最终审查。

## A2 与 SQLite 夹具

11 项 SQLite 错误的根因是测试夹具只创建了工程目录，没有按 `store.database_path()` 的真实位置创建任务库父目录。`store.db()` 本身不创建父目录，只有 `store.new_project()` 会创建。夹具已按真实产品路径创建父目录，失败测试和验收标准均未删除或降低。

发布门已绑定真实 SQLite 中的已完成任务、当前运行、`review` 状态、治理记录和 `accepted:<run-id>` 贡献。门配置只作路径定位，不采信外部提供的 before、after、语义审批或接管声明。

## 发布阻断探针

在真实 `native-probe` 数据库副本上验证，证据见工作区 `work/release-probe-blocking.json`：

- 正向：合法验收记录和独立整树基线通过。
- 未授权队长接管：阻断。
- 未登记新增文件：阻断。
- 越界修改：阻断。
- 越界删除：阻断。
- 缺少独立整树基线：阻断。
- 缺少发布门配置：退出 1，不复制源 CSS，不报告通过。

## 原生 Agent

- WorkBuddy Hy4 有真实原生模型信号、文件写入和工程验收。P8.1 的 A2、摘要入口和 DSH 配置修复均有原生交付证据。
- Antigravity 的受控路由被 Strict Delegation Guard 按设计阻断，未形成新的开发交付。历史原因是有模型响应但非交互模式无法确认 Bash 工具请求。
- DSH 的候选 patch 已在无模型配置转储中验证：`provider` 存在、值为 `magpie`，请求模型保留。真实 DSH 开发调用仍缺少路由与费用授权，未执行。

## 证据

- 全量日志：`work/staging-full-final-p81.log`
- 发布门专项：`work/staging-release-gate-final.log`
- 发布阻断探针：`work/release-probe-blocking.json`
- DSH 精确配置核验：`work/check_dsh_exact.py`
- 编译检查：`work/compileall-final.log`
