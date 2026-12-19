"""資料範圍：selectors 一律經過 scoped() 才回傳，不在 view 裡各寫各的。"""

from __future__ import annotations

from django.db.models import QuerySet

from backoffice.foundation.core import registry

from .permissions import scope_for


def scoped(user, queryset: QuerySet, code: str | None = None) -> QuerySet:
    rule = registry.scope_rules().get(queryset.model._meta.label_lower)
    if rule is None:
        return queryset
    if not getattr(user, "is_authenticated", False):
        return queryset.none()
    if rule.owner_field:
        return queryset.filter(**{rule.owner_field: user})
    if rule.department_field:
        if user.is_superadmin:
            return queryset
        scope = scope_for(user, code) if code else None
        if scope == "all":
            return queryset
        if user.department_id is None or scope is None:
            return queryset.none()
        field = rule.department_field
        if scope == "dept_tree":
            return queryset.filter(**{f"{field}__path__startswith": user.department.path})
        return queryset.filter(**{field: user.department_id})
    return queryset
