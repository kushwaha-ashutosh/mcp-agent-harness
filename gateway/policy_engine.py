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
    APPROVAL_TOOLS = ("run_python", "code_runner:run_python")
    APPROVAL_CODE_KEYWORDS = ("open(", "socket", "requests", "urllib", "write")

    ROLE_ALLOWED_TOOLS: dict[str, set[str]] = {
        "viewer": {"search_notes", "project_notes:search_notes"},
        "support": {"search_notes", "project_notes:search_notes", "run_python", "code_runner:run_python"},
        "engineer": {"search_notes", "project_notes:search_notes", "run_python", "code_runner:run_python"},
        "admin": {"*"},
    }

    @staticmethod
    def _bare_tool_name(tool_name: str) -> str:
        return tool_name.split(":", 1)[1] if ":" in tool_name else tool_name

    def evaluate(
        self,
        tool_name: str,
        arguments: dict,
        actor_id: str | None = None,
        role: str | None = None,
    ) -> PolicyEvaluation:
        normalized_role = (role or "engineer").strip().lower()
        actor_label = actor_id or "anonymous"
        bare_name = self._bare_tool_name(tool_name)

        allowed_tools = self.ROLE_ALLOWED_TOOLS.get(normalized_role)
        if allowed_tools is not None and "*" not in allowed_tools:
            if tool_name not in allowed_tools and bare_name not in allowed_tools:
                return PolicyEvaluation(
                    decision=PolicyDecision.DENY,
                    reason=f"Role '{normalized_role}' (actor '{actor_label}') is not permitted to invoke tool '{tool_name}'.",
                )

        payload = str(arguments)
        for bad in self.DENY_PATTERNS:
            if bad in payload:
                return PolicyEvaluation(
                    decision=PolicyDecision.DENY,
                    reason=f"Blocked disallowed pattern '{bad}' in arguments for actor '{actor_label}'.",
                )

        if tool_name in self.APPROVAL_TOOLS or bare_name in self.APPROVAL_TOOLS:
            code = str(arguments.get("code", ""))
            if any(kw in code for kw in self.APPROVAL_CODE_KEYWORDS):
                return PolicyEvaluation(
                    decision=PolicyDecision.REQUIRE_APPROVAL,
                    reason=f"Code touches I/O or networking keywords and requires human approval (actor '{actor_label}', role '{normalized_role}').",
                )

        return PolicyEvaluation(
            decision=PolicyDecision.ALLOW,
            reason=f"Tool call passed safety policy for actor '{actor_label}' ({normalized_role}).",
        )