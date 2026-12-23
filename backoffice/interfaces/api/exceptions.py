"""錯誤一律回 application/problem+json（RFC 9457）。code 給程式判斷，title 和 detail 給人看。"""

from django.core.exceptions import ObjectDoesNotExist
from django.db import OperationalError
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response

from backoffice.foundation.accounts.exceptions import DemoReadOnly, MissingPermission, WrongIdentity
from backoffice.foundation.core import context
from backoffice.foundation.core.exceptions import DomainError, InvalidTransition, StaleVersion

PROBLEM = "application/problem+json"

# Postgres 因為並發把交易砍掉：死結（40P01）、可序列化衝突（40001）。重送通常就會成功。
RETRYABLE_SQLSTATES = {"40P01", "40001"}


class PreconditionRequired(exceptions.APIException):
    status_code = 428
    default_detail = "這個動作要帶 If-Match 標頭（取自 GET 回應的 ETag）"
    default_code = "precondition_required"


class IdempotencyConflict(exceptions.APIException):
    status_code = 422
    default_detail = "同一個 Idempotency-Key 已經用在內容不同的請求"
    default_code = "idempotency_key_reused"


class IdempotencyInProgress(exceptions.APIException):
    status_code = 409
    default_detail = "同一個 Idempotency-Key 的請求還在處理，請稍後再送一次"
    default_code = "idempotency_in_progress"


def problem(status_code: int, code: str, title: str, detail: str = "", **extra) -> Response:
    body = {
        "type": f"https://docs.backoffice.example/problems/{code}",
        "title": title,
        "status": status_code,
        "code": code,
        "request_id": context.current().request_id,
    }
    if detail:
        body["detail"] = detail
    body.update(extra)
    return Response(body, status=status_code, content_type=PROBLEM)


def _flatten(errors, prefix="") -> list[dict]:
    out = []
    if isinstance(errors, dict):
        for key, value in errors.items():
            out += _flatten(value, f"{prefix}.{key}" if prefix else str(key))
    elif isinstance(errors, list):
        for i, value in enumerate(errors):
            if isinstance(value, dict | list):
                out += _flatten(value, f"{prefix}[{i}]")
            else:
                out.append(
                    {
                        "field": prefix or "non_field_errors",
                        "code": getattr(value, "code", "invalid"),
                        "message": str(value),
                    }
                )
    else:
        out.append(
            {
                "field": prefix or "non_field_errors",
                "code": getattr(errors, "code", "invalid"),
                "message": str(errors),
            }
        )
    return out


def handler(exc, ctx):
    if isinstance(exc, exceptions.ValidationError):
        return problem(422, "validation_error", "欄位驗證失敗", errors=_flatten(exc.detail))
    if isinstance(exc, DemoReadOnly):
        return problem(403, "demo_read_only", "示範站唯讀", str(exc), permission=exc.code)
    if isinstance(exc, MissingPermission):
        return problem(403, "permission_denied", "缺少權限", str(exc), missing_permission=exc.code)
    if isinstance(exc, WrongIdentity):
        return problem(403, "permission_denied", "缺少權限", str(exc))
    if isinstance(exc, exceptions.NotAuthenticated | exceptions.AuthenticationFailed):
        response = problem(401, "not_authenticated", "沒有登入或權杖無效", str(exc.detail))
        response["WWW-Authenticate"] = "Bearer"
        return response
    if isinstance(exc, Http404 | ObjectDoesNotExist | exceptions.NotFound):
        return problem(404, "not_found", "找不到", "不存在，或不在你的資料範圍內")
    if isinstance(exc, StaleVersion):
        return problem(412, "precondition_failed", "版本已過期", str(exc))
    if isinstance(exc, InvalidTransition):
        return problem(409, "invalid_transition", "狀態不允許這個動作", str(exc))
    if isinstance(exc, DomainError):
        return problem(422, exc.code, "無法處理", str(exc))
    if isinstance(exc, exceptions.Throttled):
        response = problem(429, "throttled", "請求太頻繁", f"請 {exc.wait or 1:.0f} 秒後再試")
        response["Retry-After"] = str(int(exc.wait or 1))
        return response
    if isinstance(exc, exceptions.ParseError):
        return problem(400, "parse_error", "請求格式錯誤", str(exc.detail))
    if isinstance(exc, OperationalError) and getattr(exc.__cause__, "sqlstate", None) in RETRYABLE_SQLSTATES:
        response = problem(409, "concurrency_conflict", "同時有其他人在改同一筆資料", "請稍後重送一次")
        response["Retry-After"] = "1"
        return response
    if isinstance(exc, IdempotencyInProgress):
        response = problem(409, exc.default_code, "請求還在處理", str(exc.detail))
        response["Retry-After"] = "1"
        return response
    if isinstance(exc, exceptions.APIException):
        codes = exc.get_codes()
        code = codes if isinstance(codes, str) else exc.default_code
        return problem(exc.status_code, code, str(exc.default_detail), str(exc.detail))
    return None


__all__ = [
    "PROBLEM",
    "IdempotencyConflict",
    "IdempotencyInProgress",
    "PreconditionRequired",
    "handler",
    "problem",
    "status",
]
