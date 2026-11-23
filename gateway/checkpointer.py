from dataclasses import asdict, is_dataclass
import json
from typing import Any
import psycopg

DB_DSN = "postgresql://mcp_user:mcp_password@localhost:5433/mcp_harness"


def _json_default(obj: Any) -> Any:
    if is_dataclass(obj) and not isinstance(obj, type):
        return asdict(obj)
    if hasattr(obj, "__dict__"):
        return vars(obj)
    return str(obj)


class RunCheckpointer:
    def __init__(self, dsn: str = DB_DSN):
        self.dsn = dsn

    def save_checkpoint(
        self,
        run_id: str,
        status: str,
        pending_tool: dict | None = None,
        context: dict | None = None,
        decision: str | None = None,
    ) -> None:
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
                    json.dumps(context or {}, default=_json_default),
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

        return {
            "run_id": row[0],
            "status": row[1],
            "pending_tool": row[2],
            "context": row[3],
            "decision": row[4],
            "updated_at": row[5].isoformat(),
        }

    def resolve_approval(self, run_id: str, approved: bool) -> dict | None:
        decision = "APPROVED" if approved else "REJECTED"
        next_status = "APPROVED" if approved else "REJECTED"
        with psycopg.connect(self.dsn) as conn:
            conn.execute(
                """
                UPDATE agent_checkpoints
                SET decision = %s, status = %s, updated_at = NOW()
                WHERE run_id = %s
                """,
                (decision, next_status, run_id),
            )
            conn.commit()
        return self.get_checkpoint(run_id)