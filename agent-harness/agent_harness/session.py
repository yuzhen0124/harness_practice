"""Conversation session persistence for multi-turn harness runs."""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SESSION_SCHEMA_VERSION = 1


def _utc_now() -> str:
    stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    return stamp.replace("+00:00", "Z")


def new_session_id() -> str:
    return f"sess-{uuid.uuid4().hex}"


@dataclass
class SessionState:
    session_id: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    turn_count: int = 0
    created_at: str = field(default_factory=_utc_now)
    updated_at: str = field(default_factory=_utc_now)

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema_version": SESSION_SCHEMA_VERSION,
            "session_id": self.session_id,
            "turn_count": self.turn_count,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "messages": self.messages,
        }

    @classmethod
    def from_payload(cls, payload: Any) -> "SessionState | None":
        if not isinstance(payload, dict):
            return None
        if payload.get("schema_version") != SESSION_SCHEMA_VERSION:
            return None
        session_id = payload.get("session_id")
        messages = payload.get("messages")
        if not isinstance(session_id, str) or not session_id.strip():
            return None
        if not isinstance(messages, list) or not all(
            isinstance(item, dict) for item in messages
        ):
            return None
        turn_count = payload.get("turn_count")
        if not isinstance(turn_count, int) or isinstance(turn_count, bool) or turn_count < 0:
            turn_count = 0
        created_at = payload.get("created_at")
        updated_at = payload.get("updated_at")
        return cls(
            session_id=session_id,
            messages=list(messages),
            turn_count=turn_count,
            created_at=created_at if isinstance(created_at, str) else _utc_now(),
            updated_at=updated_at if isinstance(updated_at, str) else _utc_now(),
        )


def resolve_session_path(workspace: Path, raw: str | os.PathLike[str] | None) -> Path | None:
    if raw is None or not str(raw).strip():
        return None
    path = Path(str(raw))
    if not path.is_absolute():
        path = workspace / path
    return path


def load_session(path: Path) -> SessionState | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return SessionState.from_payload(payload)


def save_session(path: Path, state: SessionState) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    state.updated_at = _utc_now()
    payload = json.dumps(state.to_payload(), ensure_ascii=False, indent=2) + "\n"
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(payload, encoding="utf-8")
    os.replace(temporary, path)
