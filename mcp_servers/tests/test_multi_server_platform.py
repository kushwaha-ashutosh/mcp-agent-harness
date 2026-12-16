from uuid import uuid4
import psycopg
import pytest

from gateway.orchestrator import GatewayOrchestrator
from gateway.router import SemanticToolRouter, format_qualified_tool_name


def test_format_qualified_tool_name_is_deterministic():
    assert format_qualified_tool_name("code_runner", "run_python") == "code_runner:run_python"
    assert format_qualified_tool_name("code_runner", "code_runner:run_python") == "code_runner:run_python"


def test_schema_validation_rejects_non_dict_schema():
    with pytest.raises(ValueError, match="input_schema must be a dictionary"):
        SemanticToolRouter.validate_input_schema(["code"])  # type: ignore[arg-type]


@pytest.mark.integration
def test_strict_schema_rejects_schema_drift_and_allows_matching_schema():
    router = SemanticToolRouter()
    suffix = uuid4().hex[:8]
    server_name = f"notes_srv_{suffix}"
    tool_name = "search_docs"
    schema_v1 = {
        "type": "object",
        "properties": {"topic": {"type": "string"}},
        "required": ["topic"],
    }

    try:
        router.register_tool(
            server_name=server_name,
            tool_name=tool_name,
            description="Search internal technical documentation by topic.",
            input_schema=schema_v1,
            strict_schema=True,
        )

        # Identical schema with strict_schema=True should succeed
        router.register_tool(
            server_name=server_name,
            tool_name=tool_name,
            description="Search internal technical documentation and runbooks by topic.",
            input_schema=schema_v1,
            strict_schema=True,
        )

        # Mutated schema with strict_schema=True must raise ValueError
        drifted_schema = {
            "type": "object",
            "properties": {"query": {"type": "string"}},
        }
        with pytest.raises(ValueError, match="Schema mismatch"):
            router.register_tool(
                server_name=server_name,
                tool_name=tool_name,
                description="Search internal technical documentation by topic.",
                input_schema=drifted_schema,
                strict_schema=True,
            )
    finally:
        with psycopg.connect(router.dsn) as conn:
            conn.execute("DELETE FROM mcp_tools WHERE server_name = %s", (server_name,))
            conn.commit()


@pytest.mark.integration
def test_server_names_filtering_and_namespaced_orchestrator_execution():
    router = SemanticToolRouter()
    suffix = uuid4().hex[:8]
    notes_server = f"notes_srv_{suffix}"
    calc_server = f"calc_srv_{suffix}"

    try:
        router.register_server_tools(
            notes_server,
            [
                {
                    "tool_name": "lookup_guide",
                    "description": "Look up deployment guides and release checklists.",
                    "input_schema": {"type": "object", "properties": {"topic": {"type": "string"}}},
                }
            ],
        )
        router.register_server_tools(
            calc_server,
            [
                {
                    "tool_name": "lookup_guide",
                    "description": "Look up deployment cost formulas and math helpers.",
                    "input_schema": {"type": "object", "properties": {"topic": {"type": "string"}}},
                }
            ],
        )

        filtered = router.route_tools(
            query="deployment guide checklist",
            top_k=5,
            server_names=[notes_server],
        )
        assert len(filtered) == 1
        assert filtered[0]["server_name"] == notes_server
        assert filtered[0]["qualified_name"] == f"{notes_server}:lookup_guide"

        orch = GatewayOrchestrator(router=router)
        orch.register_handler(
            tool_name="lookup_guide",
            server_name=notes_server,
            handler=lambda args: f"guide:{args.get('topic', '')}",
        )

        res = orch.run_task(
            run_id=f"multi-srv-{suffix}",
            query="deployment guide checklist",
            arguments={"topic": "release-v1"},
            top_k=5,
            server_names=[notes_server],
            actor_id="qa-runner",
            role="admin",
        )

        assert res["status"] == "COMPLETED"
        assert res["selected_tool"] == f"{notes_server}:lookup_guide"
        assert res["output"] == "guide:release-v1"
    finally:
        with psycopg.connect(router.dsn) as conn:
            conn.execute(
                "DELETE FROM mcp_tools WHERE server_name = ANY(%s)",
                ([notes_server, calc_server],),
            )
            conn.commit()
