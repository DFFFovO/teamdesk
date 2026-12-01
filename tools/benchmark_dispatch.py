"""在相同 Windows Mock 工作负载上记录串行基线与候选的本地成本。"""
import argparse
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
from unittest.mock import patch


def run_trial(source, legacy):
    sys.path.insert(0, str(source))
    import board
    import runner
    import store

    def invoke(root, task, message):
        lengths.append(len(message))
        result = json.dumps({"type": "result", "result": "基准完成"})
        code = f"import time; time.sleep(0.5); print({result!r})"
        return [sys.executable, "-B", "-c", code], None, None

    def state(ident):
        with store.db(project) as con:
            return store.task(con, ident)["state"]

    def wait(ident):
        until = time.monotonic() + 15
        while state(ident) == "执行中":
            if time.monotonic() >= until:
                raise RuntimeError("基准超时")
            time.sleep(0.02)
        if state(ident) != "待验收":
            raise RuntimeError(f"基准状态异常 {state(ident)}")

    with tempfile.TemporaryDirectory(prefix="TeamDesk Benchmark ") as folder:
        workspace = Path(folder).resolve()
        with patch.object(store, "ROOT", workspace), patch.object(
            runner, "agents", return_value=[{"name": "WorkBuddy", "ready": True}]
        ):
            if legacy:
                target = runner
            else:
                import adapters as target
            with patch.object(target, "invocation", side_effect=invoke):
                project = workspace / "benchmark"
                store.new_project(project.name)
                ids = [board.create_task(project, {
                    "title": f"任务 {index}", "agent": "WorkBuddy", "brief": "本地确定性 Mock",
                }) for index in range(3)]
                lengths, dispatch, peak = [], [], 0
                started = time.perf_counter()
                for ident in ids:
                    tick = time.perf_counter()
                    runner.dispatch(project, ident)
                    dispatch.append(1000 * (time.perf_counter() - tick))
                    peak = max(peak, sum(state(item) == "执行中" for item in ids))
                    if legacy:
                        wait(ident)
                for ident in ids:
                    wait(ident)
                    board.change(dict(action="review", project=project.name, id=ident, text="基准验收"))
                result = {"seconds": round(time.perf_counter() - started,3), "peak": peak, "passed": len(ids),
                          "dispatch_median_ms": round(statistics.median(dispatch),3), "hint_chars": lengths,
                          "database_bytes": (project / ".teamdesk" / "board.db").stat().st_size,
                          "reviews": len(ids), "reworks": 0}
                print("BENCHMARK "+json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--legacy", action="store_true")
    options = parser.parse_args()
    os.environ.pop("TEAMDESK_DATA", None)
    with patch.dict(os.environ, TEAMDESK_PROJECT_CONCURRENCY="3", TEAMDESK_MAX_CONCURRENCY="3"):
        run_trial(options.source.resolve(), options.legacy)
