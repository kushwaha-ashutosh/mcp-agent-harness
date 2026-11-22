from fastmcp import FastMCP
from sandboxes.docker_gvisor_driver import HardenedSandbox

mcp = FastMCP("JailedCodeRunner")
sandbox = HardenedSandbox(image="python:3.12-slim", timeout_sec=5)


@mcp.tool
async def run_python(code: str) -> dict:
    """Run Python code inside a locked-down, network-disabled sandbox and return output."""
    result = await sandbox.run_python(code)
    return {
        "stdout": result.stdout,
        "stderr": result.stderr,
        "exit_code": result.exit_code,
        "timed_out": result.timed_out,
    }


if __name__ == "__main__":
    mcp.run()