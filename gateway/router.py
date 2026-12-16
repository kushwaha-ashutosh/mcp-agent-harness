import json
from typing import Iterable
import psycopg
from pgvector.psycopg import register_vector
from sentence_transformers import SentenceTransformer

DB_DSN = "postgresql://mcp_user:mcp_password@localhost:5433/mcp_harness"
MODEL_NAME = "all-MiniLM-L6-v2"


def format_qualified_tool_name(server_name: str, tool_name: str) -> str:
    if ":" in tool_name:
        return tool_name
    return f"{server_name}:{tool_name}"


class SemanticToolRouter:
    def __init__(self, dsn: str = DB_DSN, model_name: str = MODEL_NAME):
        self.dsn = dsn
        self.model = SentenceTransformer(model_name)

    def _embed(self, text: str) -> list[float]:
        vec = self.model.encode(text, normalize_embeddings=True)
        return vec.tolist()

    @staticmethod
    def validate_input_schema(input_schema: dict) -> dict:
        if not isinstance(input_schema, dict):
            raise ValueError("input_schema must be a dictionary.")
        schema_type = input_schema.get("type")
        if schema_type is not None and not isinstance(schema_type, str):
            raise ValueError("input_schema['type'] must be a string when provided.")
        props = input_schema.get("properties")
        if props is not None and not isinstance(props, dict):
            raise ValueError("input_schema['properties'] must be a dictionary when provided.")
        return input_schema

    def get_tool(self, server_name: str, tool_name: str) -> dict | None:
        with psycopg.connect(self.dsn) as conn:
            register_vector(conn)
            row = conn.execute(
                """
                SELECT server_name, tool_name, description, input_schema
                FROM mcp_tools
                WHERE server_name = %s AND tool_name = %s
                """,
                (server_name, tool_name),
            ).fetchone()
        if not row:
            return None
        return {
            "server_name": row[0],
            "tool_name": row[1],
            "qualified_name": format_qualified_tool_name(row[0], row[1]),
            "description": row[2],
            "input_schema": row[3],
        }

    def list_tools(self, server_names: Iterable[str] | None = None) -> list[dict]:
        servers = list(server_names) if server_names is not None else None
        with psycopg.connect(self.dsn) as conn:
            register_vector(conn)
            if servers:
                rows = conn.execute(
                    """
                    SELECT server_name, tool_name, description, input_schema
                    FROM mcp_tools
                    WHERE server_name = ANY(%s)
                    ORDER BY server_name, tool_name
                    """,
                    (servers,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT server_name, tool_name, description, input_schema
                    FROM mcp_tools
                    ORDER BY server_name, tool_name
                    """
                ).fetchall()

        return [
            {
                "server_name": r[0],
                "tool_name": r[1],
                "qualified_name": format_qualified_tool_name(r[0], r[1]),
                "description": r[2],
                "input_schema": r[3],
            }
            for r in rows
        ]

    def register_tool(
        self,
        server_name: str,
        tool_name: str,
        description: str,
        input_schema: dict,
        strict_schema: bool = False,
    ) -> None:
        if not server_name or not tool_name:
            raise ValueError("Both server_name and tool_name are required.")
        validated_schema = self.validate_input_schema(input_schema)

        if strict_schema:
            existing = self.get_tool(server_name=server_name, tool_name=tool_name)
            if existing is not None and existing.get("input_schema") != validated_schema:
                raise ValueError(
                    f"Schema mismatch for '{format_qualified_tool_name(server_name, tool_name)}' "
                    "under strict_schema=True."
                )

        qualified_name = format_qualified_tool_name(server_name, tool_name)
        emb = self._embed(f"{qualified_name}: {description}")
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
                (server_name, tool_name, description, json.dumps(validated_schema), emb),
            )
            conn.commit()

    def register_server_tools(
        self,
        server_name: str,
        tools: list[dict],
        strict_schema: bool = False,
    ) -> list[str]:
        registered: list[str] = []
        for item in tools:
            t_name = item["tool_name"]
            self.register_tool(
                server_name=server_name,
                tool_name=t_name,
                description=item["description"],
                input_schema=item.get("input_schema", {"type": "object", "properties": {}}),
                strict_schema=strict_schema,
            )
            registered.append(format_qualified_tool_name(server_name, t_name))
        return registered

    def route_tools(
        self,
        query: str,
        top_k: int = 2,
        server_names: Iterable[str] | None = None,
    ) -> list[dict]:
        query_emb = self._embed(query)
        servers = list(server_names) if server_names is not None else None

        with psycopg.connect(self.dsn) as conn:
            register_vector(conn)
            if servers:
                rows = conn.execute(
                    """
                    SELECT server_name, tool_name, description, input_schema,
                           1 - (embedding <=> %s::vector) AS similarity
                    FROM mcp_tools
                    WHERE server_name = ANY(%s)
                    ORDER BY embedding <=> %s::vector
                    LIMIT %s
                    """,
                    (query_emb, servers, query_emb, top_k),
                ).fetchall()
            else:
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
                "qualified_name": format_qualified_tool_name(r[0], r[1]),
                "description": r[2],
                "input_schema": r[3],
                "similarity": round(float(r[4]), 4),
            }
            for r in rows
        ]