"""Self-tests for multi-turn conversation session persistence."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_harness.llm import ModelResponse  # noqa: E402
from agent_harness.loop import AgentLoop, LoopConfig  # noqa: E402
from agent_harness.session import (  # noqa: E402
    SessionState,
    load_session,
    save_session,
)
from agent_harness.trajectory import TrajectoryRecorder  # noqa: E402


class _FinalClient:
    def __init__(self, content: str) -> None:
        self.content = content
        self.seen_messages: list[list[dict]] = []

    def complete(self, messages, tools):  # noqa: ARG002
        self.seen_messages.append([dict(message) for message in messages])
        return ModelResponse(
            content=self.content,
            tool_calls=[],
            usage={},
            finish_reason="stop",
            raw={},
        )


class SessionStorageTests(unittest.TestCase):
    def test_session_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".agent_harness" / "session.json"
            state = SessionState(
                session_id="sess-test",
                messages=[
                    {"role": "system", "content": "sys"},
                    {"role": "user", "content": "first"},
                    {"role": "assistant", "content": "answer"},
                ],
                turn_count=1,
            )
            save_session(path, state)
            loaded = load_session(path)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.session_id, "sess-test")
            self.assertEqual(loaded.turn_count, 1)
            self.assertEqual(loaded.messages, state.messages)

    def test_corrupt_session_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.json"
            path.write_text("{not-json", encoding="utf-8")
            self.assertIsNone(load_session(path))


class LoopResumeTests(unittest.TestCase):
    def _config(self) -> LoopConfig:
        return LoopConfig(
            base_url="http://localhost:8887/v1",
            model="m",
            context_window=32768,
            max_tokens=8192,
        )

    def test_second_turn_receives_prior_messages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "workspace"
            workspace.mkdir()
            first_recorder = TrajectoryRecorder(Path(tmp) / "trace-1")
            first_client = _FinalClient("first answer")
            first = AgentLoop(
                self._config(),
                workspace=workspace,
                prompt="first question",
                recorder=first_recorder,
                client=first_client,
                session_id="sess-test",
                session_turn=1,
            )
            exit_code, stop_reason, final_message = first.run()
            self.assertEqual((exit_code, stop_reason, final_message), (0, "final_answer", "first answer"))

            second_recorder = TrajectoryRecorder(Path(tmp) / "trace-2")
            second_client = _FinalClient("second answer")
            second = AgentLoop(
                self._config(),
                workspace=workspace,
                prompt="second question",
                recorder=second_recorder,
                client=second_client,
                session_id="sess-test",
                session_turn=2,
                resumed_messages=first.messages,
            )
            second.run()

            sent = second_client.seen_messages[0]
            roles = [message["role"] for message in sent]
            self.assertEqual(roles, ["system", "user", "assistant", "user"])
            self.assertEqual(sent[1]["content"], "first question")
            self.assertEqual(sent[2]["content"], "first answer")
            self.assertEqual(sent[3]["content"], "second question")
            self.assertEqual(sum(1 for m in sent if m["role"] == "system"), 1)

            events = [
                json.loads(line)
                for line in second_recorder.path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            started = next(event for event in events if event["type"] == "run_started")
            self.assertEqual(started["session_id"], "sess-test")
            self.assertEqual(started["session_turn"], 2)
            self.assertIs(started["session_resumed"], True)
            self.assertEqual(started["message_count"], 4)


if __name__ == "__main__":
    unittest.main()
