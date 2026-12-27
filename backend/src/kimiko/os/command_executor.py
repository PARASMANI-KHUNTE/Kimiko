"""Kimiko Command Executor (Safety Layer).

Handles:
  - Whitelisted terminal execution without shell=True
  - Metacharacter and dangerous-flag rejection
  - Error reporting
"""

from __future__ import annotations

import logging
import os
import shlex
import subprocess
from typing import Any

logger = logging.getLogger(__name__)

# Strictly whitelisted commands
ALLOWED_BASE_COMMANDS = {
    "git", "python", "pip", "npm", "ls", "dir", "cat", "echo", "mkdir",
    "ipconfig", "systeminfo", "tasklist", "ping", "tree", "type", "where",
}

# Shell metacharacters that allow command chaining, redirection, or subshells
_SHELL_METACHARS = ("&&", "||", ";", "|", "&", ">", "<", "`", "$(", "\n", "\r")

# Dangerous patterns to block even if base is allowed
BLOCKED_PATTERNS = ("rm -rf", "format", "del /s", "shutdown", "wget", "curl")

# Interpreter/tool flags that allow arbitrary code/command execution
_DANGEROUS_FLAGS: dict[str, set[str]] = {
    "python": {"-c", "-m", "--command"},
    "git": {
        "-c",
        "--exec-path",
        "--upload-pack",
        "--receive-pack",
        "--git-dir",
        "--work-tree",
        "--config-env",
    },
}

_PIP_BLOCKED_FLAGS = {
    "-e",
    "--editable",
    "-i",
    "--index-url",
    "--extra-index-url",
    "--trusted-host",
    "-f",
    "--find-links",
    "-r",
    "--requirement",
}

_NPM_BLOCKED_SUBCOMMANDS = {"exec", "install", "i", "add", "ci", "run", "run-script", "x"}

_WINDOWS_BUILTINS = {"dir", "type", "echo", "mkdir"}


