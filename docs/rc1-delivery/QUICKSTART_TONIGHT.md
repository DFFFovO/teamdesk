# TeamDesk RC1 今晚使用指南

**离线演练版。** 当前可用于建项目、录入工程需求、拆单和查看状态。所有内置原生执行后端显示未就绪，真实开发仍待通过验证。

解压离线候选并打开 PowerShell，将工作目录切到包含 team.py 的解压目录。设置独立数据目录，避免复用现有 TeamDesk 项目及任务库。

```powershell
$env:TEAMDESK_HOME = (Get-Location).Path
$local = Join-Path (Split-Path -Parent $env:TEAMDESK_HOME) 'TeamDesk-RC1-local'
$env:TEAMDESK_ROOT = Join-Path $local 'projects'
$env:TEAMDESK_DATA = Join-Path $local 'data'
$env:TEAMDESK_PORT = '47639'
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
New-Item -ItemType Directory -Force $env:TEAMDESK_ROOT, $env:TEAMDESK_DATA | Out-Null
python -B team.py doctor
python -B server.py
```

打开 [隔离看板 47639](http://127.0.0.1:47639/)。在第二个 PowerShell 窗口切到相同目录，并重新设置同样的环境变量后执行。

```powershell
python -B team.py project RC1验收演练
python -B team.py task RC1验收演练 --title '整理新增需求' --brief '记录要实现的模块与验收条目' --agent WorkBuddy --model workbuddy/deepseek-v4.1-flash --timeout 60
python -B team.py wait-summary RC1验收演练 1 --timeout 10
```

在 Codex 可用的 Skill 中调用 `$teamdesk` 时，明确提供此解压目录、端口 47639 与独立数据路径。示例为“使用这个隔离候选整理我的 Python 项目需求，先拆分模块并建立任务卡”。使用前以 `doctor` 的结果为准。

模型调整使用 `python -B team.py assign 项目名 任务ID --agent WorkBuddy --model 模型ID`。发生中断后，用 `wait-summary` 确认状态，保留原 run，审查交付后使用 `rework` 记录返工。当前所有外部模型都无法实际派工。

前台启动窗口按 Ctrl+C 停止 47639。回滚时关闭使用候选变量的终端，按原有方式打开稳定版。原本的安装、端口和数据库独立保留。
