import os
import time
import uuid


def uuid7() -> uuid.UUID:
    """時間排序的 UUID（RFC 9562 v7），對外識別碼用，索引友善。"""
    ms = time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76
    value |= (rand >> 68 & 0xFFF) << 64
    value |= 0b10 << 62
    value |= rand & ((1 << 62) - 1)
    return uuid.UUID(int=value)


def next_number(prefix: str, *, width: int = 4, day=None) -> str:
    """依日期取下一個編號：next_number("T") → "T-20261219-0001"。要在交易裡呼叫。"""
    from django.db import transaction
    from django.utils import timezone

    from .models import Sequence

    day = day or timezone.localdate()
    key = f"{prefix}-{day:%Y%m%d}"
    with transaction.atomic():
        seq, _ = Sequence.objects.select_for_update().get_or_create(key=key)
        seq.value += 1
        seq.save(update_fields=["value"])
    return f"{key}-{seq.value:0{width}d}"
