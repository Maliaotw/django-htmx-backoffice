"""system check 延伸：API 端點沒宣告權限碼、宣告了不存在的碼、用了前台或超管的碼；棄用預告太短。"""

from django.core import checks

from backoffice.foundation.core import catalog, registry


@checks.register(checks.Tags.security, "backoffice")
def check_api_permissions(app_configs=None, **kwargs):
    errors = []
    perms = registry.permissions()
    for ep in catalog.api_endpoints():
        where = f"{ep.method} {ep.route}（{ep.view_path}）"
        if ep.required_perm is None:
            errors.append(
                checks.Error(
                    f"API 端點沒宣告權限碼：{where}",
                    hint="在 ViewSet 的 required_perms 替這個 action 寫一個碼；公開的寫 PUBLIC。",
                    id="backoffice.E010",
                )
            )
            continue
        if ep.required_perm in (registry.PUBLIC, registry.LOGIN):
            continue
        definition = perms.get(ep.required_perm)
        if definition is None:
            errors.append(
                checks.Error(f"API 宣告了不存在的權限碼 {ep.required_perm!r}：{where}", id="backoffice.E011")
            )
        elif definition.identity != (registry.PORTAL if ep.audience == "portal" else registry.CONSOLE):
            errors.append(
                checks.Error(
                    f"{'前台' if ep.audience == 'portal' else '後台'} API 用了"
                    f"{registry.IDENTITIES[definition.identity]}的權限碼 "
                    f"{ep.required_perm}：{where}",
                    id="backoffice.E012",
                )
            )
    return errors


@checks.register(checks.Tags.compatibility, "backoffice")
def check_api_deprecations(app_configs=None, **kwargs):
    """宣告棄用到下線至少 180 天（docs/api/versioning.md）。"""
    from django.urls import get_resolver

    from .deprecation import MIN_NOTICE_DAYS, for_view

    errors = []
    for route, _ns, pattern in catalog.walk_urls(get_resolver().url_patterns):
        callback = pattern.callback
        view = getattr(callback, "cls", None) or getattr(callback, "view_class", None)
        if view is None:
            continue
        actions = getattr(callback, "actions", None) or {
            m: m for m in ("get", "post", "patch", "put", "delete")
        }
        for method, action in actions.items():
            dep = for_view(view, action) if hasattr(view, action) else None
            if dep is not None and (dep.sunset - dep.since).days < MIN_NOTICE_DAYS:
                errors.append(
                    checks.Error(
                        f"棄用預告太短：{method.upper()} /{route} 從 {dep.since} 到 {dep.sunset} "
                        f"不到 {MIN_NOTICE_DAYS} 天",
                        hint="把 sunset 往後延，讓 API 用戶有時間改用替代端點。",
                        id="backoffice.E013",
                    )
                )
    return errors
