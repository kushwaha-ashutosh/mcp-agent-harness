import pytest
from gateway.orchestrator import GatewayOrchestrator


@pytest.mark.integration
def test_orchestrator_allow_pause_resume_and_deny():
    orch = GatewayOrchestrator(
        handlers={
            "run_python": lambda args: f"executed:{args.get('code', '')}",
            "search_notes": lambda args: f"notes_for:{args.get('topic', '')}",
        }
    )

    allowed = orch.run_tool_step(
        run_id="run-orch-001",
        tool_name="search_notes",
        arguments={"topic": "docker"},
    )
    assert allowed["status"] == "COMPLETED"
    assert allowed["output"] == "notes_for:docker"

    paused = orch.run_tool_step(
        run_id="run-orch-002",
        tool_name="run_python",
        arguments={"code": "open('report.txt', 'w').write('hi')"},
    )
    assert paused["status"] == "PENDING_APPROVAL"

    orch.checkpointer.resolve_approval(run_id="run-orch-002", approved=True)
    resumed = orch.resume_run(run_id="run-orch-002")
    assert resumed["status"] == "COMPLETED"
    assert "open('report.txt'" in resumed["output"]

    denied = orch.run_tool_step(
        run_id="run-orch-003",
        tool_name="run_python",
        arguments={"code": "import subprocess; subprocess.run(['ls'])"},
    )
    assert denied["status"] == "DENIED"
    assert denied["output"] is None