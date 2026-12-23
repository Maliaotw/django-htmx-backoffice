"""API 棄用規則。規則本身寫在 docs/api/versioning.md，這裡是程式的部分。

- 在 APIView／ViewSet 類別上，或 ViewSet 的某個動作上加 `@deprecated(since=..., sunset=..., successor=...)`。
- 棄用期間照常回應，另外加三個標頭：
  - `Deprecation: @<Unix 秒數>`（RFC 9745）：從哪天開始棄用。
  - `Sunset: <HTTP 日期>`（RFC 8594）：哪天下線。
  - `Link: <替代端點>; rel="successor-version", </docs/api/versioning/>; rel="deprecation"`。
- 過了下線日回 410 Gone（problem+json，code `endpoint_sunset`，附替代端點）。
- OpenAPI 的操作標 `deprecated: true` 和 `x-sunset`（`schema.py`）。
- system check `backoffice.E013`：宣告棄用到下線至少 180 天，讓用戶有時間改。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime

from django.http import JsonResponse
from django.utils import timezone
from django.utils.http import http_date

from backoffice.foundation.core import context

MIN_NOTICE_DAYS = 180
POLICY_URL = "/docs/api/versioning/"


@dataclass(frozen=True)
class Deprecation:
    since: date
    sunset: date
    successor: str = ""
    note: str = ""


def deprecated(*, since: date, sunset: date, successor: str = "", note: str = ""):
    def mark(obj):
        obj.deprecation = Deprecation(since=since, sunset=sunset, successor=successor, note=note)
        return obj

    return mark


def for_view(view_cls, action: str | None) -> Deprecation | None:
    """動作上的標記優先，沒有才看整個類別。"""
    func = getattr(view_cls, action, None) if action else None
    return getattr(func, "deprecation", None) or getattr(view_cls, "deprecation", None)


def _ts(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp())


def headers(dep: Deprecation) -> dict[str, str]:
    links = []
    if dep.successor:
        links.append(f'<{dep.successor}>; rel="successor-version"')
    links.append(f'<{POLICY_URL}>; rel="deprecation"')
    return {
        "Deprecation": f"@{_ts(dep.since)}",
        "Sunset": http_date(_ts(dep.sunset)),
        "Link": ", ".join(links),
    }


def _action(callback, method: str) -> str | None:
    actions = getattr(callback, "actions", None)  # ViewSet：方法對到動作名稱
    if actions is not None:
        return actions.get(method)
    return method


class ApiDeprecationMiddleware:
    """依網址對到的 view 找棄用標記：下線了回 410，還在棄用期就加標頭。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        dep = getattr(request, "_api_deprecation", None)
        if dep is not None:
            for key, value in headers(dep).items():
                response[key] = value
        return response

    def process_view(self, request, view_func, view_args, view_kwargs):
        view_cls = getattr(view_func, "cls", None) or getattr(view_func, "view_class", None)
        if view_cls is None:
            return None
        dep = for_view(view_cls, _action(view_func, request.method.lower()))
        if dep is None:
            return None
        request._api_deprecation = dep
        if timezone.localdate() >= dep.sunset:
            body = {
                "type": "https://docs.backoffice.example/problems/endpoint_sunset",
                "title": "這個端點已經下線",
                "status": 410,
                "code": "endpoint_sunset",
                "detail": f"{dep.sunset.isoformat()} 下線，請改用替代端點",
                "successor": dep.successor,
                "request_id": context.current().request_id,
            }
            return JsonResponse(
                body,
                status=410,
                content_type="application/problem+json",
                json_dumps_params={"ensure_ascii": False},
            )
        return None
