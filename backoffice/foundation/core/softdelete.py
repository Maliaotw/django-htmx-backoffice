"""軟刪除與還原：寫稽核。業務 app 的刪除 service 呼叫這裡；超管可還原。"""

from django.db import transaction
from django.utils import timezone

from . import audit


@transaction.atomic
def soft_delete(actor, obj, *, reason: str = "") -> None:
    if obj.deleted_at is not None:
        return
    obj.deleted_at = timezone.now()
    obj.deleted_by = actor if getattr(actor, "pk", None) else None
    obj.save(update_fields=["deleted_at", "deleted_by", "updated_at"])
    audit.record(actor, "刪除", obj, reason=reason)


@transaction.atomic
def restore(actor, obj) -> None:
    if obj.deleted_at is None:
        return
    obj.deleted_at = None
    obj.deleted_by = None
    obj.save(update_fields=["deleted_at", "deleted_by", "updated_at"])
    audit.record(actor, "還原", obj)
