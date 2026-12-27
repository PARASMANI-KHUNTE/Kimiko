"""Multi-agent swarm orchestrator with DAG scheduling and isolated contexts.

Pipeline:
  1. Plan: decompose a complex goal into a bounded, acyclic DAG of subtasks
     assigned to least-privilege worker roles.
  2. Execute: run ready subtasks concurrently (bounded by ``max_concurrency``),
     each with its own ``ScopedToolRegistry`` and ``AgentContextManager``.
  3. Share: publish compact, token-bounded summaries to ``SharedContext`` so
     downstream tasks see ONLY their direct prerequisites.
  4. Synthesize (+ optional Verify): merge artifacts into a grounded final answer.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import structlog
from langchain_core.messages import BaseMessage

from kimiko.agents.context import AgentContextManager, SharedContext
from kimiko.agents.engine import AgentEngine
from kimiko.agents.roles import DEFAULT_ROLES, ScopedToolRegistry, get_role_spec
from kimiko.config import get_settings
from kimiko.services.llm import get_llm_service
from kimiko.tools.executor import ToolExecutor
from kimiko.tools.registry import ToolRegistry

logger = structlog.get_logger(__name__)

_PLANNER_SYSTEM_PROMPT = """You are Kimiko's Swarm Coordinator.
Decompose the user's goal into a small, concrete DAG of independent or dependent subtasks.

Available specialist roles:
{roles_description}

Return ONLY valid JSON matching this schema (no markdown fences):
{{
  "subtasks": [
    {{
      "id": "t1",
      "title": "Short title",
      "goal": "Specific actionable instruction for this specialist",
      "role": "researcher|coder|os_operator|verifier|generalist",
      "depends_on": []
    }}
  ]
}}

