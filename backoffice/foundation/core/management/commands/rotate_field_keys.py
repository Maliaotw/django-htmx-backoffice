"""金鑰輪替：把所有加密欄位用 FIELD_ENCRYPTION_KEYS 的第一把重新加密（也會把加密上線前的明文補加密）。

    manage.py rotate_field_keys --check   # 只數還有幾個值不是第一把金鑰加密的
    manage.py rotate_field_keys           # 重新加密
    manage.py rotate_field_keys --rehash  # 換了 FIELD_HASH_KEY：所有雜湊欄位重算

輪替流程：新金鑰放第一位並部署 → 跑這支 → --check 是 0 → 拿掉舊金鑰。
"""

from __future__ import annotations

from collections import defaultdict

from django.core.management.base import BaseCommand
from django.db import connection, transaction

from backoffice.foundation.core import crypto
from backoffice.foundation.core.fields import BlindIndexField

BATCH = 500


class Command(BaseCommand):
    help = "用第一把金鑰重新加密所有加密欄位"

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true", help="只數，不改")
        parser.add_argument("--rehash", action="store_true", help="換了 FIELD_HASH_KEY：雜湊欄位全部重算")

    def handle(self, *args, check=False, rehash=False, **options):
        by_model = defaultdict(list)
        for model, field in crypto.encrypted_fields():
            by_model[model].append(field)
        stale = 0
        rewritten = 0
        qn = connection.ops.quote_name
        for model, fields in by_model.items():
            table = model._meta.db_table
            cols = [f.column for f in fields]
            hashes = {
                f.column: model._meta.get_field(f.source).column
                for f in model._meta.concrete_fields
                if isinstance(f, BlindIndexField)
            }
            with connection.cursor() as cur:
                cur.execute(f"SELECT {', '.join(qn(c) for c in ['id', *cols])} FROM {qn(table)}")
                rows = cur.fetchall()
            updates = []
            for pk, *values in rows:
                flags = [crypto.needs_rotation(v) for v in values]
                stale += sum(flags)
                if any(flags) or (rehash and hashes):
                    plain = dict(zip(cols, (crypto.decrypt(v) for v in values), strict=True))
                    new = [crypto.reencrypt(plain[c]) for c in cols]
                    new += [crypto.blind_index(plain[src]) for src in hashes.values()]
                    updates.append([*new, pk])
            if check or not updates:
                continue
            sets = ", ".join(f"{qn(c)} = %s" for c in [*cols, *hashes])
            with transaction.atomic(), connection.cursor() as cur:
                for i in range(0, len(updates), BATCH):
                    cur.executemany(f"UPDATE {qn(table)} SET {sets} WHERE id = %s", updates[i : i + BATCH])
            rewritten += len(updates)
        if check:
            return f"{stale} 個值還不是用第一把金鑰加密的"
        return f"{rewritten} 列重新加密"
