from rest_framework import viewsets


class BaseViewSet(viewsets.GenericViewSet):
    """所有 ViewSet 的基底：DRF 只當「驗證加路由」，寫入一律交給 service。"""

    required_perms: dict[str, str] = {}
    api_tag = ""
    heavy_actions: tuple[str, ...] = ()
    lookup_value_regex = "[0-9a-f-]{36}"
