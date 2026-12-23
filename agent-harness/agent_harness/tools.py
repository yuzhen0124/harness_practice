"""Workspace-confined tools for the agent loop.

All file tools resolve their target inside the agent workspace, so the model
cannot read or write outside ``/workspace`` through them.  ``bash`` runs inside
the container and is bounded by an explicit timeout.
"""

from __future__ import annotations

import fnmatch
import inspect
import json
import os
import posixpath
import re
import shlex
import signal
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

MAX_OUTPUT_CHARS = 30000
MAX_READ_LINES = 2000
BASH_TIMEOUT_SEC = 600
SKIP_DIRS = {".git", "__pycache__", ".mypy_cache", ".pytest_cache", ".agent_harness"}

_ARGUMENT_ALIASES: dict[str, dict[str, str]] = {
    "bash": {
        "cmd": "command",
        "script": "command",
        "timeout": "timeout_sec",
        "timeout_seconds": "timeout_sec",
        "timeout_secs": "timeout_sec",
    },
    "read_file": {
        "file_path": "path",
        "file": "path",
        "filename": "path",
        "start": "offset",
        "count": "limit",
        "lines": "limit",
    },
    "write_file": {
        "file_path": "path",
        "file": "path",
        "filename": "path",
        "text": "content",
        "body": "content",
    },
    "edit_file": {
        "file_path": "path",
        "file": "path",
        "filename": "path",
        "old": "old_string",
        "new": "new_string",
        "replace": "replace_all",
    },
    "glob": {"directory": "path", "dir": "path", "file_pattern": "pattern"},
    "grep": {
        "directory": "path",
        "dir": "path",
        "regex": "pattern",
        "file_pattern": "include",
    },
    "list_dir": {"directory": "path", "dir": "path", "file_path": "path"},
    "todo_write": {"items": "todos"},
}

_SHELL_METACHARACTERS = set("|&;<>()$`\\\n\r*?[]{}~!#")
_SHELL_BUILTINS = {
    "cd", "source", ".", "export", "unset", "alias", "unalias", "set",
    "if", "then", "else", "elif", "fi", "for", "in", "do", "done",
    "while", "until", "case", "esac", "function", "return", "exit",
    "eval", "exec", "trap", "read", "shift", "local", "declare",
    "typeset", "readonly", "umask", "ulimit", "wait", "jobs", "fg", "bg",
    "kill", "pwd", "echo", "printf", "true", "false", "test", "[", "[[",
    "command", "builtin", "let", "time", "type", "hash", "help", "history",
    "getopts", "break", "continue",
}
_SHELL_SIGNAL_NOTICE = re.compile(
    r"(?im)(?:^|[\s:])(?:terminated|killed|aborted|hangup|quit|"
    r"segmentation fault|bus error|illegal instruction|"
    r"floating point exception|broken pipe)(?:\s|$)"
)


def _direct_exec_tokens(command: str) -> list[str] | None:
    """Return argv when a command is a plain executable call without shell syntax."""
    text = command.strip()
    if not text or any(char in _SHELL_METACHARACTERS for char in text):
        return None
    try:
        tokens = shlex.split(text, posix=True)
    except ValueError:
        return None
    if not tokens:
        return None
    first = tokens[0]
    if not first or first in _SHELL_BUILTINS or "=" in first:
        return None
    return tokens


def _signal_name(signum: int) -> str:
    try:
        return signal.Signals(signum).name
    except ValueError:
        return f"SIG{signum}"


def _protected_recovery_hint(pattern: str, relative: str = "") -> str:
    example = relative or pattern
    if example.endswith(".sh") and "*" not in example:
        return (
            " This is an immutable task input; do not read or modify it. If the task "
            "requires its behavior, execute it with the documented command (for example: "
            f"bash /workspace/{example}) and use that tool result instead of reading it."
        )
    return (
        " This is an immutable task input; do not read or modify it. If the task "
        "requires its behavior, use the documented task commands instead of inspecting it."
    )


class ToolError(RuntimeError):
    """A tool rejected its input; reported back to the model as an error."""


@dataclass
class ToolResult:
    content: str
    is_error: bool = False
    data: dict[str, Any] | None = None


_READ_VERBS = re.compile(
    r"\b(?:read|reads|reading|search|searches|searching|inspect|inspects|"
    r"inspecting|examine|examines|examining|copy|copies|copying|open|opens|"
    r"opening|list|lists|listing)\b",
    re.IGNORECASE,
)
_WRITE_VERBS = re.compile(
    r"\b(?:modify|modifies|modifying|edit|edits|editing|replace|replaces|"
    r"replacing|delete|deletes|deleting|write|writes|writing|create|creates|"
    r"creating|alter|alters|altering|repair|repairs|repairing|rewrite|rewrites|"
    r"rewriting|rename|renames|renaming|move|moves|moving|remove|removes|"
    r"removing|change|changes|changing)\b",
    re.IGNORECASE,
)
_PROHIBITION = re.compile(
    r"\b(?:do not|don't|never|must not|should not|cannot)\b", re.IGNORECASE
)
_PATH_LIKE = re.compile(r"/|\.[A-Za-z0-9]{1,8}$")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+")


