"""Agent engine — orchestrates the LangGraph reasoning loop and tool execution."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from typing import Any

import structlog
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.graph import END, StateGraph

from kimiko.agents.context import AgentContextManager
from kimiko.agents.prompts import REACT_SYSTEM_PROMPT, TOOL_TEMPLATE
from kimiko.agents.state import AgentState
from kimiko.contracts import ToolRegistryProtocol
from kimiko.services.llm import get_llm_service
from kimiko.tools.executor import ToolExecutor

logger = structlog.get_logger(__name__)


class AgentEngine:
    """Core reasoning engine using LangGraph to implement ReAct or Plan-Execute loops."""

    def __init__(
        self,
        tool_registry: ToolRegistryProtocol,
        executor: ToolExecutor | None = None,
        max_steps: int = 5,
        context_manager: AgentContextManager | None = None,
    ) -> None:
        self.registry = tool_registry
        self.executor = executor or ToolExecutor()
        self.max_steps = max_steps
        self.context_manager = context_manager or AgentContextManager()
        self._graph = self._build_graph()

    def _build_graph(self) -> Any:
        """Build the LangGraph state machine."""
        workflow = StateGraph(AgentState)

        # Nodes
        workflow.add_node("reason", self.reason)
        workflow.add_node("act", self.act)

        # Edges
        workflow.set_entry_point("reason")

        # Conditional edges from reason
        workflow.add_conditional_edges(
            "reason",
            self._should_continue,
            {
                "continue": "act",
                "end": END
            }
        )

        # Act always goes back to reason
        workflow.add_edge("act", "reason")

        return workflow.compile()

    def _should_continue(self, state: AgentState) -> str:
        """Decide whether to execute an action or end the loop."""
        if state.get("next_step") == "end" or state["step_count"] >= state["max_steps"]:
            return "end"
        return "continue"

    async def reason(self, state: AgentState) -> dict[str, Any]:
        """Reasoning node: Calls LLM to determine the next step."""
        llm = get_llm_service()

        # Format tool descriptions using ToolRegistry.get_llm_schemas() when available
        user_role = state.get("user_role", "user")
        schema_getter = getattr(self.registry, "get_llm_schemas", None)
        if callable(schema_getter):
            schemas = schema_getter(user_role)
            tools_description = "\n".join(
                TOOL_TEMPLATE.format(
                    name=s.get("function", {}).get("name", s.get("name", "")),
                    description=s.get("function", {}).get("description", s.get("description", "")),
                    schema=s.get("function", {}).get("parameters", s.get("parameters", "{}")),
                )
                for s in schemas
            )
        else:
            tools = (
                self.registry.list_tools()
                if user_role == "user"
                else self.registry.list_tools(user_role=user_role)
            )
            tools_description = "\n".join([
                TOOL_TEMPLATE.format(
                    name=t.name,
                    description=t.description,
                    schema=t.args_schema.model_json_schema() if t.args_schema else "{}"
                )
                for t in tools
            ])

        # Prepare compact, token-budgeted messages for LLM
        messages = state["messages"]
        cm = getattr(self, "context_manager", None)
        if cm is not None:
            prompt = cm.format_prompt_history(messages)
        else:
            prompt = ""
            for m in messages:
                role = "Assistant" if isinstance(m, AIMessage) else "User"
                prompt += f"{role}: {m.content}\n"

        prompt += "Assistant: Thought:"

        logger.info("agent_reasoning_start", step=state["step_count"] + 1)

        # Use new structured generate API
        from kimiko.config import get_settings

        settings = get_settings()
        model_name = state.get("model") or settings.default_model
        has_images = bool(state.get("images"))
        if has_images:
            # Prefer a dedicated vision model when configured; the default
            # Qwen 3.5 model is multimodal, so this usually resolves to it.
            model_name = getattr(settings, "os_model", settings.default_model)

        try:
            system_content = REACT_SYSTEM_PROMPT.format(tools_description=tools_description)
        except KeyError as e:
            logger.error("prompt_formatting_failed", error=str(e), template=REACT_SYSTEM_PROMPT)
            # Fallback: simple join if format fails (emergency fix)
            system_content = REACT_SYSTEM_PROMPT.replace("{tools_description}", tools_description)

        try:
            response = await llm.generate(
                model=model_name,
                prompt=prompt,
                system=system_content,
                images=state.get("images"),
                temperature=0.1, # Agents need even lower temperature for tool reliability
                stop=["Observation:", "Observation :"]
            )
        except Exception:
            if has_images and model_name != settings.default_model:
                # Vision model unavailable (OOM or not found), fall back to text model
                logger.warning("vision_model_unavailable_fallback", model=model_name)
                response = await llm.generate(
                    model=settings.default_model,
                    prompt=prompt,
                    system=system_content,
                    images=None,  # Drop images for the text model
                    temperature=0.1,
                    stop=["Observation:", "Observation :"]
                )
            else:
                raise


        text = response.get("response", "")
        native_tool_calls = response.get("tool_calls") or []
        if native_tool_calls and isinstance(native_tool_calls, list):
            first_call = native_tool_calls[0]
            fn = first_call.get("function", first_call) if isinstance(first_call, dict) else {}
            call_name = fn.get("name")
            raw_args = fn.get("arguments", {})
            if call_name:
                if isinstance(raw_args, str):
                    try:
                        parsed_args = json.loads(raw_args)
                    except (json.JSONDecodeError, ValueError) as exc:
                        parsed_args = {
                            "__parse_error__": f"Error: Invalid JSON in tool call arguments ({exc})."
                        }
                elif isinstance(raw_args, dict):
                    parsed_args = raw_args
                else:
                    parsed_args = {}
                thought = text.strip() or f"Calling tool '{call_name}'."
                logger.info(
                    "agent_native_tool_call",
                    step=state["step_count"] + 1,
                    action=call_name,
                    action_input=parsed_args,
                )
                return {
                    "thought": thought,
                    "action": str(call_name),
                    "action_input": parsed_args,
                    "next_step": "act",
                    "messages": [AIMessage(content=f"Thought: {thought}\nAction: {call_name}\nAction Input: {json.dumps(parsed_args)}")],
                    "step_count": state["step_count"] + 1,
                    "trace": (state.get("trace") or []) + [f"Thought: {thought}"],
                }

        full_text = "Thought:" + text # Restore prefix deleted for prompt engineering

        logger.debug("agent_raw_output", full_text=full_text)

        # Parse Thought / Action / Final Answer
        thought_match = re.search(r"Thought:(.*?)(?=Action:|Final Answer:|$)", full_text, re.S)
        action_match = re.search(r"Action:\s*(.*)", full_text)
        action_input_raw = re.search(r"Action Input:\s*(.*)", full_text, re.S)
        final_answer_match = re.search(r"Final Answer:\s*(.*)", full_text, re.S)

        thought = thought_match.group(1).strip() if thought_match else ""

        updates = {
            "thought": thought,
            "messages": [AIMessage(content=full_text)],
            "step_count": state["step_count"] + 1,
            "trace": (state.get("trace") or []) + [f"Thought: {thought}"]
        }

        # PRIORITIZE ACTION OVER FINAL ANSWER
        # This prevents hallucinated "Observation: ... Final Answer: ..." blocks
        # from bypassing the actual tool call.
        if action_match:
            updates["action"] = action_match.group(1).strip()
            # Parse input as JSON
            try:
                input_str = action_input_raw.group(1).strip() if action_input_raw else ""
                # Strip markdown blocks if the LLM wrapped the JSON
                if input_str.startswith("```json"):
                    input_str = input_str[7:]
                elif input_str.startswith("```"):
                    input_str = input_str[3:]
                if input_str.endswith("```"):
                    input_str = input_str[:-3]
                input_str = input_str.strip()

                # Parse only the first JSON object after "Action Input:". A
                # greedy ``{.*}`` spans later braces in explanations or the
                # Final Answer fallback and silently drops the real input.
                start = input_str.find("{")
                if start == -1:
                    updates["action_input"] = {}
                else:
                    updates["action_input"], _ = json.JSONDecoder().raw_decode(
                        input_str[start:]
                    )
            except (json.JSONDecodeError, ValueError) as exc:
                updates["action_input"] = {
                    "__parse_error__": f"Error: Invalid JSON in Action Input ({exc}). Provide a valid JSON object."
                }
            updates["next_step"] = "act"

            logger.info(
                "agent_step_trace",
                step=state["step_count"] + 1,
                thought=thought,
                action=updates["action"],
                action_input=updates["action_input"]
            )
        elif final_answer_match:
            updates["next_step"] = "end"
            logger.info(
                "agent_step_trace",
                step=state["step_count"] + 1,
                thought=thought,
                conclusion=final_answer_match.group(1).strip()
            )
        else:
            # Fallback — maybe it just stopped without Final Answer
            updates["next_step"] = "end"

        return updates

    async def act(self, state: AgentState) -> dict[str, Any]:
        """Acting node: Executes the selected tool."""
        tool_name = state.get("action")
        tool_input = state.get("action_input", {})

        if not tool_name:
            err = "Error: No action specified."
            return {
                "observation": err,
                "messages": [HumanMessage(content=f"Observation: {err}")],
                "trace": (state.get("trace") or []) + [f"Observation: {err}"],
            }

        if isinstance(tool_input, dict) and "__parse_error__" in tool_input:
            err = str(tool_input["__parse_error__"])
            return {
                "observation": err,
                "messages": [HumanMessage(content=f"Observation: {err}")],
                "trace": (state.get("trace") or []) + [f"Observation: {err}"],
            }

        user_role = state.get("user_role", "user")
        tool = (
            self.registry.get_tool(tool_name)
            if user_role == "user"
            else self.registry.get_tool(tool_name, user_role=user_role)
        )
        if not tool:
            err = f"Error: Tool '{tool_name}' not found."
            return {
                "observation": err,
                "messages": [HumanMessage(content=f"Observation: {err}")],
                "trace": (state.get("trace") or []) + [f"Observation: {err}"],
            }

        observation = await self.executor.execute(tool, **tool_input)
        cm = getattr(self, "context_manager", None)
        if cm is not None and isinstance(observation, str):
            observation = cm.truncate_observation(observation)

        # Add observation back to history
        obs_msg = HumanMessage(content=f"Observation: {observation}")

        return {
            "observation": observation,
            "messages": [obs_msg],
            "trace": (state.get("trace") or []) + [f"Observation: {observation}"]
        }

    def _build_initial_state(
        self,
        goal: str,
        history: list[BaseMessage] | None = None,
        images: list[str] | None = None,
        max_steps: int | None = None,
        user_role: str = "user",
        model: str | None = None,
    ) -> AgentState:
        return {
            "messages": (history or []) + [HumanMessage(content=goal)],
            "next_step": "reason",
            "thought": None,
            "action": None,
            "action_input": {},
            "observation": None,
            "step_count": 0,
            "max_steps": max_steps if max_steps is not None else self.max_steps,
            "model": model,
            "user_role": user_role,
            "images": images or [],
            "trace": [],
        }

    @staticmethod
    def _extract_answer(messages: list[BaseMessage]) -> str:
        raw = messages[-1].content if messages else ""
        last_msg = raw if isinstance(raw, str) else str(raw)
        if "Final Answer:" in last_msg:
            return last_msg.split("Final Answer:")[-1].strip()
        return last_msg

    async def run(
        self,
        goal: str,
        history: list[BaseMessage] | None = None,
        images: list[str] | None = None,
        max_steps: int | None = None,
        user_role: str = "user",
        model: str | None = None,
    ) -> tuple[str, list[str]]:
        """Run the agent until it reaches a conclusion or max steps."""
        initial_state = self._build_initial_state(
            goal=goal,
            history=history,
            images=images,
            max_steps=max_steps,
            user_role=user_role,
            model=model,
        )
        final_state = await self._graph.ainvoke(initial_state)
        trace = final_state.get("trace", [])
        answer = self._extract_answer(final_state.get("messages", []))
        return answer, trace

    async def stream(
        self,
        goal: str,
        history: list[BaseMessage] | None = None,
        images: list[str] | None = None,
        max_steps: int | None = None,
        user_role: str = "user",
        model: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Run the agent and yield structured events as each LangGraph node completes."""
        initial_state = self._build_initial_state(
            goal=goal,
            history=history,
            images=images,
            max_steps=max_steps,
            user_role=user_role,
            model=model,
        )

        if not hasattr(self._graph, "astream"):
            final_state = await self._graph.ainvoke(initial_state)
            trace = final_state.get("trace", [])
            for idx, entry in enumerate(trace, start=1):
                event_type = "observation" if entry.startswith("Observation:") else "thought"
                yield {"event": event_type, "step": idx, "data": entry}
            answer = self._extract_answer(final_state.get("messages", []))
            yield {"event": "answer", "data": answer, "steps": trace}
            yield {"event": "done"}
            return

        trace: list[str] = []
        messages: list[BaseMessage] = list(initial_state["messages"])
        current_step = 0
        current_tool: str | None = None

        async for chunk in self._graph.astream(initial_state, stream_mode="updates"):
            if "reason" in chunk:
                updates = chunk["reason"]
                current_step = updates.get("step_count", current_step + 1)
                if updates.get("messages"):
                    messages.extend(updates["messages"])
                if updates.get("trace"):
                    trace = list(updates["trace"])

                thought = updates.get("thought")
                if thought:
                    yield {"event": "thought", "step": current_step, "data": thought}

                if (
                    updates.get("next_step") == "act"
                    and updates.get("action")
                    and current_step < initial_state["max_steps"]
                ):
                    current_tool = updates["action"]
                    yield {
                        "event": "tool_call",
                        "step": current_step,
                        "tool": current_tool,
                        "input": updates.get("action_input", {}),
                    }
            elif "act" in chunk:
                updates = chunk["act"]
                if updates.get("messages"):
                    messages.extend(updates["messages"])
                if updates.get("trace"):
                    trace = list(updates["trace"])
                observation = updates.get("observation")
                if observation is not None:
                    yield {
                        "event": "observation",
                        "step": current_step,
                        "tool": current_tool,
                        "data": str(observation),
                    }

        answer = self._extract_answer(messages)
        yield {"event": "answer", "data": answer, "steps": trace}
        yield {"event": "done"}
