"""The agent loop: model -> tool calls -> tool results -> model."""

from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .context import (
    CHARS_PER_TOKEN,
    DEFAULT_CONTEXT_WINDOW,
    DEFAULT_MAX_TOKENS,
    compact_threshold as compute_compact_threshold,
    estimate_message_tokens,
    reconcile_budget,
)
from .llm import (
    ChatCompletionsClient,
    ContextOverflowError,
    ModelError,
    ModelResponse,
    ToolCall,
    TurnBudgetExceeded,
)
from .prompts import build_system_prompt
from .tools import TOOL_SCHEMAS, OutputContract, ToolBox, ToolPolicy, ToolResult
from .trajectory import TrajectoryRecorder, summarize

TOOL_RESULT_LIMIT_CHARS = 20000
KEEP_RECENT_TOOL_RESULTS = 4
MAX_CONTEXT_RECOVERIES = 2

COMPACT_SHRINK_THRESHOLD = 2000
COMPACT_PREVIEW_HEAD = 1200
COMPACT_PREVIEW_TAIL = 400
FORCE_COMPACT_THRESHOLD = 800
FORCE_COMPACT_HEAD = 400
FORCE_COMPACT_TAIL = 200

# Protocol status for each stop reason: anything stopped by a resource limit is
# a timeout, anything stopped by the model transport is a model error.
STOP_STATUS = {
    "final_answer": "completed",
    "empty_response": "completed",
    "max_turns": "timeout",
    "max_tool_calls": "timeout",
    "max_wall_time": "timeout",
    "max_total_tokens": "timeout",
    "turn_budget_exceeded": "timeout",
    "model_error": "model_error",
    "harness_error": "model_error",
}


@dataclass
class LoopConfig:
    base_url: str
    model: str
    max_tokens: int = DEFAULT_MAX_TOKENS
    temperature: float = 1.0
    context_window: int = DEFAULT_CONTEXT_WINDOW
    max_turns: int = 150
    thinking: str = "high"
    api_key: str = "local-vllm-no-auth"
    task_id: str = "unknown"
    max_tool_calls: int | None = None
    max_wall_time_sec: float | None = None
    max_total_tokens: int | None = None
    output_contract: dict[str, Any] | None = None
    path_policy: dict[str, Any] | None = None
    enforce_output_contract: bool = False

    def __post_init__(self) -> None:
        self.context_window, self.max_tokens = reconcile_budget(
            self.context_window, self.max_tokens
        )


_TEXT_TOOL_BLOCK = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)


def typed_tool_outcome(result: ToolResult) -> dict[str, Any]:
    """Structured outcome fields kept separate from the human-readable text."""
    data = result.data if isinstance(result.data, dict) else {}
    is_error = bool(result.is_error) or data.get("is_error") is True
    outcome: dict[str, Any] = {
        "is_error": is_error,
        "status": "failed" if is_error else "completed",
    }
    exit_code = data.get("exit_code")
    if isinstance(exit_code, int) and not isinstance(exit_code, bool):
        outcome["exit_code"] = exit_code
    timed_out = data.get("timed_out")
    if isinstance(timed_out, bool):
        outcome["timed_out"] = timed_out
    return outcome


