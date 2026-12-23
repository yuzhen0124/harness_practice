"""Self-tests for context-window budgeting and overflow recovery.

Run from ``agent-harness/``::

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_harness import cli  # noqa: E402
from agent_harness.context import (  # noqa: E402
    compact_threshold,
    estimate_message_tokens,
    reconcile_budget,
    request_max_tokens,
)
from agent_harness.llm import (  # noqa: E402
    ChatCompletionsClient,
    ContextOverflowError,
    ModelResponse,
    context_overflow_limit,
    is_context_overflow,
    parse_model_context_window,
)
from agent_harness.loop import AgentLoop, LoopConfig  # noqa: E402
from agent_harness.render import render_config  # noqa: E402
from agent_harness.trajectory import TrajectoryRecorder  # noqa: E402

VLLM_OVERFLOW_DETAIL = (
    "You passed 7855 input characters and requested 32768 output tokens. "
    "However, the model's context length is only 32768 tokens, resulting in "
    "a maximum input length of 0 tokens"
)


class _FakeResponse:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class _FinalClient:
    """Minimal fake client that returns a final answer immediately."""

    def __init__(self, content: str = "done") -> None:
        self.content = content
        self.calls = 0
        self.context_window = 32768
        self.max_tokens = 8192

    def complete(self, messages, tools):  # noqa: ARG002
        self.calls += 1
        return ModelResponse(
            content=self.content,
            tool_calls=[],
            usage={},
            finish_reason="stop",
            raw={},
        )


class _OverflowOnceClient(_FinalClient):
    def __init__(self) -> None:
        super().__init__()
        self.overflowed = False

    def complete(self, messages, tools):
        self.calls += 1
        if not self.overflowed:
            self.overflowed = True
            raise ContextOverflowError("context length exceeded", context_limit=32768)
        return ModelResponse(
            content="done",
            tool_calls=[],
            usage={},
            finish_reason="stop",
            raw={},
        )


class BudgetTests(unittest.TestCase):
    def test_reconcile_budget_clamps_contradictory_output_reservation(self) -> None:
        self.assertEqual(reconcile_budget(32768, 32768), (32768, 8192))
        self.assertEqual(reconcile_budget(200000, 32768), (200000, 32768))
        self.assertEqual(reconcile_budget(4096, 4096), (4096, 1024))
        self.assertEqual(reconcile_budget(128000, 4096), (128000, 4096))
        self.assertEqual(reconcile_budget(2048, 128), (2048, 128))

    def test_compact_threshold_leaves_room_for_output_and_input(self) -> None:
        threshold = compact_threshold(32768, 8192)
        self.assertEqual(threshold, 20480)
        self.assertLess(threshold + 8192, 32768)
        self.assertEqual(compact_threshold(4096, 1024), 2048)
        self.assertGreaterEqual(compact_threshold(256, 64), 256)

    def test_request_max_tokens_fits_input_inside_window(self) -> None:
        allowed = request_max_tokens(32768, 8192, 1000)
        self.assertEqual(allowed, 8192)
        self.assertLessEqual(1000 + allowed, 32768)
        self.assertEqual(request_max_tokens(4096, 1024, 3000), 840)

    def test_estimate_includes_tool_schema_chars(self) -> None:
        messages = [{"role": "user", "content": "a" * 400}]
        without_schema = estimate_message_tokens(messages, 0)
        with_schema = estimate_message_tokens(messages, 4000)
        self.assertEqual(with_schema - without_schema, 1000)


class ConfigTests(unittest.TestCase):
    def _load(self, payload: dict) -> LoopConfig:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            return cli._load_config(path)

    def test_load_config_defaults_are_coherent(self) -> None:
        config = self._load({"base_url": "http://localhost:8887/v1", "model": "m"})
        self.assertEqual(config.context_window, 32768)
        self.assertEqual(config.max_tokens, 4096)

    def test_load_config_reconciles_large_output_reservation(self) -> None:
        config = self._load(
            {
                "base_url": "http://localhost:8887/v1",
                "model": "m",
                "context_window": 32768,
                "max_tokens": 32768,
            }
        )
        self.assertEqual(config.context_window, 32768)
        self.assertEqual(config.max_tokens, 8192)

    def test_load_config_defaults_max_tokens_from_small_window(self) -> None:
        config = self._load(
            {
                "base_url": "http://localhost:8887/v1",
                "model": "m",
                "context_window": 8192,
            }
        )
        self.assertEqual(config.context_window, 8192)
        self.assertEqual(config.max_tokens, 2048)

    def test_loop_config_reconciles_on_construction(self) -> None:
        config = LoopConfig(
            base_url="http://localhost:8887/v1",
            model="m",
            context_window=32768,
            max_tokens=32768,
        )
        self.assertEqual(config.max_tokens, 8192)

    def test_render_config_reconciles_task_model_params(self) -> None:
        rendered = render_config(
            {
                "task_id": "t1",
                "model_params": {"context_window": 32768, "max_tokens": 32768},
            },
            base_url="http://localhost:8887/v1",
            model="m",
        )
        self.assertEqual(rendered["context_window"], 32768)
        self.assertEqual(rendered["max_tokens"], 8192)


class ClientContextTests(unittest.TestCase):
    def _client(self, **kwargs) -> ChatCompletionsClient:
        defaults = {
            "base_url": "http://localhost:8887/v1",
            "model": "m",
            "max_tokens": 8192,
            "temperature": 0.0,
            "context_window": 32768,
        }
        defaults.update(kwargs)
        return ChatCompletionsClient(**defaults)

    def test_complete_caps_max_tokens_to_fit_estimated_input(self) -> None:
        client = self._client(max_tokens=32768, context_window=32768)
        captured: list[dict] = []

        def fake_post(payload):
            captured.append(dict(payload))
            return {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}

        client._post = fake_post  # type: ignore[method-assign]
        messages = [{"role": "user", "content": "x" * 4000}]
        client.complete(messages, [])
        sent = captured[0]
        self.assertLess(sent["max_tokens"], 32768)
        input_tokens = estimate_message_tokens(messages, 0)
        self.assertLessEqual(input_tokens + sent["max_tokens"], 32768)

    def test_complete_without_context_window_keeps_configured_max_tokens(self) -> None:
        client = self._client(max_tokens=1234, context_window=None)
        captured: list[dict] = []

        def fake_post(payload):
            captured.append(dict(payload))
            return {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}

        client._post = fake_post  # type: ignore[method-assign]
        client.complete([{"role": "user", "content": "hi"}], [])
        self.assertEqual(captured[0]["max_tokens"], 1234)

    def test_complete_raises_overflow_when_input_fills_window(self) -> None:
        client = self._client(max_tokens=1024, context_window=1024)
        messages = [{"role": "user", "content": "x" * 8000}]
        with self.assertRaises(ContextOverflowError):
            client.complete(messages, [])

    def test_client_learns_context_limit_from_400_and_retries(self) -> None:
        client = self._client(max_tokens=32768, context_window=200000)
        captured: list[dict] = []

        def fake_post(payload):
            captured.append(dict(payload))
            if len(captured) == 1:
                raise ContextOverflowError(
                    f"HTTP 400: {VLLM_OVERFLOW_DETAIL}",
                    context_limit=32768,
                )
            return {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}

        client._post = fake_post  # type: ignore[method-assign]
        client.complete([{"role": "user", "content": "hi"}], [])
        self.assertEqual(client.context_window, 32768)
        self.assertEqual(client.max_tokens, 8192)
        self.assertEqual(len(captured), 2)
        self.assertLessEqual(captured[1]["max_tokens"], 8192)

    def test_overflow_error_parsing(self) -> None:
        self.assertTrue(is_context_overflow(VLLM_OVERFLOW_DETAIL))
        self.assertEqual(context_overflow_limit(VLLM_OVERFLOW_DETAIL), 32768)
        self.assertTrue(
            is_context_overflow("This model's maximum context length is 4096 tokens")
        )
        self.assertFalse(is_context_overflow("invalid API key"))
        self.assertIsNone(context_overflow_limit("invalid API key"))

    def test_parse_model_context_window(self) -> None:
        payload = {
            "data": [
                {"id": "other", "max_model_len": 4096},
                {"id": "m", "max_model_len": 32768},
            ]
        }
        self.assertEqual(parse_model_context_window(payload, "m"), 32768)
        single = {"data": [{"id": "alias", "context_length": 8192}]}
        self.assertEqual(parse_model_context_window(single, "m"), 8192)
        self.assertIsNone(parse_model_context_window({"data": []}, "m"))
        self.assertIsNone(parse_model_context_window({}, "m"))

    def test_discover_context_window_queries_models_endpoint(self) -> None:
        client = self._client()
        payload = json.dumps({"data": [{"id": "m", "max_model_len": 32768}]}).encode()
        with mock.patch(
            "agent_harness.llm.urllib.request.urlopen",
            return_value=_FakeResponse(payload),
        ) as opener:
            self.assertEqual(client.discover_context_window(), 32768)
            request = opener.call_args.args[0]
            self.assertTrue(request.full_url.endswith("/models"))

    def test_discover_context_window_is_best_effort(self) -> None:
        client = self._client()
        with mock.patch(
            "agent_harness.llm.urllib.request.urlopen",
            side_effect=OSError("offline"),
        ):
            self.assertIsNone(client.discover_context_window())


class LoopContextTests(unittest.TestCase):
    def _make_loop(self, config: LoopConfig, client=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        workspace = Path(tmp.name) / "workspace"
        workspace.mkdir()
        recorder = TrajectoryRecorder(Path(tmp.name) / "trace")
        loop = AgentLoop(
            config,
            workspace=workspace,
            prompt="solve the task",
            recorder=recorder,
            client=client,
        )
        return loop, recorder

    def test_loop_adopts_context_window_from_models_endpoint(self) -> None:
        config = LoopConfig(
            base_url="http://localhost:8887/v1",
            model="m",
            context_window=200000,
            max_tokens=32768,
        )
        with mock.patch.object(
            ChatCompletionsClient,
            "discover_context_window",
            return_value=32768,
        ), mock.patch.object(
            ChatCompletionsClient,
            "complete",
            return_value=ModelResponse("done", [], {}, "stop", {}),
        ):
            loop, _ = self._make_loop(config)
            self.assertEqual(loop.config.context_window, 32768)
            self.assertEqual(loop.config.max_tokens, 8192)
            self.assertEqual(loop.compact_threshold, 20480)
            self.assertEqual(loop._context_window_source, "models_endpoint")
            exit_code, stop_reason, final = loop.run()
        self.assertEqual((exit_code, stop_reason, final), (0, "final_answer", "done"))

    def test_loop_recovers_from_context_overflow_by_compacting(self) -> None:
        config = LoopConfig(
            base_url="http://localhost:8887/v1",
            model="m",
            context_window=32768,
            max_tokens=8192,
        )
        client = _OverflowOnceClient()
        loop, recorder = self._make_loop(config, client=client)
        loop.messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "bash", "arguments": "{}"},
                    }
                ],
            }
        )
        loop.messages.append(
            {"role": "tool", "tool_call_id": "call_1", "content": "x" * 12000}
        )
        exit_code, stop_reason, final = loop.run()
        self.assertEqual((exit_code, stop_reason, final), (0, "final_answer", "done"))
        self.assertEqual(client.calls, 2)
        self.assertGreaterEqual(recorder.stats["compactions"], 1)
        events = [
            json.loads(line)
            for line in (recorder.path).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        compact_events = [e for e in events if e.get("type") == "compact"]
        self.assertTrue(
            any(e.get("reason") == "context_overflow" for e in compact_events)
        )
        tool_messages = [m for m in loop.messages if m.get("role") == "tool"]
        self.assertTrue(any("[compacted]" in m["content"] for m in tool_messages))

    def test_loop_calibrates_estimate_from_prompt_tokens(self) -> None:
        config = LoopConfig(
            base_url="http://localhost:8887/v1",
            model="m",
            context_window=32768,
            max_tokens=8192,
        )
        loop, _ = self._make_loop(config, client=_FinalClient())
        loop._prompt_calibration = 1.0
        loop._calibrate_prompt_tokens({"prompt_tokens": 2000}, 1000)
        self.assertAlmostEqual(loop._prompt_calibration, 1.5, places=4)
        loop._calibrate_prompt_tokens({"prompt_tokens": 0}, 1000)
        self.assertAlmostEqual(loop._prompt_calibration, 1.5, places=4)

    def test_maybe_compact_shrinks_old_tool_results(self) -> None:
        config = LoopConfig(
            base_url="http://localhost:8887/v1",
            model="m",
            context_window=32768,
            max_tokens=8192,
        )
        loop, recorder = self._make_loop(config, client=_FinalClient())
        for index in range(6):
            loop.messages.append(
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": f"call_{index}",
                            "type": "function",
                            "function": {"name": "bash", "arguments": "{}"},
                        }
                    ],
                }
            )
            loop.messages.append(
                {
                    "role": "tool",
                    "tool_call_id": f"call_{index}",
                    "content": "y" * 15000,
                }
            )
        before = loop._estimate_tokens()
        self.assertGreater(before, loop.compact_threshold)
        loop._maybe_compact(1)
        after = loop._estimate_tokens()
        self.assertLess(after, before)
        self.assertEqual(recorder.stats["compactions"], 1)
        compacted = [
            m["content"]
            for m in loop.messages
            if m.get("role") == "tool" and "[compacted]" in m["content"]
        ]
        self.assertTrue(compacted)
        self.assertEqual(loop.messages[0]["role"], "system")
        self.assertEqual(loop.messages[1]["role"], "user")

    def test_force_compact_drops_oldest_groups_but_keeps_head(self) -> None:
        config = LoopConfig(
            base_url="http://localhost:8887/v1",
            model="m",
            context_window=4096,
            max_tokens=1024,
        )
        loop, _ = self._make_loop(config, client=_FinalClient())
        for index in range(3):
            loop.messages.append(
                {
                    "role": "assistant",
                    "content": "a" * 4000,
                    "tool_calls": [
                        {
                            "id": f"call_{index}",
                            "type": "function",
                            "function": {"name": "bash", "arguments": "{}"},
                        }
                    ],
                }
            )
            loop.messages.append(
                {
                    "role": "tool",
                    "tool_call_id": f"call_{index}",
                    "content": "z" * 6000,
                }
            )
        original_count = len(loop.messages)
        changed = loop._force_compact(1)
        self.assertTrue(changed)
        self.assertLess(len(loop.messages), original_count)
        self.assertEqual(loop.messages[0]["role"], "system")
        self.assertEqual(loop.messages[1]["role"], "user")
        self.assertLessEqual(loop._estimate_tokens(), loop.compact_threshold)


if __name__ == "__main__":
    unittest.main()