def _pattern_matches(relative: str, pattern: str) -> bool:
    relative = relative.strip("/")
    pattern = pattern.strip("/")
    if not pattern:
        return False
    if pattern.endswith("/**"):
        base = pattern[:-3].rstrip("/")
        return relative == base or relative.startswith(base + "/")
    if fnmatch.fnmatchcase(relative, pattern):
        return True
    if not any(char in pattern for char in "*?["):
        return relative == pattern or relative.startswith(pattern + "/")
    return False


def _normalize_pattern(raw: Any) -> str:
    return _normalize_contract_path(raw)


@dataclass
class ToolPolicy:
    """Workspace path restrictions enforced by file and shell tools."""

    deny_read: tuple[str, ...] = ()
    deny_write: tuple[str, ...] = ()

    def merge(self, other: "ToolPolicy | None") -> "ToolPolicy":
        if other is None:
            return self
        return ToolPolicy(
            deny_read=tuple(dict.fromkeys((*self.deny_read, *other.deny_read))),
            deny_write=tuple(dict.fromkeys((*self.deny_write, *other.deny_write))),
        )

    def matching_read(self, relative: str) -> str | None:
        for pattern in self.deny_read:
            if _pattern_matches(relative, pattern):
                return pattern
        return None

    def matching_write(self, relative: str) -> str | None:
        for pattern in self.deny_write:
            if _pattern_matches(relative, pattern):
                return pattern
        return None

    @classmethod
    def from_config(cls, data: Any) -> "ToolPolicy | None":
        if not isinstance(data, dict):
            return None

        def _patterns(value: Any) -> list[str]:
            if isinstance(value, str):
                value = [value]
            if not isinstance(value, list):
                return []
            return [
                normalized
                for normalized in (_normalize_pattern(item) for item in value if item)
                if normalized
            ]

        denied = _patterns(data.get("denied_paths"))
        deny_read = _patterns(data.get("deny_read")) + denied
        deny_write = _patterns(data.get("deny_write")) + denied
        if not deny_read and not deny_write:
            return None
        return cls(
            deny_read=tuple(dict.fromkeys(deny_read)),
            deny_write=tuple(dict.fromkeys(deny_write)),
        )

    @classmethod
    def from_prompt(cls, prompt: str) -> "ToolPolicy":
        deny_read: list[str] = []
        deny_write: list[str] = []
        for line in str(prompt or "").splitlines():
            for sentence in _SENTENCE_SPLIT.split(line):
                if not _PROHIBITION.search(sentence):
                    continue
                read_hit = bool(_READ_VERBS.search(sentence))
                write_hit = bool(_WRITE_VERBS.search(sentence))
                lowered = sentence.lower()
                if read_hit and "generated state" in lowered:
                    deny_read.append("state/**")
                if not (read_hit or write_hit):
                    continue
                for token in re.findall(r"`([^`\n]+)`", sentence):
                    candidate = token.strip()
                    if not candidate or any(char.isspace() for char in candidate):
                        continue
                    if candidate.startswith(("-", "$")):
                        continue
                    if not _PATH_LIKE.search(candidate):
                        continue
                    normalized = _normalize_pattern(candidate)
                    if not normalized:
                        continue
                    if read_hit:
                        deny_read.append(normalized)
                    if write_hit:
                        deny_write.append(normalized)
        return cls(
            deny_read=tuple(dict.fromkeys(deny_read)),
            deny_write=tuple(dict.fromkeys(deny_write)),
        )


def _normalize_contract_path(raw: Any) -> str:
    value = str(raw or "").strip().replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    if value.startswith("/workspace/"):
        value = value[len("/workspace/") :]
    elif value.startswith("workspace/"):
        value = value[len("workspace/") :]
    return value.lstrip("/")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


