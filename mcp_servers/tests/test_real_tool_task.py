import pytest

from gateway.cli import main as cli_main
from gateway.orchestrator import GatewayOrchestrator
from gateway.router import SemanticToolRouter


@pytest.mark.integration
def test_run_task_routes_and_executes_notes_tool():
    router = SemanticToolRouter()
    router.register_tool(
        server_name="code_runner",
        tool_name="run_python",
        description="Run Python code inside a locked-down sandbox for math, data crunching, or scripts.",
        input_schema={"type": "object", "properties": {"code": {"type": "string"}}},
    )
    router.register_tool(
        server_name="project_notes",
        tool_name="search_notes",
        description="Search internal project notes and architecture memos by keyword or topic.",
        input_schema={"type": "object", "properties": {"topic": {"type": "string"}}},
    )

    orch = GatewayOrchestrator(router=router)
    res = orch.run_task(
        run_id="run-task-notes-001",
        query="search notes about architecture and routing",
        arguments={"topic": "routing"},
    )

    assert res["status"] == "COMPLETED"
    assert res["selected_tool"] == "project_notes:search_notes"
    assert res["output"] is not None

    ckpt = orch.checkpointer.get_checkpoint("run-task-notes-001")
    assert ckpt is not None
    assert len(ckpt["context"]["steps"]) == 1
    assert ckpt["context"]["steps"][0]["selected_tool"] == "project_notes:search_notes"


@pytest.mark.integration
def test_run_task_live_sandbox_and_hitl_resume(capsys):
    orch = GatewayOrchestrator()

    allowed = orch.run_task(
        run_id="run-task-sandbox-001",
        query="compute 6 * 7",
        tool_name="run_python",
        arguments={"code": "print(6 * 7)"},
    )
    assert allowed["status"] == "COMPLETED"
    assert "42" in str(allowed["output"])

    paused = orch.run_task(
        run_id="run-task-hitl-002",
        query="write a summary file",
        tool_name="run_python",
        arguments={"code": "open('notes.txt', 'w').write('ok')"},
    )
    assert paused["status"] == "PENDING_APPROVAL"

    rc = cli_main(["decide", "--run-id", "run-task-hitl-002", "--decision", "approve"])
    captured = capsys.readouterr()
    assert rc == 0
    assert '"status": "COMPLETED"' in captured.out