class CommandExecutor:
    """Safely executes whitelisted terminal commands on the host."""

    @staticmethod
    def _parse(command: str) -> tuple[list[str], str]:
        if not isinstance(command, str) or not command.strip():
            return [], "Empty command"

        for token in _SHELL_METACHARS:
            if token in command:
                return [], f"Command contains forbidden shell operator: '{token}'"

        try:
            parts = shlex.split(command, posix=(os.name != "nt"))
        except ValueError as exc:
            return [], f"Malformed command quoting: {exc}"

        if not parts:
            return [], "Empty command"
        return parts, ""

    @staticmethod
    def is_safe(command: str) -> tuple[bool, str]:
        """Check if a command is whitelisted and free of shell injection vectors."""
        cmd_parts, parse_err = CommandExecutor._parse(command)
        if parse_err:
            return False, parse_err

        base_cmd = os.path.basename(cmd_parts[0]).lower()
        if base_cmd.endswith(".exe"):
            base_cmd = base_cmd[:-4]

        if base_cmd not in ALLOWED_BASE_COMMANDS:
            return False, f"Command '{base_cmd}' is not in the whitelist."

        lowered = command.lower()
        for pattern in BLOCKED_PATTERNS:
            if pattern in lowered:
                return False, f"Command contains forbidden pattern: '{pattern}'"

        blocked_flags = _DANGEROUS_FLAGS.get(base_cmd, set())
        for arg in cmd_parts[1:]:
            flag = arg.split("=", 1)[0].lower()
            if flag in blocked_flags:
                return False, f"Flag '{flag}' is not permitted for '{base_cmd}'."
            # Catch combined short flags like `python -uc` or `python -Im`
            if base_cmd == "python" and arg.startswith("-") and not arg.startswith("--") and len(arg) > 2:
                short_opts = arg[1:].lower()
                if "c" in short_opts or "m" in short_opts:
                    return False, f"Combined flag '{arg}' is not permitted for 'python'."

        if base_cmd == "pip":
            sub_args = [a.lower() for a in cmd_parts[1:]]
            if "install" in sub_args:
                for arg in cmd_parts[1:]:
                    low = arg.lower()
                    flag = low.split("=", 1)[0]
                    if flag in _PIP_BLOCKED_FLAGS:
                        return False, f"Flag '{flag}' is not permitted for 'pip install'."
                    if "://" in low or low.startswith("git+"):
                        return False, "Installing packages from URLs or VCS sources is not permitted."

        if base_cmd == "npm" and len(cmd_parts) > 1:
            sub = cmd_parts[1].lower()
            if sub in _NPM_BLOCKED_SUBCOMMANDS:
                return False, f"Subcommand 'npm {sub}' is not permitted."

        return True, ""

    @staticmethod
    def _validate_builtin_path(
        target_cwd: str,
        raw_arg: str,
        path_validator=None,
    ) -> tuple[str | None, str]:
        target = os.path.realpath(os.path.join(target_cwd, raw_arg))
        if path_validator is not None:
            if not path_validator(target):
                return None, "Access denied: path outside allowed roots"
            return target, ""
        norm_cwd = os.path.normcase(os.path.realpath(target_cwd))
        norm_target = os.path.normcase(target)
        try:
            if os.path.commonpath([norm_target, norm_cwd]) != norm_cwd:
                return None, "Access denied: path escapes working directory"
        except ValueError:
            return None, "Access denied: path escapes working directory"
        return target, ""

    @staticmethod
    def _run_windows_builtin(
        base_cmd: str,
        args: list[str],
        cwd: str | None,
        path_validator=None,
    ) -> dict[str, Any]:
        target_cwd = os.path.realpath(cwd or os.getcwd())
        if base_cmd == "echo":
            return {"success": True, "stdout": " ".join(args) + "\n", "stderr": "", "exit_code": 0}
        if base_cmd == "dir":
            if args:
                target, err = CommandExecutor._validate_builtin_path(target_cwd, args[0], path_validator)
                if err:
                    return {"success": False, "error": f"Safety Violation: {err}", "stdout": "", "stderr": err, "exit_code": 1}
            else:
                target = target_cwd
            entries = sorted(os.listdir(target))
            return {"success": True, "stdout": "\n".join(entries) + "\n", "stderr": "", "exit_code": 0}
        if base_cmd == "type":
            if not args:
                return {"success": False, "stdout": "", "stderr": "Missing file path", "exit_code": 1}
            target, err = CommandExecutor._validate_builtin_path(target_cwd, args[0], path_validator)
            if err:
                return {"success": False, "error": f"Safety Violation: {err}", "stdout": "", "stderr": err, "exit_code": 1}
            with open(target, encoding="utf-8", errors="replace") as fh:
                return {"success": True, "stdout": fh.read(), "stderr": "", "exit_code": 0}
        if base_cmd == "mkdir":
            if not args:
                return {"success": False, "stdout": "", "stderr": "Missing directory path", "exit_code": 1}
            target, err = CommandExecutor._validate_builtin_path(target_cwd, args[0], path_validator)
            if err:
                return {"success": False, "error": f"Safety Violation: {err}", "stdout": "", "stderr": err, "exit_code": 1}
            os.makedirs(target, exist_ok=True)
            return {"success": True, "stdout": "", "stderr": "", "exit_code": 0}
        return {"success": False, "stdout": "", "stderr": "Unsupported builtin", "exit_code": 1}

    @staticmethod
    def execute(
        command: str,
        cwd: str | None = None,
        path_validator=None,
    ) -> dict[str, Any]:
        """Execute a validated command with shell=False and return stdout/stderr/exit_code."""
        is_safe, reason = CommandExecutor.is_safe(command)
        if not is_safe:
            return {
                "success": False,
                "error": f"Safety Violation: {reason}",
                "stdout": "",
                "stderr": reason,
                "exit_code": 1,
            }

        cmd_parts, _ = CommandExecutor._parse(command)
        base_cmd = os.path.basename(cmd_parts[0]).lower()
        if base_cmd.endswith(".exe"):
            base_cmd = base_cmd[:-4]

        try:
            if os.name == "nt" and base_cmd in _WINDOWS_BUILTINS:
                return CommandExecutor._run_windows_builtin(
                    base_cmd, cmd_parts[1:], cwd, path_validator=path_validator
                )

            result = subprocess.run(
                cmd_parts,
                cwd=cwd,
                shell=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            return {
                "success": result.returncode == 0,
                "stdout": result.stdout,
                "stderr": result.stderr,
                "exit_code": result.returncode,
            }
        except subprocess.TimeoutExpired:
            return {
                "success": False,
                "error": "Execution timed out (30s)",
                "stdout": "",
                "stderr": "Timeout",
                "exit_code": 124,
            }
        except Exception as e:
            logger.error("Execution Error: %s", e)
            return {
                "success": False,
                "error": str(e),
                "stdout": "",
                "stderr": str(e),
                "exit_code": 1,
            }
