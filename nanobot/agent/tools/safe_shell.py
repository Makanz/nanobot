"""Safe shell execution with command whitelist."""

import asyncio
import os
import shlex
from typing import Any

from nanobot.agent.tools.base import Tool


# Whitelist of allowed commands (base command only, no args)
SAFE_COMMANDS = {
    # File operations (read-only)
    "ls", "dir", "cat", "type", "head", "tail", "less", "more", "file",
    # Directory operations
    "pwd", "cd",
    # Search and filter
    "grep", "find", "findstr", "locate", "which", "whereis", "where",
    # Text processing
    "wc", "sort", "uniq", "cut", "awk", "sed",
    # Archive viewing (not extraction)
    "tar", "unzip", "gzip", "gunzip",
    # System info (read-only)
    "date", "whoami", "hostname", "uname", "df", "du",
    # Git operations (read-only)
    "git",  # Will validate subcommands separately
    # Python
    "python", "python3", "pip", "pip3", "pytest",
    # Node
    "node", "npm", "npx",
    # .NET
    "dotnet",
    # Echo for testing
    "echo",
}

# Dangerous commands that are NEVER allowed
BLOCKED_COMMANDS = {
    "rm", "rmdir", "del", "erase",  # Deletion
    "mv", "move", "rename", "ren",  # Moving/renaming
    "chmod", "chown", "chgrp",  # Permission changes
    "kill", "killall", "pkill", "taskkill",  # Process killing
    "shutdown", "reboot", "halt",  # System shutdown
    "dd", "mkfs", "fdisk",  # Disk operations
    "wget", "curl", "Invoke-WebRequest",  # Network downloads (use web_fetch tool instead)
    "nc", "netcat", "ncat",  # Network connections
    "eval", "exec",  # Dynamic execution
    "sudo", "su", "runas",  # Privilege escalation
    "format",  # Disk formatting
}

# Git subcommands that are safe (read-only)
SAFE_GIT_SUBCOMMANDS = {
    "log", "status", "diff", "show", "branch", "remote", "config",
    "rev-parse", "ls-files", "ls-tree", "cat-file", "describe",
}


class SafeExecTool(Tool):
    """Safe shell execution with command whitelist."""

    def __init__(
        self,
        timeout: int = 60,
        working_dir: str | None = None,
        allow_unsafe: bool = False,
    ):
        """Initialize safe exec tool.

        Args:
            timeout: Timeout in seconds for command execution
            working_dir: Working directory for commands
            allow_unsafe: If True, bypass whitelist (DANGEROUS)
        """
        self.timeout = timeout
        self.working_dir = working_dir
        self.allow_unsafe = allow_unsafe  # For advanced users

    @property
    def name(self) -> str:
        return "exec"

    @property
    def description(self) -> str:
        return (
            "Execute a safe shell command and return output. "
            "Only whitelisted read-only commands are allowed. "
            f"Allowed: {', '.join(sorted(list(SAFE_COMMANDS)[:10]))}..."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "The shell command to execute (only safe commands allowed)"
                },
                "working_dir": {
                    "type": "string",
                    "description": "Optional working directory"
                }
            },
            "required": ["command"]
        }

    async def execute(
        self,
        command: str,
        working_dir: str | None = None,
        **kwargs: Any
    ) -> str:
        """Execute command with safety checks.

        Args:
            command: Shell command to execute
            working_dir: Optional working directory
            **kwargs: Additional arguments (ignored)

        Returns:
            Command output or error message
        """
        # Security check
        if not self.allow_unsafe:
            safety_result = self._check_command_safety(command)
            if not safety_result["safe"]:
                return f"Error: Command blocked for safety: {safety_result['reason']}"

        cwd = working_dir or self.working_dir or os.getcwd()

        try:
            process = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
            )

            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=self.timeout
                )
            except asyncio.TimeoutError:
                process.kill()
                return f"Error: Command timed out after {self.timeout} seconds"

            output_parts = []

            if stdout:
                output_parts.append(stdout.decode("utf-8", errors="replace"))

            if stderr:
                stderr_text = stderr.decode("utf-8", errors="replace")
                if stderr_text.strip():
                    output_parts.append(f"STDERR:\n{stderr_text}")

            if process.returncode != 0:
                output_parts.append(f"\nExit code: {process.returncode}")

            result = "\n".join(output_parts) if output_parts else "(no output)"

            # Truncate very long output
            max_len = 10000
            if len(result) > max_len:
                result = result[:max_len] + f"\n... (truncated, {len(result) - max_len} more chars)"

            return result

        except Exception as e:
            return f"Error executing command: {str(e)}"

    def _check_command_safety(self, command: str) -> dict[str, Any]:
        """Check if command is safe to execute.

        Args:
            command: Command to check

        Returns:
            Dict with 'safe' (bool) and 'reason' (str) keys
        """
        # Parse command to extract base command
        try:
            parts = shlex.split(command)
        except ValueError:
            # Windows-style parsing fallback
            parts = command.split()

        if not parts:
            return {"safe": False, "reason": "Empty command"}

        base_cmd = parts[0].lower()

        # Remove path from command (e.g., /usr/bin/python -> python)
        if "/" in base_cmd or "\\" in base_cmd:
            base_cmd = os.path.basename(base_cmd)

        # Remove .exe extension on Windows
        if base_cmd.endswith(".exe"):
            base_cmd = base_cmd[:-4]

        # Check if blocked
        if base_cmd in BLOCKED_COMMANDS:
            return {
                "safe": False,
                "reason": f"'{base_cmd}' is explicitly blocked"
            }

        # Check if whitelisted
        if base_cmd not in SAFE_COMMANDS:
            return {
                "safe": False,
                "reason": f"'{base_cmd}' is not in whitelist. Allowed: {', '.join(sorted(SAFE_COMMANDS))}"
            }

        # Special validation for git commands
        if base_cmd == "git" and len(parts) > 1:
            git_subcommand = parts[1].lower()
            if git_subcommand not in SAFE_GIT_SUBCOMMANDS:
                return {
                    "safe": False,
                    "reason": f"Git subcommand '{git_subcommand}' is not allowed. Safe: {', '.join(sorted(SAFE_GIT_SUBCOMMANDS))}"
                }

        # Check for dangerous patterns
        dangerous_patterns = [
            (">", "Output redirection (can overwrite files)"),
            (">>", "Append redirection (can modify files)"),
            ("|", "Piping (can chain dangerous commands)"),
            ("&&", "Command chaining"),
            ("||", "Command chaining"),
            (";", "Command separator"),
            ("`", "Command substitution"),
            ("$(", "Command substitution"),
            ("rm ", "Deletion pattern"),
            ("del ", "Deletion pattern"),
        ]

        for pattern, reason in dangerous_patterns:
            if pattern in command:
                return {
                    "safe": False,
                    "reason": f"Dangerous pattern '{pattern}' detected: {reason}"
                }

        return {"safe": True, "reason": "Command is whitelisted"}
