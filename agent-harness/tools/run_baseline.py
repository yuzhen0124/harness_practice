"""Run the baseline task set end to end: prepare -> agent container -> grade.

    python tools/run_baseline.py --base-url http://host.docker.internal:8000/v1 \\
        --model glm-5.3-flash --run-root .runs/baseline-v0.2

Each task gets its own directory::

    <run-root>/<task-id>/
    ├── workspace/            # agent 唯一可写目录
    ├── run/                  # run.json, harness-config.json, trace.jsonl, result.json
    └── state/                # 容器 HOME 等临时状态

``--dry-run`` prints every command without executing anything.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

from agent_harness import __version__  # noqa: E402
from agent_harness.render import render_config  # noqa: E402


def _read_env_file(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    if not path.is_file():
        return data
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip().strip("'\"")
    return data


def _run(cmd: list[str], *, cwd: Path | None = None, timeout: float | None = None,
         dry: bool = False, required: bool = False) -> subprocess.CompletedProcess | None:
    shown = [
        "HARNESSBENCH_API_KEY=***" if item.startswith("HARNESSBENCH_API_KEY=") else item
        for item in cmd
    ]
    print("  $ " + " ".join(shown))
    if dry:
        return None
    completed = subprocess.run(
        cmd, cwd=cwd, timeout=timeout, text=True,
        capture_output=True, check=False,
    )
    if required and completed.returncode != 0:
        tail = (completed.stderr or completed.stdout or "").strip().splitlines()
        raise SystemExit(f"command failed ({completed.returncode}): {tail[-1] if tail else ''}")
    return completed


def _task_ids(data_dir: Path) -> list[str]:
    tasks = data_dir / "tasks"
    return sorted(p.name for p in tasks.iterdir() if p.is_dir())


def _grade(data_dir: Path, task_id: str, workspace: Path,
           result_path: Path, dry: bool) -> dict:
    cmd = [
        sys.executable, "run_task.py", "--grade",
        "--task", task_id, "--workspace", str(workspace), "--out", str(result_path),
    ]
    _run(cmd, cwd=data_dir, dry=dry)
    if dry or not result_path.is_file():
        return {"score": None, "passed": None, "status": "no_result"}
    result = json.loads(result_path.read_text(encoding="utf-8"))
    failed = [c["id"] for c in result.get("checks", []) if not c.get("pass")]
    return {
        "score": result.get("score"),
        "passed": result.get("passed"),
        "failed_checks": failed,
        "status": "graded",
    }


def run_one(args, task_id: str, attempt: int, dest: Path) -> dict:
    if dest.exists() and not args.keep:
        shutil.rmtree(dest)
    run_dir = dest / "run"
    workspace = dest / "workspace"
    state = dest / "state"

    # 1. prepare: only workspace/ is copied, tests stay out of reach.
    _run(
        [sys.executable, "run_task.py", "--prepare", "--task", task_id, "--dest", str(dest)],
        cwd=args.data_dir, dry=args.dry_run, required=True,
    )
    if not args.dry_run:
        run_dir.mkdir(parents=True, exist_ok=True)
        state.mkdir(parents=True, exist_ok=True)

    # 2. render the model endpoint + budgets into a harness config.
    config_path = run_dir / "harness-config.json"
    run_json = dest / "run.json"
    if args.dry_run:
        config = render_config({"task_id": task_id}, base_url=args.base_url, model=args.model)
    else:
        run_meta = json.loads(run_json.read_text(encoding="utf-8"))
        config = render_config(run_meta, base_url=args.base_url, model=args.model)
        config_path.write_text(
            json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    # 3. run the agent container against the prepared workspace.
    instruction = args.data_dir / "tasks" / task_id / "instruction.md"
    container = f"agent-harness-{task_id}-{attempt}".lower().replace("_", "-")
    docker = [
        "docker", "run", "--rm", "--name", container,
        "--mount", f"type=bind,source={workspace},target=/workspace",
        "--mount", f"type=bind,source={run_dir},target=/trace",
        "--mount", f"type=bind,source={state},target=/state",
        "--mount", f"type=bind,source={config_path},target=/run/harness/config.json,readonly",
        "--mount", f"type=bind,source={instruction},target=/run/harness/prompt.txt,readonly",
        "-e", "HARNESSBENCH_PROMPT=/run/harness/prompt.txt",
        "-e", "HARNESSBENCH_CONFIG=/run/harness/config.json",
        "-e", "HARNESSBENCH_WORKSPACE=/workspace",
        "-e", "HARNESSBENCH_TRACE=/trace/trace.jsonl",
        "-e", "HARNESSBENCH_STATE=/state",
    ]
    if args.api_key:
        docker += ["-e", f"HARNESSBENCH_API_KEY={args.api_key}"]
    docker.append(args.image)
    wall = (config.get("max_wall_time_sec") or 300) + 120
    started = time.monotonic()
    completed = _run(docker, timeout=wall if not args.dry_run else None, dry=args.dry_run)
    duration = round(time.monotonic() - started, 1)
    if completed is not None and completed.returncode != 0:
        print(f"  ! container exit {completed.returncode}")
        if completed.stderr:
            print("  ! " + completed.stderr.strip().splitlines()[-1][:300])

    # 4. grade whatever landed in the workspace.
    graded = _grade(args.data_dir, task_id, workspace, run_dir / "result.json", args.dry_run)
    graded.update(task_id=task_id, attempt=attempt, duration_sec=duration)
    return graded


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the baseline set against agent-harness")
    parser.add_argument("--data-dir", default=str(HERE.parent / "eval" / "data"))
    parser.add_argument("--run-root", required=True)
    parser.add_argument("--base-url", help="OpenAI-compatible endpoint; default from --env-file")
    parser.add_argument("--model", help="Model name; default from --env-file")
    parser.add_argument("--env-file", default=str(HERE / ".env"),
                        help="KEY=VALUE file with base_url / model / api_key")
    parser.add_argument("--api-key", help="Bearer token; default from --env-file")
    parser.add_argument("--image", default=f"agent-harness:{__version__}")
    parser.add_argument("--tasks", help="Comma separated task ids; default all")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--keep", action="store_true", help="Reuse existing run directories")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    args.data_dir = Path(args.data_dir).resolve()
    env = _read_env_file(Path(args.env_file)) if args.env_file else {}
    args.base_url = args.base_url or env.get("base_url")
    args.model = args.model or env.get("model")
    args.api_key = args.api_key or env.get("api_key") or os.environ.get("HARNESSBENCH_API_KEY")
    if not args.base_url or not args.model:
        raise SystemExit("需要 --base-url 与 --model，或在 --env-file 中提供 base_url / model")
    run_root = Path(args.run_root).resolve()
    if not args.dry_run:
        run_root.mkdir(parents=True, exist_ok=True)

    task_ids = (
        [item.strip() for item in args.tasks.split(",") if item.strip()]
        if args.tasks else _task_ids(args.data_dir)
    )
    print(f"harness=agent-harness {__version__} model={args.model} tasks={len(task_ids)}")

    rows: list[dict] = []
    for task_id in task_ids:
        for attempt in range(1, args.repeat + 1):
            suffix = "" if args.repeat == 1 else f"/attempt-{attempt}"
            dest = run_root / f"{task_id}{suffix}"
            print(f"\n[{task_id}] attempt {attempt}/{args.repeat}")
            rows.append(run_one(args, task_id, attempt, dest))

    scored = [r for r in rows if isinstance(r.get("score"), (int, float))]
    per_task: dict[str, list[dict]] = {}
    for row in rows:
        per_task.setdefault(row["task_id"], []).append(row)
    summary = {
        "harness": "agent-harness",
        "version": __version__,
        "model": args.model,
        "base_url": args.base_url,
        "image": args.image,
        "data_dir": str(args.data_dir),
        "repeat": args.repeat,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "pass_at_1": round(sum(1 for r in scored if r["passed"]) / len(scored), 4) if scored else None,
        "mean_score": round(statistics.fmean(r["score"] for r in scored), 4) if scored else None,
        "scored": len(scored),
        "invalid": len(rows) - len(scored),
        "tasks": rows,
        "pass_all": sorted(
            task for task, items in per_task.items()
            if items and all(item.get("passed") for item in items)
        ),
    }
    if not args.dry_run:
        (run_root / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    print("\n" + "=" * 64)
    for row in rows:
        score = "n/a" if row["score"] is None else f"{row['score']:.2f}"
        flag = "PASS" if row["passed"] else "FAIL"
        failed = ",".join(row.get("failed_checks") or []) or "-"
        print(f"{flag} {row['task_id']:<32} score={score:<5} failed={failed}")
    print("=" * 64)
    print(f"pass@1={summary['pass_at_1']} mean_score={summary['mean_score']} "
          f"scored={summary['scored']} invalid={summary['invalid']}")
    print(f"summary -> {run_root / 'summary.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
