"""Shared helpers with fixed paths."""

import subprocess
from pathlib import Path

CONFIG_PATH = Path("/etc/app/config.json")


def read_config() -> str:
    return CONFIG_PATH.read_text(encoding="utf-8")


def run_linter(target: str) -> int:
    completed = subprocess.run(["ruff", "check", target], check=False)
    return completed.returncode
