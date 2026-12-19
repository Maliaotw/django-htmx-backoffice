from django import forms

from backoffice.domain.inventory.models import StockMovement
from backoffice.interfaces.web.shared.forms import StyledFormMixin


class AdjustForm(StyledFormMixin, forms.Form):
    direction = forms.ChoiceField(label="增減", choices=[("in", "增加"), ("out", "減少")], initial="out")
    quantity = forms.IntegerField(label="數量", min_value=1)
    reason = forms.ChoiceField(label="原因", choices=[("", "請選擇"), *StockMovement.Reason.choices])
    note = forms.CharField(label="備註", max_length=200, required=False, help_text="原因選「其他」時必填")

    def signed_quantity(self) -> int:
        q = self.cleaned_data["quantity"]
        return q if self.cleaned_data["direction"] == "in" else -q


class SafetyStockForm(StyledFormMixin, forms.Form):
    safety_stock = forms.IntegerField(
        label="安全庫存", min_value=0, max_value=100_000, help_text="可用低於這個數字，每天早上通知倉管與採購"
    )


class TransferForm(StyledFormMixin, forms.Form):
    target = forms.ChoiceField(label="轉入倉庫")
    quantity = forms.IntegerField(label="數量", min_value=1)
    note = forms.CharField(label="備註", max_length=200, required=False)

    def __init__(self, *args, targets=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["target"].choices = [(w.code, w.name) for w in targets]
