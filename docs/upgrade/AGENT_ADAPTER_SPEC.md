# Agent Adapter 规范

`Adapter` 暴露 `health_check`、`capabilities`、`execute`、`resume`、`cancel`、`get_usage`。runner 管理运行、任务状态、额度暂停和 Codex 会话事件存储。Adapter 使用注入的进程控制器以及各应用原生权限参数。

- 已发现但未核验的内置入口报告 `blocked`。安装探针失败分别报告 `not_installed` 和不可读取。进程失败分类覆盖登录、CLI 版本、模型、额度、结果格式及其他异常。
- 当前原生恢复接口由 Codex 接入。Antigravity CLI 的功能未在候选恢复路径实现。DSH 的用量不可稳定取得，返回未知。WorkBuddy 用量依应用原生结果。
- 原生 stdout、stderr 与 JSON 解析保持应用各自口径。WorkBuddy 兼容 JSON 文档与 JSON 行的最终 result。输出没有有效 result 时保留可诊断的失败。
## RC1 受控 WorkBuddy 接入

默认的 WorkBuddy 执行入口保持阻断。只有可信启动方可将已核验的执行后端接入 VerifiedWorkBuddy，项目配置、任务 API、模型结果和目录数据不参与注册。

- verified_routes 返回可信 Level 1 探针及产品授权记录。每条记录精确绑定模型、授权账户、适用 CLI 权益、有效期、费用封顶、回退和隔离。自动派工另行授权。
- reserve 在每次派工前核验当前余额和授权，返回受限授权。真实后端必须在网关层兑现账户、金额、总请求数、模型及期限限制。
- execute_product 只接收独占隔离目录和声明文件清单。实际调用与写入来源通过受信的原生记录回传。run_check 在同一文件访问和权限边界内执行登记的验收命令。
- 受控子进程工作目录必须位于隔离树内。启动环境只包含 Windows 启动所需变量及无凭证的 Python 开关。网关凭证由后端在隔离子进程之外管理。
- 离线替身用于测试契约。生产候选未配置真实后端，禁止将离线夹具的标志当作账户费用、OS 隔离或模型身份证据。

