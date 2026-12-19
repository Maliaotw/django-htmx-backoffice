from django import forms

from backoffice.domain.catalog.models import Category
from backoffice.interfaces.web.shared.forms import StyledFormMixin


class StockCountCreateForm(StyledFormMixin, forms.Form):
    warehouse = forms.ChoiceField(label="倉庫")
    category = forms.ModelChoiceField(
        label="分類",
        queryset=Category.objects.all(),
        required=False,
        empty_label="全部分類",
        help_text="只盤這個分類（含子分類）的商品；空白就是整個倉庫",
    )
    note = forms.CharField(label="備註", max_length=200, required=False)

    def __init__(self, *args, warehouses=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["warehouse"].choices = [(w.code, w.name) for w in warehouses]
        self.fields["category"].label_from_instance = lambda c: ("　" if c.parent_id else "") + c.name


class ReasonForm(StyledFormMixin, forms.Form):
    reason = forms.CharField(label="原因", max_length=200)


class OptionalReasonForm(StyledFormMixin, forms.Form):
    reason = forms.CharField(label="原因", max_length=200, required=False)
