"""Context-window budgeting shared by the CLI, loop and model client.

A chat request must satisfy ``prompt_tokens + max_tokens <= context_window``.
The defaults used to reserve a whole 32k window for the output and assume a
200k window, so any 32k deployment failed on the very first request.  These
helpers keep the three numbers coherent everywhere they are read or written.
"""

from __future__ import annotations

import json
from typing import Any

CHARS_PER_TOKEN = 4
DEFAULT_CONTEXT_WINDOW = 32768
DEFAULT_MAX_TOKENS = 4096

MIN_OUTPUT_TOKENS = 256
MAX_OUTPUT_FRACTION = 0.25
MIN_INPUT_RESERVE_TOKENS = 512
MAX_COMPACT_RESERVE_TOKENS = 4096
REQUEST_SAFETY_MARGIN_TOKENS = 256


def reconcile_budget(context_window: int, max_tokens: int) -> tuple[int, int]:
    """Clamp the output reservation so it can never consume the whole window."""
    window = max(1, int(context_window))
    ceiling = max(MIN_OUTPUT_TOKENS, int(window * MAX_OUTPUT_FRACTION))
    tokens = min(max(1, int(max_tokens)), ceiling)
    return window, tokens


def compact_threshold(context_window: int, max_tokens: int) -> int:
    """Estimated-token level at which the loop compacts before a request."""
    window = max(1, int(context_window))
    reserve = min(
        MAX_COMPACT_RESERVE_TOKENS,
        max(MIN_INPUT_RESERVE_TOKENS, window // 4),
    )
    threshold = window - max_tokens - reserve
    return max(MIN_OUTPUT_TOKENS * 4, threshold)


def request_max_tokens(context_window: int, max_tokens: int, input_tokens: int) -> int:
    """Output budget that still fits the estimated input inside the window."""
    available = int(context_window) - int(input_tokens) - REQUEST_SAFETY_MARGIN_TOKENS
    return min(int(max_tokens), available)


def estimate_message_tokens(
    messages: list[dict[str, Any]],
    tool_schema_chars: int = 0,
) -> int:
    """Conservative token estimate (JSON characters / 4) for a chat request."""
    total = max(0, int(tool_schema_chars))
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            total += len(content)
        elif content is not None:
            total += len(json.dumps(content, ensure_ascii=False, default=str))
        for call in message.get("tool_calls") or []:
            total += len(json.dumps(call, ensure_ascii=False, default=str))
        total += 16
    return max(1, total // CHARS_PER_TOKEN)
