"""OpenAI-compatible chat completions client.

HarnessBench injects a per-trial proxy URL as ``base_url``; the harness never
sees the upstream API key.  Requests are sent non-streamed so one response maps
cleanly onto one trajectory step.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from .context import (
    MIN_OUTPUT_TOKENS,
    estimate_message_tokens,
    request_max_tokens,
)


class ModelError(RuntimeError):
    """Unrecoverable model/transport failure for the current round."""


class TurnBudgetExceeded(ModelError):
    """The benchmark proxy refused further generation requests."""


class ContextOverflowError(ModelError):
    """The request does not fit the model context window."""

    def __init__(self, message: str, *, context_limit: int | None = None) -> None:
        super().__init__(message)
        self.context_limit = context_limit


class _RetryableModelError(ModelError):
    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


_CONTEXT_OVERFLOW_MARKERS = (
    "maximum input length",
    "context length is only",
    "maximum context length",
    "context_length_exceeded",
    "maximum input tokens",
    "reduce the length of the messages",
)

_CONTEXT_LIMIT_PATTERNS = (
    re.compile(r"context length is only (\d+)", re.IGNORECASE),
    re.compile(r"maximum context length is (\d+)", re.IGNORECASE),
    re.compile(r"context window[^\d]{0,24}(\d+)", re.IGNORECASE),
)

_MODEL_CONTEXT_KEYS = (
    "max_model_len",
    "context_length",
    "max_context_length",
    "context_window",
)


def is_context_overflow(detail: str) -> bool:
    lowered = (detail or "").lower()
    return any(marker in lowered for marker in _CONTEXT_OVERFLOW_MARKERS)


def context_overflow_limit(detail: str) -> int | None:
    text = detail or ""
    for pattern in _CONTEXT_LIMIT_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        value = int(match.group(1))
        if value > 0:
            return value
    return None


def parse_model_context_window(data: Any, model: str) -> int | None:
    """Read a model's context limit from an OpenAI-compatible ``/models`` payload."""
    entries = data.get("data") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        return None
    chosen: dict[str, Any] | None = None
    for entry in entries:
        if isinstance(entry, dict) and entry.get("id") == model:
            chosen = entry
            break
    if chosen is None and len(entries) == 1 and isinstance(entries[0], dict):
        chosen = entries[0]
    if chosen is None:
        return None
    for key in _MODEL_CONTEXT_KEYS:
        value = chosen.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return None


@dataclass
class ToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    parse_error: str | None = None
    raw_arguments: str = ""


@dataclass
class ModelResponse:
    content: str
    tool_calls: list[ToolCall]
    usage: dict[str, Any]
    finish_reason: str | None
    raw: dict[str, Any]


def _message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks: list[str] = []
        for item in content:
            if isinstance(item, str):
                chunks.append(item)
            elif isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    chunks.append(text)
        return "".join(chunks)
    return ""


