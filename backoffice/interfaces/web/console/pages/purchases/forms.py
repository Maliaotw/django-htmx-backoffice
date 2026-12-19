from django import forms

from backoffice.domain.catalog.models import Supplier
from backoffice.interfaces.web.shared.forms import StyledFormMixin


class PurchaseHeaderForm(StyledFormMixin, forms.Form):
    supplier = forms.ModelChoiceField(
        label="供應商", queryset=Supplier.objects.none(), empty_label="請選擇供應商"
    )
    warehouse = forms.ChoiceField(label="入庫倉")
    expected_at = forms.DateField(
        label="預計到貨",
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        help_text="空白就用供應商的平均交期",
    )
    note = forms.CharField(label="備註", max_length=200, required=False)

    def __init__(self, *args, warehouses=(), suppliers=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["supplier"].queryset = suppliers if suppliers is not None else Supplier.objects.none()
        self.fields["warehouse"].choices = [(w.code, w.name) for w in warehouses]


class CancelForm(StyledFormMixin, forms.Form):
    reason = forms.CharField(label="取消原因", max_length=200)
