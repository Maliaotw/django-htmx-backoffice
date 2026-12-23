"""個資欄位加密（應用層）。

- 只加密指定的欄位：model 上把欄位宣告成 `EncryptedCharField`（`fields.py`），
  寫入資料庫前加密、讀出時解密；view、service、序列化器拿到的都是明文。
- 密文格式 `fe1:<Fernet token>`。Fernet 是 AES-128-CBC 加 HMAC-SHA256，
  每次加密有隨機 IV，同一個值的密文每次都不同。
  `fe1:` 前綴分得出密文和加密上線前的明文：舊資料照樣讀得出來，輪替時補加密。
- 金鑰：`FIELD_ENCRYPTION_KEYS`（逗號分隔），第一把加密、每一把都能解密（MultiFernet）。
  輪替：新金鑰放第一位部署 → `manage.py rotate_field_keys` → `--check` 是 0 → 拿掉舊金鑰。
  金鑰是任意長亂數字串，用 SHA-256 導出 Fernet 金鑰。沒設時由 `SECRET_KEY` 導出，
  正式環境沒設會被 system check 擋下。從預設搬到正式金鑰：設 `新金鑰,@secret_key`，
  輪替後拿掉 `@secret_key`。
- 查詢：密文不能比對也不能模糊搜尋。用手機找人時查 `phone_hash`：
  手機只留數字後的 HMAC-SHA256（`blind_index()`），金鑰 `FIELD_HASH_KEY` 和加密金鑰分開。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from functools import cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.test.signals import setting_changed

PREFIX = "fe1:"


class FieldDecryptionError(InvalidToken):
    """密文解不開：通常是換了 SECRET_KEY，或從 FIELD_ENCRYPTION_KEYS 拿掉了還在用的舊金鑰。"""

    def __init__(self):
        super().__init__(
            "加密欄位解不開：資料是用 FIELD_ENCRYPTION_KEYS 裡沒有的金鑰加密的"
            "（換了 SECRET_KEY，或拿掉了還在用的舊金鑰？）。把舊金鑰加回清單後跑 rotate_field_keys。"
        )


def _derive(secret: str, purpose: str) -> bytes:
    return base64.urlsafe_b64encode(hashlib.sha256(f"{purpose}:{secret}".encode()).digest())


SECRET_KEY_ALIAS = "@secret_key"  # 金鑰清單裡代表「由 SECRET_KEY 導出的那把」


def _secrets() -> list[str]:
    keys = [k.strip() for k in getattr(settings, "FIELD_ENCRYPTION_KEYS", []) if k.strip()]
    keys = keys or [SECRET_KEY_ALIAS]
    return [f"from-secret-key:{settings.SECRET_KEY}" if k == SECRET_KEY_ALIAS else k for k in keys]


@cache
def _fernet() -> MultiFernet:
    return MultiFernet([Fernet(_derive(s, "field-encryption")) for s in _secrets()])


@cache
def _primary() -> Fernet:
    return Fernet(_derive(_secrets()[0], "field-encryption"))


@cache
def _hash_key() -> bytes:
    secret = getattr(settings, "FIELD_HASH_KEY", "") or f"from-secret-key:{settings.SECRET_KEY}"
    return hashlib.sha256(f"field-hash:{secret}".encode()).digest()


def reset() -> None:
    """設定換了（測試、輪替）之後清掉快取的金鑰。"""
    _fernet.cache_clear()
    _primary.cache_clear()
    _hash_key.cache_clear()


def _on_setting_changed(*, setting, **kwargs):
    if setting in ("FIELD_ENCRYPTION_KEYS", "FIELD_HASH_KEY", "SECRET_KEY"):
        reset()


setting_changed.connect(_on_setting_changed)


def is_encrypted(value) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def encrypt(value: str) -> str:
    if value is None or value == "" or is_encrypted(value):
        return value
    return PREFIX + _fernet().encrypt(str(value).encode()).decode()


def reencrypt(plain: str) -> str:
    """一定用第一把金鑰重新加密（輪替用）；空字串維持空字串。"""
    if plain in (None, ""):
        return plain
    return PREFIX + _primary().encrypt(str(plain).encode()).decode()


def decrypt(value):
    if not is_encrypted(value):
        return value  # 空字串，或加密上線前的明文
    try:
        return _fernet().decrypt(value[len(PREFIX) :].encode()).decode()
    except InvalidToken:
        raise FieldDecryptionError() from None


def needs_rotation(value) -> bool:
    """不是用第一把金鑰加密的（或還是明文）就要重新加密。"""
    if value in (None, ""):
        return False
    if not is_encrypted(value):
        return True
    try:
        _primary().decrypt(value[len(PREFIX) :].encode())
    except InvalidToken:
        return True
    return False


def normalize_phone(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def blind_index(phone: str) -> str:
    """手機只留數字後算 HMAC；空的回空字串。"""
    digits = normalize_phone(phone)
    if not digits:
        return ""
    return hmac.new(_hash_key(), digits.encode(), hashlib.sha256).hexdigest()


def encrypted_fields():
    """所有加密欄位 (model, field)。稽核、匯出和金鑰輪替都依這份清單。"""
    from django.apps import apps

    from .fields import EncryptedCharField

    return [
        (model, field)
        for model in apps.get_models()
        for field in model._meta.concrete_fields
        if isinstance(field, EncryptedCharField)
    ]


def migrate_table(schema_editor, table: str, columns: list[str], *, hashes=None, forward: bool = True) -> int:
    """資料遷移用：用原始 SQL 把整張表的欄位加密（forward）或還原成明文（反向遷移）。

    hashes = {"phone_hash": "phone"}：順便算雜湊欄位（反向時清空）。回處理了幾列。
    """
    hashes = hashes or {}
    conn = schema_editor.connection
    qn = conn.ops.quote_name
    select = ", ".join(qn(c) for c in ["id", *columns])
    sets = ", ".join(f"{qn(c)} = %s" for c in [*columns, *hashes])
    with conn.cursor() as cur:
        cur.execute(f"SELECT {select} FROM {qn(table)}")
        rows = cur.fetchall()
    params = []
    for pk, *values in rows:
        plain = dict(zip(columns, (decrypt(v) for v in values), strict=True))
        new = [encrypt(plain[c]) if forward else plain[c] for c in columns]
        new += [blind_index(plain[src]) if forward else "" for src in hashes.values()]
        params.append([*new, pk])
    with conn.cursor() as cur:
        for i in range(0, len(params), 500):
            cur.executemany(f"UPDATE {qn(table)} SET {sets} WHERE id = %s", params[i : i + 500])
    return len(params)
