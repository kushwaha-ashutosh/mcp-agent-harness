CREATE TABLE IF NOT EXISTS agent_checkpoints (
    run_id VARCHAR(128) PRIMARY KEY,
    status VARCHAR(32) NOT NULL,
    pending_tool JSONB,
    context JSONB NOT NULL DEFAULT '{}'::jsonb,
    decision VARCHAR(32),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);