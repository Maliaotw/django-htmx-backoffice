"""跨模組共用的業務例外。畫面和 API 依型別決定回應：409、412、422。"""


class DomainError(ValueError):
    """一般的業務驗證失敗（422）。訊息給人看。"""

    code = "validation_error"


class InvalidTransition(DomainError):
    """狀態不允許這個轉換（409）。"""

    code = "invalid_transition"


class StaleVersion(DomainError):
    """版本已過期，別人先改了（412）。"""

    code = "precondition_failed"