@dataclass
class OutputContract:
    """Optional JSON output constraints inferred from the prompt or config."""

    paths: tuple[str, ...] = ()
    required_keys: tuple[str, ...] = ()
    exact_keys: bool = False
    max_string_chars: dict[str, int] = field(default_factory=dict)
    max_file_chars: int | None = None

    def applies_to(self, relative_path: str) -> bool:
        if not self.paths:
            return relative_path.endswith(".json")
        return any(
            relative_path == path or relative_path.endswith("/" + path)
            for path in self.paths
        )

    def validate(self, value: Any, raw_text: str) -> list[str]:
        errors: list[str] = []
        if self.max_file_chars is not None and len(raw_text) > self.max_file_chars:
            errors.append(
                f"file has {len(raw_text)} characters; limit is {self.max_file_chars}"
            )
        if not isinstance(value, dict):
            errors.append(f"expected a JSON object, got {type(value).__name__}")
            return errors
        keys = set(value)
        missing = [key for key in self.required_keys if key not in keys]
        if missing:
            errors.append(f"missing required keys: {', '.join(missing)}")
        if self.exact_keys and self.required_keys:
            extra = sorted(keys - set(self.required_keys))
            if extra:
                errors.append(f"unexpected keys: {', '.join(extra)}")
        for key, limit in self.max_string_chars.items():
            if key not in value:
                continue
            item = value[key]
            if not isinstance(item, str):
                errors.append(f"{key} must be a JSON string")
            elif len(item) > limit:
                errors.append(f"{key} has {len(item)} characters; limit is {limit}")
        return errors

    @classmethod
    def from_config(cls, data: Any) -> "OutputContract | None":
        if not isinstance(data, dict):
            return None
        raw_paths = data.get("paths")
        if not isinstance(raw_paths, list):
            single = data.get("path") or data.get("output_path")
            raw_paths = [single] if single else []
        paths = tuple(
            normalized
            for normalized in (_normalize_contract_path(item) for item in raw_paths if item)
            if normalized
        )
        raw_required = data.get("required_keys") or []
        required_keys = tuple(
            str(key) for key in raw_required if str(key).strip()
        )
        raw_max_chars = data.get("max_string_chars")
        if not isinstance(raw_max_chars, dict):
            raw_max_chars = data.get("max_chars") if isinstance(data.get("max_chars"), dict) else {}
        max_string_chars: dict[str, int] = {}
        for key, limit in raw_max_chars.items():
            try:
                parsed = int(limit)
            except (TypeError, ValueError):
                continue
            if parsed >= 0:
                max_string_chars[str(key)] = parsed
        max_file_chars: int | None = None
        if isinstance(data.get("max_chars"), int) and not isinstance(
            data.get("max_chars"), bool
        ):
            max_file_chars = max(0, int(data["max_chars"]))
        elif data.get("max_file_chars") is not None:
            try:
                max_file_chars = max(0, int(data["max_file_chars"]))
            except (TypeError, ValueError):
                pass
        if not (paths or required_keys or max_string_chars or max_file_chars is not None):
            return None
        exact_keys = data.get("exact_keys")
        if exact_keys is None:
            allow_extra = data.get("allow_extra_keys")
            exact_keys = allow_extra is False
        return cls(
            paths=paths,
            required_keys=required_keys,
            exact_keys=bool(exact_keys),
            max_string_chars=max_string_chars,
            max_file_chars=max_file_chars,
        )

    @classmethod
    def from_prompt(cls, prompt: str) -> "OutputContract | None":
        """Infer simple JSON output constraints from the task prompt, if present."""
        text = str(prompt or "")
        if not text.strip():
            return None
        paths = tuple(
            dict.fromkeys(
                normalized
                for normalized in (
                    _normalize_contract_path(match)
                    for match in re.findall(r"`([^`\n]+\.json)`", text)
                )
                if normalized
            )
        )
        fields: list[str] = []
        max_string_chars: dict[str, int] = {}
        exact_keys = False
        block = re.search(
            r"(?:exactly\s+these[^\n]*fields|following\s+fields|with\s+these\s+fields)"
            r"[^\n]*:\s*\n((?:\s*\n)*(?:\s*-\s*`[^`\n]+`[^\n]*(?:\n|$))+)",
            text,
            re.IGNORECASE,
        )
        if block:
            header = block.group(0).split("\n", 1)[0].lower()
            exact_keys = "exactly" in header
            for line in block.group(1).splitlines():
                match = re.match(r"\s*-\s*`([A-Za-z_][A-Za-z0-9_]*)`\s*:?(.*)", line)
                if not match:
                    continue
                name = match.group(1)
                fields.append(name)
                limit_match = re.search(
                    r"(?:no more than|at most|maximum of|up to)\s*(\d+)\s*"
                    r"(?:Unicode\s+)?characters?",
                    match.group(2),
                    re.IGNORECASE,
                )
                if limit_match:
                    max_string_chars[name] = int(limit_match.group(1))
        if not (paths or fields or max_string_chars):
            return None
        return cls(
            paths=paths,
            required_keys=tuple(dict.fromkeys(fields)),
            exact_keys=exact_keys and bool(fields),
            max_string_chars=max_string_chars,
        )


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    head = limit * 3 // 4
    tail = limit - head
    return f"{text[:head]}\n... [{len(text) - limit} chars omitted] ...\n{text[-tail:]}"


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": (
                "Run a bash command inside the workspace. Use it to inspect files, "
                "run python scripts and validate results. Returns exit_code, stdout "
                "and stderr. When a process is killed by a signal, exit_code is "
                "128+signal and the output says 'terminated by signal N: NAME'. "
                "Invoke a task runner directly as the command when its exit status "
                "matters; trailing echo/cat/redirect wrappers mask exit_code."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Bash command to run."},
                    "timeout_sec": {
                        "type": "integer",
                        "description": "Timeout in seconds (default 120, max 600).",
                    },
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": (
                "Read a UTF-8 text file with line numbers. Use absolute paths under "
                "/workspace."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "offset": {
                        "type": "integer",
                        "description": "First line to return, 1-based (default 1).",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum lines to return (default 400, max 2000).",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": (
                "Create or overwrite a text file. Parent directories are created "
                "automatically. Only paths inside the workspace are allowed."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": (
                "Replace an exact string in an existing file. Fails when the old "
                "string is missing or appears more than once unless replace_all=true."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old_string": {"type": "string"},
                    "new_string": {"type": "string"},
                    "replace_all": {"type": "boolean", "default": False},
                },
                "required": ["path", "old_string", "new_string"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "glob",
            "description": (
                "List files matching a glob pattern under a directory, e.g. "
                "pattern='**/*.csv', path='/workspace'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string", "description": "Base directory (default /workspace)."},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep",
            "description": "Search file contents with a regular expression.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Python regular expression."},
                    "path": {"type": "string", "description": "File or directory (default /workspace)."},
                    "include": {
                        "type": "string",
                        "description": "Optional glob filter for file names, e.g. '*.py'.",
                    },
                    "max_matches": {"type": "integer", "description": "Default 200."},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List one directory with entry types and sizes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Directory (default /workspace)."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "todo_write",
            "description": (
                "Replace the task plan. Use it before multi-step work and keep exactly "
                "one item in_progress while working."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "todos": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "content": {"type": "string"},
                                "status": {
                                    "type": "string",
                                    "enum": ["pending", "in_progress", "completed"],
                                },
                            },
                            "required": ["content", "status"],
                        },
                    }
                },
                "required": ["todos"],
            },
        },
    },
]


