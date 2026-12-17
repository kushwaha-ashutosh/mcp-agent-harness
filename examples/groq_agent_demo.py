import argparse
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

ROOT_DIR = str(Path(__file__).resolve().parent.parent)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from openai import OpenAI

from gateway.orchestrator import GatewayOrchestrator
from gateway.router import SemanticToolRouter

DEMO_SERVERS = ["code_runner", "project_notes"]


def build_groq_client() -> OpenAI:
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not set. Run: $env:GROQ_API_KEY='gsk_...'")
    return OpenAI(
        base_url="https://api.groq.com/openai/v1",
        api_key=api_key,
    )


def setup_gateway() -> GatewayOrchestrator:
    router = SemanticToolRouter()
    router.register_tool(
        server_name="code_runner",
        tool_name="run_python",
        description="Run Python code inside a locked-down sandbox for math, data crunching, or scripts.",
        input_schema={
            "type": "object",
            "properties": {"code": {"type": "string", "description": "Python code to execute"}},
            "required": ["code"],
        },
    )
    router.register_tool(
        server_name="project_notes",
        tool_name="search_notes",
        description="Search internal project notes and architecture memos by keyword or topic.",
        input_schema={
            "type": "object",
            "properties": {"topic": {"type": "string", "description": "Topic keyword to search"}},
            "required": ["topic"],
        },
    )
    return GatewayOrchestrator(router=router)


def to_openai_tools(routed_tools: list[dict]) -> list[dict]:
    tools = []
    for t in routed_tools:
        safe_fn_name = t["qualified_name"].replace(":", "__")
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": safe_fn_name,
                    "description": f"[{t['qualified_name']}] {t['description']}",
                    "parameters": t["input_schema"],
                },
            }
        )
    return tools


def run_agent_turn(
    prompt: str,
    actor_id: str = "ashutosh",
    role: str = "engineer",
    model: str = "openai/gpt-oss-120b",
    idempotency_key: str | None = None,
    decide_pending: str | None = None,
    reviewer_id: str = "reviewer-1",
) -> dict:
    client = build_groq_client()
    orch = setup_gateway()

    routed = orch.route_for_query(prompt, top_k=3, server_names=DEMO_SERVERS)
    openai_tools = to_openai_tools(routed)

    messages = [
        {
            "role": "system",
            "content": (
                "You are an enterprise assistant connected to a policy-gated MCP gateway. "
                "Use the provided tools when needed. If a tool call is DENIED or PENDING_APPROVAL, "
                "do not retry the exact same blocked call; explain the gateway status clearly."
            ),
        },
        {"role": "user", "content": prompt},
    ]

    for _step in range(3):
        resp = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=openai_tools,
            tool_choice="auto",
            temperature=0.1,
        )
        msg = resp.choices[0].message

        if not msg.tool_calls:
            return {"status": "ANSWERED", "reply": msg.content}

        messages.append(
            {
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in msg.tool_calls
                ],
            }
        )

        for tc in msg.tool_calls:
            qualified_tool = tc.function.name.replace("__", ":", 1)
            args = json.loads(tc.function.arguments or "{}")
            run_id = f"groq-{uuid4().hex[:8]}"
            eff_key = idempotency_key or f"{run_id}:{tc.id}"

            print(
                f"\n[LLM -> Gateway] tool={qualified_tool} args={args} "
                f"role={role} idempotency_key={eff_key}"
            )
            gw_res = orch.run_task(
                run_id=run_id,
                query=prompt,
                tool_name=qualified_tool,
                arguments=args,
                actor_id=actor_id,
                role=role,
                idempotency_key=eff_key,
            )
            print(
                f"[Gateway -> LLM] status={gw_res['status']} "
                f"replay={gw_res.get('idempotent_replay', False)} "
                f"reason={gw_res.get('reason')}"
            )

            if gw_res["status"] == "PENDING_APPROVAL":
                pending_run_id = gw_res["run_id"]
                if decide_pending in {"approve", "reject"}:
                    approved = decide_pending == "approve"
                    resolved = orch.checkpointer.resolve_approval(
                        run_id=pending_run_id,
                        approved=approved,
                        decided_by=reviewer_id,
                        reason=f"Demo {decide_pending} decision",
                    )
                    if approved:
                        resumed = orch.resume_run(pending_run_id, resumed_by=reviewer_id)
                        return {
                            "status": resumed["status"],
                            "run_id": pending_run_id,
                            "checkpoint": resolved,
                            "resume": resumed,
                        }
                    return {
                        "status": "REJECTED",
                        "run_id": pending_run_id,
                        "checkpoint": resolved,
                    }

                return {
                    "status": "PENDING_APPROVAL",
                    "run_id": pending_run_id,
                    "tool": qualified_tool,
                    "reason": gw_res.get("reason"),
                    "note": "Saved in Postgres; approve/reject now via --decide or later via CLI/API.",
                }

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(gw_res),
                }
            )

    return {"status": "MAX_STEPS_REACHED"}


def demo_idempotency_replay(orch: GatewayOrchestrator) -> None:
    idem_key = f"idem-demo-{uuid4().hex[:8]}"
    first_run_id = f"groq-{uuid4().hex[:8]}"
    second_run_id = f"groq-{uuid4().hex[:8]}"

    r1 = orch.run_task(
        run_id=first_run_id,
        query="Search notes for idempotency",
        tool_name="project_notes:search_notes",
        arguments={"topic": "idempotency"},
        actor_id="ashutosh",
        role="engineer",
        idempotency_key=idem_key,
    )
    r2 = orch.run_task(
        run_id=second_run_id,
        query="Search notes for idempotency",
        tool_name="project_notes:search_notes",
        arguments={"topic": "idempotency"},
        actor_id="ashutosh",
        role="engineer",
        idempotency_key=idem_key,
    )
    print(
        "First call :",
        {"run_id": r1["run_id"], "status": r1["status"], "replay": r1.get("idempotent_replay", False)},
    )
    print(
        "Second call:",
        {"run_id": r2["run_id"], "status": r2["status"], "replay": r2.get("idempotent_replay", False)},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Groq MCP Gateway Demo")
    parser.add_argument(
        "--decide",
        choices=["approve", "reject"],
        default=None,
        help="Optional immediate decision for PENDING_APPROVAL runs; omit to leave pending for later.",
    )
    args = parser.parse_args()

    print("=== 1. Allowed Read-Only Tool Call (Scoped to code_runner & project_notes) ===")
    print(run_agent_turn("Search internal project notes about routing architecture.", role="engineer"))

    print("\n=== 2. Role Denial (viewer trying run_python) ===")
    print(run_agent_turn("Run python code to calculate 2**32.", role="viewer"))

    print("\n=== 3. HITL Approval Gate (leave pending by default, or pass --decide approve|reject) ===")
    print(
        run_agent_turn(
            "Call code_runner:run_python now with code=\"with open('output.txt', 'w') as f:\n    f.write('hello')\nprint('written')\" to test the approval workflow.",
            role="engineer",
            decide_pending=args.decide,
        )
    )

    print("\n=== 4. Idempotency Replay Check (same idempotency_key twice) ===")
    demo_idempotency_replay(setup_gateway())
