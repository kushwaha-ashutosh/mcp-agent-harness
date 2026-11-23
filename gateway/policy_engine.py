from dataclasses import dataclass
from enum import Enum


class PolicyDecision(str, Enum):
    ALLOW = "ALLOW"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
    DENY = "DENY"


@dataclass
class PolicyEvaluation:
    decision: PolicyDecision
    reason: str


class PolicyEngine:
    DENY_PATTERNS = ("os.system", "subprocess", "shutil.rmtree", "eval(", "exec(")
    APPROVAL_TOOLS = ("run_python",)
    APPROVAL_CODE_KEYWORDS = ("open(", "socket", "requests", "urllib", "write")

    def evaluate(self, tool_name: str, arguments: dict) -> PolicyEvaluation:
        payload = str(arguments)

        for bad in self.DENY_PATTERNS:
            if bad in payload:
                return PolicyEvaluation(
                    decision=PolicyDecision.DENY,
                    reason=f"Blocked disallowed pattern '{bad}' in arguments.",
                )

        if tool_name in self.APPROVAL_TOOLS:
            code = str(arguments.get("code", ""))
            if any(kw in code for kw in self.APPROVAL_CODE_KEYWORDS):
                return PolicyEvaluation(
                    decision=PolicyDecision.REQUIRE_APPROVAL,
                    reason="Code touches I/O or networking keywords and requires human approval.",
                )

        return PolicyEvaluation(
            decision=PolicyDecision.ALLOW,
            reason="Tool call passed safety policy.",
        )