from typing import Any, cast

from rest_framework import serializers, viewsets


def cleaned(serializer: serializers.BaseSerializer) -> dict[str, Any]:
    """驗證過的欄位。DRF 沒有型別標註，validated_data 會被推成 empty | None，這裡統一轉成 dict。"""
    return cast(dict[str, Any], serializer.validated_data)


class BaseViewSet(viewsets.GenericViewSet):
    """所有 ViewSet 的基底：DRF 只當「驗證加路由」，寫入一律交給 service。"""

    required_perms: dict[str, str] = {}
    api_tag = ""
    heavy_actions: tuple[str, ...] = ()
    lookup_value_regex = "[0-9a-f-]{36}"
