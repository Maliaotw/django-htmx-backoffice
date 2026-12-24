"""自備金鑰（BYO key）：訪客貼上自己的免費金鑰，這個人在這個登入期間的互動式 AI 呼叫就改走真模型。

- 金鑰加密後放 Redis（快取），鍵是「使用者 + 這次登入的 session」，2 小時後自動失效；
  不寫進資料庫、不進 log、不進 AICall。
- 只有這個人在網頁上觸發的呼叫會用（回覆草稿、重跑 AI 分類、用中文問報表）；
  背景任務（建單時的自動分類）照舊用假模型。
- 供應商只能從預設清單挑（ai_svc/providers/openai_compat.PRESETS），不能填任意網址。
"""

from __future__ import annotations

import json
import time
from contextvars import ContextVar
from dataclasses import dataclass

from django.core.cache import cache

from ai_svc.providers.openai_compat import PRESETS, Preset, validate
from backoffice.foundation.core import crypto

TTL_SECONDS = 2 * 60 * 60

__all__ = ["PRESETS", "ByoConfig", "Preset", "activate", "active", "clear", "load", "redact", "save"]


@dataclass(frozen=True)
class ByoConfig:
    preset: str
    model: str
    key: str
    expires_at: float = 0.0

    @property
    def minutes_left(self) -> int:
        return max(0, int((self.expires_at - time.time()) // 60))

    @property
    def label(self) -> str:
        return f"{PRESETS[self.preset].label.split('（')[0]} {self.model}"

    @property
    def key_hint(self) -> str:
        return f"••••{self.key[-4:]}" if len(self.key) >= 8 else "••••"


def _cache_key(user, session_key: str) -> str:
    return f"bo:ai:byo:{user.pk}:{session_key}"


def save(user, session_key: str, *, preset: str, model: str, key: str) -> ByoConfig:
    validate(preset, model, key)  # 不合格丟 ValueError
    cfg = ByoConfig(preset, model.strip(), key.strip(), time.time() + TTL_SECONDS)
    blob = crypto.encrypt(
        json.dumps({"preset": cfg.preset, "model": cfg.model, "key": cfg.key, "expires_at": cfg.expires_at})
    )
    cache.set(_cache_key(user, session_key), blob, timeout=TTL_SECONDS)
    return cfg


def load(user, session_key: str | None) -> ByoConfig | None:
    if not session_key or not getattr(user, "pk", None):
        return None
    blob = cache.get(_cache_key(user, session_key))
    if not blob:
        return None
    try:
        data = json.loads(crypto.decrypt(blob))
        return ByoConfig(data["preset"], data["model"], data["key"], float(data.get("expires_at", 0)))
    except Exception:  # 金鑰輪替或格式變了：當作沒設，讓人重貼
        clear(user, session_key)
        return None


def clear(user, session_key: str | None) -> None:
    if session_key and getattr(user, "pk", None):
        cache.delete(_cache_key(user, session_key))


# 目前這個請求用的設定：web 的 middleware 設定，gateway 選 client 時讀
_active: ContextVar[ByoConfig | None] = ContextVar("ai_byo", default=None)


def active() -> ByoConfig | None:
    return _active.get()


def activate(cfg: ByoConfig | None):
    return _active.set(cfg)


def deactivate(token) -> None:
    _active.reset(token)


def redact(text: str, cfg: ByoConfig | None) -> str:
    """錯誤訊息裡萬一夾帶金鑰（有些供應商會回顯），存進 AICall 前先遮掉。"""
    if cfg and cfg.key and cfg.key in text:
        text = text.replace(cfg.key, "***")
    return text


def _on_logout(sender, request, user, **kwargs):
    """登出時立刻刪掉金鑰（不等 2 小時到期）。"""
    if request is not None and user is not None:
        clear(user, request.session.session_key)


def connect_signals() -> None:
    from django.contrib.auth.signals import user_logged_out

    user_logged_out.connect(_on_logout, dispatch_uid="ai-byo-logout")
