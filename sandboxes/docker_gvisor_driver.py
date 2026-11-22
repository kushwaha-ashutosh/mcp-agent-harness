import asyncio
from dataclasses import dataclass


@dataclass
class SandboxResult:
    stdout: str
    stderr: str
    exit_code: int
    timed_out: bool


class HardenedSandbox:
    def __init__(self, image: str = "python:3.12-slim", timeout_sec: int = 5):
        self.image = image
        self.timeout_sec = timeout_sec

    async def run_python(self, code: str) -> SandboxResult:
        cmd = [
            "docker", "run", "--rm",
            "--network", "none",                          # No internet access
            "--read-only",                                # Main filesystem cannot be modified
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=32m",  # Small temporary scratch space only
            "--memory", "256m",                           # Cap RAM so it can't freeze the host
            "--cpus", "0.5",                              # Cap CPU usage
            "--pids-limit", "64",                         # Block fork bombs
            "--cap-drop", "ALL",                          # Drop extra Linux privileges
            "--security-opt", "no-new-privileges",        # Prevent privilege escalation
            "--user", "65534:65534",                      # Run as low-privilege 'nobody' user
            self.image,
            "python", "-c", code,
        ]

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=self.timeout_sec
            )
            return SandboxResult(
                stdout=stdout.decode("utf-8", errors="replace")[:8192],
                stderr=stderr.decode("utf-8", errors="replace")[:8192],
                exit_code=proc.returncode if proc.returncode is not None else 1,
                timed_out=False,
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            return SandboxResult(
                stdout="",
                stderr=f"Execution timed out after {self.timeout_sec}s",
                exit_code=124,
                timed_out=True,
            )