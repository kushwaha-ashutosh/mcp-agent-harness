CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS mcp_tools (
    tool_id SERIAL PRIMARY KEY,
    server_name VARCHAR(128) NOT NULL,
    tool_name VARCHAR(128) NOT NULL,
    description TEXT NOT NULL,
    input_schema JSONB NOT NULL,
    embedding vector(384),
    UNIQUE(server_name, tool_name)
);