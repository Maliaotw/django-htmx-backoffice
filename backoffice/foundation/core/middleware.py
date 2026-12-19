import uuid

from . import context


class RequestContextMiddleware:
    """每個請求帶一個 X-Request-ID，並放進 contextvar 給稽核和 log 用。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        ip = forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR")
        request.request_id = request_id
        token = context.set_current(
            context.RequestContext(
                request_id=request_id, ip=ip, channel="api" if request.path.startswith("/api/") else "web"
            )
        )
        try:
            response = self.get_response(request)
        finally:
            context.reset(token)
        response["X-Request-ID"] = request_id
        return response
