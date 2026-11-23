from fastmcp import FastMCP

mcp = FastMCP("ProjectNotesServer")

NOTES = {
    "docker_limits": "Sandboxes run with --network none, --read-only, 256m RAM, and pids-limit 64.",
    "git_stages": "v0.1 is jailed code runner; v0.2 adds multi-server gateway and semantic tool routing.",
}


@mcp.tool
def search_notes(topic: str) -> str:
    """Search internal project notes and architecture memos by keyword or topic."""
    topic_lower = topic.lower()
    matches = [f"[{k}] {v}" for k, v in NOTES.items() if topic_lower in k or topic_lower in v.lower()]
    return "\n".join(matches) if matches else "No matching notes found."


if __name__ == "__main__":
    mcp.run()