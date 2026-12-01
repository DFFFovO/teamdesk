# TeamDesk RC1 测试报告（冻结基线）

## Windows 实测

- Python 3.13.11，Node.js v24.15.0。`python -B -m unittest discover -s tests -v` 发现并运行 323 项，321 项通过、2 项跳过，26.014 秒。历史 P8.1 日志同样是 `Ran 323` 和 `OK (skipped=2)`，交接文案把总数误写成通过数。
- `python -B -m unittest discover -s tests -p test_p8_release_gate.py -v` 共 54 项，52 项通过、2 项跳过。两项均因 Windows 缺少创建符号链接所需权限（WinError 1314）。`node --check web/app.js` 通过。
- 安装器使用 `-SkillTarget` 指向任务隔离目录、`-SkipUserEnv`，完成 Install、Doctor、Upgrade、Uninstall 和卸载后 Doctor。
- 合成探针的登记测试和独立复查均通过，独立复查确认 2 项单元测试通过。探针回执格式仍待修复。

## 外部 Linux 结果对账

外部报告发现 323 项，其中 317 通过、2 失败、1 错误、3 跳过。发现总数和本次 Windows 复跑一致，状态分布不同。当前 WSL 无发行版，Docker 引擎未运行，本轮未独立复跑 Linux。

- `tests/test_runtime_config.py:32` 把 `C:/TeamDesk/repo` 当作绝对路径。在 POSIX 这是相对路径，而 `runtime_config.py:56` 会将输入转为绝对路径。差异可由测试夹具解释。应以该平台可创建的真实绝对临时路径验收，产品 Windows 支持范围无需因此重构。
- `tests/test_lifecycle.py:97` 的子进程按固定间隔写 stderr。`lifecycle.py:358` 确实读取 stdout 和 stderr，读到任一即更新空闲时钟。启动及调度延迟能影响这一真实计时测试，缺 Linux 重放依据，仍无法确认外部失败是测试时限还是 POSIX I/O 生命周期。
- `tests/test_candidate_cycle.py:166` 依赖真实进程和多个固定墙钟上限来触发超时、失败及回退。本次 Windows 测试通过。当前缺外部失败堆栈与 Linux 重放结果，尚不能归因。应先记录进程开始、超时、回收、状态迁移和接管时间，再选择修产品或替换脆弱测试同步方式。

运行日志位于 `work/rc1/baseline-windows.log` 和 `work/rc1/baseline-release-gate.log`。以上结果均为 P8.1 基线与独立探针，RC1 增量回归尚未形成。

本次仅执行阶段 0 和阶段 1。复核两套 SQLite `quick_check`、ZIP 内容与冻结树，另做五条路线的本地参数和守卫核查。源码无增量，历史测试计数继续标为基线。因五条路线均阻断，没有启动新的模型探针或 RC1 回归验收。
