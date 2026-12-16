import asyncio
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from gateway.checkpointer import RunCheckpointer, utc_now_iso
from gateway.policy_engine import PolicyDecision, PolicyEngine
from gateway.router import SemanticToolRouter, format_qualified_tool_name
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
        "code_runner:run_python": _run_python_handler,
        "search_notes": _search_notes_handler,
        "project_notes:search_notes": _search_notes_handler,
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

    def register_handler(
        self,
        tool_name: str,
        handler: ToolHandler,
        server_name: str | None = None,
    ) -> None:
        key = format_qualified_tool_name(server_name, tool_name) if server_name else tool_name
        self.handlers[key] = handler

    def route_for_query(
        self,
        query: str,
        top_k: int = 2,
        server_names: Iterable[str] | None = None,
    ) -> list[dict]:
        return self.router.route_tools(query=query, top_k=top_k, server_names=server_names)

    def _replay_from_checkpoint(self, ckpt: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        ctx = dict(ckpt.get("context") or {})
        steps = ctx.get("steps") or []
        last_step = steps[-1] if steps else {}
        routed_tools = ctx.get("routed_tools") or []
        selected_tool = last_step.get("selected_tool") or (
            ckpt.get("pending_tool") or {}
        ).get("tool_name")

        return {
            "run_id": ckpt["run_id"],
            "status": ckpt["status"],
            "reason": ctx.get("policy_reason") or f"Idempotent replay for key '{idempotency_key}'.",
            "output": ctx.get("last_output"),
            "selected_tool": selected_tool,
            "routed_tools": routed_tools,
            "actor_id": ctx.get("actor_id", "anonymous"),
            "role": ctx.get("role", "engineer"),
            "idempotency_key": idempotency_key,
            "idempotent_replay": True,
        }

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
        idempotency_key: str | None = None,
        server_names: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        ctx = dict(context or {})
        effective_key = idempotency_key or ctx.get("idempotency_key")

        if effective_key:
            existing_by_key = self.checkpointer.get_checkpoint_by_idempotency_key(effective_key)
            if existing_by_key:
                return self._replay_from_checkpoint(existing_by_key, effective_key)

            existing_by_run = self.checkpointer.get_checkpoint(run_id)
            if existing_by_run and (existing_by_run.get("context") or {}).get("idempotency_key") == effective_key:
                return self._replay_from_checkpoint(existing_by_run, effective_key)

        routed = self.route_for_query(query=query, top_k=top_k, server_names=server_names)
        if tool_name:
            selected_tool = tool_name
        elif routed:
            selected_tool = routed[0].get("qualified_name") or format_qualified_tool_name(
                routed[0]["server_name"], routed[0]["tool_name"]
            )
        else:
            selected_tool = None

        if not selected_tool:
            raise ValueError("No tool specified and no routed tools found in registry.")

        bare_tool = selected_tool.split(":", 1)[1] if ":" in selected_tool else selected_tool
        if arguments is not None:
            resolved_args = dict(arguments)
        elif bare_tool == "run_python":
            resolved_args = {"code": query}
        else:
            resolved_args = {"topic": query}

        effective_actor = actor_id or ctx.get("actor_id") or "anonymous"
        effective_role = role or ctx.get("role") or "engineer"
        ctx["actor_id"] = effective_actor
        ctx["role"] = effective_role
        ctx.setdefault("created_at", utc_now_iso())
        if effective_key:
            ctx["idempotency_key"] = effective_key

        routed_names = [
            t.get("qualified_name") or format_qualified_tool_name(t["server_name"], t["tool_name"])
            for t in routed
        ]
        steps = list(ctx.get("steps") or [])
        step_index = len(steps) + 1
        steps.append(
            {
                "step": step_index,
                "timestamp": utc_now_iso(),
                "actor_id": effective_actor,
                "role": effective_role,
                "idempotency_key": effective_key,
                "query": query,
                "selected_tool": selected_tool,
                "routed_tools": routed_names,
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
            idempotency_key=effective_key,
        )
        result["selected_tool"] = selected_tool
        result["routed_tools"] = routed
        result["actor_id"] = effective_actor
        result["role"] = effective_role
        if effective_key:
            result["idempotency_key"] = effective_key
            result["idempotent_replay"] = False
        return result

    def run_tool_step(
        self,
        run_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        context: dict[str, Any] | None = None,
        actor_id: str | None = None,
        role: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        ctx = dict(context or {})
        effective_actor = actor_id or ctx.get("actor_id") or "anonymous"
        effective_role = role or ctx.get("role") or "engineer"
        effective_key = idempotency_key or ctx.get("idempotency_key")
        ctx["actor_id"] = effective_actor
        ctx["role"] = effective_role
        ctx.setdefault("created_at", utc_now_iso())
        if effective_key:
            ctx["idempotency_key"] = effective_key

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
                idempotency_key=effective_key,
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
                idempotency_key=effective_key,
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
            idempotency_key=effective_key,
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
            idempotency_key=ctx.get("idempotency_key"),
        )
        return {
            "run_id": run_id,
            "status": "COMPLETED",
            "reason": "Resumed after human approval.",
            "output": output,
        }

    def _invoke_handler(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        handler = self.handlers.get(tool_name)
        if handler is None and ":" in tool_name:
            bare_name = tool_name.split(":", 1)[1]
            handler = self.handlers.get(bare_name)
        if not handler:
            raise KeyError(f"No execution handler registered for tool '{tool_name}'")
        return handler(arguments)
