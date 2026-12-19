from decimal import Decimal

from django import forms
from django.utils import timezone

from backoffice.domain.catalog.models import SKU, Category
from backoffice.domain.customers.models import Customer
from backoffice.domain.customers.segments import CHOICES as SEGMENT_CHOICES
from backoffice.domain.pricing.models import PriceRule
from backoffice.interfaces.web.shared.forms import StyledFormMixin


def _plain(value: Decimal):
    """85.00 → 85、92.50 → 92.5，表單上不要顯示多餘的小數。"""
    return int(value) if value == value.to_integral_value() else value.normalize()


class PriceRuleForm(StyledFormMixin, forms.Form):
    name = forms.CharField(label="名稱", max_length=80, help_text="例如：森野設計年度合約價")
    kind = forms.ChoiceField(label="類型", choices=PriceRule.Kind.choices)
    customer = forms.CharField(
        label="客戶編號",
        required=False,
        help_text="客戶專屬價才要填，例如 C-000015",
        widget=forms.TextInput(attrs={"list": "customer-options", "autocomplete": "off"}),
    )
    tier = forms.ChoiceField(
        label="適用等級", required=False, choices=[("", "請選擇等級"), *Customer.Tier.choices]
    )
    segment = forms.ChoiceField(
        label="適用分群",
        required=False,
        choices=[("", "請選擇分群"), *SEGMENT_CHOICES],
        help_text="套用在目前屬於這個分群的客戶；分群每晚重算，客戶換群後就不再適用",
    )
    discount = forms.DecimalField(
        label="打幾折",
        min_value=Decimal("50"),
        max_value=Decimal("99.5"),
        decimal_places=1,
        help_text="填 85 代表 85 折、9 折請填 90",
        widget=forms.NumberInput(attrs={"step": "0.5", "inputmode": "decimal"}),
    )
    category = forms.ModelChoiceField(
        label="商品分類", queryset=Category.objects.all(), required=False, empty_label="全部商品"
    )
    sku = forms.CharField(
        label="指定 SKU",
        required=False,
        help_text="只適用一個 SKU 時填；會蓋過分類",
        widget=forms.TextInput(attrs={"list": "sku-options", "autocomplete": "off"}),
    )
    min_qty = forms.IntegerField(label="同一品項至少幾件", min_value=1, initial=1)
    starts_at = forms.DateField(
        label="開始日", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
    )
    ends_at = forms.DateField(
        label="結束日（含）",
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    priority = forms.IntegerField(
        label="優先序", min_value=1, max_value=999, initial=100, help_text="數字小的先算"
    )
    stackable = forms.BooleanField(
        label="可以和其他折扣疊加", required=False, help_text="不勾的話，同時符合好幾條只取最優惠的一條"
    )
    note = forms.CharField(label="說明（給核准的人看）", max_length=200, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["starts_at"].initial = timezone.localdate()

    def clean_customer(self):
        value = self.cleaned_data["customer"].strip().upper()
        if not value:
            return None
        customer = Customer.objects.filter(number=value).first()
        if customer is None:
            raise forms.ValidationError("找不到這個客戶編號")
        return customer

    def clean_sku(self):
        value = self.cleaned_data["sku"].strip().upper()
        if not value:
            return None
        sku = SKU.objects.filter(code=value).first()
        if sku is None:
            raise forms.ValidationError("找不到這個 SKU")
        return sku

    def clean(self):
        d = super().clean()
        if d.get("kind") == PriceRule.Kind.CUSTOMER and not d.get("customer"):
            self.add_error("customer", "客戶專屬價要填客戶編號")
        if d.get("kind") == PriceRule.Kind.TIER and not d.get("tier"):
            self.add_error("tier", "等級折扣要選等級")
        if d.get("kind") == PriceRule.Kind.SEGMENT and not d.get("segment"):
            self.add_error("segment", "分群活動要選分群")
        if d.get("kind") == PriceRule.Kind.QUANTITY and (d.get("min_qty") or 1) < 2:
            self.add_error("min_qty", "數量級距至少 2 件")
        if d.get("ends_at") and d.get("starts_at") and d["ends_at"] < d["starts_at"]:
            self.add_error("ends_at", "結束日不能早於開始日")
        return d

    def rule_values(self) -> dict:
        """轉成 service 吃的欄位（日期變成當天 00:00 與結束日隔天 00:00）。"""
        from datetime import datetime, time, timedelta

        d = self.cleaned_data
        tz = timezone.get_current_timezone()
        start = datetime.combine(d["starts_at"], time.min, tzinfo=tz)
        end = (
            datetime.combine(d["ends_at"] + timedelta(days=1), time.min, tzinfo=tz) if d["ends_at"] else None
        )
        return {
            "name": d["name"],
            "kind": d["kind"],
            "percent_off": Decimal("100") - d["discount"],
            "customer": d["customer"],
            "tier": d["tier"] or "",
            "segment": d["segment"] or "",
            "category": d["category"],
            "sku": d["sku"],
            "min_qty": d["min_qty"],
            "starts_at": start,
            "ends_at": end,
            "priority": d["priority"],
            "stackable": d["stackable"],
            "note": d["note"],
        }

    @classmethod
    def initial_for(cls, rule: PriceRule) -> dict:
        from datetime import timedelta

        return {
            "name": rule.name,
            "kind": rule.kind,
            "customer": rule.customer.number if rule.customer_id else "",
            "tier": rule.tier,
            "segment": rule.segment,
            "discount": _plain(Decimal("100") - rule.percent_off),
            "category": rule.category_id,
            "sku": rule.sku.code if rule.sku_id else "",
            "min_qty": rule.min_qty,
            "starts_at": timezone.localdate(rule.starts_at),
            "ends_at": timezone.localdate(rule.ends_at - timedelta(days=1)) if rule.ends_at else None,
            "priority": rule.priority,
            "stackable": rule.stackable,
            "note": rule.note,
        }


class ReasonForm(StyledFormMixin, forms.Form):
    reason = forms.CharField(label="退回原因（建立的人會收到）", max_length=200)
