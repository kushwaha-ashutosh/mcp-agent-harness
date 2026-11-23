import pytest
from gateway.checkpointer import RunCheckpointer
from gateway.policy_engine import PolicyDecision, PolicyEngine


def test_policy_engine_decisions():
    policy = PolicyEngine()

    assert policy.evaluate("run_python", {"code": "print(2 + 2)"}).decision == PolicyDecision.ALLOW
    assert policy.evaluate("run_python", {"code": "open('x.txt', 'w')"}).decision == PolicyDecision.REQUIRE_APPROVAL
    assert policy.evaluate("run_python", {"code": "import subprocess"}).decision == PolicyDecision.DENY


@pytest.mark.integration
def test_checkpoint_pause_and_approval_persists():
    ckpt = RunCheckpointer()
    run_id = "run-test-hitl-001"
    pending = {"tool_name": "run_python", "arguments": {"code": "open('out.txt', 'w')"}}

    ckpt.save_checkpoint(run_id=run_id, status="PENDING_APPROVAL", pending_tool=pending, context={"step": 1})
    paused = ckpt.get_checkpoint(run_id)
    assert paused is not None
    assert paused["status"] == "PENDING_APPROVAL"
    assert paused["pending_tool"]["tool_name"] == "run_python"

    resolved = ckpt.resolve_approval(run_id=run_id, approved=True)
    assert resolved is not None
    assert resolved["status"] == "APPROVED"
    assert resolved["decision"] == "APPROVED"