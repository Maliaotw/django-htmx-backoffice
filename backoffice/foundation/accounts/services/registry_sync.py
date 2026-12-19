from django.db import transaction

from backoffice.foundation.core import registry


@transaction.atomic
def sync_permissions() -> dict[str, int]:
    """把程式宣告的權限碼同步進資料庫；程式拿掉的碼標成已停用，不留孤兒權限。"""
    from ..models import Permission

    declared = registry.permissions()
    created = updated = 0
    existing = {p.code: p for p in Permission.objects.all()}
    for code, d in declared.items():
        values = {
            "name": d.name,
            "identity": d.identity,
            "sensitive": d.sensitive,
            "description": d.description,
            "deprecated": False,
        }
        perm = existing.get(code)
        if perm is None:
            Permission.objects.create(code=code, **values)
            created += 1
        elif any(getattr(perm, k) != v for k, v in values.items()):
            Permission.objects.filter(code=code).update(**values)
            updated += 1
    stale = Permission.objects.exclude(code__in=declared).filter(deprecated=False)
    deprecated = stale.update(deprecated=True)
    return {"created": created, "updated": updated, "deprecated": deprecated}