Rules:
- Use 1 to {max_subtasks} subtasks. Keep simple goals as 1 subtask.
- Reference only earlier subtask IDs in depends_on. No cycles.
- Assign the least-privilege role that fits each subtask.
"""

_SYNTHESIS_SYSTEM_PROMPT = (
    "You are Kimiko's Swarm Synthesizer. Combine the completed specialist findings "
    "into one clear, accurate, concise final answer that directly satisfies the user's goal. "
    "Cite subtask IDs when helpful. Never invent facts beyond the findings provided."
)


@dataclass
class SubTask:
    id: str
    title: str
    goal: str
    role: str = "generalist"
    depends_on: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "goal": self.goal,
            "role": self.role,
            "depends_on": list(self.depends_on),
        }


@dataclass
class SubTaskResult:
    id: str
    title: str
    role: str
    status: str  # "completed" | "failed" | "timeout" | "skipped"
    output: str
    trace: list[str] = field(default_factory=list)
    duration_ms: float = 0.0
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "role": self.role,
            "status": self.status,
            "output": self.output,
            "steps": list(self.trace),
            "duration_ms": round(self.duration_ms, 2),
            "error": self.error,
        }


@dataclass
class SwarmRunResult:
    goal: str
    answer: str
    plan: list[SubTask]
    results: list[SubTaskResult]
    trace: list[str]
    verification_note: str | None = None


def _extract_first_json_object(raw: str) -> dict[str, Any] | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[7:]
    elif cleaned.startswith("```"):
        cleaned = cleaned[3:]
    if cleaned.endswith("```"):
        cleaned = cleaned[:-3]
    cleaned = cleaned.strip()
    start = cleaned.find("{")
    if start == -1:
        return None
    try:
        parsed, _ = json.JSONDecoder().raw_decode(cleaned[start:])
        return parsed if isinstance(parsed, dict) else None
    except (json.JSONDecodeError, ValueError):
        return None


def _topological_waves(tasks: list[SubTask]) -> list[list[SubTask]]:
    """Group tasks into parallelizable DAG waves; raises ``ValueError`` on cycles."""
    by_id = {t.id: t for t in tasks}
    in_degree: dict[str, int] = {}
    dependents: dict[str, list[str]] = {t.id: [] for t in tasks}

    for task in tasks:
        valid_deps = [d for d in task.depends_on if d in by_id and d != task.id]
        in_degree[task.id] = len(valid_deps)
        for dep in valid_deps:
            dependents[dep].append(task.id)

    waves: list[list[SubTask]] = []
    ready = [t for t in tasks if in_degree[t.id] == 0]
    visited = 0

    while ready:
        waves.append(ready)
        visited += len(ready)
        next_ready: list[SubTask] = []
        for task in ready:
            for child_id in dependents[task.id]:
                in_degree[child_id] -= 1
                if in_degree[child_id] == 0:
                    next_ready.append(by_id[child_id])
        ready = next_ready

    if visited != len(tasks):
        raise ValueError("Subtask plan contains a dependency cycle.")
    return waves


def normalize_plan(raw_subtasks: Any, goal: str, *, max_subtasks: int = 5) -> list[SubTask]:
    """Validate and sanitize a planner DAG, falling back to a single task on bad input."""
    if not isinstance(raw_subtasks, list) or not raw_subtasks:
        return [SubTask(id="t1", title="Execute goal", goal=goal, role="generalist")]

    tasks: list[SubTask] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_subtasks[:max_subtasks], start=1):
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("id") or f"t{idx}").strip()
        task_id = raw_id if raw_id and raw_id not in seen_ids else f"t{idx}"
        if task_id in seen_ids:
            continue
        seen_ids.add(task_id)
        sub_goal = str(item.get("goal") or "").strip()
        if not sub_goal:
            continue
        title = str(item.get("title") or sub_goal[:60]).strip()
        role_name = get_role_spec(str(item.get("role") or "generalist")).name
        raw_deps = item.get("depends_on") or []
        deps = [str(d).strip() for d in raw_deps if isinstance(d, str) and d.strip()]
        tasks.append(
            SubTask(id=task_id, title=title, goal=sub_goal, role=role_name, depends_on=deps)
        )

    if not tasks:
        return [SubTask(id="t1", title="Execute goal", goal=goal, role="generalist")]

    valid_ids = {t.id for t in tasks}
    for task in tasks:
        task.depends_on = [d for d in task.depends_on if d in valid_ids and d != task.id]

    try:
        _topological_waves(tasks)
    except ValueError:
        logger.warning("swarm_plan_cycle_detected_fallback")
        # Break cycles by preserving task order sequentially.
        for idx, task in enumerate(tasks):
            task.depends_on = [tasks[idx - 1].id] if idx > 0 else []

    return tasks


class SwarmOrchestrator:
    """Coordinates planning, parallel specialized workers, shared context, and synthesis."""

    def __init__(
        self,
        tool_registry: ToolRegistry,
        executor: ToolExecutor | None = None,
        *,
        context_manager: AgentContextManager | None = None,
        max_subtasks: int = 5,
        max_concurrency: int = 3,
        subtask_timeout: float = 60.0,
        verify: bool = False,
    ) -> None:
        self.tool_registry = tool_registry
        self.executor = executor or ToolExecutor()
        self.context_manager = context_manager or AgentContextManager()
        self.max_subtasks = max(1, max_subtasks)
        self.max_concurrency = max(1, max_concurrency)
        self.subtask_timeout = max(1.0, subtask_timeout)
        self.verify = verify

    async def plan(
        self,
        goal: str,
        *,
        history: list[BaseMessage] | None = None,
        max_subtasks: int | None = None,
        model: str | None = None,
    ) -> list[SubTask]:
        """Decompose ``goal`` into a validated DAG of ``SubTask`` entries."""
        limit = max(1, min(max_subtasks or self.max_subtasks, self.max_subtasks))
        roles_description = "\n".join(
            f"- {r.name}: {r.description}" for r in DEFAULT_ROLES.values()
        )
        system_prompt = _PLANNER_SYSTEM_PROMPT.format(
            roles_description=roles_description,
            max_subtasks=limit,
        )
        history_text = self.context_manager.format_prompt_history(history or [], max_tokens=1000)
        prompt = f"{history_text}Goal: {goal}\nPlan JSON:"

        target_model = model or get_settings().default_model
        llm = get_llm_service()
        try:
            response = await llm.generate(
                model=target_model,
                prompt=prompt,
                system=system_prompt,
                temperature=0.1,
            )
            parsed = _extract_first_json_object(str(response.get("response", "")))
            if parsed and "subtasks" in parsed:
                return normalize_plan(parsed["subtasks"], goal, max_subtasks=limit)
        except Exception as exc:
            logger.warning("swarm_planning_failed_fallback", error=str(exc))

        return [SubTask(id="t1", title="Execute goal", goal=goal, role="generalist")]

    async def _run_subtask(
        self,
        task: SubTask,
        shared_context: SharedContext,
        semaphore: asyncio.Semaphore,
        *,
        history: list[BaseMessage] | None = None,
        images: list[str] | None = None,
        user_role: str = "user",
        max_steps_per_task: int | None = None,
        model: str | None = None,
    ) -> SubTaskResult:
        role_spec = get_role_spec(task.role)
        scoped_registry = ScopedToolRegistry(self.tool_registry, role_spec)
        worker_cm = AgentContextManager(
            token_manager=self.context_manager.token_manager,
            max_history_tokens=role_spec.max_history_tokens,
            max_observation_tokens=self.context_manager.max_observation_tokens,
        )
        worker_engine = AgentEngine(
            tool_registry=scoped_registry,  # type: ignore[arg-type]
            executor=self.executor,
            max_steps=min(max_steps_per_task or role_spec.max_steps, role_spec.max_steps),
            context_manager=worker_cm,
        )

        dep_context = shared_context.build_dependency_context(task.depends_on)
        worker_goal_parts = [role_spec.system_guidance]
        if dep_context:
            worker_goal_parts.append(dep_context)
        worker_goal_parts.append(f"Assigned Subtask ({task.id}): {task.goal}")
        worker_goal = "\n\n".join(worker_goal_parts)

        # Keep worker history compact & scoped; prerequisite data flows via dep_context.
        worker_history: list[BaseMessage] = (
            worker_cm.compact_messages(history, max_tokens=max(256, role_spec.max_history_tokens // 2))
            if history
            else []
        )

        started = time.perf_counter()
        async with semaphore:
            try:
                async with asyncio.timeout(self.subtask_timeout):
                    answer, trace = await worker_engine.run(
                        goal=worker_goal,
                        history=worker_history,
                        images=images,
                        max_steps=min(max_steps_per_task or role_spec.max_steps, role_spec.max_steps),
                        user_role=user_role,
                        model=model,
                    )
                duration_ms = (time.perf_counter() - started) * 1000
                shared_context.publish(
                    task.id, task.role, task.title, answer, status="completed"
                )
                return SubTaskResult(
                    id=task.id,
                    title=task.title,
                    role=task.role,
                    status="completed",
                    output=answer,
                    trace=trace,
                    duration_ms=duration_ms,
                )
            except TimeoutError:
                duration_ms = (time.perf_counter() - started) * 1000
                err = f"Timed out after {self.subtask_timeout}s"
                shared_context.publish(
                    task.id, task.role, task.title, f"Error: {err}", status="timeout"
                )
                return SubTaskResult(
                    id=task.id,
                    title=task.title,
                    role=task.role,
                    status="timeout",
                    output="",
                    duration_ms=duration_ms,
                    error=err,
                )
            except Exception as exc:
                duration_ms = (time.perf_counter() - started) * 1000
                err = str(exc)
                logger.warning("swarm_subtask_failed", task_id=task.id, role=task.role, error=err)
                shared_context.publish(
                    task.id, task.role, task.title, f"Error: {err}", status="failed"
                )
                return SubTaskResult(
                    id=task.id,
                    title=task.title,
                    role=task.role,
                    status="failed",
                    output="",
                    duration_ms=duration_ms,
                    error=err,
                )

    async def synthesize(
        self,
        goal: str,
        results: list[SubTaskResult],
        shared_context: SharedContext,
        *,
        model: str | None = None,
    ) -> str:
        """Synthesize worker artifacts into one grounded final answer."""
        if not results:
            return "No subtasks were executed."
        if len(results) == 1 and results[0].status == "completed" and results[0].output:
            return results[0].output

        artifacts = shared_context.all_artifacts()
        artifact_block = "\n\n".join(
            f"[{art.task_id} · {art.role} · {art.status}] {art.title}\n{art.summary}"
            for art in artifacts
        )
        prompt = self.context_manager.token_manager.truncate_text(
            f"Original Goal: {goal}\n\nSpecialist Findings:\n\n{artifact_block}\n\nFinal Answer:",
            3200,
        )
        target_model = model or get_settings().default_model
        llm = get_llm_service()
        try:
            response = await llm.generate(
                model=target_model,
                prompt=prompt,
                system=_SYNTHESIS_SYSTEM_PROMPT,
                temperature=0.2,
            )
            answer = str(response.get("response", "")).strip()
            if answer:
                return answer
        except Exception as exc:
            logger.warning("swarm_synthesis_failed_fallback", error=str(exc))

        completed = [f"[{r.id}] {r.title}: {r.output}" for r in results if r.output]
        if completed:
            return "\n\n".join(completed)
        errors = [f"[{r.id}] {r.error or r.status}" for r in results]
        return "Swarm subtasks failed: " + "; ".join(errors)

    async def _verify_answer(
        self,
        goal: str,
        answer: str,
        shared_context: SharedContext,
        *,
        model: str | None = None,
    ) -> str | None:
        artifact_ids = [a.task_id for a in shared_context.all_artifacts() if a.status == "completed"]
        if not artifact_ids:
            return "No specialist subtasks completed successfully."
        verifier_prompt = self.context_manager.token_manager.truncate_text(
            f"Goal: {goal}\n\nDraft Answer:\n{answer}\n\n"
            f"Completed subtasks: {', '.join(artifact_ids)}\n"
            "Briefly note any missing requirement or contradiction, or reply 'OK'.",
            1600,
        )
        try:
            response = await get_llm_service().generate(
                model=model or get_settings().default_model,
                prompt=verifier_prompt,
                system=DEFAULT_ROLES["verifier"].system_guidance,
                temperature=0.0,
            )
            note = str(response.get("response", "")).strip()
            return note if note and note.upper() != "OK" else None
        except Exception as exc:
            logger.debug("swarm_verify_skipped", error=str(exc))
            return None

    async def run(
        self,
        goal: str,
        *,
        history: list[BaseMessage] | None = None,
        images: list[str] | None = None,
        max_steps: int = 4,
        max_subtasks: int | None = None,
        user_role: str = "user",
        model: str | None = None,
        verify: bool | None = None,
    ) -> SwarmRunResult:
        """Execute a full swarm run (plan → parallel DAG waves → synthesize)."""
        results: list[SubTaskResult] = []
        plan: list[SubTask] = []
        trace: list[str] = []
        answer = ""
        verification_note: str | None = None

        async for event in self.stream(
            goal=goal,
            history=history,
            images=images,
            max_steps=max_steps,
            max_subtasks=max_subtasks,
            user_role=user_role,
            model=model,
            verify=verify,
        ):
            ev_type = event.get("event")
            if ev_type == "plan":
                plan = [SubTask(**item) for item in event.get("subtasks", [])]
                trace.append(f"Plan: {len(plan)} subtasks")
            elif ev_type == "subtask_done":
                res = SubTaskResult(
                    id=event["task_id"],
                    title=event["title"],
                    role=event["role"],
                    status=event["status"],
                    output=event.get("output", ""),
                    trace=event.get("steps", []),
                    duration_ms=event.get("duration_ms", 0.0),
                    error=event.get("error"),
                )
                results.append(res)
                trace.append(f"[{res.id}·{res.role}] {res.status}")
            elif ev_type == "verification":
                verification_note = event.get("note")
            elif ev_type == "answer":
                answer = event.get("data", "")

        return SwarmRunResult(
            goal=goal,
            answer=answer,
            plan=plan,
            results=results,
            trace=trace,
            verification_note=verification_note,
        )

    async def stream(
        self,
        goal: str,
        *,
        history: list[BaseMessage] | None = None,
        images: list[str] | None = None,
        max_steps: int = 4,
        max_subtasks: int | None = None,
        user_role: str = "user",
        model: str | None = None,
        verify: bool | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream structured swarm orchestration events over SSE."""
        plan = await self.plan(
            goal, history=history, max_subtasks=max_subtasks, model=model
        )
        yield {"event": "plan", "subtasks": [t.to_dict() for t in plan]}

        waves = _topological_waves(plan)
        shared_context = SharedContext(self.context_manager)
        semaphore = asyncio.Semaphore(self.max_concurrency)
        all_results: list[SubTaskResult] = []
        trace: list[str] = [f"Plan: {', '.join(f'{t.id}({t.role})' for t in plan)}"]

        for wave_idx, wave in enumerate(waves, start=1):
            yield {
                "event": "wave_start",
                "wave": wave_idx,
                "task_ids": [t.id for t in wave],
            }
            for task in wave:
                yield {
                    "event": "subtask_start",
                    "task_id": task.id,
                    "title": task.title,
                    "role": task.role,
                    "depends_on": list(task.depends_on),
                }

            wave_results = await asyncio.gather(
                *[
                    self._run_subtask(
                        task,
                        shared_context,
                        semaphore,
                        history=history,
                        images=images,
                        user_role=user_role,
                        max_steps_per_task=max_steps,
                        model=model,
                    )
                    for task in wave
                ]
            )
            for res in wave_results:
                all_results.append(res)
                trace.append(f"[{res.id}·{res.role}] {res.status}")
                yield {
                    "event": "subtask_done",
                    "task_id": res.id,
                    "title": res.title,
                    "role": res.role,
                    "status": res.status,
                    "output": res.output,
                    "steps": res.trace,
                    "duration_ms": round(res.duration_ms, 2),
                    "error": res.error,
                }

        yield {"event": "synthesis", "data": "Synthesizing specialist findings..."}
        answer = await self.synthesize(goal, all_results, shared_context, model=model)

        should_verify = self.verify if verify is None else verify
        if should_verify:
            note = await self._verify_answer(goal, answer, shared_context, model=model)
            if note:
                yield {"event": "verification", "note": note}
                answer = f"{answer}\n\n> **Verification note:** {note}"

        yield {"event": "answer", "data": answer, "steps": trace}
        yield {"event": "done"}
