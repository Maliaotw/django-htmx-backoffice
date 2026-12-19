from decimal import Decimal

from django import forms

from backoffice.domain.catalog.models import SKU, Category
from backoffice.interfaces.web.shared.forms import StyledFormMixin


def _leaf_categories():
    return Category.objects.filter(children__isnull=True).select_related("parent")


class ProductCreateForm(StyledFormMixin, forms.Form):
    code = forms.CharField(label="商品代碼", max_length=40, help_text="例如 AP-TEE-099，建立後不能改")
    name = forms.CharField(label="名稱", max_length=200)
    category = forms.ModelChoiceField(
        label="分類", queryset=Category.objects.none(), empty_label="請選擇分類"
    )
    list_price = forms.DecimalField(label="售價（元）", min_value=Decimal("1"), decimal_places=0)
    cost = forms.DecimalField(label="成本（元）", min_value=Decimal("0"), decimal_places=0, required=False)

    def __init__(self, *args, can_view_cost=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = _leaf_categories()
        self.fields["category"].label_from_instance = lambda c: (
            f"{c.parent.name} › {c.name}" if c.parent_id else c.name
        )
        if not can_view_cost:
            del self.fields["cost"]


class SkuEditForm(StyledFormMixin, forms.Form):
    name = forms.CharField(label="商品名稱", max_length=200)
    category = forms.ModelChoiceField(
        label="分類", queryset=Category.objects.none(), empty_label="請選擇分類"
    )
    list_price = forms.DecimalField(label="售價（元）", min_value=Decimal("1"), decimal_places=2)
    cost = forms.DecimalField(label="成本（元）", min_value=Decimal("0"), decimal_places=2)
    status = forms.ChoiceField(label="狀態", choices=SKU.Status.choices)
    barcode = forms.CharField(label="條碼", max_length=32, required=False)

    def __init__(self, *args, can_view_cost=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = _leaf_categories()
        self.fields["category"].label_from_instance = lambda c: (
            f"{c.parent.name} › {c.name}" if c.parent_id else c.name
        )
        if not can_view_cost:
            del self.fields["cost"]
