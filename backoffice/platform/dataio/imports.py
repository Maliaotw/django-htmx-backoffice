"""匯入格式註冊表：每種 CSV 格式宣告欄位、逐列檢查、套用。

格式寫在 integration/reporting（要呼叫各模組的 services），這裡只管宣告：

    @import_format("catalog.sku_price", "SKU 售價批次調整", perm="catalog.sku.edit",
                   columns=[Column("sku", "SKU", required=True), Column("price", "新售價", required=True)])
    class SkuPrice:
        def check(self, user, row) -> Change: ...   # 只檢查，不寫入；錯誤丟 RowError
        def apply(self, user, change) -> None: ...  # 真的寫入，走模組的 services（會檢查權限、寫稽核）

流程：上傳 → 每列 check() 產生預覽 → 使用者看過按「套用」→ 背景任務逐列重新 check() 再 apply()。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backoffice.foundation.accounts.permissions import has_perm


class RowError(ValueError):
    """這一列不能匯入；訊息給人看。"""


@dataclass(frozen=True)
class Column:
    name: str
    label: str
    required: bool = False
    help: str = ""


@dataclass
class Change:
    """一列檢查後的結果：要寫入的值（values）和給人看的變更說明（summary）。"""

    target: str
    summary: str
    values: dict[str, Any] = field(default_factory=dict)
    unchanged: bool = False


@dataclass(frozen=True)
class ImportFormat:
    key: str
    title: str
    perm: str
    columns: tuple[Column, ...]
    handler: Any
    description: str = ""
    sample: tuple[dict, ...] = ()

    def allowed(self, user) -> bool:
        return has_perm(user, "dataio.import.run") and has_perm(user, self.perm)

    def header(self) -> list[str]:
        return [c.name for c in self.columns]


_FORMATS: dict[str, ImportFormat] = {}


def import_format(key, title, *, perm, columns, description="", sample=()):
    def decorator(cls):
        _FORMATS[key] = ImportFormat(key, title, perm, tuple(columns), cls(), description, tuple(sample))
        return cls

    return decorator


def all_formats() -> dict[str, ImportFormat]:
    return dict(_FORMATS)


def get(key: str) -> ImportFormat:
    try:
        return _FORMATS[key]
    except KeyError as exc:
        raise KeyError(f"沒有這種匯入格式：{key}") from exc


def available(user) -> list[ImportFormat]:
    return sorted((f for f in _FORMATS.values() if f.allowed(user)), key=lambda f: f.title)
