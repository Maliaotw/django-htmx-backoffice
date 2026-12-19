"""三個入口：前台（顧客）、後台（員工）、超級管理員。版型、選單和 session 都分開。"""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings

from backoffice.foundation.core.registry import CONSOLE, PORTAL, SUPERADMIN


@dataclass(frozen=True)
class Realm:
    key: str
    label: str
    prefix: str
    home: str
    login_url: str
    cookie_name: str
    user_kind: str


REALMS = {
    PORTAL: Realm(PORTAL, "前台", "/", "/me/", "/accounts/login/", "bo_portal_sid", "customer"),
    CONSOLE: Realm(CONSOLE, "後台", "/console/", "/console/", "/console/login/", "bo_console_sid", "staff"),
    SUPERADMIN: Realm(
        SUPERADMIN,
        "超級管理員",
        "/superadmin/",
        "/superadmin/",
        "/superadmin/login/",
        "bo_superadmin_sid",
        "superadmin",
    ),
}


def realm_for_path(path: str) -> Realm:
    if path.startswith("/superadmin/"):
        return REALMS[SUPERADMIN]
    if path.startswith("/api/v1/portal/"):
        return REALMS[PORTAL]  # 前台 API 用顧客的 session
    if path.startswith(("/console/", "/api/")):
        return REALMS[CONSOLE]
    return REALMS[PORTAL]


def realm_for_user(user) -> Realm:
    return REALMS[user.identity]


def cookie_settings() -> dict:
    return {
        "domain": settings.SESSION_COOKIE_DOMAIN,
        "path": settings.SESSION_COOKIE_PATH,
        "secure": settings.SESSION_COOKIE_SECURE or None,
        "httponly": settings.SESSION_COOKIE_HTTPONLY or None,
        "samesite": settings.SESSION_COOKIE_SAMESITE,
    }
