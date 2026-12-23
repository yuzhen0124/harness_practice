"""Command-line entry point for one HarnessBench agent round."""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any

from .context import DEFAULT_CONTEXT_WINDOW, DEFAULT_MAX_TOKENS, reconcile_budget
from .loop import STOP_STATUS, AgentLoop, LoopConfig
from .session import (
    SessionState,
    load_session,
    new_session_id,
    resolve_session_path,
    save_session,
)
from .trajectory import TrajectoryRecorder


def _int_option(config: dict[str, Any], key: str, default: int) -> int:
    value = config.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return max(1, int(value))


def _float_option(config: dict[str, Any], key: str, default: float) -> float:
    value = config.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


def _optional_int(config: dict[str, Any], key: str) -> int | None:
    value = config.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return max(1, int(value))


def _optional_float(config: dict[str, Any], key: str) -> float | None:
    value = config.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return max(0.0, float(value))


def _load_config(path: Path) -> LoopConfig:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("harness config must be a JSON object")
    base_url = str(data.get("base_url") or "").strip()
    model = str(data.get("model") or "").strip()
    if not base_url or not model:
        raise ValueError("harness config requires base_url and model")
    context_window = _int_option(data, "context_window", DEFAULT_CONTEXT_WINDOW)
    max_tokens = _int_option(
        data, "max_tokens", min(DEFAULT_MAX_TOKENS, context_window)
    )
    context_window, max_tokens = reconcile_budget(context_window, max_tokens)
    return LoopConfig(
        base_url=base_url,
        model=model,
        max_tokens=max_tokens,
        temperature=_float_option(data, "temperature", 1.0),
        context_window=context_window,
        max_turns=_int_option(data, "max_turns", 150),
        thinking=str(data.get("thinking") or "high"),
        api_key=str(
            data.get("api_key")
            or os.environ.get("HARNESSBENCH_API_KEY")
            or "local-vllm-no-auth"
        ),
        task_id=str(data.get("task_id") or "unknown"),
        max_tool_calls=_optional_int(data, "max_tool_calls"),
        max_wall_time_sec=_optional_float(data, "max_wall_time_sec"),
        max_total_tokens=_optional_int(data, "max_total_tokens"),
        output_contract=(
            data.get("output_contract")
            if isinstance(data.get("output_contract"), dict)
            else None
        ),
        path_policy=(
            data.get("path_policy")
            if isinstance(data.get("path_policy"), dict)
            else None
        ),
        enforce_output_contract=bool(data.get("enforce_output_contract", False)),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Trace-first agent harness")
    parser.add_argument(
        "--prompt-file",
        default=os.environ.get("HARNESSBENCH_PROMPT"),
        help="File containing the task prompt for this round.",
    )
    parser.add_argument(
        "--config",
        default=os.environ.get("HARNESSBENCH_CONFIG"),
        help="Rendered harness config (JSON).",
    )
    parser.add_argument(
        "--workspace",
        default=os.environ.get("HARNESSBENCH_WORKSPACE", "/workspace"),
    )
    parser.add_argument(
        "--trace",
        default=os.environ.get("HARNESSBENCH_TRACE", "/state/agent-harness-trace"),
        help="Directory for trace.jsonl, or an explicit *.jsonl path.",
    )
    parser.add_argument(
        "--session-file",
        default=os.environ.get("HARNESSBENCH_SESSION_FILE"),
        help="Optional JSON file used to persist conversation history across turns.",
    )
    parser.add_argument(
        "--session-id",
        default=os.environ.get("HARNESSBENCH_SESSION_ID"),
        help="Optional session id for resuming a persisted conversation.",
    )
    args = parser.parse_args(argv)

    if not args.prompt_file or not Path(args.prompt_file).is_file():
        print("error: --prompt-file is missing or unreadable", file=sys.stderr)
        return 2
    if not args.config or not Path(args.config).is_file():
        print("error: --config is missing or unreadable", file=sys.stderr)
        return 2

    prompt = Path(args.prompt_file).read_text(encoding="utf-8")
    workspace = Path(args.workspace)
    trace_dir = Path(args.trace)
    workspace.mkdir(parents=True, exist_ok=True)
    recorder = TrajectoryRecorder(trace_dir)

    session_path = resolve_session_path(workspace, args.session_file)
    requested_session_id = (
        str(args.session_id).strip() if args.session_id else None
    )
    session_state: SessionState | None = None
    if session_path is not None:
        if requested_session_id:
            loaded = load_session(session_path)
            if loaded is not None and loaded.session_id == requested_session_id:
                session_state = loaded
            else:
                session_state = SessionState(session_id=requested_session_id)
        else:
            # No id means a fresh conversation turn (or a new session boundary).
            session_state = SessionState(session_id=new_session_id())

    exit_code = 1
    stop_reason = "harness_error"
    final_message = ""
    loop: AgentLoop | None = None
    try:
        config = _load_config(Path(args.config))
        loop = AgentLoop(
            config,
            workspace=workspace,
            prompt=prompt,
            recorder=recorder,
            session_id=session_state.session_id if session_state else None,
            session_turn=(
                session_state.turn_count + 1 if session_state else 1
            ),
            resumed_messages=session_state.messages if session_state else None,
        )
        exit_code, stop_reason, final_message = loop.run()
    except Exception as exc:  # noqa: BLE001 - always leave a usable trace
        recorder.record(
            "error",
            step=0,
            kind="uncaught_exception",
            message=f"{type(exc).__name__}: {exc}",
            traceback=traceback.format_exc(),
        )
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
    finally:
        messages = loop.messages if loop is not None else []
        if session_path is not None and session_state is not None and loop is not None:
            try:
                session_state.messages = list(loop.messages)
                session_state.turn_count += 1
                save_session(session_path, session_state)
            except OSError as exc:
                print(
                    f"agent-harness: failed to persist session: {exc}",
                    file=sys.stderr,
                    flush=True,
                )
        recorder.finalize(
            exit_code=exit_code,
            stop_reason=stop_reason,
            status=STOP_STATUS.get(stop_reason, "model_error"),
            final_message=final_message,
            messages=messages,
        )

    if exit_code != 0 and stop_reason == "harness_error":
        print("error: harness stopped before completing the round", file=sys.stderr)
    if final_message:
        print(final_message)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
