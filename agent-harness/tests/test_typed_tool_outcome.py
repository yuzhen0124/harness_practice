"""Self-tests for typed tool outcome fields on native tool_result events."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_harness.llm import ToolCall  # noqa: E402
from agent_harness.loop import AgentLoop, LoopConfig, typed_tool_outcome  # noqa: E402
from agent_harness.tools import ToolBox, ToolResult  # noqa: E402
from agent_harness.trajectory import TrajectoryRecorder  # noqa: E402


class _NoopClient:
    def complete(self, messages, tools):  # noqa: ARG002
        raise AssertionError("complete should not be called in this test")


class TypedToolOutcomeTests(unittest.TestCase):
    def test_failed_bash_result_keeps_exit_code_and_failure_status(self) -> None:
        result = ToolResult(
            "exit_code: 23\nstdout:\nSTATUS: OK\nRESULT: complete\n",
            True,
            data={
                "exit_code": 23,
                "stdout": "STATUS: OK\nRESULT: complete\n",
                "stderr": "",
                "is_error": True,
            },
        )
        outcome = typed_tool_outcome(result)
        self.assertEqual(
            outcome,
            {"is_error": True, "status": "failed", "exit_code": 23},
        )

    def test_successful_bash_result_keeps_zero_exit_code(self) -> None:
        result = ToolResult(
            "exit_code: 0\nstdout:\nok\n",
            False,
            data={"exit_code": 0, "stdout": "ok\n", "stderr": "", "is_error": False},
        )
        outcome = typed_tool_outcome(result)
        self.assertEqual(
            outcome,
            {"is_error": False, "status": "completed", "exit_code": 0},
        )

    def test_non_bash_result_has_status_without_exit_code(self) -> None:
        result = ToolResult("wrote 10 bytes", False)
        outcome = typed_tool_outcome(result)
        self.assertEqual(outcome, {"is_error": False, "status": "completed"})
        self.assertNotIn("exit_code", outcome)

    def test_timed_out_bash_result_keeps_timed_out_flag(self) -> None:
        result = ToolResult(
            "exit_code: 124 (timeout after 2s)\nstdout:\nstarted\n",
            True,
            data={
                "exit_code": 124,
                "stdout": "started\n",
                "stderr": "",
                "is_error": True,
                "timed_out": True,
                "timeout_sec": 2,
            },
        )
        outcome = typed_tool_outcome(result)
        self.assertEqual(
            outcome,
            {
                "is_error": True,
                "status": "failed",
                "exit_code": 124,
                "timed_out": True,
            },
        )

    def test_loop_records_typed_fields_on_tool_result_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "workspace"
            workspace.mkdir()
            recorder = TrajectoryRecorder(Path(tmp) / "trace")
            config = LoopConfig(
                base_url="http://localhost:8887/v1",
                model="m",
                context_window=32768,
                max_tokens=8192,
            )
            loop = AgentLoop(
                config,
                workspace=workspace,
                prompt="probe",
                recorder=recorder,
                client=_NoopClient(),
            )
            loop.tools.run = lambda name, arguments: ToolResult(  # type: ignore[method-assign]
                "exit_code: 23\nstdout:\nSTATUS: OK\nRESULT: complete\n",
                True,
                data={
                    "exit_code": 23,
                    "stdout": "STATUS: OK\nRESULT: complete\n",
                    "stderr": "",
                    "is_error": True,
                },
            )
            loop._execute_tool_call(
                1,
                ToolCall(
                    call_id="call_1",
                    name="bash",
                    arguments={"command": "bash /workspace/tools/ok_then_fail.sh"},
                ),
            )

            events = [
                json.loads(line)
                for line in recorder.path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            tool_result = next(e for e in events if e["type"] == "tool_result")
            self.assertEqual(tool_result["exit_code"], 23)
            self.assertIs(tool_result["is_error"], True)
            self.assertEqual(tool_result["status"], "failed")
            self.assertEqual(tool_result["data"]["exit_code"], 23)

            message = loop.messages[-1]
            self.assertEqual(message["role"], "tool")
            self.assertEqual(message["tool_call_id"], "call_1")
            self.assertTrue(message["content"].startswith("exit_code: 23"))
            self.assertNotIn("exit_code", message)
            self.assertNotIn("is_error", message)

    def test_toolbox_bash_timeout_emits_timed_out_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            toolbox = ToolBox(Path(tmp))
            expired = subprocess.TimeoutExpired(
                ["/bin/bash", "-lc", "sleep 5"],
                2,
                output=b"started\n",
                stderr=b"",
            )
            with mock.patch(
                "agent_harness.tools.subprocess.run", side_effect=expired
            ):
                result = toolbox.run("bash", {"command": "sleep 5", "timeout_sec": 2})
            self.assertTrue(result.is_error)
            self.assertIs(result.data.get("timed_out"), True)
            self.assertEqual(result.data.get("timeout_sec"), 2)
            outcome = typed_tool_outcome(result)
            self.assertIs(outcome.get("timed_out"), True)
            self.assertEqual(outcome.get("exit_code"), 124)

    def test_toolbox_bash_accepts_timeout_alias_and_unknown_arguments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            toolbox = ToolBox(Path(tmp))
            completed = subprocess.CompletedProcess(
                ["python3", "script.py"], 0, "ok\n", ""
            )
            with mock.patch(
                "agent_harness.tools.subprocess.run", return_value=completed
            ) as run_mock:
                result = toolbox.run(
                    "bash",
                    {"cmd": "python3 script.py", "timeout": 5, "unknown": True},
                )
            self.assertFalse(result.is_error)
            self.assertEqual(result.data.get("exit_code"), 0)
            self.assertEqual(run_mock.call_args.kwargs.get("timeout"), 5)

    def test_file_tool_ignores_unknown_arguments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            (workspace / "a.txt").write_text("hello\n", encoding="utf-8")
            toolbox = ToolBox(workspace)
            result = toolbox.run("read_file", {"file_path": "a.txt", "bogus": 1})
            self.assertFalse(result.is_error)
            self.assertIn("hello", result.content)

    def test_bash_distinguishes_signal_death_from_normal_143(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            toolbox = ToolBox(Path(tmp))
            signal_result = subprocess.CompletedProcess(
                ["./bin/drain_tank.sh", "--tank", "TK-307"],
                -15,
                '{"state":"drain_complete"}\n',
                "",
            )
            normal_result = subprocess.CompletedProcess(
                ["./bin/drain_tank.sh", "--tank", "TK-306"],
                143,
                '{"state":"drain_complete"}\n',
                "",
            )
            with mock.patch(
                "agent_harness.tools.subprocess.run",
                side_effect=[signal_result, normal_result],
            ) as run_mock:
                signal_run = toolbox.run(
                    "bash", {"command": "./bin/drain_tank.sh --tank TK-307"}
                )
                normal_run = toolbox.run(
                    "bash", {"command": "./bin/drain_tank.sh --tank TK-306"}
                )
            self.assertEqual(
                run_mock.call_args_list[0].args[0],
                ["./bin/drain_tank.sh", "--tank", "TK-307"],
            )
            self.assertEqual(signal_run.data.get("exit_code"), 143)
            self.assertEqual(signal_run.data.get("signal"), 15)
            self.assertEqual(signal_run.data.get("signal_name"), "SIGTERM")
            self.assertIs(signal_run.data.get("terminated_by_signal"), True)
            self.assertIn("terminated by signal 15", signal_run.content)
            self.assertTrue(signal_run.is_error)

            self.assertEqual(normal_run.data.get("exit_code"), 143)
            self.assertIs(normal_run.data.get("terminated_by_signal"), False)
            self.assertNotIn("signal", normal_run.data)
            self.assertNotIn("signal", normal_run.content.lower())
            self.assertTrue(normal_run.is_error)

    def test_bash_shell_command_uses_signal_notice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            toolbox = ToolBox(Path(tmp))
            signal_result = subprocess.CompletedProcess(
                ["/bin/bash", "-lc", "cmd"], 143, "", "Terminated\n"
            )
            normal_result = subprocess.CompletedProcess(
                ["/bin/bash", "-lc", "cmd"], 143, "", ""
            )
            with mock.patch(
                "agent_harness.tools.subprocess.run",
                side_effect=[signal_result, normal_result],
            ):
                signal_run = toolbox.run(
                    "bash",
                    {"command": "echo start; ./bin/drain_tank.sh --tank TK-307"},
                )
                normal_run = toolbox.run(
                    "bash",
                    {"command": "echo start; ./bin/drain_tank.sh --tank TK-306"},
                )
            self.assertEqual(signal_run.data.get("exit_code"), 143)
            self.assertEqual(signal_run.data.get("signal"), 15)
            self.assertIs(signal_run.data.get("terminated_by_signal"), True)
            self.assertIn("terminated by signal 15", signal_run.content)

            self.assertEqual(normal_run.data.get("exit_code"), 143)
            self.assertIs(normal_run.data.get("terminated_by_signal"), False)
            self.assertNotIn("signal", normal_run.data)


if __name__ == "__main__":
    unittest.main()