class ChatCompletionsClient:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        max_tokens: int,
        temperature: float,
        api_key: str = "local-vllm-no-auth",
        timeout_sec: float = 1800.0,
        max_attempts: int = 3,
        context_window: int | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.url = self.base_url + "/chat/completions"
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.api_key = api_key
        self.timeout_sec = timeout_sec
        self.max_attempts = max(1, max_attempts)
        self.context_window = int(context_window) if context_window else None

    def discover_context_window(self, timeout_sec: float = 5.0) -> int | None:
        """Ask the endpoint for its real context limit, if it advertises one."""
        request = urllib.request.Request(
            self.base_url + "/models",
            headers={"Authorization": f"Bearer {self.api_key}"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_sec) as response:
                raw = response.read()
        except Exception:  # noqa: BLE001 - discovery is best effort
            return None
        try:
            data = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            return None
        return parse_model_context_window(data, self.model)

    def _effective_max_tokens(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> int:
        if not self.context_window:
            return self.max_tokens
        schema_chars = len(json.dumps(tools, ensure_ascii=False)) if tools else 0
        input_tokens = estimate_message_tokens(messages, schema_chars)
        allowed = request_max_tokens(
            self.context_window, self.max_tokens, input_tokens
        )
        required = min(self.max_tokens, MIN_OUTPUT_TOKENS)
        if allowed < required:
            raise ContextOverflowError(
                f"estimated input {input_tokens} tokens leaves {allowed} output "
                f"tokens in a {self.context_window}-token window",
                context_limit=self.context_window,
            )
        return allowed

    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ModelResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                payload["max_tokens"] = self._effective_max_tokens(messages, tools)
                return self._parse(self._post(payload))
            except TurnBudgetExceeded:
                raise
            except ContextOverflowError as exc:
                limit = exc.context_limit
                if (
                    limit
                    and limit > 0
                    and limit != self.context_window
                    and attempt < self.max_attempts
                ):
                    self.context_window = limit
                    self.max_tokens = min(self.max_tokens, max(1, limit // 4))
                    continue
                raise
            except _RetryableModelError as exc:
                last_error = exc
                if attempt >= self.max_attempts:
                    break
                delay = exc.retry_after or min(2**attempt, 30)
                time.sleep(delay)
        raise ModelError(f"model request failed after retries: {last_error}")

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_sec) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            if exc.code == 400 and "max_agent_turns_exceeded" in detail:
                raise TurnBudgetExceeded(detail) from exc
            if exc.code == 400 and is_context_overflow(detail):
                raise ContextOverflowError(
                    f"HTTP 400: {detail[:2000]}",
                    context_limit=context_overflow_limit(detail),
                ) from exc
            message = f"HTTP {exc.code}: {detail[:2000]}"
            if exc.code in {408, 409, 425, 429} or exc.code >= 500:
                raise _RetryableModelError(message) from exc
            raise ModelError(message) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise _RetryableModelError(
                f"{type(exc).__name__}: {exc}"
            ) from exc
        try:
            data = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise _RetryableModelError(f"invalid JSON response: {exc}") from exc
        if not isinstance(data, dict):
            raise _RetryableModelError("model response is not a JSON object")
        return data

    def _parse(self, data: dict[str, Any]) -> ModelResponse:
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            error = data.get("error")
            if isinstance(error, dict) and "max_agent_turns_exceeded" in str(
                error.get("type")
            ):
                raise TurnBudgetExceeded(str(error))
            raise _RetryableModelError(
                f"response has no choices: {json.dumps(data, ensure_ascii=False)[:1000]}"
            )
        choice = choices[0] if isinstance(choices[0], dict) else {}
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        content = _message_text(message.get("content"))

        tool_calls: list[ToolCall] = []
        raw_calls = message.get("tool_calls")
        if isinstance(raw_calls, list):
            for index, raw_call in enumerate(raw_calls):
                if not isinstance(raw_call, dict):
                    continue
                function = raw_call.get("function")
                function = function if isinstance(function, dict) else {}
                name = str(function.get("name") or "")
                raw_arguments = function.get("arguments")
                arguments: dict[str, Any] = {}
                parse_error: str | None = None
                if isinstance(raw_arguments, dict):
                    arguments = raw_arguments
                elif isinstance(raw_arguments, str) and raw_arguments.strip():
                    try:
                        parsed = json.loads(raw_arguments)
                    except json.JSONDecodeError as exc:
                        parse_error = str(exc)
                    else:
                        arguments = parsed if isinstance(parsed, dict) else {
                            "value": parsed
                        }
                tool_calls.append(
                    ToolCall(
                        call_id=str(raw_call.get("id") or f"call_{index}"),
                        name=name,
                        arguments=arguments,
                        parse_error=parse_error,
                        raw_arguments=(
                            raw_arguments
                            if isinstance(raw_arguments, str)
                            else json.dumps(raw_arguments, ensure_ascii=False)
                        ),
                    )
                )

        usage = data.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        finish_reason = choice.get("finish_reason")
        return ModelResponse(
            content=content,
            tool_calls=tool_calls,
            usage=usage,
            finish_reason=finish_reason if isinstance(finish_reason, str) else None,
            raw=data,
        )
