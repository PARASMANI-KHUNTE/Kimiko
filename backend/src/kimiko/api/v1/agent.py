"""Agent endpoint — POST /v1/agent/run, POST /v1/agent/stream, and OS approval proxy."""

from __future__ import annotations

import asyncio
import json
from contextlib import aclosing
from typing import Any

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, status
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from kimiko.api.deps import get_orchestrator
from kimiko.api.middleware.auth import authorize_user_id, require_admin, verify_api_key
from kimiko.api.middleware.rate_limit import (
    RateLimitManager,
    rate_limit_middleware,
)
from kimiko.config import get_settings
from kimiko.core.orchestrator import RequestOrchestrator
from kimiko.models.schemas import AgentTaskRequest, AgentTaskResponse, Message, Role
from kimiko.tools.os_bridge import get_os_bridge_headers

router = APIRouter(prefix="/agent", tags=["agent"])

logger = structlog.get_logger(__name__)


class ApprovalDecisionRequest(BaseModel):
    """Payload for approving or denying a pending OS bridge action."""

    action_id: str


class SwarmTaskRequest(AgentTaskRequest):
    """Payload for running a multi-agent swarm task."""

    max_subtasks: int = 5
    verify: bool = False


def _client_id_for(auth: dict, http_request: Request) -> str:
    return auth.get("key_id") or auth.get("user_id") or (
        http_request.client.host if http_request.client else "unknown"
    )


async def _prepare_agent_run(
    body: AgentTaskRequest,
    http_request: Request,
    orchestrator: RequestOrchestrator,
    auth: dict,
) -> tuple[str, str | None, str, str, list[BaseMessage]]:
    """Enforce limits, persist the user turn, schedule the model, and load history."""
    client_id = _client_id_for(auth, http_request)
    await RateLimitManager.check_agent_steps(client_id)
    request_id = structlog.contextvars.get_contextvars().get("request_id")
    session_id = body.session_id or request_id or "default"

    logger.info("agent_task_received", goal=body.goal, session_id=session_id)

    user_id = authorize_user_id(auth, body.user_id)
    await orchestrator.memory.add_message(
        session_id,
        Message(role=Role.USER, content=body.goal),
        request_id=request_id,
        user_id=user_id,
    )

    if body.images:
        try:
            body.images = [
                orchestrator.vision_engine.validate_and_preprocess(img)
                for img in body.images
            ]
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid image payload: {exc}",
            ) from exc
        await orchestrator.scheduler.schedule_vision(
            orchestrator.vision_engine.get_vision_model()
        )
    else:
        await orchestrator.scheduler.schedule_chat(get_settings().default_model)

    history = await orchestrator.memory.get_conversation(session_id)
    lc_history: list[BaseMessage] = [
        HumanMessage(content=m.content)
        if m.role == Role.USER
        else AIMessage(content=m.content)
        for m in history[:-1]
    ]
    return client_id, request_id, session_id, user_id, lc_history


