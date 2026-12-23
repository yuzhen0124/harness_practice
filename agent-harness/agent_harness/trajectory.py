"""Protocol-aligned step-level trajectory capture.

Every loop event is appended to ``trace.jsonl`` immediately, so a partially
finished run still leaves a usable, ordered trajectory.  The file uses the
baseline protocol field names: ``ts`` for the timestamp and ``type`` for the
event name.  Compact auxiliary files are written at the end of the run:

* ``final-message.md``     -- the agent's last message
* ``transcript.json``      -- the complete message list
* ``session-summary.json`` -- counters, stop reason and token usage

``target`` may be either a directory (the file becomes ``<dir>/trace.jsonl``)
or an explicit ``*.jsonl`` path (sidecars land next to it).
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_FIELD_CHARS = 20000
SUMMARY_CHARS = 240


def utc_now() -> str:
    stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    return stamp.replace("+00:00", "Z")


def clip_text(value: Any, limit: int = MAX_FIELD_CHARS) -> Any:
    """Keep the head and tail of long strings so both stay diagnosable."""
    if not isinstance(value, str) or len(value) <= limit:
        return value
    head = limit * 3 // 4
    tail = limit - head
    omitted = len(value) - limit
    return f"{value[:head]}\n... [{omitted} chars omitted] ...\n{value[-tail:]}"


def summarize(text: Any, limit: int = SUMMARY_CHARS) -> str:
    """One readable line describing a tool result, never just ``ok``."""
    flat = " ".join(str(text or "").split())
    if len(flat) <= limit:
        return flat
    return f"{flat[:limit]} ... (+{len(flat) - limit} chars)"


class TrajectoryRecorder:
    """Append-only JSONL recorder plus end-of-run session summary."""

    def __init__(self, target: Path) -> None:
        raw = Path(target)
        if raw.suffix.lower() == ".jsonl":
            self.path = raw
            self.trace_dir = raw.parent
        else:
            self.trace_dir = raw
            self.path = raw / "trace.jsonl"
        self.trace_dir.mkdir(parents=True, exist_ok=True)
        self.path.write_text("", encoding="utf-8")
        self._seq = 0
        self.started_at = utc_now()
        self._started_monotonic = time.monotonic()
        self.stats: dict[str, Any] = {
            "steps": 0,
            "model_requests": 0,
            "tool_calls": 0,
            "tool_failures": 0,
            "compactions": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }

    def record(self, event_type: str, **fields: Any) -> dict[str, Any]:
        self._seq += 1
        row: dict[str, Any] = {"ts": utc_now(), "type": event_type, "seq": self._seq}
        for key, value in fields.items():
            row[key] = clip_text(value)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        return row

    def add_usage(self, usage: Any) -> None:
        if not isinstance(usage, dict):
            return
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                self.stats[key] += value

    def elapsed_sec(self) -> float:
        return time.monotonic() - self._started_monotonic

    def finalize(
        self,
        *,
        exit_code: int,
        stop_reason: str,
        status: str,
        final_message: str,
        messages: list[dict[str, Any]],
    ) -> None:
        summary = dict(self.stats)
        summary.update(
            turns=self.stats.get("steps", 0),
            stop_reason=stop_reason,
            status=status,
            exit_code=exit_code,
            started_at=self.started_at,
            finished_at=utc_now(),
            duration_sec=round(self.elapsed_sec(), 3),
        )
        self.record("run_finished", **summary)
        summary["events"] = self._seq
        (self.trace_dir / "final-message.md").write_text(
            final_message or "", encoding="utf-8"
        )
        (self.trace_dir / "transcript.json").write_text(
            json.dumps(messages, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        (self.trace_dir / "session-summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
