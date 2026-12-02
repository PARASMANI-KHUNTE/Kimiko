"""Agent endpoint — POST /v1/agent/run."""

from __future__ import annotations

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, status

from kimiko.api.deps import get_orchestrator
from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.middleware.rate_limit import (
    RateLimitManager,
    rate_limit_middleware,
)
from kimiko.core.orchestrator import RequestOrchestrator
from kimiko.db.bootstrap import resolve_user_id
from kimiko.models.schemas import AgentTaskRequest, AgentTaskResponse, Message, Role

router = APIRouter(prefix="/agent", tags=["agent"])

logger = structlog.get_logger(__name__)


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
    client_id = auth.get("key_id") or auth.get("user_id") or (
        http_request.client.host if http_request.client else "unknown"
    )
    await RateLimitManager.check_agent_steps(client_id)
    request_id = structlog.contextvars.get_contextvars().get("request_id")
    session_id = body.session_id or request_id or "default"

    logger.info("agent_task_received", goal=body.goal, session_id=session_id)

    try:
        user_id = resolve_user_id(body.user_id)
        await orchestrator.memory.add_message(
            session_id,
            Message(role=Role.USER, content=body.goal),
            request_id=request_id,
            user_id=user_id,
        )

        if body.images:
            await orchestrator.scheduler.schedule_vision(
                orchestrator.vision_engine.get_vision_model()
            )
        else:
            from kimiko.config import get_settings

            await orchestrator.scheduler.schedule_chat(get_settings().default_model)

        history = await orchestrator.memory.get_conversation(session_id)
        from langchain_core.messages import AIMessage, HumanMessage
        lc_history = []
        for m in history[:-1]:
            if m.role == Role.USER:
                lc_history.append(HumanMessage(content=m.content))
            else:
                lc_history.append(AIMessage(content=m.content))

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
        for _ in trace:
            await RateLimitManager.record_agent_step(client_id)

        return AgentTaskResponse(
            id=request_id or "unknown",
            goal=body.goal,
            answer=answer,
            steps=trace,
            session_id=session_id
        )
    except Exception as e:
        logger.error("agent_task_failed", error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Agent execution failed: {str(e)}"
        )


@router.get("/activity")
async def get_tool_activity(
    limit: int = 25,
    orchestrator: RequestOrchestrator = Depends(get_orchestrator),
    _auth: dict = Depends(verify_api_key),
) -> dict[str, Any]:
    """Return recent tool execution audit entries (newest first)."""
    executor = getattr(getattr(orchestrator, "agent_engine", None), "executor", None)
    audit_log = list(getattr(executor, "audit_log", []))
    audit_log.reverse()
    return {"activity": audit_log[: max(1, min(limit, 100))]}