@router.post("/run", response_model=AgentTaskResponse)
async def run_agent_task(
    body: AgentTaskRequest,
    http_request: Request,
    orchestrator: RequestOrchestrator = Depends(get_orchestrator),
    auth: dict = Depends(verify_api_key),
    _rate: None = Depends(rate_limit_middleware),
) -> AgentTaskResponse:
    """Execute an autonomous task using the AI Agent.

    The agent will reason, use tools, and provide a final answer.
    """
    try:
        client_id, request_id, session_id, user_id, lc_history = await _prepare_agent_run(
            body, http_request, orchestrator, auth
        )
        # Reserve at least 1 step before running so concurrent/failing runs cannot bypass limits.
        await RateLimitManager.record_agent_step(client_id)
        answer, trace = await orchestrator.agent_engine.run(
            goal=body.goal,
            history=lc_history,
            images=body.images,
            max_steps=body.max_steps,
        )
        await orchestrator.memory.add_message(
            session_id,
            Message(role=Role.ASSISTANT, content=answer),
            request_id=request_id,
            user_id=user_id,
        )
        for _ in range(max(0, len(trace) - 1)):
            await RateLimitManager.record_agent_step(client_id)

        return AgentTaskResponse(
            id=request_id or "unknown",
            goal=body.goal,
            answer=answer,
            steps=trace,
            session_id=session_id,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("agent_task_failed", error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Agent execution failed: {str(e)}",
        )


@router.get("/activity")
async def get_tool_activity(
    limit: int = 25,
    orchestrator: RequestOrchestrator = Depends(get_orchestrator),
    _auth: dict = Depends(require_admin),
    _rate: None = Depends(rate_limit_middleware),
) -> dict[str, Any]:
    """Return recent tool execution audit entries (newest first)."""
    executor = getattr(getattr(orchestrator, "agent_engine", None), "executor", None)
    audit_log = list(getattr(executor, "audit_log", []))
    audit_log.reverse()
    return {"activity": audit_log[: max(1, min(limit, 100))]}


@router.post("/stream")
async def stream_agent_task(
    body: AgentTaskRequest,
    http_request: Request,
    orchestrator: RequestOrchestrator = Depends(get_orchestrator),
    auth: dict = Depends(verify_api_key),
    _rate: None = Depends(rate_limit_middleware),
) -> EventSourceResponse:
    """Stream agent thoughts, tool calls, observations, and final answer via SSE."""
    try:
        client_id, request_id, session_id, user_id, lc_history = await _prepare_agent_run(
            body, http_request, orchestrator, auth
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("agent_stream_prepare_failed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to start agent stream: {exc}",
        ) from exc

    disconnect_event = asyncio.Event()

    async def check_disconnect() -> None:
        while not disconnect_event.is_set():
            if await http_request.is_disconnected():
                disconnect_event.set()
                return
            await asyncio.sleep(0.5)

    watcher = asyncio.create_task(check_disconnect())

    async def event_generator():
        final_answer: str | None = None
        try:
            async with aclosing(
                orchestrator.agent_engine.stream(
                    goal=body.goal,
                    history=lc_history,
                    images=body.images,
                    max_steps=body.max_steps,
                )
            ) as stream_iter:
                async for event in stream_iter:
                    if disconnect_event.is_set():
                        break

                    ev_type = event.get("event")
                    if ev_type == "thought":
                        await RateLimitManager.record_agent_step(client_id)
                    elif ev_type == "answer":
                        final_answer = event.get("data", "")
                        await orchestrator.memory.add_message(
                            session_id,
                            Message(role=Role.ASSISTANT, content=final_answer),
                            request_id=request_id,
                            user_id=user_id,
                        )
                    yield {"data": json.dumps(event)}
        except Exception as e:
            logger.error("agent_stream_failed", error=str(e))
            yield {"data": json.dumps({"event": "error", "data": str(e)})}
        finally:
            disconnect_event.set()
            watcher.cancel()
            try:
                await watcher
            except asyncio.CancelledError:
                pass

    return EventSourceResponse(event_generator())


@router.get("/swarm/roles")
async def list_swarm_roles(
    _auth: dict = Depends(verify_api_key),
    _rate: None = Depends(rate_limit_middleware),
) -> dict[str, Any]:
    """Return available specialist roles for swarm orchestration."""
    from kimiko.agents.roles import DEFAULT_ROLES

    return {"roles": [role.to_dict() for role in DEFAULT_ROLES.values()]}


@router.post("/swarm/run")
async def run_swarm_task(
    body: SwarmTaskRequest,
    http_request: Request,
    orchestrator: RequestOrchestrator = Depends(get_orchestrator),
    auth: dict = Depends(verify_api_key),
    _rate: None = Depends(rate_limit_middleware),
) -> dict[str, Any]:
    """Execute a multi-agent swarm task (plan -> parallel DAG -> synthesize)."""
    try:
        client_id, request_id, session_id, user_id, lc_history = await _prepare_agent_run(
            body, http_request, orchestrator, auth
        )
        await RateLimitManager.record_agent_step(client_id)
        result = await orchestrator.swarm_orchestrator.run(
            goal=body.goal,
            history=lc_history,
            images=body.images,
            max_steps=body.max_steps,
            max_subtasks=body.max_subtasks,
            user_role=auth.get("role", "user"),
            verify=body.verify,
        )
        await orchestrator.memory.add_message(
            session_id,
            Message(role=Role.ASSISTANT, content=result.answer),
            request_id=request_id,
            user_id=user_id,
        )
        for _ in range(max(0, len(result.results) - 1)):
            await RateLimitManager.record_agent_step(client_id)
        return {
            "id": request_id or "unknown",
            "goal": result.goal,
            "answer": result.answer,
            "plan": [t.to_dict() for t in result.plan],
            "subtasks": [r.to_dict() for r in result.results],
            "steps": result.trace,
            "verification_note": result.verification_note,
            "session_id": session_id,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("swarm_task_failed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Swarm execution failed: {exc}",
        ) from exc


@router.post("/swarm/stream")
async def stream_swarm_task(
    body: SwarmTaskRequest,
    http_request: Request,
    orchestrator: RequestOrchestrator = Depends(get_orchestrator),
    auth: dict = Depends(verify_api_key),
    _rate: None = Depends(rate_limit_middleware),
) -> EventSourceResponse:
    """Stream live swarm planning, parallel subtask progress, synthesis, and answer."""
    try:
        client_id, request_id, session_id, user_id, lc_history = await _prepare_agent_run(
            body, http_request, orchestrator, auth
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("swarm_stream_prepare_failed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to start swarm stream: {exc}",
        ) from exc

    disconnect_event = asyncio.Event()

    async def check_disconnect() -> None:
        while not disconnect_event.is_set():
            if await http_request.is_disconnected():
                disconnect_event.set()
                return
            await asyncio.sleep(0.5)

    watcher = asyncio.create_task(check_disconnect())

    async def event_generator():
        try:
            async with aclosing(
                orchestrator.swarm_orchestrator.stream(
                    goal=body.goal,
                    history=lc_history,
                    images=body.images,
                    max_steps=body.max_steps,
                    max_subtasks=body.max_subtasks,
                    user_role=auth.get("role", "user"),
                    verify=body.verify,
                )
            ) as stream_iter:
                async for event in stream_iter:
                    if disconnect_event.is_set():
                        break
                    ev_type = event.get("event")
                    if ev_type == "subtask_start":
                        await RateLimitManager.record_agent_step(client_id)
                    elif ev_type == "answer":
                        await orchestrator.memory.add_message(
                            session_id,
                            Message(role=Role.ASSISTANT, content=event.get("data", "")),
                            request_id=request_id,
                            user_id=user_id,
                        )
                    yield {"data": json.dumps(event)}
        except Exception as exc:
            logger.error("swarm_stream_failed", error=str(exc))
            yield {"data": json.dumps({"event": "error", "data": str(exc)})}
        finally:
            disconnect_event.set()
            watcher.cancel()
            try:
                await watcher
            except asyncio.CancelledError:
                pass

    return EventSourceResponse(event_generator())


@router.get("/approvals/pending")
async def get_pending_approval(
    _auth: dict = Depends(require_admin),
    _rate: None = Depends(rate_limit_middleware),
) -> dict[str, Any]:
    """Return the current pending OS bridge action (with secret token stripped)."""
    os_bridge_url = get_settings().os_bridge_url
    headers = get_os_bridge_headers()
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{os_bridge_url}/approval/pending", headers=headers)
            if resp.status_code != 200:
                return {"pending": None, "bridge_available": False}
            pending = resp.json().get("pending")
            if isinstance(pending, dict):
                pending = {k: v for k, v in pending.items() if k != "confirm_token"}
            return {"pending": pending, "bridge_available": True}
    except httpx.HTTPError:
        return {"pending": None, "bridge_available": False}


async def _forward_approval_decision(action_id: str, endpoint: str) -> dict[str, Any]:
    """Verify the pending action matches ``action_id`` and forward confirm/deny to the bridge."""
    os_bridge_url = get_settings().os_bridge_url
    headers = get_os_bridge_headers()
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            pending_resp = await client.get(
                f"{os_bridge_url}/approval/pending", headers=headers
            )
            if pending_resp.status_code != 200:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="OS bridge rejected approval lookup.",
                )
            pending = pending_resp.json().get("pending")
            if not pending or pending.get("id") != action_id:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"No pending approval matching action_id '{action_id}'.",
                )

            confirm_token = pending.get("confirm_token", "")
            decision_resp = await client.post(
                f"{os_bridge_url}{endpoint}",
                json={"confirm_token": confirm_token},
                headers=headers,
            )
            if decision_resp.status_code != 200:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"OS bridge returned {decision_resp.status_code}.",
                )
            return decision_resp.json()
    except HTTPException:
        raise
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"OS bridge unavailable: {exc}",
        ) from exc


@router.post("/approvals/confirm")
async def confirm_pending_approval(
    body: ApprovalDecisionRequest,
    _auth: dict = Depends(require_admin),
    _rate: None = Depends(rate_limit_middleware),
) -> dict[str, Any]:
    """Approve a pending OS bridge action by action_id."""
    return await _forward_approval_decision(body.action_id, "/approval/confirm")


@router.post("/approvals/deny")
async def deny_pending_approval(
    body: ApprovalDecisionRequest,
    _auth: dict = Depends(require_admin),
    _rate: None = Depends(rate_limit_middleware),
) -> dict[str, Any]:
    """Deny a pending OS bridge action by action_id."""
    return await _forward_approval_decision(body.action_id, "/approval/deny")
