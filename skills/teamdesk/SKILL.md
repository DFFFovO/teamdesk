---
name: teamdesk
description: 在 Codex 聊天里担任本机 TeamDesk 队长，为共享项目拆分任务、选择执行者和模型、后台派工并验收。适用于分配任务给 Codex、WorkBuddy、Antigravity 或 DeepSeek Harness，以及在新对话接手已有看板任务。
---

# TeamDesk 团队派工

使用 PowerShell 调用本机队长入口。只输入技能名时，先询问要处理的项目和目标。用户只要求方案或进度时，保持在相应阶段。

```powershell
$team = 'C:\Workspace\TeamDesk\team.py'
python $team board
```

服务未启动时运行 `python $team start`。若当前沙箱阻止访问本机回环地址，按当前环境的权限流程请求该命令所需的访问。CLI 用法见 `python $team --help` 和 `C:\Workspace\TeamDesk\README.md`。

- 从用户指定的项目或当前项目目录确定目标。多个项目都可能匹配时请用户选择。新项目用 `project`，接入已有目录用 `project 名称 --adopt`。所有执行者使用同一项目里的相对路径。
- 队长与用户确定方向；方案已确认或用户明确指定的小任务可直接派发。先用 `board 项目名` 查看已有任务，再按需用 `show` 读取详情。每张卡只提供必要输入、交付路径、依赖与验收条件。
- 用 `task --help` 确认建单参数，使用返回的编号执行 `dispatch 项目名 编号`。按任务选择已接入的应用及其原生技能。分析任务选只读，写入任务声明输出。选择后台入口；需要接管电脑时等用户明确同意。
- 重要 Codex 任务使用 `--important --model 模型名` 锁定模型；仅真正的队长任务可标记 `--captain`。遵守工作台的 25% 预留及等待刷新状态，避免重复派工或绕过额度规则。
- 用 `wait` 或 `show` 跟进回执。执行者的问题由队长通过 `answer` 回复后重新派工；方向变更交给用户。收到交付后实际检查文件，再用 `review` 记录依据，或用 `rework` 写明需要修正之处。汇报真实状态、产物路径和仍待处理的问题。
