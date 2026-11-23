import pytest
from gateway.router import SemanticToolRouter


@pytest.mark.integration
def test_semantic_routing_ranks_relevant_tool():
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

    math_matches = router.route_tools("calculate compound interest and prime numbers in python", top_k=1)
    assert math_matches[0]["tool_name"] == "run_python"

    note_matches = router.route_tools("find notes about docker sandbox limits", top_k=1)
    assert note_matches[0]["tool_name"] == "search_notes"