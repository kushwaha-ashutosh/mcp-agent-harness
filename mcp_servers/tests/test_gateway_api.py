from uuid import uuid4
from fastapi.testclient import TestClient
import pytest

from gateway.api import app

client = TestClient(app)


def test_health_endpoint():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_get_unknown_run_returns_404():
    resp = client.get(f"/runs/missing-{uuid4().hex[:8]}")
    assert resp.status_code == 404


@pytest.mark.integration
def test_api_hitl_reject_flow():
    run_id = f"api-test-reject-{uuid4().hex[:8]}"
    create_resp = client.post(
        "/runs",
        json={
            "run_id": run_id,
            "query": "read file",
            "tool_name": "run_python",
            "arguments": {"code": "print(open('x.txt').read())"},
            "actor_id": "test-user",
            "role": "engineer",
        },
    )
    assert create_resp.status_code == 200
    assert create_resp.json()["status"] == "PENDING_APPROVAL"

    decide_resp = client.post(
        f"/runs/{run_id}/decide",
        json={
            "decision": "reject",
            "decided_by": "test-reviewer",
            "reason": "Blocked file read",
        },
    )
    assert decide_resp.status_code == 200
    ckpt = decide_resp.json()["checkpoint"]
    assert ckpt["status"] == "REJECTED"
    assert ckpt["context"]["decided_by"] == "test-reviewer"
    assert ckpt["context"]["decision_reason"] == "Blocked file read"

    status_resp = client.get(f"/runs/{run_id}")
    assert status_resp.status_code == 200
    assert status_resp.json()["status"] == "REJECTED"


@pytest.mark.integration
def test_api_hitl_approve_and_idempotency_replay():
    run_id = f"api-test-approve-{uuid4().hex[:8]}"
    create_resp = client.post(
        "/runs",
        json={
            "run_id": run_id,
            "query": "write file",
            "tool_name": "run_python",
            "arguments": {"code": "open('note.txt', 'w'); print(12 + 30)"},
            "actor_id": "test-user",
            "role": "engineer",
        },
    )
    assert create_resp.status_code == 200
    assert create_resp.json()["status"] == "PENDING_APPROVAL"

    decide_resp = client.post(
        f"/runs/{run_id}/decide",
        json={
            "decision": "approve",
            "decided_by": "test-approver",
            "reason": "Safe write inside sandbox",
        },
    )
    assert decide_resp.status_code == 200
    assert decide_resp.json()["resume"]["status"] == "COMPLETED"

    idem_key = f"api-idem-{uuid4().hex[:8]}"
    first = client.post(
        "/runs",
        json={
            "run_id": f"idem-first-{uuid4().hex[:6]}",
            "query": "search notes about docker",
            "tool_name": "search_notes",
            "arguments": {"topic": "docker"},
            "actor_id": "test-user",
            "role": "engineer",
            "idempotency_key": idem_key,
        },
    )
    assert first.status_code == 200
    assert first.json()["idempotent_replay"] is False

    second = client.post(
        "/runs",
        json={
            "run_id": f"idem-second-{uuid4().hex[:6]}",
            "query": "search notes about docker",
            "tool_name": "search_notes",
            "arguments": {"topic": "docker"},
            "actor_id": "test-user",
            "role": "engineer",
            "idempotency_key": idem_key,
        },
    )
    assert second.status_code == 200
    assert second.json()["idempotent_replay"] is True
    assert second.json()["output"] == first.json()["output"]