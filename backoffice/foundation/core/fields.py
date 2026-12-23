"""加密欄位。用法和 CharField 一樣（max_length 照樣驗證明文長度），資料庫欄位是 text，存的是密文。

不能拿它來查詢或排序：`filter(phone=...)`、`phone__icontains` 都會丟 FieldError，提示改查雜湊欄位。
只有 `isnull` 和「等於空字串」（有沒有填）可以用。細節見 `crypto.py`。
"""

from __future__ import annotations

from django.core.exceptions import FieldError
from django.db import models

from . import crypto


class _BlankOnlyExact(models.lookups.Exact):
    """只允許和空字串比（「有沒有填」），其他值的密文每次都不同，比不到。"""

    def __init__(self, lhs, rhs):
        if rhs not in ("", None):
            field = lhs.target
            hint = f"，請改查 {field.hash_field}" if getattr(field, "hash_field", "") else ""
            raise FieldError(f"{field.model.__name__}.{field.name} 是加密欄位，只能和空字串比對{hint}")
        super().__init__(lhs, rhs)


class EncryptedCharField(models.CharField):
    description = "加密的文字（寫入加密、讀出解密）"

    def __init__(self, *args, hash_field: str = "", **kwargs):
        self.hash_field = hash_field  # 只是提示訊息用：查詢時該改查哪個欄位
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        if self.hash_field:
            kwargs["hash_field"] = self.hash_field
        return name, path, args, kwargs

    def get_internal_type(self):
        return "TextField"  # 密文比明文長很多，欄位用 text

    def db_type(self, connection):
        return models.TextField().db_type(connection)

    def from_db_value(self, value, expression, connection):
        return crypto.decrypt(value)

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        return crypto.encrypt(value)

    def get_lookup(self, lookup_name):
        if lookup_name == "isnull":
            return super().get_lookup(lookup_name)
        if lookup_name == "exact":
            return _BlankOnlyExact
        hint = f"，請改查 {self.hash_field}" if self.hash_field else ""
        raise FieldError(f"{self.model.__name__}.{self.name} 是加密欄位，不能用 {lookup_name} 查詢{hint}")


class BlindIndexField(models.CharField):
    """手機的 HMAC 雜湊，存檔時由來源欄位算出（`pre_save`，bulk_create 也會走）。"""

    def __init__(self, *args, source: str = "", **kwargs):
        self.source = source
        kwargs.setdefault("max_length", 64)
        kwargs.setdefault("blank", True)
        kwargs.setdefault("editable", False)
        kwargs.setdefault("db_index", True)
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        kwargs["source"] = self.source
        for key, default in (("max_length", 64), ("blank", True), ("editable", False), ("db_index", True)):
            if kwargs.get(key) == default:
                kwargs.pop(key, None)
        return name, path, args, kwargs

    def pre_save(self, model_instance, add):
        value = crypto.blind_index(getattr(model_instance, self.source))
        setattr(model_instance, self.attname, value)
        return value
