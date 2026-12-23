"""Render a baseline ``run.json`` into a harness config.

The baseline protocol keeps task metadata (``run.json``, produced by
``run_task.py --prepare``) separate from the model endpoint.  This module joins
them into the single JSON object ``cli.py`` consumes.

Usage::

    python -m agent_harness.render --run-json .runs/T01/run.json \
        --base-url http://host.docker.internal:8000/v1 \
        --model glm-5.3-flash --out .runs/T01/run/harness-config.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .context import reconcile_budget

DEFAULT_MODEL_PARAMS: dict[str, Any] = {
    "temperature": 0.6,
    "max_tokens": 4096,
    "context_window": 128000,
    "thinking": "low",
    "max_turns": 15,
}


def render_config(
    run: dict[str, Any],
    *,
    base_url: str,
    model: str,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge task metadata and model endpoint into one harness config."""
    if not isinstance(run, dict):
        raise ValueError("run.json must be a JSON object")
    if not str(base_url or "").strip() or not str(model or "").strip():
        raise ValueError("base_url and model are required")

    params = dict(DEFAULT_MODEL_PARAMS)
    for key, value in (run.get("model_params") or {}).items():
        if value is not None:
            params[key] = value
    budget = run.get("budget") or {}

    max_turns = budget.get("max_turns") or params.get("max_turns") or 15
    try:
        context_window = max(1, int(params.get("context_window") or 128000))
        max_tokens = max(1, int(params.get("max_tokens") or 4096))
    except (TypeError, ValueError):
        context_window, max_tokens = 128000, 4096
    context_window, max_tokens = reconcile_budget(context_window, max_tokens)
    config: dict[str, Any] = {
        "base_url": str(base_url).rstrip("/"),
        "model": str(model),
        "temperature": params.get("temperature", 0.6),
        "max_tokens": max_tokens,
        "context_window": context_window,
        "thinking": params.get("thinking", "low"),
        "max_turns": max(1, int(max_turns)),
        "max_tool_calls": budget.get("max_tool_calls"),
        "max_wall_time_sec": budget.get("max_wall_time_sec"),
        "max_total_tokens": budget.get("max_total_tokens"),
        "task_id": run.get("task_id"),
        "required_artifacts": run.get("required_artifacts") or [],
        "protected_inputs": run.get("protected_inputs") or [],
    }
    if overrides:
        config.update(overrides)
    return config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render a baseline run.json into a harness config"
    )
    parser.add_argument("--run-json", required=True, help="run.json produced by --prepare")
    parser.add_argument("--base-url", required=True, help="OpenAI-compatible endpoint")
    parser.add_argument("--model", required=True)
    parser.add_argument("--out", help="Write the config here instead of stdout only")
    args = parser.parse_args(argv)

    run = json.loads(Path(args.run_json).read_text(encoding="utf-8"))
    config = render_config(run, base_url=args.base_url, model=args.model)
    payload = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
