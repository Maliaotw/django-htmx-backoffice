"""報表註冊表：每張報表宣告一次，報表中心、匯出、API 都讀同一份。

報表本身寫在 integration/reporting（要跨模組查資料），這裡只管宣告、參數、權限和輸出格式：

    @report("sales.daily_revenue", "每日營收", group="銷售", perm="orders.order.view",
            params=[DAYS], description="已付款訂單的每日營收")
    def daily_revenue(user, days):
        return Result(columns=[("day", "日期"), ...], rows=[...], chart=line_chart(...))

看報表要有 dataio.report.view 加上報表自己的 perm；資料範圍沿用各模組的 scoped()，
所以北倉倉管跑庫存報表只會看到北倉。
"""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from backoffice.foundation.accounts.permissions import authorize, has_perm

GROUP_ORDER = ["銷售", "售後", "庫存", "客戶"]


class InvalidParams(ValueError):
    """參數不合法；訊息給人看。"""


@dataclass(frozen=True)
class Param:
    name: str
    label: str
    choices: tuple[tuple[str, str], ...] = ()
    default: str = ""
    # 動態選項（例如「使用者看得到的倉庫」）：callable(user) -> [(value, label)]
    choices_for: Callable | None = None

    def options(self, user) -> list[tuple[str, str]]:
        return list(self.choices_for(user)) if self.choices_for else list(self.choices)

    def clean(self, user, raw: Any) -> str:
        value = "" if raw is None else str(raw).strip()
        if not value:
            return self.default
        allowed = {v for v, _ in self.options(user)}
        if value not in allowed:
            raise InvalidParams(f"「{self.label}」不是可選的值")
        return value


@dataclass
class Result:
    columns: list[tuple[str, str]]
    rows: list[dict]
    chart: dict | None = None
    summary: list[tuple[str, str]] = field(default_factory=list)
    note: str = ""

    def table(self) -> list[list]:
        return [[row.get(key, "") for key, _ in self.columns] for row in self.rows]


@dataclass(frozen=True)
class ReportDef:
    key: str
    title: str
    group: str
    perm: str
    run: Callable[..., Result]
    description: str = ""
    params: tuple[Param, ...] = ()
    # 資料有照部門範圍篩（例如工單、倉庫）；False 代表不分部門，範圍註記會寫全公司
    by_department: bool = False

    def allowed(self, user) -> bool:
        return has_perm(user, "dataio.report.view") and has_perm(user, self.perm)

    def clean_params(self, user, raw: dict) -> dict[str, str]:
        return {p.name: p.clean(user, (raw or {}).get(p.name)) for p in self.params}


_REPORTS: dict[str, ReportDef] = {}


def report(
    key: str, title: str, *, group: str, perm: str, description: str = "", params=(), by_department=False
):
    if group not in GROUP_ORDER:
        raise ValueError(f"報表分組要是 {GROUP_ORDER} 之一：{key}")

    def decorator(fn):
        if key in _REPORTS and _REPORTS[key].run is not fn:
            raise ValueError(f"報表重複宣告：{key}")
        _REPORTS[key] = ReportDef(key, title, group, perm, fn, description, tuple(params), by_department)
        return fn

    return decorator


def all_reports() -> dict[str, ReportDef]:
    return dict(_REPORTS)


def get(key: str) -> ReportDef:
    try:
        return _REPORTS[key]
    except KeyError as exc:
        raise KeyError(f"沒有這張報表：{key}") from exc


def available(user) -> list[ReportDef]:
    order = {g: i for i, g in enumerate(GROUP_ORDER)}
    found = [d for d in _REPORTS.values() if d.allowed(user)]
    return sorted(found, key=lambda d: (order[d.group], d.title))


def grouped(user) -> list[tuple[str, list[ReportDef]]]:
    groups: dict[str, list[ReportDef]] = {}
    for d in available(user):
        groups.setdefault(d.group, []).append(d)
    return list(groups.items())


def run(user, key: str, raw_params: dict | None = None) -> tuple[ReportDef, dict, Result]:
    definition = get(key)
    authorize(user, "dataio.report.view")
    authorize(user, definition.perm)
    params = definition.clean_params(user, raw_params or {})
    return definition, params, definition.run(user, **params)


def to_csv(result: Result) -> bytes:
    """Excel 打開不亂碼：UTF-8 加 BOM。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([label for _, label in result.columns])
    writer.writerows(result.table())
    return ("\ufeff" + buffer.getvalue()).encode()


def params_label(definition: ReportDef, user, params: dict) -> str:
    parts = []
    for p in definition.params:
        labels = dict(p.options(user))
        parts.append(f"{p.label}：{labels.get(params.get(p.name), params.get(p.name))}")
    return "，".join(parts)


SCOPE_LABELS = {"all": "全部部門", "dept_tree": "{dept}和底下的部門", "own_dept": "{dept}"}


def scope_note(user, definition: ReportDef) -> str:
    """這份報表對這個人的資料範圍，問答與報表頁都會寫出來，免得以為看到的是全公司。"""
    if not definition.by_department:
        return "資料範圍：全公司（這份報表不分部門）。"
    if getattr(user, "is_superadmin", False):
        return "資料範圍：全部部門。"
    from backoffice.foundation.accounts.permissions import scope_for

    scope = scope_for(user, definition.perm)
    dept = user.department.name if getattr(user, "department_id", None) else "你的部門"
    sentences = [s for s in definition.description.replace("；", "。").split("。") if s.startswith("只")]
    label = SCOPE_LABELS.get(scope or "", "")
    head = f"資料範圍：{label.format(dept=dept)}。" if label else ""
    return head + "".join(f"{s}。" for s in sentences)
