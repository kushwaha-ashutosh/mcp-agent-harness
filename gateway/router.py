import json
import psycopg
from pgvector.psycopg import register_vector
from sentence_transformers import SentenceTransformer

DB_DSN = "postgresql://mcp_user:mcp_password@localhost:5433/mcp_harness"
MODEL_NAME = "all-MiniLM-L6-v2"


class SemanticToolRouter:
    def __init__(self, dsn: str = DB_DSN, model_name: str = MODEL_NAME):
        self.dsn = dsn
        self.model = SentenceTransformer(model_name)

    def _embed(self, text: str) -> list[float]:
        vec = self.model.encode(text, normalize_embeddings=True)
        return vec.tolist()

    def register_tool(
        self,
        server_name: str,
        tool_name: str,
        description: str,
        input_schema: dict,
    ) -> None:
        emb = self._embed(f"{tool_name}: {description}")
        with psycopg.connect(self.dsn) as conn:
            register_vector(conn)
            conn.execute(
                """
                INSERT INTO mcp_tools (server_name, tool_name, description, input_schema, embedding)
                VALUES (%s, %s, %s, %s::jsonb, %s)
                ON CONFLICT (server_name, tool_name) DO UPDATE SET
                    description = EXCLUDED.description,
                    input_schema = EXCLUDED.input_schema,
                    embedding = EXCLUDED.embedding
                """,
                (server_name, tool_name, description, json.dumps(input_schema), emb),
            )
            conn.commit()

    def route_tools(self, query: str, top_k: int = 2) -> list[dict]:
        query_emb = self._embed(query)
        with psycopg.connect(self.dsn) as conn:
            register_vector(conn)
            rows = conn.execute(
                """
                SELECT server_name, tool_name, description, input_schema,
                       1 - (embedding <=> %s::vector) AS similarity
                FROM mcp_tools
                ORDER BY embedding <=> %s::vector
                LIMIT %s
                """,
                (query_emb, query_emb, top_k),
            ).fetchall()

        return [
            {
                "server_name": r[0],
                "tool_name": r[1],
                "description": r[2],
                "input_schema": r[3],
                "similarity": round(float(r[4]), 4),
            }
            for r in rows
        ]