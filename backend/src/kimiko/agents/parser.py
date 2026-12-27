"""Agent LLM response parser supporting native tool calls and ReAct text."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ParsedAgentStep:
    """Structured outcome parsed from one agent LLM generation."""

    thought: str
    message_text: str
    next_step: str  # "act" | "end"
    action: str | None = None
    action_input: dict[str, Any] = field(default_factory=dict)
    conclusion: str | None = None


def parse_action_input_json(raw_input: str) -> dict[str, Any]:
    """Decode only the first JSON object after ``Action Input:``."""
    input_str = raw_input.strip()
    if input_str.startswith("```json"):
        input_str = input_str[7:]
    elif input_str.startswith("```"):
        input_str = input_str[3:]
    if input_str.endswith("```"):
        input_str = input_str[:-3]
    input_str = input_str.strip()

    start = input_str.find("{")
    if start == -1:
        return {}
    try:
        parsed, _ = json.JSONDecoder().raw_decode(input_str[start:])
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, ValueError) as exc:
        return {
            "__parse_error__": (
                f"Error: Invalid JSON in Action Input ({exc}). Provide a valid JSON object."
            )
        }


def parse_agent_response(response: dict[str, Any]) -> ParsedAgentStep:
    """Parse either a native ``tool_calls`` payload or a ReAct ``Thought:/Action:`` response."""
    text = str(response.get("response", ""))
    native_tool_calls = response.get("tool_calls") or []
    if native_tool_calls and isinstance(native_tool_calls, list):
        first_call = native_tool_calls[0]
        fn = first_call.get("function", first_call) if isinstance(first_call, dict) else {}
        call_name = fn.get("name")
        if call_name:
            raw_args = fn.get("arguments", {})
            if isinstance(raw_args, str):
                try:
                    parsed_args = json.loads(raw_args)
                    if not isinstance(parsed_args, dict):
                        parsed_args = {}
                except (json.JSONDecodeError, ValueError) as exc:
                    parsed_args = {
                        "__parse_error__": f"Error: Invalid JSON in tool call arguments ({exc})."
                    }
            elif isinstance(raw_args, dict):
                parsed_args = raw_args
            else:
                parsed_args = {}

            thought = text.strip() or f"Calling tool '{call_name}'."
            msg = (
                f"Thought: {thought}\n"
                f"Action: {call_name}\n"
                f"Action Input: {json.dumps(parsed_args)}"
            )
            return ParsedAgentStep(
                thought=thought,
                message_text=msg,
                next_step="act",
                action=str(call_name),
                action_input=parsed_args,
            )

    full_text = "Thought:" + text
    thought_match = re.search(r"Thought:(.*?)(?=Action:|Final Answer:|$)", full_text, re.S)
    action_match = re.search(r"Action:\s*(.*)", full_text)
    action_input_raw = re.search(r"Action Input:\s*(.*)", full_text, re.S)
    final_answer_match = re.search(r"Final Answer:\s*(.*)", full_text, re.S)
    thought = thought_match.group(1).strip() if thought_match else ""

    if action_match:
        raw_input = action_input_raw.group(1).strip() if action_input_raw else ""
        return ParsedAgentStep(
            thought=thought,
            message_text=full_text,
            next_step="act",
            action=action_match.group(1).strip(),
            action_input=parse_action_input_json(raw_input),
        )
    if final_answer_match:
        return ParsedAgentStep(
            thought=thought,
            message_text=full_text,
            next_step="end",
            conclusion=final_answer_match.group(1).strip(),
        )
    return ParsedAgentStep(thought=thought, message_text=full_text, next_step="end")
