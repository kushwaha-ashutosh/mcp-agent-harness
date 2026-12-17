
# Sandboxed MCP Agent Harness & Policy Gateway

A local-first agent execution gateway built in Python that routes tool calls semantically via `pgvector`, enforces a 3-tier safety policy (`ALLOW`, `REQUIRE_APPROVAL`, `DENY`), persists human-in-the-loop (HITL) checkpoints in PostgreSQL, and runs untrusted Python code inside a hardened Docker sandbox.

## Architecture Overview

```text
Task Query ─▶ SemanticToolRouter (pgvector) ─▶ PolicyEngine (ALLOW / REQUIRE_APPROVAL / DENY)
                                                       │
                    ┌──────────────────────────────────┼──────────────────────────────────┐
                    ▼                                  ▼                                  ▼
                [ALLOW]                      [REQUIRE_APPROVAL]                         [DENY]
                    │                                  │                                  │
                    ▼                                  ▼                                  ▼
         Execute Tool Handler              Save PENDING_APPROVAL              Save DENIED Checkpoint
     (HardenedSandbox / Notes)             in PostgreSQL (JSONB)              & Block Execution
                    │                                  │                                  │
                    │                        Operator CLI: `decide`
                    │                        (approve / reject)
                    │                                  │
                    └───────────────┬──────────────────┘
                                    ▼
                        Save COMPLETED Checkpoint
                        & Step Audit Trail (JSONB)
```

## Core Components

- **Semantic Tool Router (`gateway/router.py`):** Embeds tool descriptions/schemas and ranks the top-K candidate tools in PostgreSQL (`pgvector`) for incoming task prompts.
- **Policy Engine (`gateway/policy_engine.py`):** Evaluates tool calls against safety rules prior to execution, returning `ALLOW`, `REQUIRE_APPROVAL`, or `DENY`.
- **PostgreSQL Checkpointer (`gateway/checkpointer.py`):** Persists run status, step audit trails, pending tool calls, approval decisions, and custom-serialized `SandboxResult` payloads in `JSONB` for pause/resume workflows.
- **Hardened Docker Sandbox (`sandboxes/docker_gvisor_driver.py`):** Executes generated or untrusted Python code inside an isolated container (`python:3.12-slim`) with strict execution timeouts (`5s`), read-only root filesystem protections, and network isolation.
- **Gateway Orchestrator & CLI (`gateway/orchestrator.py`, `gateway/cli.py`):** Coordinates semantic routing, policy gating, async-to-sync sandbox invocation, checkpoint persistence, and terminal operator controls (`run`, `status`, `decide`).

## Project Structure

```text
mcp-agent-harness/
├── gateway/
│   ├── checkpointer.py
│   ├── cli.py
│   ├── orchestrator.py
│   ├── policy_engine.py
│   └── router.py
├── mcp_servers/
│   ├── notes_server.py
│   └── tests/
├── sandboxes/
│   └── docker_gvisor_driver.py
├── sql/
├── docker-compose.yml
└── pyproject.toml
```

## Quickstart

### 1. Start PostgreSQL (`pgvector`)

```powershell
docker compose up -d
```

Ensure the `pgvector` service is listening on `localhost:5433` and schemas in `sql/` are applied.

### 2. Set Up Virtual Environment & Install Dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
```

### 3. Run the Test Suite

```powershell
python -m pytest -v
```

All **10/10** unit and integration tests validate:

- **Adversarial Sandbox Escapes:** Blocks outbound network access, prevents root filesystem writes, and terminates infinite loops on timeout.
- **Semantic Routing:** Ranks relevant tools (`run_python` vs. `search_notes`) via `pgvector` cosine similarity.
- **Policy & Checkpointing:** Enforces `ALLOW`, `REQUIRE_APPROVAL`, and `DENY` decisions and persists state across pause/resume cycles.
- **Live Orchestration & CLI:** Executes end-to-end tasks, serializes `SandboxResult` objects cleanly, and resumes paused runs after CLI approval.

## End-to-End LLM Agent Demo (Groq)

`examples/groq_agent_demo.py` connects a live OpenAI-compatible LLM (`openai/gpt-oss-120b` via Groq) directly to `GatewayOrchestrator` to verify every safety layer end to end:

1. **Scoped Semantic Routing:** Restricts tool discovery with `server_names=["code_runner", "project_notes"]` so unrelated or stale test tools in PostgreSQL are never exposed to the model.
2. **RBAC Role Denial:** Attempts `code_runner:run_python` as `role="viewer"` and verifies the gateway returns `DENIED` before execution.
3. **Human-in-the-Loop (HITL) Gate + Sandbox Isolation:** Triggers a file-write Python snippet (`open('output.txt', 'w')`) as `role="engineer"` that pauses at `PENDING_APPROVAL`. Supports both:
   - **Decide later (default):** Leaves the checkpoint durably saved in PostgreSQL for inspection via CLI or `POST /runs/{run_id}/decide`.
   - **Decide now (`--decide approve|reject`):** Resolves the checkpoint via `checkpointer.resolve_approval(...)`, appends the UTC `audit_trail` entry, and resumes approved runs inside the read-only Docker sandbox (`OSError: [Errno 30] Read-only file system`).
4. **Idempotency Replay:** Submits the same `idempotency_key` twice and verifies the second call returns `idempotent_replay: True` under the original `run_id`.

### Running the Demo

```powershell
# Install OpenAI-compatible client (if not already installed)
.\.venv\Scripts\python.exe -m pip install openai

# Set your Groq API key in the current session only (never commit keys)
$env:GROQ_API_KEY = "gsk_your_key_here"
$env:PYTHONPATH = "."

# Option A: Leave PENDING_APPROVAL checkpoints in Postgres to decide later
.\.venv\Scripts\python.exe examples\groq_agent_demo.py

# Option B: Immediately approve and resume PENDING_APPROVAL runs
.\.venv\Scripts\python.exe examples\groq_agent_demo.py --decide approve

# Option C: Immediately reject PENDING_APPROVAL runs
.\.venv\Scripts\python.exe examples\groq_agent_demo.py --decide reject

### 4. CLI Usage

#### Run a Task

```powershell
python -m gateway.cli run --run-id demo-001 --query "print(2 ** 8)" --tool run_python --args '{"code":"print(2 ** 8)"}'
```

#### Inspect Checkpoint Status

```powershell
python -m gateway.cli status --run-id demo-001
```

#### Approve or Reject a Pending Run

```powershell
python -m gateway.cli decide --run-id demo-001 --decision approve
```

## Release Milestones

- `v0.1` – Hardened Docker sandbox runner and adversarial escape test suite
- `v0.2-semantic-gateway` – `pgvector` semantic tool registration and top-K routing
- `v0.3-policy-checkpoint` – 3-tier policy engine (`ALLOW`, `REQUIRE_APPROVAL`, `DENY`) and PostgreSQL checkpoint persistence
- `v0.4` – Unified `GatewayOrchestrator` pause/resume workflow
- `v0.5-real-tools-task-runner` – Real tool bindings (`run_python`, `search_notes`) and checkpoint step history
- `v0.6-gateway-cli` – Operator CLI (`run`, `status`, `decide`), custom `SandboxResult` JSON serialization, and live HITL integration test
