import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from gateway.checkpointer import RunCheckpointer, utc_now_iso
from gateway.policy_engine import PolicyDecision, PolicyEngine
from gateway.router import SemanticToolRouter
from mcp_servers.notes_server import search_notes as _notes_tool
from sandboxes.docker_gvisor_driver import HardenedSandbox

ToolHandler = Callable[[dict[str, Any]], Any]


def _call_notes_tool(topic: str) -> Any:
    fn = getattr(_notes_tool, "fn", _notes_tool)
    return fn(topic=topic)


def _run_coro_sync(coro: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _default_handlers() -> dict[str, ToolHandler]:
    sandbox = HardenedSandbox()

    def _run_python_handler(args: dict[str, Any]) -> Any:
        code = args.get("code", "")
        return _run_coro_sync(sandbox.run_python(code))

    def _search_notes_handler(args: dict[str, Any]) -> Any:
        topic = args.get("topic", "")
        return _call_notes_tool(topic)

    return {
        "run_python": _run_python_handler,
        "search_notes": _search_notes_handler,
    }


class GatewayOrchestrator:
    def __init__(
        self,
        router: SemanticToolRouter | None = None,
        policy: PolicyEngine | None = None,
        checkpointer: RunCheckpointer | None = None,
        handlers: dict[str, ToolHandler] | None = None,
    ):
        self.router = router or SemanticToolRouter()
        self.policy = policy or PolicyEngine()
        self.checkpointer = checkpointer or RunCheckpointer()
        self.handlers: dict[str, ToolHandler] = (
            dict(handlers) if handlers is not None else _default_handlers()
        )

    def register_handler(self, tool_name: str, handler: ToolHandler) -> None:
        self.handlers[tool_name] = handler

    def route_for_query(self, query: str, top_k: int = 2) -> list[dict]:
        return self.router.route_tools(query=query, top_k=top_k)

    def run_task(
        self,
        run_id: str,
        query: str,
        arguments: dict[str, Any] | None = None,
        tool_name: str | None = None,
        top_k: int = 2,
        context: dict[str, Any] | None = None,
        actor_id: str | None = None,
        role: str | None = None,
    ) -> dict[str, Any]:
        routed = self.route_for_query(query=query, top_k=top_k)
        selected_tool = tool_name or (routed[0]["tool_name"] if routed else None)
        if not selected_tool:
            raise ValueError("No tool specified and no routed tools found in registry.")

        if arguments is not None:
            resolved_args = dict(arguments)
        elif selected_tool == "run_python":
            resolved_args = {"code": query}
        else:
            resolved_args = {"topic": query}

        ctx = dict(context or {})
        effective_actor = actor_id or ctx.get("actor_id") or "anonymous"
        effective_role = role or ctx.get("role") or "engineer"
        ctx["actor_id"] = effective_actor
        ctx["role"] = effective_role
        ctx.setdefault("created_at", utc_now_iso())

        steps = list(ctx.get("steps") or [])
        step_index = len(steps) + 1
        steps.append(
            {
                "step": step_index,
                "timestamp": utc_now_iso(),
                "actor_id": effective_actor,
                "role": effective_role,
                "query": query,
                "selected_tool": selected_tool,
                "routed_tools": [t["tool_name"] for t in routed],
            }
        )
        ctx["steps"] = steps
        ctx["last_query"] = query
        ctx["routed_tools"] = routed

        result = self.run_tool_step(
            run_id=run_id,
            tool_name=selected_tool,
            arguments=resolved_args,
            context=ctx,
            actor_id=effective_actor,
            role=effective_role,
        )
        result["selected_tool"] = selected_tool
        result["routed_tools"] = routed
        result["actor_id"] = effective_actor
        result["role"] = effective_role
        return result

    def run_tool_step(
        self,
        run_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        context: dict[str, Any] | None = None,
        actor_id: str | None = None,
        role: str | None = None,
    ) -> dict[str, Any]:
        ctx = dict(context or {})
        effective_actor = actor_id or ctx.get("actor_id") or "anonymous"
        effective_role = role or ctx.get("role") or "engineer"
        ctx["actor_id"] = effective_actor
        ctx["role"] = effective_role
        ctx.setdefault("created_at", utc_now_iso())

        evaluation = self.policy.evaluate(
            tool_name=tool_name,
            arguments=arguments,
            actor_id=effective_actor,
            role=effective_role,
        )

        if evaluation.decision == PolicyDecision.DENY:
            ctx["policy_reason"] = evaluation.reason
            ctx["denied_at"] = utc_now_iso()
            self.checkpointer.save_checkpoint(
                run_id=run_id,
                status="DENIED",
                pending_tool={"tool_name": tool_name, "arguments": arguments},
                context=ctx,
                decision="DENIED",
            )
            return {
                "run_id": run_id,
                "status": "DENIED",
                "reason": evaluation.reason,
                "output": None,
            }

        if evaluation.decision == PolicyDecision.REQUIRE_APPROVAL:
            ctx["policy_reason"] = evaluation.reason
            ctx["approval_requested_at"] = utc_now_iso()
            self.checkpointer.save_checkpoint(
                run_id=run_id,
                status="PENDING_APPROVAL",
                pending_tool={"tool_name": tool_name, "arguments": arguments},
                context=ctx,
            )
            return {
                "run_id": run_id,
                "status": "PENDING_APPROVAL",
                "reason": evaluation.reason,
                "output": None,
            }

        output = self._invoke_handler(tool_name=tool_name, arguments=arguments)
        ctx["last_output"] = output
        ctx["executed_at"] = utc_now_iso()
        self.checkpointer.save_checkpoint(
            run_id=run_id,
            status="COMPLETED",
            pending_tool=None,
            context=ctx,
            decision="ALLOW",
        )
        return {
            "run_id": run_id,
            "status": "COMPLETED",
            "reason": evaluation.reason,
            "output": output,
        }

    def resume_run(self, run_id: str, resumed_by: str | None = None) -> dict[str, Any]:
        ckpt = self.checkpointer.get_checkpoint(run_id)
        if not ckpt:
            raise ValueError(f"Checkpoint not found for run_id='{run_id}'")

        if ckpt["status"] != "APPROVED":
            return {
                "run_id": run_id,
                "status": ckpt["status"],
                "reason": f"Run cannot resume while status is '{ckpt['status']}'.",
                "output": (ckpt.get("context") or {}).get("last_output"),
            }

        pending = ckpt.get("pending_tool") or {}
        tool_name = pending.get("tool_name")
        arguments = pending.get("arguments", {})
        if not tool_name:
            raise ValueError(f"No pending_tool recorded for approved run_id='{run_id}'")

        output = self._invoke_handler(tool_name=tool_name, arguments=arguments)
        ctx = dict(ckpt.get("context") or {})
        ctx["last_output"] = output
        ctx["resumed_at"] = utc_now_iso()
        if resumed_by:
            ctx["resumed_by"] = resumed_by

        self.checkpointer.save_checkpoint(
            run_id=run_id,
            status="COMPLETED",
            pending_tool=None,
            context=ctx,
            decision=ckpt.get("decision") or "APPROVED",
        )
        return {
            "run_id": run_id,
            "status": "COMPLETED",
            "reason": "Resumed after human approval.",
            "output": output,
        }

    def _invoke_handler(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        handler = self.handlers.get(tool_name)
        if not handler:
            raise KeyError(f"No execution handler registered for tool '{tool_name}'")
        return handler(arguments)