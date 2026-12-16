from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from gateway.orchestrator import GatewayOrchestrator

app = FastAPI(
    title="Sandboxed MCP Agent Harness Gateway API",
    version="0.9.0",
)

_orchestrator: GatewayOrchestrator | None = None


def get_orchestrator() -> GatewayOrchestrator:
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = GatewayOrchestrator()
    return _orchestrator


class RunTaskRequest(BaseModel):
    run_id: str = Field(..., min_length=1)
    query: str = Field(..., min_length=1)
    arguments: dict[str, Any] | None = None
    tool_name: str | None = None
    top_k: int = Field(default=2, ge=1, le=20)
    context: dict[str, Any] | None = None
    actor_id: str = Field(default="api-user", min_length=1)
    role: str = Field(default="engineer", min_length=1)
    idempotency_key: str | None = None

class DecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(approve|reject)$")
    decided_by: str = Field(default="api-operator", min_length=1)
    reason: str | None = None


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/runs")
def create_run(payload: RunTaskRequest) -> dict[str, Any]:
    orch = get_orchestrator()
    try:
        return orch.run_task(
            run_id=payload.run_id,
            query=payload.query,
            arguments=payload.arguments,
            tool_name=payload.tool_name,
            top_k=payload.top_k,
            context=payload.context,
            actor_id=payload.actor_id,
            role=payload.role,
            idempotency_key=payload.idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/runs/{run_id}")
def get_run_status(run_id: str) -> dict[str, Any]:
    orch = get_orchestrator()
    ckpt = orch.checkpointer.get_checkpoint(run_id)
    if not ckpt:
        raise HTTPException(status_code=404, detail=f"Checkpoint not found for run_id='{run_id}'.")
    return ckpt


@app.post("/runs/{run_id}/decide")
def decide_run(run_id: str, payload: DecisionRequest) -> dict[str, Any]:
    orch = get_orchestrator()
    approved = payload.decision.lower() == "approve"
    resolved = orch.checkpointer.resolve_approval(
        run_id=run_id,
        approved=approved,
        decided_by=payload.decided_by,
        reason=payload.reason,
    )
    if not resolved:
        raise HTTPException(status_code=404, detail=f"Checkpoint not found for run_id='{run_id}'.")

    if approved:
        try:
            resumed = orch.resume_run(run_id, resumed_by=payload.decided_by)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"checkpoint": resolved, "resume": resumed}

    return {"checkpoint": resolved}