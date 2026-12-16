from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
import json
from typing import Any
import psycopg

DB_DSN = "postgresql://mcp_user:mcp_password@localhost:5433/mcp_harness"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_default(obj: Any) -> Any:
    if is_dataclass(obj) and not isinstance(obj, type):
        return asdict(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if hasattr(obj, "__dict__"):
        return vars(obj)
    return str(obj)


class RunCheckpointer:
    def __init__(self, dsn: str = DB_DSN):
        self.dsn = dsn

    def _row_to_checkpoint(self, row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "run_id": row[0],
            "status": row[1],
            "pending_tool": row[2],
            "context": row[3],
            "decision": row[4],
            "updated_at": row[5].isoformat(),
        }

    def save_checkpoint(
        self,
        run_id: str,
        status: str,
        pending_tool: dict | None = None,
        context: dict | None = None,
        decision: str | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        ctx = dict(context or {})
        now_iso = utc_now_iso()
        ctx.setdefault("created_at", now_iso)
        ctx["last_updated_at"] = now_iso
        if idempotency_key:
            ctx["idempotency_key"] = idempotency_key
        if status == "COMPLETED":
            ctx["completed_at"] = now_iso

        with psycopg.connect(self.dsn) as conn:
            conn.execute(
                """
                INSERT INTO agent_checkpoints (run_id, status, pending_tool, context, decision, updated_at)
                VALUES (%s, %s, %s::jsonb, %s::jsonb, %s, NOW())
                ON CONFLICT (run_id) DO UPDATE SET
                    status = EXCLUDED.status,
                    pending_tool = EXCLUDED.pending_tool,
                    context = EXCLUDED.context,
                    decision = COALESCE(EXCLUDED.decision, agent_checkpoints.decision),
                    updated_at = NOW()
                """,
                (
                    run_id,
                    status,
                    json.dumps(pending_tool, default=_json_default) if pending_tool is not None else None,
                    json.dumps(ctx, default=_json_default),
                    decision,
                ),
            )
            conn.commit()

    def get_checkpoint(self, run_id: str) -> dict | None:
        with psycopg.connect(self.dsn) as conn:
            row = conn.execute(
                """
                SELECT run_id, status, pending_tool, context, decision, updated_at
                FROM agent_checkpoints
                WHERE run_id = %s
                """,
                (run_id,),
            ).fetchone()

        if not row:
            return None

        return self._row_to_checkpoint(row)

    def get_checkpoint_by_idempotency_key(self, idempotency_key: str) -> dict | None:
        with psycopg.connect(self.dsn) as conn:
            row = conn.execute(
                """
                SELECT run_id, status, pending_tool, context, decision, updated_at
                FROM agent_checkpoints
                WHERE context->>'idempotency_key' = %s
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (idempotency_key,),
            ).fetchone()

        if not row:
            return None

        return self._row_to_checkpoint(row)

    def resolve_approval(
        self,
        run_id: str,
        approved: bool,
        decided_by: str | None = None,
        reason: str | None = None,
    ) -> dict | None:
        existing = self.get_checkpoint(run_id)
        if not existing:
            return None

        decision = "APPROVED" if approved else "REJECTED"
        next_status = "APPROVED" if approved else "REJECTED"
        now_iso = utc_now_iso()
        reviewer = decided_by or "cli-operator"

        ctx = dict(existing.get("context") or {})
        ctx["decided_at"] = now_iso
        ctx["decided_by"] = reviewer
        if reason:
            ctx["decision_reason"] = reason

        audit_events = list(ctx.get("audit_trail") or [])
        audit_events.append(
            {
                "event": decision,
                "actor": reviewer,
                "reason": reason,
                "timestamp": now_iso,
            }
        )
        ctx["audit_trail"] = audit_events

        with psycopg.connect(self.dsn) as conn:
            conn.execute(
                """
                UPDATE agent_checkpoints
                SET decision = %s, status = %s, context = %s::jsonb, updated_at = NOW()
                WHERE run_id = %s
                """,
                (decision, next_status, json.dumps(ctx, default=_json_default), run_id),
            )
            conn.commit()
        return self.get_checkpoint(run_id)