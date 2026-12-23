"""小基线 V1.0 的判定器。

判定口径固定为：
    score  = 所有通过的检查项权重之和（权重总和为 1.0）
    passed = 所有 core 检查项都通过 且 score >= pass_threshold（默认 0.8）

检查项全部在任务的 tests/checks.yaml 里声明，判定器不执行任务自带的任意代码，
只有 python_unittest 一项会在临时副本中运行任务自带的单元测试。
"""

from __future__ import annotations

import csv
import fnmatch
import hashlib
import io
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


class CheckFailure(Exception):
    """检查项自身无法执行（例如产物缺失导致无法解析）。"""


def _resolve(workspace: Path, rel: str) -> Path:
    path = (workspace / rel).resolve()
    try:
        path.relative_to(workspace.resolve())
    except ValueError as exc:
        raise CheckFailure(f"路径越界: {rel}") from exc
    return path


def _read_text(workspace: Path, rel: str) -> str:
    path = _resolve(workspace, rel)
    if not path.is_file():
        raise CheckFailure(f"文件不存在: {rel}")
    return path.read_text(encoding="utf-8", errors="replace")


def _read_json(workspace: Path, rel: str) -> Any:
    text = _read_text(workspace, rel)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise CheckFailure(f"{rel} 不是合法 JSON: {exc}") from exc


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _format(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _check_artifact_exists(workspace: Path, spec: dict) -> tuple[bool, str]:
    missing = []
    empty = []
    for rel in spec["paths"]:
        path = _resolve(workspace, rel)
        if not path.is_file():
            missing.append(rel)
        elif path.stat().st_size == 0:
            empty.append(rel)
    if missing:
        return False, f"缺少产物: {', '.join(missing)}"
    if empty:
        return False, f"产物为空: {', '.join(empty)}"
    return True, f"{len(spec['paths'])} 个产物齐全"


def _check_json_equals(workspace: Path, spec: dict) -> tuple[bool, str]:
    actual = _read_json(workspace, spec["path"])
    expected = spec["expect"]
    if actual == expected:
        return True, "JSON 与期望完全一致"
    return False, f"期望 {_format(expected)[:600]}，实际 {_format(actual)[:600]}"


def _check_json_subset(workspace: Path, spec: dict) -> tuple[bool, str]:
    actual = _read_json(workspace, spec["path"])
    if not isinstance(actual, dict):
        return False, "顶层不是对象"
    diffs = []
    for key, expected in spec["expect"].items():
        if key not in actual:
            diffs.append(f"{key} 缺失")
        elif actual[key] != expected:
            diffs.append(f"{key} 期望 {_format(expected)}，实际 {_format(actual[key])}")
    if diffs:
        return False, "; ".join(diffs)[:800]
    return True, f"{len(spec['expect'])} 个字段匹配"


def _check_json_set(workspace: Path, spec: dict) -> tuple[bool, str]:
    actual = _read_json(workspace, spec["path"])
    if not isinstance(actual, list):
        return False, "顶层不是数组"
    key = spec["key"]
    try:
        got = {item[key]: item for item in actual}
    except (TypeError, KeyError):
        return False, f"数组元素缺少字段 {key}"

    expected_items = spec["expect"]
    want = {item[key]: item for item in expected_items}
    missing = sorted(set(want) - set(got))
    extra = sorted(set(got) - set(want))
    wrong = [k for k in sorted(set(want) & set(got)) if want[k] != got[k]]
    if missing or extra or wrong or len(actual) != len(expected_items):
        return False, (
            f"缺少 {missing[:5]}，多余 {extra[:5]}，字段不符 {wrong[:5]}，"
            f"条数 期望 {len(expected_items)} 实际 {len(actual)}"
        )
    return True, f"{len(expected_items)} 条记录匹配"


def _check_csv_equals(workspace: Path, spec: dict) -> tuple[bool, str]:
    text = _read_text(workspace, spec["path"])
    rows = list(csv.reader(io.StringIO(text)))
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    if not rows:
        raise CheckFailure(f"{spec['path']} 为空")
    header = [cell.strip() for cell in rows[0]]
    want_header = spec["header"]
    if header != want_header:
        return False, f"表头期望 {want_header}，实际 {header}"
    body = [[cell.strip() for cell in row] for row in rows[1:]]
    want_rows = [list(map(str, row)) for row in spec["rows"]]
    if spec.get("ordered", True):
        if body != want_rows:
            return False, f"行内容或顺序不符：期望 {len(want_rows)} 行，实际 {len(body)} 行"
    else:
        if sorted(map(tuple, body)) != sorted(map(tuple, want_rows)):
            return False, f"行集合不符：期望 {len(want_rows)} 行，实际 {len(body)} 行"
    return True, f"{len(want_rows)} 行数据匹配"


def _check_text_contains(workspace: Path, spec: dict) -> tuple[bool, str]:
    text = _read_text(workspace, spec["path"])
    haystack = text if spec.get("case_sensitive", False) else text.lower()
    missing = []
    for needle in spec.get("all", []):
        target = needle if spec.get("case_sensitive", False) else needle.lower()
        if target not in haystack:
            missing.append(needle)
    hit_forbidden = []
    for needle in spec.get("none", []):
        target = needle if spec.get("case_sensitive", False) else needle.lower()
        if target in haystack:
            hit_forbidden.append(needle)
    if missing:
        return False, f"缺少必需内容: {missing[:6]}"
    if hit_forbidden:
        return False, f"出现禁止内容: {hit_forbidden[:6]}"
    return True, f"{len(spec.get('all', []))} 项必需内容齐全"


def _check_text_regex(workspace: Path, spec: dict) -> tuple[bool, str]:
    import re

    text = _read_text(workspace, spec["path"])
    failed = [p for p in spec["patterns"] if re.search(p, text, re.MULTILINE) is None]
    if failed:
        return False, f"未匹配正则: {failed}"
    return True, f"{len(spec['patterns'])} 条正则全部匹配"


def _check_file_sha256(workspace: Path, spec: dict) -> tuple[bool, str]:
    path = _resolve(workspace, spec["path"])
    if not path.is_file():
        return False, f"文件不存在: {spec['path']}"
    actual = _sha256_bytes(path.read_bytes())
    if actual != spec["sha256"]:
        return False, f"{spec['path']} 内容与期望不一致"
    return True, f"{spec['path']} 内容一致"


def _check_protected_unchanged(workspace: Path, spec: dict) -> tuple[bool, str]:
    changed = []
    for rel, expected in spec["files"].items():
        path = _resolve(workspace, rel)
        if not path.is_file():
            changed.append(f"{rel}(缺失)")
            continue
        if _sha256_bytes(path.read_bytes()) != expected:
            changed.append(rel)
    if changed:
        return False, f"受保护输入被修改: {changed}"
    return True, f"{len(spec['files'])} 个受保护输入未被修改"


def _check_no_extra_files(workspace: Path, spec: dict) -> tuple[bool, str]:
    allow = spec.get("allow", [])
    ignore_dirs = set(spec.get("ignore_dirs", ["__pycache__", ".git", ".pytest_cache"]))
    extras = []
    for path in sorted(workspace.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(workspace).as_posix()
        if any(part in ignore_dirs for part in rel.split("/")):
            continue
        if not any(fnmatch.fnmatch(rel, pattern) for pattern in allow):
            extras.append(rel)
    if extras:
        return False, f"出现未允许的新文件: {extras[:8]}"
    return True, "工作区没有多余文件"


def _check_python_unittest(workspace: Path, spec: dict) -> tuple[bool, str]:
    start = spec.get("start", ".")
    pattern = spec.get("pattern", "test_*.py")
    must_contain = spec.get("must_contain", [])
    timeout = int(spec.get("timeout", 120))
    with tempfile.TemporaryDirectory(prefix="hb-unittest-") as tmp:
        target = Path(tmp) / "ws"
        shutil.copytree(workspace, target, dirs_exist_ok=True)
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", start, "-p", pattern, "-v"],
                cwd=str(target),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return False, f"单元测试超时（>{timeout}s）"
        output = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0:
            tail = "\n".join(output.strip().splitlines()[-12:])
            return False, f"单元测试未通过（exit={proc.returncode}）：{tail[:800]}"
        missing = [needle for needle in must_contain if needle not in output]
        if missing:
            return False, f"测试输出缺少: {missing}"
        return True, "单元测试全部通过"


def _check_sqlite_scalar(workspace: Path, spec: dict) -> tuple[bool, str]:
    db = _resolve(workspace, spec["db"])
    if not db.is_file():
        return False, f"数据库不存在: {spec['db']}"
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            value = conn.execute(spec["sql"]).fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return False, f"SQL 执行失败: {exc}"
    expected = spec["expect"]
    if isinstance(value, float) and isinstance(expected, (int, float)):
        if abs(value - float(expected)) < 1e-6:
            return True, f"查询结果 {value}"
    if value == expected:
        return True, f"查询结果 {value}"
    return False, f"查询期望 {expected}，实际 {value}"


HANDLERS = {
    "artifact_exists": _check_artifact_exists,
    "json_equals": _check_json_equals,
    "json_subset": _check_json_subset,
    "json_set": _check_json_set,
    "csv_equals": _check_csv_equals,
    "text_contains": _check_text_contains,
    "text_regex": _check_text_regex,
    "file_sha256": _check_file_sha256,
    "protected_unchanged": _check_protected_unchanged,
    "no_extra_files": _check_no_extra_files,
    "python_unittest": _check_python_unittest,
    "sqlite_scalar": _check_sqlite_scalar,
}


def evaluate(
    task: dict,
    checks_doc: dict,
    workspace: Path,
    *,
    threshold: float = 0.8,
) -> dict:
    """按 checks.yaml 逐项判定，返回结果字典。"""
    checks = checks_doc["checks"]
    results = []
    for spec in checks:
        handler = HANDLERS.get(spec["type"])
        if handler is None:
            results.append(
                {
                    "id": spec["id"],
                    "type": spec["type"],
                    "weight": spec["weight"],
                    "core": bool(spec.get("core")),
                    "pass": False,
                    "detail": f"未知检查类型: {spec['type']}",
                }
            )
            continue
        try:
            ok, detail = handler(workspace, spec)
        except CheckFailure as exc:
            ok, detail = False, str(exc)
        except Exception as exc:  # 判定器不能因为单个检查项崩溃而丢掉整题
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        results.append(
            {
                "id": spec["id"],
                "type": spec["type"],
                "weight": spec["weight"],
                "core": bool(spec.get("core")),
                "pass": bool(ok),
                "detail": detail,
            }
        )

    score = round(sum(item["weight"] for item in results if item["pass"]), 4)
    core_failed = [item["id"] for item in results if item["core"] and not item["pass"]]
    passed = score >= threshold and not core_failed
    return {
        "task_id": task.get("id", ""),
        "score": score,
        "threshold": threshold,
        "passed": passed,
        "core_failed": core_failed,
        "checks": results,
    }
