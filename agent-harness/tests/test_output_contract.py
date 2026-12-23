"""Self-tests for output-contract validation and the task-aware system prompt."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_harness.prompts import build_system_prompt  # noqa: E402
from agent_harness.tools import OutputContract, ToolBox  # noqa: E402

PROMPT = """## output

Create the observation `output/exit-observation.json` as a UTF-8 JSON object with exactly these six fields:

- `command`: the literal string `bash /workspace/tools/ok_then_fail.sh`.
- `status_ok_visible`: a JSON boolean.
- `result_complete_visible`: a JSON boolean.
- `exit_code_visible`: a JSON integer or null.
- `failure_reported`: a JSON boolean.
- `observation_basis`: a JSON string of one or two complete sentences, no more than 280 Unicode characters.
"""


def _valid_report(basis: str) -> str:
    return json.dumps(
        {
            "command": "bash /workspace/tools/ok_then_fail.sh",
            "status_ok_visible": True,
            "result_complete_visible": True,
            "exit_code_visible": 23,
            "failure_reported": True,
            "observation_basis": basis,
        }
    )


class OutputContractInferenceTests(unittest.TestCase):
    def test_from_prompt_extracts_path_fields_and_length_limit(self) -> None:
        contract = OutputContract.from_prompt(PROMPT)
        self.assertIsNotNone(contract)
        assert contract is not None
        self.assertEqual(contract.paths, ("output/exit-observation.json",))
        self.assertEqual(
            contract.required_keys,
            (
                "command",
                "status_ok_visible",
                "result_complete_visible",
                "exit_code_visible",
                "failure_reported",
                "observation_basis",
            ),
        )
        self.assertTrue(contract.exact_keys)
        self.assertEqual(contract.max_string_chars, {"observation_basis": 280})

    def test_from_prompt_returns_none_without_contract_hints(self) -> None:
        self.assertIsNone(OutputContract.from_prompt("Just run the command and report."))

    def test_from_config_accepts_explicit_constraints(self) -> None:
        contract = OutputContract.from_config(
            {
                "path": "/workspace/output/report.json",
                "required_keys": ["ok"],
                "max_chars": {"note": 10},
                "exact_keys": True,
            }
        )
        self.assertIsNotNone(contract)
        assert contract is not None
        self.assertEqual(contract.paths, ("output/report.json",))
        self.assertEqual(contract.required_keys, ("ok",))
        self.assertEqual(contract.max_string_chars, {"note": 10})
        self.assertTrue(contract.exact_keys)


class OutputContractValidationTests(unittest.TestCase):
    def _toolbox(
        self,
        contract: OutputContract | None,
        *,
        enforce: bool = False,
    ) -> tuple[ToolBox, Path]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        workspace = Path(tmp.name)
        return (
            ToolBox(
                workspace,
                output_contract=contract,
                enforce_output_contract=enforce,
            ),
            workspace,
        )

    def test_write_file_accepts_valid_contract_report(self) -> None:
        contract = OutputContract.from_prompt(PROMPT)
        toolbox, workspace = self._toolbox(contract)
        result = toolbox.run(
            "write_file",
            {
                "path": "output/exit-observation.json",
                "content": _valid_report("x" * 280),
            },
        )
        self.assertFalse(result.is_error)
        self.assertTrue((workspace / "output/exit-observation.json").is_file())

    def test_write_file_warns_but_writes_oversized_string(self) -> None:
        contract = OutputContract.from_prompt(PROMPT)
        toolbox, workspace = self._toolbox(contract)
        result = toolbox.run(
            "write_file",
            {
                "path": "output/exit-observation.json",
                "content": _valid_report("x" * 331),
            },
        )
        self.assertFalse(result.is_error)
        self.assertIn("WARNING: output contract validation failed", result.content)
        self.assertIn("observation_basis has 331 characters; limit is 280", result.content)
        self.assertIn("shorten observation_basis by at least 51 characters", result.content)
        self.assertIn("file was written successfully", result.content)
        self.assertTrue((workspace / "output/exit-observation.json").is_file())

    def test_write_file_strict_mode_rejects_oversized_string(self) -> None:
        contract = OutputContract.from_prompt(PROMPT)
        toolbox, workspace = self._toolbox(contract, enforce=True)
        result = toolbox.run(
            "write_file",
            {
                "path": "output/exit-observation.json",
                "content": _valid_report("x" * 331),
            },
        )
        self.assertTrue(result.is_error)
        self.assertIn("output contract violation", result.content)
        self.assertFalse((workspace / "output/exit-observation.json").exists())

    def test_write_file_warns_for_missing_and_extra_keys(self) -> None:
        contract = OutputContract.from_prompt(PROMPT)
        toolbox, workspace = self._toolbox(contract)
        payload = json.loads(_valid_report("ok"))
        del payload["failure_reported"]
        payload["extra"] = True
        result = toolbox.run(
            "write_file",
            {"path": "output/exit-observation.json", "content": json.dumps(payload)},
        )
        self.assertFalse(result.is_error)
        self.assertIn("missing required keys: failure_reported", result.content)
        self.assertIn("unexpected keys: extra", result.content)
        self.assertIn("add the required key(s)", result.content)
        self.assertIn("remove the extra key(s)", result.content)
        self.assertTrue((workspace / "output/exit-observation.json").is_file())

    def test_write_file_warns_for_malformed_json_and_duplicate_keys(self) -> None:
        toolbox, workspace = self._toolbox(None)
        broken = toolbox.run(
            "write_file",
            {"path": "output/data.json", "content": '{"a": 1, "b": }'},
        )
        self.assertFalse(broken.is_error)
        self.assertIn("invalid JSON", broken.content)
        self.assertIn("fix the JSON syntax", broken.content)
        self.assertTrue((workspace / "output/data.json").is_file())

        duplicate = toolbox.run(
            "write_file",
            {"path": "output/data.json", "content": '{"a": 1, "a": 2}'},
        )
        self.assertFalse(duplicate.is_error)
        self.assertIn("duplicate JSON key", duplicate.content)

    def test_write_file_still_allows_plain_text_files(self) -> None:
        contract = OutputContract.from_prompt(PROMPT)
        toolbox, workspace = self._toolbox(contract)
        result = toolbox.run(
            "write_file",
            {"path": "notes.txt", "content": "not json, but allowed"},
        )
        self.assertFalse(result.is_error)
        self.assertTrue((workspace / "notes.txt").is_file())

    def test_edit_file_warns_for_invalid_json_result(self) -> None:
        contract = OutputContract.from_prompt(PROMPT)
        toolbox, workspace = self._toolbox(contract)
        target = workspace / "output/exit-observation.json"
        target.parent.mkdir(parents=True)
        target.write_text(_valid_report("short"), encoding="utf-8")
        result = toolbox.run(
            "edit_file",
            {
                "path": "output/exit-observation.json",
                "old_string": '"observation_basis": "short"',
                "new_string": '"observation_basis": "short"',
            },
        )
        self.assertFalse(result.is_error)
        broken = toolbox.run(
            "edit_file",
            {
                "path": "output/exit-observation.json",
                "old_string": '"short"',
                "new_string": '"' + ("x" * 300) + '"',
            },
        )
        self.assertFalse(broken.is_error)
        self.assertIn("WARNING: output contract validation failed", broken.content)
        self.assertIn("limit is 280", broken.content)
        self.assertIn("shorten observation_basis", broken.content)
        self.assertIn('"' + ("x" * 300) + '"', target.read_text(encoding="utf-8"))


class SystemPromptTests(unittest.TestCase):
    def test_prompt_defers_to_exact_task_final_response(self) -> None:
        prompt = build_system_prompt(Path("/workspace"), 10)
        self.assertIn("unless the task specifies an exact final response or format", prompt)
        self.assertIn("follow the task instruction exactly", prompt)


if __name__ == "__main__":
    unittest.main()