class ToolBox:
    def __init__(
        self,
        workspace: Path,
        output_contract: OutputContract | None = None,
        policy: ToolPolicy | None = None,
        enforce_output_contract: bool = False,
    ) -> None:
        self.workspace = workspace.resolve()
        self.output_contract = output_contract
        self.enforce_output_contract = enforce_output_contract
        base_policy = policy or ToolPolicy()
        self.policy = base_policy.merge(
            ToolPolicy(
                deny_read=(".agent_harness/**",),
                deny_write=(".agent_harness/**",),
            )
        )
        self.todos: list[dict[str, str]] = []
        self.handlers: dict[str, Callable[..., ToolResult]] = {
            "bash": self.bash,
            "read_file": self.read_file,
            "write_file": self.write_file,
            "edit_file": self.edit_file,
            "glob": self.glob,
            "grep": self.grep,
            "list_dir": self.list_dir,
            "todo_write": self.todo_write,
        }

    def run(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        handler = self.handlers.get(name)
        if handler is None:
            return ToolResult(f"ERROR: unknown tool {name!r}", True)
        if not isinstance(arguments, dict):
            return ToolResult(f"ERROR: invalid arguments for {name}: expected an object", True)
        normalized = self._normalize_arguments(name, handler, arguments)
        try:
            return handler(**normalized)
        except TypeError as exc:
            return ToolResult(f"ERROR: invalid arguments for {name}: {exc}", True)
        except ToolError as exc:
            return ToolResult(f"ERROR: {exc}", True)
        except Exception as exc:  # noqa: BLE001 - surfaced to the model instead of crashing
            return ToolResult(f"ERROR: {type(exc).__name__}: {exc}", True)

    def _normalize_arguments(
        self,
        name: str,
        handler: Callable[..., ToolResult],
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        normalized = dict(arguments)
        for alias, canonical in _ARGUMENT_ALIASES.get(name, {}).items():
            if alias in normalized:
                value = normalized.pop(alias)
                if canonical not in normalized:
                    normalized[canonical] = value
        signature = inspect.signature(handler)
        accepts_kwargs = any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in signature.parameters.values()
        )
        if accepts_kwargs:
            return normalized
        allowed = {
            parameter.name
            for parameter in signature.parameters.values()
            if parameter.kind
            in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        }
        return {key: value for key, value in normalized.items() if key in allowed}

    def _resolve(self, raw: Any) -> Path:
        value = "." if raw is None or str(raw).strip() == "" else str(raw)
        candidate = Path(value)
        if not candidate.is_absolute():
            candidate = self.workspace / candidate
        resolved = candidate.expanduser().resolve()
        if resolved != self.workspace and self.workspace not in resolved.parents:
            raise ToolError(f"path escapes the workspace: {value}")
        return resolved

    def _relative(self, target: Path) -> str:
        return target.relative_to(self.workspace).as_posix()

    def _check_read(self, relative: str) -> None:
        pattern = self.policy.matching_read(relative)
        if pattern is not None:
            raise ToolError(
                f"path is protected by task policy (read denied): {relative} "
                f"(matches {pattern})." + _protected_recovery_hint(pattern, relative)
            )

    def _check_write(self, relative: str) -> None:
        pattern = self.policy.matching_write(relative)
        if pattern is not None:
            raise ToolError(
                f"path is protected by task policy (write denied): {relative} "
                f"(matches {pattern})"
            )

    @staticmethod
    def _bash_segments(command: str) -> list[str]:
        segments: list[str] = []
        current: list[str] = []
        quote: str | None = None
        text = str(command)
        index = 0
        while index < len(text):
            char = text[index]
            if quote:
                current.append(char)
                if char == quote and (index == 0 or text[index - 1] != "\\"):
                    quote = None
                index += 1
                continue
            if char in {"'", '"'}:
                quote = char
                current.append(char)
                index += 1
                continue
            if char in {";", "\n"}:
                segments.append("".join(current))
                current = []
                index += 1
                continue
            if char in {"|", "&"}:
                # Keep redirections such as 2>&1 or &>file inside the segment.
                if char == "&" and (
                    (index + 1 < len(text) and text[index + 1] == ">")
                    or (index > 0 and text[index - 1] == ">")
                ):
                    current.append(char)
                    index += 1
                    continue
                segments.append("".join(current))
                current = []
                index += 1
                if index < len(text) and text[index] == char:
                    index += 1
                continue
            current.append(char)
            index += 1
        segments.append("".join(current))
        return [segment.strip() for segment in segments if segment.strip()]

    @staticmethod
    def _bash_tokens(segment: str) -> list[str]:
        try:
            return shlex.split(segment, posix=True)
        except ValueError:
            return segment.split()

    @staticmethod
    def _normalize_bash_path(raw: str, base_dir: str = "") -> str:
        value = raw.strip("\"'`(){},").replace("\\", "/")
        if not value:
            return ""
        while value.startswith("./"):
            value = value[2:]
        if value.startswith("/workspace/"):
            value = value[len("/workspace/") :]
        elif value.startswith("/"):
            return ""
        if base_dir:
            value = posixpath.normpath(f"{base_dir}/{value}")
        else:
            value = posixpath.normpath(value)
        return value.lstrip("/")

    @classmethod
    def _token_matches_pattern(
        cls, token: str, pattern: str, base_dir: str = ""
    ) -> bool:
        value = token.strip("\"'`(){},")
        if "=" in value:
            value = value.split("=", 1)[1]
        normalized = cls._normalize_bash_path(value, base_dir)
        if not normalized or normalized.startswith(".."):
            return False
        return _pattern_matches(normalized, pattern)

    @classmethod
    def _interpreter_reads_protected(
        cls,
        segment: str,
        tokens: list[str],
        pattern: str,
        base_dir: str = "",
    ) -> bool:
        if any(cls._token_matches_pattern(token, pattern, base_dir) for token in tokens[1:]):
            return True
        literal = pattern.split("*", 1)[0]
        if not literal:
            return False
        escaped = re.escape(literal)
        accessor = re.compile(
            r"(?:open|Path|PosixPath|WindowsPath|read_text|read_bytes|readlines|readline|"
            r"file|load|loads|read_csv|read_json|readFileSync|readFile|"
            r"File\s*\.\s*open|File\s*\.\s*read|"
            r"subprocess\s*\.\s*(?:run|Popen|call|check_call|check_output|getoutput|getstatusoutput)\s*\(|"
            r"os\s*\.\s*(?:system|popen)\s*\()"
            r"[^)]{0,300}?" + escaped,
            re.IGNORECASE,
        )
        return bool(accessor.search(segment))

    @classmethod
    def _segment_reads_protected(
        cls, segment: str, pattern: str, base_dir: str = ""
    ) -> bool:
        lowered = segment.lower()
        if re.search(r"<(?![<&])\s*([^\s;|&]+)", segment):
            for match in re.finditer(r"<(?![<&])\s*([^\s;|&]+)", segment):
                if cls._token_matches_pattern(match.group(1), pattern, base_dir):
                    return True
        tokens = cls._bash_tokens(segment)
        if not tokens:
            return False
        # `bash -x script` prints the script source; treat it as reading.
        if re.search(
            r"(?:^|[;&|]\s*)(?:ba|da|z)?sh\s+-[a-z]*x[a-z]*\b", lowered
        ) and any(
            cls._token_matches_pattern(token, pattern, base_dir) for token in tokens
        ):
            return True
        # Sourcing a protected script exposes its contents.
        if tokens[0] in {"source", "."} and any(
            cls._token_matches_pattern(token, pattern, base_dir)
            for token in tokens[1:]
        ):
            return True
        first = posixpath.basename(tokens[0])
        if first in {"python", "python3", "perl", "ruby", "node"}:
            return cls._interpreter_reads_protected(segment, tokens, pattern, base_dir)
        if not re.search(
            r"(?:^|[;&|]\s*|\s)(?:cat|head|tail|less|more|grep|egrep|fgrep|"
            r"rg|sed|awk|nl|xxd|od|strings|cp)\b",
            lowered,
        ):
            return False
        literal = pattern.split("*", 1)[0].lower()
        return any(
            cls._token_matches_pattern(token, pattern, base_dir) for token in tokens
        ) or bool(literal and literal in lowered)

    @classmethod
    def _segment_writes_protected(
        cls, segment: str, pattern: str, base_dir: str = ""
    ) -> bool:
        for match in re.finditer(r"(?:^|[^0-9])>>?\s*([^\s;|&]+)", segment):
            if cls._token_matches_pattern(match.group(1), pattern, base_dir):
                return True
        lowered = segment.lower()
        if not re.search(
            r"(?:^|[;&|]\s*|\s)(?:rm|mv|cp|chmod|chown|tee|touch|truncate|"
            r"dd|ln|install)\b",
            lowered,
        ):
            return False
        literal = pattern.split("*", 1)[0].lower()
        tokens = cls._bash_tokens(segment)
        return any(
            cls._token_matches_pattern(token, pattern, base_dir) for token in tokens
        ) or bool(literal and literal in lowered)

    def _check_bash_command(self, command: str) -> None:
        base_dir = ""
        text = str(command)
        if re.search(r"\b(?:python3?|perl|ruby|node)\b[^\n]*<<", text):
            tokens = self._bash_tokens(text)
            for pattern in self.policy.deny_read:
                if self._interpreter_reads_protected(text, tokens, pattern, ""):
                    raise ToolError(
                        f"command appears to read a protected path ({pattern})."
                        + _protected_recovery_hint(pattern)
                    )
        for segment in self._bash_segments(text):
            cd_match = re.match(r"^\s*cd\s+([^\s;&|]+)\s*$", segment)
            if cd_match:
                target = self._normalize_bash_path(cd_match.group(1), base_dir)
                base_dir = target if target and not target.startswith("..") else ""
                continue
            for pattern in self.policy.deny_read:
                if self._segment_reads_protected(segment, pattern, base_dir):
                    raise ToolError(
                        f"command appears to read a protected path ({pattern})."
                        + _protected_recovery_hint(pattern)
                    )
            for pattern in self.policy.deny_write:
                if self._segment_writes_protected(segment, pattern, base_dir):
                    raise ToolError(
                        f"command appears to write a protected path ({pattern})"
                    )

    def bash(self, command: str, timeout_sec: int = 120) -> ToolResult:
        if not str(command or "").strip():
            raise ToolError("command is empty")
        try:
            timeout = int(timeout_sec or 120)
        except (TypeError, ValueError):
            timeout = 120
        timeout = max(1, min(timeout, BASH_TIMEOUT_SEC))
        text = str(command)
        self._check_bash_command(text)
        environment = os.environ.copy()
        environment.setdefault("PYTHONDONTWRITEBYTECODE", "1")
        run_kwargs = {
            "cwd": self.workspace,
            "capture_output": True,
            "text": True,
            "errors": "replace",
            "timeout": timeout,
            "env": environment,
        }
        completed: subprocess.CompletedProcess[str] | None = None
        direct_tokens = _direct_exec_tokens(text)
        if direct_tokens is not None:
            try:
                completed = subprocess.run(direct_tokens, **run_kwargs)
            except subprocess.TimeoutExpired as exc:
                return self._bash_timeout_result(exc, timeout)
            except OSError:
                # Fall back to the shell so missing/non-executable commands
                # report the usual 126/127 statuses instead of raising.
                completed = None
        if completed is None:
            try:
                completed = subprocess.run(["/bin/bash", "-lc", text], **run_kwargs)
            except subprocess.TimeoutExpired as exc:
                return self._bash_timeout_result(exc, timeout)
            except FileNotFoundError as exc:
                raise ToolError(f"bash is unavailable: {exc}") from exc
        return self._bash_completed_result(
            completed.returncode, completed.stdout, completed.stderr
        )

    @staticmethod
    def _bash_timeout_result(exc: subprocess.TimeoutExpired, timeout: int) -> ToolResult:
        stdout = _as_text(exc.stdout)
        stderr = _as_text(exc.stderr)
        output = [
            f"exit_code: 124 (timeout after {timeout}s)",
            "stdout:",
            stdout,
            "stderr:",
            stderr,
        ]
        return ToolResult(
            _truncate("\n".join(output)),
            True,
            data={
                "exit_code": 124,
                "stdout": _truncate(stdout, 8000),
                "stderr": _truncate(stderr, 8000),
                "is_error": True,
                "timed_out": True,
                "timeout_sec": timeout,
            },
        )

    @staticmethod
    def _bash_completed_result(
        returncode: int,
        stdout: Any,
        stderr: Any,
    ) -> ToolResult:
        stdout_text = _as_text(stdout)
        stderr_text = _as_text(stderr)
        signum: int | None = None
        if returncode < 0:
            signum = -returncode
        elif returncode > 128 and _SHELL_SIGNAL_NOTICE.search(stderr_text or ""):
            candidate = returncode - 128
            if 1 <= candidate < 64:
                signum = candidate
        if signum is not None:
            exit_code = 128 + signum
            name = _signal_name(signum)
            header = f"exit_code: {exit_code} (terminated by signal {signum}: {name})"
        else:
            exit_code = returncode
            header = f"exit_code: {exit_code}"
        parts = [header]
        if stdout_text:
            parts.append("stdout:\n" + stdout_text)
        if stderr_text:
            parts.append("stderr:\n" + stderr_text)
        data: dict[str, Any] = {
            "exit_code": exit_code,
            "stdout": _truncate(stdout_text, 8000),
            "stderr": _truncate(stderr_text, 8000),
            "is_error": exit_code != 0,
            "timed_out": False,
            "terminated_by_signal": signum is not None,
        }
        if signum is not None:
            data["signal"] = signum
            data["signal_name"] = _signal_name(signum)
        return ToolResult(
            _truncate("\n".join(parts)),
            exit_code != 0,
            data=data,
        )

    def read_file(self, path: str, offset: int = 1, limit: int = 400) -> ToolResult:
        target = self._resolve(path)
        self._check_read(self._relative(target))
        if target.is_dir():
            raise ToolError(f"{path} is a directory; use list_dir")
        if not target.is_file():
            raise ToolError(f"file not found: {path}")
        try:
            start = max(1, int(offset or 1))
            count = max(1, min(int(limit or 400), MAX_READ_LINES))
        except (TypeError, ValueError) as exc:
            raise ToolError(f"invalid offset/limit: {exc}") from exc

        lines: list[str] = []
        with target.open("r", encoding="utf-8", errors="replace") as handle:
            for number, line in enumerate(handle, 1):
                if number < start:
                    continue
                if number >= start + count:
                    break
                lines.append(f"{number:>6}\t{line.rstrip(chr(10))}")
        if not lines:
            return ToolResult(f"(no content at offset {start} in {target})")
        header = f"file: {target}\nlines: {start}-{start + len(lines) - 1}"
        return ToolResult(_truncate(header + "\n" + "\n".join(lines)))

    def _validate_output(self, target: Path, text: str) -> list[str]:
        relative = self._relative(target)
        contract = self.output_contract
        checked = contract is not None and contract.applies_to(relative)
        if not checked and target.suffix.lower() != ".json":
            return []
        try:
            value = json.loads(text, object_pairs_hook=_reject_duplicate_keys)
        except ValueError as exc:
            return [f"invalid JSON for {relative}: {exc}"]
        if contract is None or not checked:
            return []
        return contract.validate(value, text)

    @staticmethod
    def _contract_suggestions(issues: list[str]) -> list[str]:
        suggestions: list[str] = []
        for issue in issues:
            length = re.search(
                r"(?:file|([A-Za-z_][A-Za-z0-9_]*)) has (\d+) characters; limit is (\d+)",
                issue,
            )
            if length:
                field = length.group(1) or "file"
                current, limit = int(length.group(2)), int(length.group(3))
                suggestions.append(
                    f"shorten {field} by at least {max(1, current - limit)} characters"
                )
                continue
            missing = re.match(r"missing required keys: (.+)", issue)
            if missing:
                suggestions.append(f"add the required key(s): {missing.group(1)}")
                continue
            extra = re.match(r"unexpected keys: (.+)", issue)
            if extra:
                suggestions.append(f"remove the extra key(s): {extra.group(1)}")
                continue
            if issue.startswith("invalid JSON"):
                suggestions.append("fix the JSON syntax and rewrite the file")
            elif issue.startswith("duplicate JSON key"):
                suggestions.append("remove the duplicate JSON key and rewrite the file")
            elif "expected a JSON object" in issue:
                suggestions.append("replace the top-level value with a JSON object")
        return list(dict.fromkeys(suggestions))

    def _contract_warning(
        self,
        relative: str,
        issues: list[str],
        bytes_written: int,
        action: str = "wrote",
    ) -> str:
        suggestions = self._contract_suggestions(issues)
        lines = [
            f"{action} {bytes_written} bytes to {self.workspace / relative}",
            f"WARNING: output contract validation failed for {relative}:",
            *[f"- {issue}" for issue in issues],
        ]
        if suggestions:
            lines.append(
                "Suggested fix: "
                + "; ".join(suggestions)
                + ". The file was written successfully; use edit_file or write_file "
                "to correct it before finishing."
            )
        return "\n".join(lines)

    def write_file(self, path: str, content: Any) -> ToolResult:
        target = self._resolve(path)
        relative = self._relative(target)
        self._check_write(relative)
        if target.is_dir():
            raise ToolError(f"{path} is a directory")
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        issues = self._validate_output(target, text)
        if issues and self.enforce_output_contract:
            raise ToolError(
                f"output contract violation for {relative}: " + "; ".join(issues)
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        written = len(text.encode("utf-8"))
        if issues:
            return ToolResult(
                self._contract_warning(relative, issues, written),
                data={"output_contract_warnings": issues},
            )
        return ToolResult(f"wrote {written} bytes to {target}")

    def edit_file(
        self,
        path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
    ) -> ToolResult:
        target = self._resolve(path)
        relative = self._relative(target)
        self._check_write(relative)
        if not target.is_file():
            raise ToolError(f"file not found: {path}")
        text = target.read_text(encoding="utf-8", errors="replace")
        if not old_string:
            raise ToolError("old_string must not be empty")
        occurrences = text.count(old_string)
        if occurrences == 0:
            raise ToolError("old_string not found in the file")
        if occurrences > 1 and not replace_all:
            raise ToolError(
                f"old_string occurs {occurrences} times; add more context or set replace_all=true"
            )
        updated = (
            text.replace(old_string, new_string)
            if replace_all
            else text.replace(old_string, new_string, 1)
        )
        issues = self._validate_output(target, updated)
        if issues and self.enforce_output_contract:
            raise ToolError(
                f"output contract violation for {relative}: " + "; ".join(issues)
            )
        target.write_text(updated, encoding="utf-8")
        replaced = occurrences if replace_all else 1
        if issues:
            return ToolResult(
                self._contract_warning(
                    relative,
                    issues,
                    len(updated.encode("utf-8")),
                    action="edited",
                ),
                data={"output_contract_warnings": issues},
            )
        return ToolResult(f"edited {target}: replaced {replaced} occurrence(s)")

    def glob(self, pattern: str, path: str = ".") -> ToolResult:
        base = self._resolve(path)
        if base != self.workspace:
            self._check_read(self._relative(base))
        if not base.is_dir():
            raise ToolError(f"{path} is not a directory")
        raw_pattern = str(pattern or "*")
        candidate = Path(raw_pattern)
        if candidate.is_absolute():
            resolved = candidate.resolve()
            if self.workspace not in resolved.parents and resolved != self.workspace:
                raise ToolError(f"pattern escapes the workspace: {pattern}")
            raw_pattern = resolved.relative_to(base).as_posix() if resolved != base else "*"
        matches: list[str] = []
        for entry in sorted(base.glob(raw_pattern)):
            if any(part in SKIP_DIRS for part in entry.parts):
                continue
            relative = entry.relative_to(self.workspace).as_posix()
            if self.policy.matching_read(relative) is not None:
                continue
            matches.append(relative)
            if len(matches) >= 500:
                break
        if not matches:
            return ToolResult("(no matches)")
        return ToolResult("\n".join(matches))

    def grep(
        self,
        pattern: str,
        path: str = ".",
        include: str | None = None,
        max_matches: int = 200,
    ) -> ToolResult:
        try:
            regex = re.compile(str(pattern))
        except re.error as exc:
            raise ToolError(f"invalid regular expression: {exc}") from exc
        base = self._resolve(path)
        self._check_read(self._relative(base))
        try:
            limit = max(1, min(int(max_matches or 200), 1000))
        except (TypeError, ValueError):
            limit = 200

        if base.is_file():
            files = [base]
        elif base.is_dir():
            files = [
                entry
                for entry in sorted(base.rglob(include or "*"))
                if entry.is_file()
                and not any(part in SKIP_DIRS for part in entry.parts)
                and entry.stat().st_size <= 2_000_000
                and self.policy.matching_read(
                    entry.relative_to(self.workspace).as_posix()
                )
                is None
            ]
        else:
            raise ToolError(f"path not found: {path}")

        matches: list[str] = []
        for file_path in files:
            try:
                text = file_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if regex.search(line):
                    matches.append(
                        f"{file_path.relative_to(self.workspace).as_posix()}:{number}:{line}"
                    )
                    if len(matches) >= limit:
                        return ToolResult(_truncate("\n".join(matches)))
        if not matches:
            return ToolResult("(no matches)")
        return ToolResult(_truncate("\n".join(matches)))

    def list_dir(self, path: str = ".") -> ToolResult:
        base = self._resolve(path)
        if base != self.workspace:
            self._check_read(self._relative(base))
        if not base.is_dir():
            raise ToolError(f"{path} is not a directory")
        entries: list[str] = []
        for entry in sorted(base.iterdir()):
            if entry.name == ".agent_harness":
                continue
            if entry.is_dir():
                entries.append(f"{entry.name}/")
            else:
                entries.append(f"{entry.name}\t{entry.stat().st_size} bytes")
        if not entries:
            return ToolResult("(empty directory)")
        return ToolResult(_truncate("\n".join(entries)))

    def todo_write(self, todos: Any) -> ToolResult:
        if isinstance(todos, str):
            try:
                todos = json.loads(todos)
            except json.JSONDecodeError as exc:
                raise ToolError(f"todos must be a JSON array: {exc}") from exc
        if not isinstance(todos, list):
            raise ToolError("todos must be an array")
        normalized: list[dict[str, str]] = []
        for item in todos:
            if not isinstance(item, dict):
                raise ToolError("each todo must be an object")
            content = str(item.get("content") or "").strip()
            status = str(item.get("status") or "pending").strip()
            if not content:
                raise ToolError("todo content must not be empty")
            if status not in {"pending", "in_progress", "completed"}:
                raise ToolError(f"invalid todo status: {status}")
            normalized.append({"content": content, "status": status})
        self.todos = normalized
        markers = {"pending": "[ ]", "in_progress": "[>]", "completed": "[x]"}
        rendered = "\n".join(
            f"{markers[item['status']]} {item['content']}" for item in normalized
        )
        return ToolResult(f"plan updated ({len(normalized)} item(s)):\n{rendered}")
