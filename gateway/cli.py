import argparse
import json
import sys
from typing import Any

from gateway.orchestrator import GatewayOrchestrator


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, default=str))


def cmd_run(args: argparse.Namespace, orch: GatewayOrchestrator) -> int:
    parsed_args = json.loads(args.args) if args.args else None
    result = orch.run_task(
        run_id=args.run_id,
        query=args.query,
        arguments=parsed_args,
        tool_name=args.tool,
        top_k=args.top_k,
        actor_id=args.actor_id,
        role=args.role,
        idempotency_key=args.idempotency_key,
    )
    _print_json(result)
    return 0


def cmd_status(args: argparse.Namespace, orch: GatewayOrchestrator) -> int:
    ckpt = orch.checkpointer.get_checkpoint(args.run_id)
    if not ckpt:
        print(f"No checkpoint found for run_id='{args.run_id}'", file=sys.stderr)
        return 1
    _print_json(ckpt)
    return 0


def cmd_decide(args: argparse.Namespace, orch: GatewayOrchestrator) -> int:
    approved = args.decision.lower() == "approve"
    resolved = orch.checkpointer.resolve_approval(
        run_id=args.run_id,
        approved=approved,
        decided_by=args.decided_by,
        reason=args.reason,
    )
    if not resolved:
        print(f"No checkpoint found for run_id='{args.run_id}'", file=sys.stderr)
        return 1

    if approved:
        resumed = orch.resume_run(args.run_id, resumed_by=args.decided_by)
        _print_json({"checkpoint": resolved, "resume": resumed})
    else:
        _print_json({"checkpoint": resolved})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="MCP Agent Harness Gateway CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_p = subparsers.add_parser("run", help="Run a task through the gateway orchestrator")
    run_p.add_argument("--run-id", required=True, help="Unique run identifier")
    run_p.add_argument("--query", required=True, help="Task prompt or code/topic query")
    run_p.add_argument("--tool", default=None, help="Explicit tool name override (e.g., run_python, search_notes)")
    run_p.add_argument("--args", default=None, help="JSON string of explicit tool arguments")
    run_p.add_argument("--top-k", type=int, default=2, help="Number of semantically routed tools to consider")
    run_p.add_argument("--actor-id", default="cli-user", help="Caller identifier (user/service ID)")
    run_p.add_argument("--role", default="engineer", help="Caller role (e.g., viewer, support, engineer, admin)")
    run_p.add_argument("--idempotency-key", default=None, help="Optional idempotency key to deduplicate retries")

    status_p = subparsers.add_parser("status", help="Inspect checkpoint state for a run")
    status_p.add_argument("--run-id", required=True, help="Run identifier to inspect")

    decide_p = subparsers.add_parser("decide", help="Approve or reject a pending run and resume if approved")
    decide_p.add_argument("--run-id", required=True, help="Run identifier to approve or reject")
    decide_p.add_argument(
        "--decision",
        required=True,
        choices=["approve", "reject"],
        help="Approval action for a PENDING_APPROVAL run",
    )
    decide_p.add_argument("--decided-by", default="cli-operator", help="Operator approving or rejecting the run")
    decide_p.add_argument("--reason", default=None, help="Optional reason for approval or rejection")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    orch = GatewayOrchestrator()

    if args.command == "run":
        return cmd_run(args, orch)
    if args.command == "status":
        return cmd_status(args, orch)
    if args.command == "decide":
        return cmd_decide(args, orch)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())