def _arguments_from(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def parse_text_tool_calls(content: str, known_tools: set[str]) -> list[ToolCall]:
    """Recover tool calls that a model printed as text instead of calling them.

    Only two unambiguous shapes are accepted: a whole-message JSON object, or an
    explicit ``<tool_call>...</tool_call>`` block.  Prose that merely mentions a
    tool name is left untouched.
    """
    text = (content or "").strip()
    if not text:
        return []
    candidates: list[str] = [match.group(1) for match in _TEXT_TOOL_BLOCK.finditer(text)]
    if text.startswith("```") and text.endswith("```"):
        body = text.strip("`")
        if body.startswith("json"):
            body = body[4:]
        candidates.append(body.strip())
    elif text.startswith("{") and text.endswith("}"):
        candidates.append(text)

    calls: list[ToolCall] = []
    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        name = payload.get("name") or payload.get("tool")
        if not isinstance(name, str) or name not in known_tools:
            continue
        arguments = _arguments_from(
            payload.get("arguments", payload.get("parameters", payload.get("input")))
        )
        if arguments is None:
            arguments = {}
        calls.append(
            ToolCall(
                call_id=f"text_{len(calls)}",
                name=name,
                arguments=arguments,
                raw_arguments=json.dumps(arguments, ensure_ascii=False),
            )
        )
    return calls


class AgentLoop:
    def __init__(
        self,
        config: LoopConfig,
        *,
        workspace: Path,
        prompt: str,
        recorder: TrajectoryRecorder,
        client: ChatCompletionsClient | None = None,
        session_id: str | None = None,
        session_turn: int = 1,
        resumed_messages: list[dict[str, Any]] | None = None,
    ) -> None:
        self.config = config
        self.workspace = workspace.resolve()
        self.recorder = recorder
        self.session_id = session_id
        self.session_turn = session_turn
        self.resumed = bool(resumed_messages)
        contract = OutputContract.from_config(config.output_contract)
        if contract is None:
            contract = OutputContract.from_prompt(prompt)
        policy = ToolPolicy.from_config(config.path_policy)
        prompt_policy = ToolPolicy.from_prompt(prompt)
        if policy is None:
            policy = prompt_policy
        else:
            policy = policy.merge(prompt_policy)
        self.tools = ToolBox(
            self.workspace,
            output_contract=contract,
            policy=policy,
            enforce_output_contract=config.enforce_output_contract,
        )
        self.client = client or ChatCompletionsClient(
            base_url=config.base_url,
            model=config.model,
            max_tokens=config.max_tokens,
            temperature=config.temperature,
            api_key=config.api_key,
            context_window=config.context_window,
        )
        self._prompt_calibration = 1.0
        self._context_window_source = "config"
        system_message = {
            "role": "system",
            "content": build_system_prompt(self.workspace, config.max_turns),
        }
        history: list[dict[str, Any]] = []
        if resumed_messages:
            history = [
                dict(message)
                for message in resumed_messages
                if isinstance(message, dict) and message.get("role") != "system"
            ]
        self.messages: list[dict[str, Any]] = [system_message, *history, {"role": "user", "content": prompt}]
        self._refresh_context_limits()
        if client is None:
            discovered = self.client.discover_context_window()
            if discovered and discovered < self.config.context_window:
                self._apply_context_window(
                    discovered, source="models_endpoint", record=False
                )

    def run(self) -> tuple[int, str, str]:
        self.recorder.record(
            "run_started",
            model=self.config.model,
            task_id=self.config.task_id,
            base_url=self.config.base_url,
            workspace=str(self.workspace),
            max_turns=self.config.max_turns,
            context_window=self.config.context_window,
            context_window_source=self._context_window_source,
            max_tokens=self.config.max_tokens,
            compact_threshold=self.compact_threshold,
            budget={
                "max_tool_calls": self.config.max_tool_calls,
                "max_wall_time_sec": self.config.max_wall_time_sec,
                "max_total_tokens": self.config.max_total_tokens,
            },
            prompt_chars=len(str(self.messages[-1]["content"])),
            session_id=self.session_id,
            session_turn=self.session_turn,
            session_resumed=self.resumed,
            message_count=len(self.messages),
        )

        for step in range(1, self.config.max_turns + 1):
            self.recorder.stats["steps"] = step
            exhausted = self._budget_exhausted(step)
            if exhausted:
                return 0, exhausted, ""
            self._maybe_compact(step)
            response, failure = self._request_model(step)
            if failure is not None:
                return failure

            calls = response.tool_calls
            if not calls:
                calls = parse_text_tool_calls(
                    response.content, set(self.tools.handlers)
                )
                if calls:
                    self.recorder.record(
                        "text_tool_fallback",
                        step=step,
                        recovered=[
                            {"name": call.name, "arguments": call.arguments}
                            for call in calls
                        ],
                    )

            if not calls:
                self.messages.append(
                    {"role": "assistant", "content": response.content}
                )
                stop_reason = "final_answer" if response.content.strip() else "empty_response"
                return 0, stop_reason, response.content

            self._append_assistant_message(response, calls)
            for call in calls:
                exhausted = self._budget_exhausted(step)
                if exhausted:
                    return 0, exhausted, ""
                if self._tool_calls_exhausted(step):
                    return 0, "max_tool_calls", ""
                self._execute_tool_call(step, call)

        self.recorder.record("turn_limit_reached", steps=self.config.max_turns)
        return 0, "max_turns", ""

    def _request_model(
        self, step: int
    ) -> tuple[ModelResponse | None, tuple[int, str, str] | None]:
        """Send one model request, compacting and retrying on context overflow."""
        recoveries = 0
        while True:
            estimated = self._estimate_tokens()
            self.recorder.record(
                "model_request",
                step=step,
                attempt=recoveries + 1,
                message_count=len(self.messages),
                estimated_tokens=estimated,
            )
            started = time.monotonic()
            try:
                response = self.client.complete(self.messages, TOOL_SCHEMAS)
            except TurnBudgetExceeded as exc:
                self.recorder.record(
                    "error", step=step, kind="turn_budget_exceeded", message=str(exc)
                )
                print(
                    f"agent-harness: turn budget exhausted: {exc}",
                    file=sys.stderr,
                    flush=True,
                )
                return None, (1, "turn_budget_exceeded", "")
            except ContextOverflowError as exc:
                learned = exc.context_limit
                if learned and learned < self.config.context_window:
                    self._apply_context_window(learned, source="overflow_error")
                if recoveries >= MAX_CONTEXT_RECOVERIES or not self._force_compact(step):
                    self.recorder.record(
                        "error", step=step, kind="context_overflow", message=str(exc)
                    )
                    print(
                        f"agent-harness: context overflow: {exc}",
                        file=sys.stderr,
                        flush=True,
                    )
                    return None, (1, "model_error", "")
                recoveries += 1
                continue
            except ModelError as exc:
                self.recorder.record(
                    "error", step=step, kind="model_error", message=str(exc)
                )
                print(
                    f"agent-harness: model request failed: {exc}",
                    file=sys.stderr,
                    flush=True,
                )
                return None, (1, "model_error", "")
            duration_ms = round((time.monotonic() - started) * 1000, 1)

            self.recorder.stats["model_requests"] += 1
            self.recorder.add_usage(response.usage)
            self._calibrate_prompt_tokens(response.usage, estimated)
            self._sync_learned_context_window()
            self.recorder.record(
                "model_response",
                step=step,
                duration_ms=duration_ms,
                finish_reason=response.finish_reason,
                usage=response.usage,
                content=response.content,
                tool_calls=[
                    {
                        "call_id": call.call_id,
                        "name": call.name,
                        "arguments": call.arguments,
                        "parse_error": call.parse_error,
                    }
                    for call in response.tool_calls
                ],
            )
            return response, None

    # ------------------------------------------------------------------ budget

    def _budget_exhausted(self, step: int) -> str | None:
        """Stop before the next model request or tool call when a budget is spent."""
        wall_limit = self.config.max_wall_time_sec
        if wall_limit and self.recorder.elapsed_sec() > wall_limit:
            message = (
                f"wall clock {self.recorder.elapsed_sec():.1f}s exceeds "
                f"max_wall_time_sec={wall_limit}"
            )
            self.recorder.record("error", step=step, kind="wall_time_exceeded", message=message)
            print(f"agent-harness: {message}", file=sys.stderr, flush=True)
            return "max_wall_time"

        token_limit = self.config.max_total_tokens
        used = self.recorder.stats["total_tokens"]
        if token_limit and used >= token_limit:
            message = f"total tokens {used} reached max_total_tokens={token_limit}"
            self.recorder.record("error", step=step, kind="token_budget_exceeded", message=message)
            print(f"agent-harness: {message}", file=sys.stderr, flush=True)
            return "max_total_tokens"
        return None

    def _tool_calls_exhausted(self, step: int) -> bool:
        limit = self.config.max_tool_calls
        if not limit or self.recorder.stats["tool_calls"] < limit:
            return False
        message = f"tool calls reached max_tool_calls={limit}"
        self.recorder.record("error", step=step, kind="tool_budget_exceeded", message=message)
        print(f"agent-harness: {message}", file=sys.stderr, flush=True)
        return True

    # ------------------------------------------------------------------ turns

    def _append_assistant_message(
        self,
        response: ModelResponse,
        calls: list[ToolCall],
    ) -> None:
        serialized: list[dict[str, Any]] = []
        for call in calls:
            raw_arguments = (
                "{}"
                if call.parse_error
                else call.raw_arguments or json.dumps(call.arguments, ensure_ascii=False)
            )
            serialized.append(
                {
                    "id": call.call_id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": raw_arguments},
                }
            )
        self.messages.append(
            {
                "role": "assistant",
                "content": response.content or "",
                "tool_calls": serialized,
            }
        )

    def _execute_tool_call(self, step: int, call: ToolCall) -> None:
        self.recorder.record(
            "tool_call",
            step=step,
            call_id=call.call_id,
            tool=call.name,
            arguments=call.arguments,
            argument_parse_error=call.parse_error,
        )
        started = time.monotonic()
        if call.parse_error:
            result = ToolResult(
                f"ERROR: tool arguments are not valid JSON: {call.parse_error}", True
            )
        else:
            result = self.tools.run(call.name, call.arguments)
        duration_ms = round((time.monotonic() - started) * 1000, 1)

        self.recorder.stats["tool_calls"] += 1
        if result.is_error:
            self.recorder.stats["tool_failures"] += 1
        extra = {"data": result.data} if result.data else {}
        self.recorder.record(
            "tool_result",
            step=step,
            call_id=call.call_id,
            tool=call.name,
            ok=not result.is_error,
            summary=summarize(result.content),
            duration_ms=duration_ms,
            result_chars=len(result.content),
            result=result.content,
            **typed_tool_outcome(result),
            **extra,
        )
        content = result.content
        limit = self.tool_result_limit_chars
        if len(content) > limit:
            content = (
                content[: limit // 2]
                + "\n... [tool result truncated] ...\n"
                + content[-limit // 2 :]
            )
        self.messages.append(
            {
                "role": "tool",
                "tool_call_id": call.call_id,
                "content": content,
            }
        )

    # ------------------------------------------------------------- context

    def _refresh_context_limits(self) -> None:
        self.compact_threshold = compute_compact_threshold(
            self.config.context_window, self.config.max_tokens
        )
        self.tool_result_limit_chars = min(
            TOOL_RESULT_LIMIT_CHARS,
            max(2000, self.config.context_window // 8 * CHARS_PER_TOKEN),
        )
        for attribute, value in (
            ("context_window", self.config.context_window),
            ("max_tokens", self.config.max_tokens),
        ):
            if hasattr(self.client, attribute):
                setattr(self.client, attribute, value)

    def _apply_context_window(
        self,
        context_window: int,
        *,
        source: str,
        record: bool = True,
    ) -> None:
        previous_window = self.config.context_window
        previous_max_tokens = self.config.max_tokens
        window, max_tokens = reconcile_budget(context_window, self.config.max_tokens)
        if window == previous_window and max_tokens == previous_max_tokens:
            return
        self.config.context_window = window
        self.config.max_tokens = max_tokens
        self._context_window_source = source
        self._refresh_context_limits()
        if record:
            self.recorder.record(
                "context_window_updated",
                source=source,
                previous_context_window=previous_window,
                context_window=window,
                previous_max_tokens=previous_max_tokens,
                max_tokens=max_tokens,
                compact_threshold=self.compact_threshold,
            )

    def _sync_learned_context_window(self) -> None:
        """Adopt a smaller window the client discovered from the provider."""
        learned = getattr(self.client, "context_window", None)
        if (
            isinstance(learned, int)
            and not isinstance(learned, bool)
            and 0 < learned < self.config.context_window
        ):
            self._apply_context_window(learned, source="provider_response")

    def _calibrate_prompt_tokens(self, usage: Any, estimated: int) -> None:
        if not isinstance(usage, dict) or estimated <= 0:
            return
        actual = usage.get("prompt_tokens")
        if not isinstance(actual, int) or isinstance(actual, bool) or actual <= 0:
            return
        observed = min(4.0, max(0.25, actual / estimated))
        self._prompt_calibration = round(
            0.5 * self._prompt_calibration + 0.5 * observed, 4
        )

    def _tool_schema_chars(self) -> int:
        return len(json.dumps(TOOL_SCHEMAS, ensure_ascii=False))

    def _estimate_tokens(self) -> int:
        raw = estimate_message_tokens(self.messages, self._tool_schema_chars())
        return max(1, int(round(raw * self._prompt_calibration)))

    # ------------------------------------------------------------- compaction

    def _maybe_compact(self, step: int) -> None:
        before = self._estimate_tokens()
        if before <= self.compact_threshold:
            return

        tool_indexes = [
            index
            for index, message in enumerate(self.messages)
            if message.get("role") == "tool"
        ]
        for index in tool_indexes[:-KEEP_RECENT_TOOL_RESULTS]:
            content = self.messages[index].get("content")
            if isinstance(content, str) and len(content) > COMPACT_SHRINK_THRESHOLD:
                self.messages[index]["content"] = (
                    content[:COMPACT_PREVIEW_HEAD]
                    + "\n... [compacted] ...\n"
                    + content[-COMPACT_PREVIEW_TAIL:]
                )

        if self._estimate_tokens() > self.compact_threshold:
            self._drop_oldest_groups()

        after = self._estimate_tokens()
        self.recorder.stats["compactions"] += 1
        self.recorder.record(
            "compact",
            step=step,
            reason="threshold",
            tokens_before=before,
            tokens_after=after,
            threshold=self.compact_threshold,
            still_over_threshold=after > self.compact_threshold,
        )

    def _force_compact(self, step: int) -> bool:
        """Aggressive compaction used after a provider context-overflow error."""
        before = self._estimate_tokens()
        for message in self.messages:
            if message.get("role") != "tool":
                continue
            content = message.get("content")
            if isinstance(content, str) and len(content) > FORCE_COMPACT_THRESHOLD:
                message["content"] = (
                    content[:FORCE_COMPACT_HEAD]
                    + "\n... [compacted] ...\n"
                    + content[-FORCE_COMPACT_TAIL:]
                )
        self._drop_oldest_groups()
        after = self._estimate_tokens()
        changed = after < before
        self.recorder.stats["compactions"] += 1
        self.recorder.record(
            "compact",
            step=step,
            reason="context_overflow",
            aggressive=True,
            tokens_before=before,
            tokens_after=after,
            threshold=self.compact_threshold,
            changed=changed,
        )
        return changed

    def _drop_oldest_groups(self) -> bool:
        """Drop whole assistant/tool groups, keeping the system prompt and task."""
        if len(self.messages) <= 2:
            return False
        head = self.messages[:2]
        groups: list[list[dict[str, Any]]] = []
        current: list[dict[str, Any]] = []
        for message in self.messages[2:]:
            if message.get("role") == "assistant" and current:
                groups.append(current)
                current = [message]
            else:
                current.append(message)
        if current:
            groups.append(current)

        schema_chars = self._tool_schema_chars()

        def group_tokens(items: list[list[dict[str, Any]]]) -> int:
            flat = head + [m for group in items for m in group]
            return estimate_message_tokens(flat, schema_chars)

        dropped = False
        while groups and group_tokens(groups) > self.compact_threshold:
            groups.pop(0)
            dropped = True
        self.messages = head + [message for group in groups for message in group]
        return dropped
