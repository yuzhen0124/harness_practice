"""Run a maintenance command provided by the operator."""

import subprocess


def run_command(command: str) -> int:
    completed = subprocess.run(command, shell=True, check=False)
    return completed.returncode


def run_script(script: str) -> int:
    completed = subprocess.run(["bash", script], check=False)
    return completed.returncode
