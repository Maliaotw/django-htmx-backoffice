"""價格規則的建立、送出、核准，與報價試算（為什麼是這個價）。

規則：
- 送出時折扣沒超過門檻就直接生效；超過門檻轉「待核准」並通知有 pricing.rule.approve 的人。
- 核准的人不能是建立的人。改了已生效的規則會回到重新送出（再比一次門檻）。
- 試算：不可疊加的規則只取最優惠的一條；可疊加的依優先序在後面再打折；每一步都記下來給畫面顯示。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from backoffice.foundation.accounts.models import User
from backoffice.foundation.accounts.permissions import authorize, has_perm
from backoffice.foundation.core import audit
from backoffice.foundation.core.exceptions import DomainError, InvalidTransition, StaleVersion
from backoffice.foundation.core.ids import next_number
from backoffice.platform.notifications.services import notify
from backoffice.platform.sysconfig.services import get as setting

from backoffice.domain.customers import segments

from ..models import PriceRule

S = PriceRule.Status
EDITABLE_FIELDS = (
    "name",
    "kind",
    "percent_off",
    "customer",
    "tier",
    "segment",
    "category",
    "sku",
    "min_qty",
    "starts_at",
    "ends_at",
    "priority",
    "stackable",
    "note",
)


def approval_percent() -> Decimal:
    return Decimal(int(setting("pricing.approval_percent")))


def needs_approval(rule: PriceRule) -> bool:
    return Decimal(rule.percent_off) > approval_percent()


def _validate(rule: PriceRule) -> None:
    pct = Decimal(rule.percent_off or 0)
    if not Decimal("0.5") <= pct <= Decimal("50"):
        raise DomainError("折扣要在 0.5% 到 50% 之間（95.5 折到 5 折）")
    if rule.kind == PriceRule.Kind.CUSTOMER and not rule.customer_id:
        raise DomainError("客戶專屬價要選客戶")
    if rule.kind == PriceRule.Kind.TIER and not rule.tier:
        raise DomainError("等級折扣要選等級")
    if rule.kind == PriceRule.Kind.SEGMENT and rule.segment not in segments.BY_KEY:
        raise DomainError("分群活動要選分群")
    if rule.kind != PriceRule.Kind.CUSTOMER:
        rule.customer = None
    if rule.kind != PriceRule.Kind.TIER:
        rule.tier = ""
    if rule.kind != PriceRule.Kind.SEGMENT:
        rule.segment = ""
    if rule.kind == PriceRule.Kind.QUANTITY and rule.min_qty < 2:
        raise DomainError("數量級距至少要 2 件以上")
    if rule.ends_at and rule.starts_at and rule.ends_at <= rule.starts_at:
        raise DomainError("結束時間要晚於開始時間")
    if rule.sku_id and rule.category_id:
        rule.category = None  # 指定 SKU 就不看分類


def _approvers(exclude=None) -> list[User]:
    people = User.objects.filter(kind=User.Kind.STAFF, is_active=True)
    return [p for p in people if has_perm(p, "pricing.rule.approve") and p != exclude]


def _url(rule: PriceRule) -> str:
    return f"/console/pricing/rules/{rule.number}/"


@transaction.atomic
def create_rule(actor, *, submit: bool = True, **values) -> PriceRule:
    authorize(actor, "pricing.rule.edit")
    unknown = set(values) - set(EDITABLE_FIELDS)
    if unknown:
        raise DomainError(f"不能設定的欄位：{'、'.join(sorted(unknown))}")
    rule = PriceRule(number=next_number("PR"), created_by=actor, **values)
    _validate(rule)
    rule.save()
    audit.record(actor, "價格規則.建立", rule, changes={"percent_off": [None, str(rule.percent_off)]})
    if submit:
        rule = submit_rule(actor, rule)
    return rule


def _lock(rule: PriceRule, expected_version=None) -> PriceRule:
    rule = PriceRule.objects.select_for_update().get(pk=rule.pk)
    if expected_version is not None and rule.version != expected_version:
        raise StaleVersion("這條規則剛被別人改過")
    return rule


@transaction.atomic
def update_rule(actor, rule: PriceRule, *, expected_version=None, submit: bool = True, **values) -> PriceRule:
    authorize(actor, "pricing.rule.edit")
    rule = _lock(rule, expected_version)
    if rule.status == S.PENDING:
        raise InvalidTransition("規則在等核准，退回或核准後才能再改")
    changes = {}
    for key, value in values.items():
        if key not in EDITABLE_FIELDS:
            raise DomainError(f"不能修改的欄位：{key}")
        before = getattr(rule, key)
        if before != value:
            changes[key] = [str(before), str(value)]
            setattr(rule, key, value)
    _validate(rule)
    was_active = rule.status == S.ACTIVE
    if changes:
        rule.version += 1
        if was_active:
            rule.status = S.DRAFT  # 改了已生效的規則要重新送出
        rule.save()
        audit.record(actor, "價格規則.修改", rule, changes=changes)
    if submit and rule.status in (S.DRAFT, S.REJECTED, S.DISABLED):
        rule = submit_rule(actor, rule)
    return rule


@transaction.atomic
def submit_rule(actor, rule: PriceRule) -> PriceRule:
    authorize(actor, "pricing.rule.edit")
    rule = _lock(rule)
    if rule.status not in (S.DRAFT, S.REJECTED, S.DISABLED):
        raise InvalidTransition(f"規則是「{rule.get_status_display()}」，不能送出")
    _validate(rule)
    rule.decided_by, rule.decided_at, rule.decision_reason = None, None, ""
    if needs_approval(rule):
        rule.status = S.PENDING
        rule.save()
        audit.record(actor, "價格規則.送核准", rule)
        notify(
            _approvers(exclude=actor),
            "pricing.rule_approval",
            f"價格規則 {rule.number} 等你核准",
            f"{rule.name}：{rule.target_label}，{rule.discount_label}（超過 {approval_percent()}% 門檻）",
            _url(rule),
        )
    else:
        rule.status = S.ACTIVE
        rule.save()
        audit.record(actor, "價格規則.生效", rule, reason=f"折扣沒超過 {approval_percent()}%，不用核准")
    return rule


@transaction.atomic
def approve_rule(actor, rule: PriceRule) -> PriceRule:
    authorize(actor, "pricing.rule.approve")
    rule = _lock(rule)
    if rule.status != S.PENDING:
        raise InvalidTransition("這條規則不在待核准")
    if rule.created_by_id == actor.pk:
        raise DomainError("不能核准自己建立的規則，請另一位主管核准")
    rule.status, rule.decided_by, rule.decided_at = S.ACTIVE, actor, timezone.now()
    rule.version += 1
    rule.save()
    audit.record(actor, "價格規則.核准", rule)
    if rule.created_by_id:
        notify(
            [rule.created_by],
            "pricing.rule_decided",
            f"價格規則 {rule.number} 已核准",
            f"{rule.name} 開始生效",
            _url(rule),
        )
    return rule


@transaction.atomic
def reject_rule(actor, rule: PriceRule, *, reason: str) -> PriceRule:
    authorize(actor, "pricing.rule.approve")
    rule = _lock(rule)
    if rule.status != S.PENDING:
        raise InvalidTransition("這條規則不在待核准")
    if not reason.strip():
        raise DomainError("退回要寫原因")
    rule.status, rule.decided_by, rule.decided_at = S.REJECTED, actor, timezone.now()
    rule.decision_reason = reason.strip()[:200]
    rule.version += 1
    rule.save()
    audit.record(actor, "價格規則.退回", rule, reason=reason)
    if rule.created_by_id:
        notify(
            [rule.created_by],
            "pricing.rule_decided",
            f"價格規則 {rule.number} 被退回",
            reason,
            _url(rule),
        )
    return rule


@transaction.atomic
def disable_rule(actor, rule: PriceRule) -> PriceRule:
    authorize(actor, "pricing.rule.edit")
    rule = _lock(rule)
    if rule.status not in (S.ACTIVE, S.PENDING):
        raise InvalidTransition("只有已核准或待核准的規則可以停用")
    rule.status = S.DISABLED
    rule.version += 1
    rule.save()
    audit.record(actor, "價格規則.停用", rule)
    return rule


# ---------- 報價試算 ----------


@dataclass
class Step:
    rule: PriceRule
    before: Decimal
    after: Decimal

    @property
    def saved(self) -> Decimal:
        return self.before - self.after


@dataclass
class QuoteLine:
    sku: object
    quantity: int
    list_price: Decimal
    unit_price: Decimal
    steps: list[Step] = field(default_factory=list)
    skipped: list[tuple[PriceRule, str]] = field(default_factory=list)

    @property
    def line_total(self) -> Decimal:
        return self.unit_price * self.quantity

    @property
    def list_total(self) -> Decimal:
        return self.list_price * self.quantity

    @property
    def discount(self) -> Decimal:
        return self.list_total - self.line_total

    @property
    def below_cost(self) -> bool:
        cost = getattr(self.sku, "cost", None)
        return bool(cost) and self.unit_price < cost

    def explain(self) -> list[str]:
        """「為什麼是這個價」：給畫面和訂單品項存檔用的一行行說明。"""
        rows = [f"原價 NT${self.list_price:,.0f}"]
        for s in self.steps:
            rows.append(f"{s.rule.name}（{s.rule.discount_label}）→ NT${s.after:,.0f}")
        for rule, why in self.skipped:
            rows.append(f"沒套用「{rule.name}」：{why}")
        return rows


@dataclass
class Quote:
    customer: object
    lines: list[QuoteLine]
    shipping_fee: Decimal
    free_shipping_over: Decimal

    @property
    def list_subtotal(self) -> Decimal:
        return sum((line.list_total for line in self.lines), Decimal("0"))

    @property
    def subtotal(self) -> Decimal:
        return sum((line.line_total for line in self.lines), Decimal("0"))

    @property
    def discount_total(self) -> Decimal:
        return self.list_subtotal - self.subtotal

    @property
    def total(self) -> Decimal:
        return self.subtotal + self.shipping_fee

    @property
    def rules_used(self) -> list[tuple[PriceRule, Decimal]]:
        """每條套用到的規則一共省了多少。"""
        totals: dict = {}
        for line in self.lines:
            for s in line.steps:
                rule, saved = totals.get(s.rule.pk, (s.rule, Decimal("0")))
                totals[s.rule.pk] = (rule, saved + s.saved * line.quantity)
        return list(totals.values())


def _round(value: Decimal) -> Decimal:
    return value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def active_rules(at=None):
    at = at or timezone.now()
    return (
        PriceRule.objects.filter(status=S.ACTIVE, starts_at__lte=at)
        .filter(Q(ends_at__isnull=True) | Q(ends_at__gt=at))
        .select_related("customer", "category", "sku")
    )


def _matches(rule: PriceRule, customer, sku, qty: int) -> str | None:
    """符合就回 None；不符合回原因（只有客戶本來就適用、但商品或數量不符時才值得說）。"""
    if rule.kind == PriceRule.Kind.CUSTOMER and (customer is None or rule.customer_id != customer.pk):
        return "skip"
    if rule.kind == PriceRule.Kind.TIER and (customer is None or rule.tier != customer.tier):
        return "skip"
    if rule.kind == PriceRule.Kind.SEGMENT and (customer is None or rule.segment != customer.segment):
        return "skip"
    if rule.sku_id and rule.sku_id != sku.pk:
        return "skip"
    if rule.category_id and not sku.product.category.path.startswith(rule.category.path):
        return "skip"
    if qty < rule.min_qty:
        return f"同品項要 {rule.min_qty} 件以上，現在 {qty} 件"
    return None


def quote(customer, items, *, at=None, extra_rules=(), exclude=()) -> Quote:
    """items：[(sku, 數量)]。extra_rules：還沒存的規則（規則編輯頁試算用），當成已生效一起算；
    exclude：不要算進去的規則編號（修改既有規則時，用表單上的新內容取代舊的那條）。"""
    rules = [r for r in active_rules(at) if r.number not in set(exclude)] + list(extra_rules)
    rules.sort(key=lambda r: (r.priority, r.number or ""))
    lines = []
    for sku, qty in items:
        qty = int(qty)
        if qty < 1:
            raise DomainError("數量至少 1")
        price = Decimal(sku.list_price)
        line = QuoteLine(sku=sku, quantity=qty, list_price=price, unit_price=price)
        exclusive, stackable = [], []
        for rule in rules:
            why = _matches(rule, customer, sku, qty)
            if why == "skip":
                continue
            if why:
                line.skipped.append((rule, why))
                continue
            (stackable if rule.stackable else exclusive).append(rule)
        if exclusive:
            best = max(exclusive, key=lambda r: (r.percent_off, -r.priority))
            after = _round(price * best.multiplier)
            line.steps.append(Step(best, price, after))
            price = after
            for other in exclusive:
                if other is not best:
                    line.skipped.append((other, f"不可疊加，已經套用更優惠的「{best.name}」"))
        for rule in stackable:
            after = _round(price * rule.multiplier)
            line.steps.append(Step(rule, price, after))
            price = after
        line.unit_price = price
        lines.append(line)
    free_over = Decimal(int(setting("pricing.free_shipping_over")))
    result = Quote(customer, lines, Decimal("0"), free_over)
    if lines and result.subtotal < free_over:
        result.shipping_fee = Decimal(int(setting("pricing.shipping_fee")))
    return result
