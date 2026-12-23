"""小基线 V1.0 的运行入口。

常用命令：
    python run_task.py --list
    python run_task.py --validate
    python run_task.py --prepare --task T01-log-error-triage --dest .runs/T01
    python run_task.py --grade   --task T01-log-error-triage --workspace .runs/T01/workspace
    python run_task.py --selftest

--prepare 只复制 workspace/（agent 可见），tests/ 与参考解不会出现在运行目录里。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from lib.checker import evaluate  # noqa: E402

TASKS_DIR = HERE / "tasks"
CONFIG_PATH = HERE / "config" / "model.yaml"
REQUIRED_KEYS = (
    "id",
    "title",
    "split",
    "difficulty",
    "capability_tags",
    "harness_focus",
    "budget",
    "required_artifacts",
    "rationale",
)


def load_task(task_id: str) -> tuple[dict, dict]:
    task_dir = TASKS_DIR / task_id
    if not task_dir.is_dir():
        raise SystemExit(f"任务不存在: {task_id}")
    task = yaml.safe_load((task_dir / "task.yaml").read_text(encoding="utf-8"))
    checks = yaml.safe_load((task_dir / "tests" / "checks.yaml").read_text(encoding="utf-8"))
    return task, checks


def all_task_ids() -> list[str]:
    return sorted(p.name for p in TASKS_DIR.iterdir() if p.is_dir())


def cmd_list() -> int:
    rows = []
    for task_id in all_task_ids():
        task, _ = load_task(task_id)
        rows.append(
            (
                task["split"],
                task["id"],
                task["difficulty"],
                task["title"],
                ",".join(task.get("capability_tags", [])),
            )
        )
    for split in ("train", "heldout", "diagnostic"):
        group = [row for row in rows if row[0] == split]
        print(f"\n[{split}] {len(group)} 题")
        for _, task_id, difficulty, title, tags in group:
            print(f"  {task_id:<32} {difficulty:<7} {title}  <{tags}>")
    print(f"\n合计 {len(rows)} 题")
    return 0


def cmd_validate() -> int:
    problems: list[str] = []
    for task_id in all_task_ids():
        try:
            task, checks_doc = load_task(task_id)
        except Exception as exc:
            problems.append(f"{task_id}: 无法加载 ({exc})")
            continue
        for key in REQUIRED_KEYS:
            if key not in task:
                problems.append(f"{task_id}: task.yaml 缺少字段 {key}")
        if task.get("id") != task_id:
            problems.append(f"{task_id}: id 与目录名不一致")
        if task.get("split") not in {"train", "heldout", "diagnostic"}:
            problems.append(f"{task_id}: split 非法")
        checks = checks_doc.get("checks", [])
        if not checks:
            problems.append(f"{task_id}: 没有检查项")
            continue
        total = sum(float(c.get("weight", 0)) for c in checks)
        if abs(total - 1.0) > 1e-6:
            problems.append(f"{task_id}: 检查项权重合计 {total} != 1.0")
        ids = [c.get("id") for c in checks]
        if len(ids) != len(set(ids)):
            problems.append(f"{task_id}: 检查项 id 重复")
        if not any(c.get("core") for c in checks):
            problems.append(f"{task_id}: 没有 core 检查项")
        declared = set(task.get("required_artifacts", []))
        exists_paths = {
            path
            for c in checks
            if c.get("type") == "artifact_exists"
            for path in c.get("paths", [])
        }
        for artifact in declared:
            if artifact not in exists_paths:
                problems.append(f"{task_id}: 产物 {artifact} 未列入 artifact_exists 检查")
        for c in checks:
            if c.get("type") in {"json_equals", "json_subset", "json_set", "csv_equals", "text_contains", "text_regex", "file_sha256"}:
                rel = c.get("path")
                if rel and rel not in declared:
                    problems.append(f"{task_id}/{c['id']}: 检查目标 {rel} 未列入 required_artifacts")
        ref = TASKS_DIR / task_id / "tests" / "reference"
        if not ref.is_dir():
            problems.append(f"{task_id}: 缺少 tests/reference 参考解")
    if problems:
        print("校验未通过：")
        for item in problems:
            print(f"  - {item}")
        return 1
    print(f"校验通过：{len(all_task_ids())} 道任务包结构一致")
    return 0


def cmd_prepare(task_id: str, dest: str) -> int:
    task, _ = load_task(task_id)
    dest_path = Path(dest).resolve()
    if dest_path.exists():
        shutil.rmtree(dest_path)
    dest_path.mkdir(parents=True)
    shutil.copytree(TASKS_DIR / task_id / "workspace", dest_path / "workspace")
    (dest_path / "run").mkdir()
    (dest_path / "run" / "trace.jsonl").write_text("", encoding="utf-8", newline="\n")
    model_config = {}
    if CONFIG_PATH.is_file():
        model_config = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    run_config = {
        "protocol_version": "baseline-v1",
        "task_id": task["id"],
        "split": task["split"],
        "title": task["title"],
        "workspace": str(dest_path / "workspace"),
        "trace": str(dest_path / "run" / "trace.jsonl"),
        "budget": task["budget"],
        "required_artifacts": task["required_artifacts"],
        "protected_inputs": task.get("protected_inputs", []),
        "pass_threshold": task.get("scoring", {}).get("pass_threshold", 0.8),
        "model": model_config.get("model"),
        "model_params": model_config.get("model_params", {}),
        "prepared_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    (dest_path / "run.json").write_text(
        json.dumps(run_config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"已准备运行目录: {dest_path}")
    print(f"  workspace : {dest_path / 'workspace'}")
    print(f"  run.json  : {dest_path / 'run.json'}")
    print(f"  trace     : {dest_path / 'run' / 'trace.jsonl'}")
    return 0


def cmd_grade(task_id: str, workspace: str, out: str | None) -> int:
    task, checks_doc = load_task(task_id)
    ws = Path(workspace).resolve()
    if not ws.is_dir():
        raise SystemExit(f"工作区不存在: {ws}")
    threshold = float(task.get("scoring", {}).get("pass_threshold", 0.8))
    started = time.time()
    result = evaluate(task, checks_doc, ws, threshold=threshold)
    result["workspace"] = str(ws)
    result["duration_ms"] = int((time.time() - started) * 1000)
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    print(payload)
    if out:
        Path(out).write_text(payload + "\n", encoding="utf-8", newline="\n")
    return 0 if result["passed"] else 1


def _grade_dir(task: dict, checks_doc: dict, workspace: Path) -> dict:
    return evaluate(
        task,
        checks_doc,
        workspace,
        threshold=float(task.get("scoring", {}).get("pass_threshold", 0.8)),
    )


def cmd_selftest(only: str | None) -> int:
    task_ids = [only] if only else all_task_ids()
    failures = 0
    for task_id in task_ids:
        task, checks_doc = load_task(task_id)
        task_dir = TASKS_DIR / task_id
        with tempfile.TemporaryDirectory(prefix="hb-selftest-") as tmp:
            pristine = Path(tmp) / "pristine"
            shutil.copytree(task_dir / "workspace", pristine)
            baseline = _grade_dir(task, checks_doc, pristine)

            reference = Path(tmp) / "reference"
            shutil.copytree(task_dir / "workspace", reference)
            shutil.copytree(task_dir / "tests" / "reference", reference, dirs_exist_ok=True)
            solved = _grade_dir(task, checks_doc, reference)

        ok = (not baseline["passed"]) and solved["passed"] and solved["score"] == 1.0
        mark = "OK  " if ok else "FAIL"
        if not ok:
            failures += 1
        print(
            f"[{mark}] {task_id:<32} 空工作区={baseline['score']:<5} "
            f"参考解={solved['score']:<5} passed={solved['passed']}"
        )
        if not ok:
            if solved["score"] != 1.0:
                bad = [c["id"] for c in solved["checks"] if not c["pass"]]
                print(f"        参考解未满分，失败项: {bad}")
            if baseline["passed"]:
                print("        空工作区竟然通过，检查项过松")
    print(f"\n自检完成：{len(task_ids) - failures}/{len(task_ids)} 通过")
    return 0 if failures == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="小基线 V1.0 运行入口")
    parser.add_argument("--list", action="store_true", help="列出全部任务")
    parser.add_argument("--validate", action="store_true", help="校验任务包结构")
    parser.add_argument("--prepare", action="store_true", help="准备一次运行目录")
    parser.add_argument("--grade", action="store_true", help="按 checks.yaml 判定")
    parser.add_argument("--selftest", action="store_true", help="参考解满分、空工作区不及格自检")
    parser.add_argument("--task", help="任务 id")
    parser.add_argument("--dest", help="--prepare 的输出目录")
    parser.add_argument("--workspace", help="--grade 的工作区路径")
    parser.add_argument("--out", help="--grade 结果写入文件")
    args = parser.parse_args()

    if args.list:
        return cmd_list()
    if args.validate:
        return cmd_validate()
    if args.prepare:
        if not args.task or not args.dest:
            raise SystemExit("--prepare 需要 --task 与 --dest")
        return cmd_prepare(args.task, args.dest)
    if args.grade:
        if not args.task or not args.workspace:
            raise SystemExit("--grade 需要 --task 与 --workspace")
        return cmd_grade(args.task, args.workspace, args.out)
    if args.selftest:
        return cmd_selftest(args.task)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
