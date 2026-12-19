"""공통 도메인 예외 (고치지 않는다)."""


class BusinessRuleViolation(Exception):
    """업무 규칙 위반. rule 은 task.md 의 규칙 ID(예: "BR-12")."""

    def __init__(self, rule: str, message: str = "") -> None:
        super().__init__(message or rule)
        self.rule = rule
        self.message = message or rule
