"""請求層級的脈絡（操作者、IP、request_id、來源），讓 service 寫稽核時不必一路傳參數。"""

from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class RequestContext:
    request_id: str = ""
    ip: str | None = None
    channel: str = "system"  # web / api / system


_DEFAULT = RequestContext()
_current: ContextVar[RequestContext] = ContextVar("request_context", default=_DEFAULT)


def current() -> RequestContext:
    return _current.get()


def set_current(ctx: RequestContext):
    return _current.set(ctx)


def reset(token) -> None:
    _current.reset(token)
