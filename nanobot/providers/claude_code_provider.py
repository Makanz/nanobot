"""Claude Code CLI provider for nanobot."""

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from loguru import logger

from nanobot.providers.base import LLMProvider, LLMResponse, ToolCallRequest


class ClaudeCodeProvider(LLMProvider):
    """Provider that uses Claude Code CLI for LLM calls."""

    def __init__(
        self,
        default_model: str = "sonnet",
        claude_code_path: str | None = None,
        working_dir: str | None = None,
        timeout: int = 300,
    ):
        """Initialize Claude Code provider.

        Args:
            default_model: Default model name (sonnet, opus, haiku)
            claude_code_path: Path to claude CLI executable
            working_dir: Working directory for CLI execution
            timeout: Timeout in seconds for CLI calls
        """
        super().__init__(api_key=None, api_base=None)
        self.default_model = default_model
        self.claude_code_path = claude_code_path or "claude"
        self.working_dir = Path(working_dir) if working_dir else Path.cwd()
        self.timeout = timeout

    def get_default_model(self) -> str:
        """Get the default model."""
        return self.default_model

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
    ) -> LLMResponse:
        """Call Claude Code CLI with messages.

        Args:
            messages: List of message dicts with 'role' and 'content'
            tools: Optional list of tool definitions (Claude Code format)
            model: Model identifier (sonnet, opus, haiku)
            max_tokens: Maximum tokens in response
            temperature: Sampling temperature

        Returns:
            LLMResponse with content and/or tool calls
        """
        # Build prompt from messages
        prompt = self._build_prompt(messages, tools)

        # Map model names: "sonnet" -> "claude-sonnet-4-5"
        model_arg = self._map_model_name(model or self.default_model)

        # Build CLI command
        cmd = [
            self.claude_code_path,
            "--model", model_arg,
            "--max-tokens", str(max_tokens),
            "--temperature", str(temperature),
            "--no-interactive",  # Non-interactive mode
            "--message", prompt,
        ]

        logger.debug(f"Calling Claude Code CLI: {' '.join(cmd[:6])}...")

        # Execute CLI command
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.working_dir,
            )

            stdout, stderr = await asyncio.wait_for(
                process.communicate(),
                timeout=self.timeout
            )

            if process.returncode != 0:
                error_msg = stderr.decode("utf-8", errors="replace")
                logger.error(f"Claude Code failed: {error_msg}")
                raise RuntimeError(f"Claude Code CLI error: {error_msg}")

            # Parse response
            response_text = stdout.decode("utf-8", errors="replace")
            logger.debug(f"Claude Code response length: {len(response_text)} chars")

            # Parse tool calls if present (Claude Code format)
            tool_calls = self._extract_tool_calls(response_text)

            # Remove tool call XML from response text
            clean_text = self._clean_tool_calls_from_text(response_text)

            return LLMResponse(
                content=clean_text or None,
                tool_calls=tool_calls,
                finish_reason="stop",
                usage={"prompt_tokens": 0, "completion_tokens": 0}
            )

        except asyncio.TimeoutError:
            logger.error(f"Claude Code timeout after {self.timeout}s")
            raise RuntimeError(f"Claude Code timeout after {self.timeout}s")
        except FileNotFoundError:
            logger.error(f"Claude Code CLI not found at: {self.claude_code_path}")
            raise RuntimeError(
                f"Claude Code CLI not found. Please install it: "
                f"npm install -g @anthropic/claude-code"
            )
        except Exception as e:
            logger.error(f"Error calling Claude Code: {e}")
            raise RuntimeError(f"Error calling Claude Code: {e}")

    def _build_prompt(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None
    ) -> str:
        """Convert OpenAI message format to Claude Code prompt.

        Args:
            messages: List of messages in OpenAI format
            tools: Optional tool definitions

        Returns:
            Formatted prompt string
        """
        prompt_parts = []

        for msg in messages:
            role = msg.get("role")
            content = msg.get("content", "")

            if role == "system":
                prompt_parts.append(f"System: {content}\n")
            elif role == "user":
                prompt_parts.append(f"User: {content}\n")
            elif role == "assistant":
                # Include tool calls if present
                if "tool_calls" in msg and msg["tool_calls"]:
                    if content:
                        prompt_parts.append(f"Assistant: {content}\n")
                    for tc in msg["tool_calls"]:
                        name = tc["function"]["name"]
                        args = tc["function"]["arguments"]
                        # Format as JSON for clarity
                        if isinstance(args, str):
                            args_str = args
                        else:
                            args_str = json.dumps(args, indent=2)
                        prompt_parts.append(f"Tool call: {name}({args_str})\n")
                else:
                    prompt_parts.append(f"Assistant: {content}\n")
            elif role == "tool":
                # Tool results
                name = msg.get("name", "unknown")
                result = content
                prompt_parts.append(f"Tool result ({name}): {result}\n")

        # Add tool definitions if provided
        if tools:
            prompt_parts.append("\n--- Available Tools ---\n")
            for tool in tools:
                func = tool.get("function", {})
                name = func.get("name")
                desc = func.get("description")
                params = func.get("parameters", {})
                prompt_parts.append(
                    f"- {name}: {desc}\n"
                    f"  Parameters: {json.dumps(params, indent=2)}\n"
                )
            prompt_parts.append("\nYou can call these tools by responding with:\n")
            prompt_parts.append('<function_calls>\n<invoke name="tool_name">\n')
            prompt_parts.append('<parameter name="param_name">value</parameter>\n')
            prompt_parts.append('</invoke>\n</function_calls>\n\n')

        return "".join(prompt_parts)

    def _map_model_name(self, model: str) -> str:
        """Map nanobot model names to Claude Code model names.

        Args:
            model: Model name in nanobot format

        Returns:
            Model name in Claude Code format
        """
        mapping = {
            "sonnet": "sonnet",
            "opus": "opus",
            "haiku": "haiku",
            "anthropic/claude-opus-4-5": "opus",
            "anthropic/claude-sonnet-4-5": "sonnet",
            "anthropic/claude-haiku-4-5": "haiku",
            "claude-opus-4-5": "opus",
            "claude-sonnet-4-5": "sonnet",
            "claude-haiku-4-5": "haiku",
        }
        return mapping.get(model, "sonnet")

    def _extract_tool_calls(self, response: str) -> list[ToolCallRequest]:
        """Extract tool calls from Claude Code response.

        Claude Code returns tool calls in XML-like format:
        <function_calls>
        <invoke name="tool_name">
        <parameter name="param">value</parameter>
        </invoke>
        </function_calls>

        Args:
            response: Response text from Claude Code

        Returns:
            List of ToolCallRequest objects
        """
        tool_calls = []

        # Find all function_calls blocks
        function_calls_pattern = r'<function_calls>(.*?)</function_calls>'
        function_calls_matches = re.findall(
            function_calls_pattern,
            response,
            re.DOTALL
        )

        for fc_block in function_calls_matches:
            # Find all invoke blocks within function_calls
            invoke_pattern = r'<invoke name="([^"]+)">(.*?)</invoke>'
            invoke_matches = re.findall(invoke_pattern, fc_block, re.DOTALL)

            for tool_name, invoke_content in invoke_matches:
                # Extract parameters
                param_pattern = r'<parameter name="([^"]+)">([^<]*)</parameter>'
                params = re.findall(param_pattern, invoke_content)

                arguments = {}
                for param_name, param_value in params:
                    # Try to parse as JSON if it looks like JSON
                    param_value = param_value.strip()
                    if param_value.startswith('{') or param_value.startswith('['):
                        try:
                            arguments[param_name] = json.loads(param_value)
                        except json.JSONDecodeError:
                            arguments[param_name] = param_value
                    else:
                        arguments[param_name] = param_value

                # Generate a unique ID for this tool call
                tool_id = f"call_{len(tool_calls)}"

                tool_calls.append(ToolCallRequest(
                    id=tool_id,
                    name=tool_name,
                    arguments=arguments,
                ))

        logger.debug(f"Extracted {len(tool_calls)} tool calls from response")
        return tool_calls

    def _clean_tool_calls_from_text(self, response: str) -> str:
        """Remove tool call XML blocks from response text.

        Args:
            response: Response text from Claude Code

        Returns:
            Cleaned response text without tool call blocks
        """
        # Remove function_calls blocks
        cleaned = re.sub(
            r'<function_calls>.*?</function_calls>',
            '',
            response,
            flags=re.DOTALL
        )
        return cleaned.strip()
