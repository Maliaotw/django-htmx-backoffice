from django import forms

from backoffice.domain.aftersales.models import Ticket
from backoffice.interfaces.web.shared.forms import StyledFormMixin


class TicketCreateForm(StyledFormMixin, forms.Form):
    type = forms.ChoiceField(label="類型", choices=Ticket.Type.choices)
    subject = forms.CharField(label="主旨", max_length=120)
    description = forms.CharField(label="說明", widget=forms.Textarea(attrs={"rows": 4}), max_length=2000)
    lines = forms.MultipleChoiceField(
        label="品項（退換貨要選）", required=False, widget=forms.CheckboxSelectMultiple
    )

    def __init__(self, *args, order=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.order = order
        self.fields["lines"].choices = [
            (str(line.pk), f"{line.product_name}（{line.options_label or '單一規格'}）× {line.quantity}")
            for line in (order.lines.all() if order else [])
        ]


class ReasonForm(StyledFormMixin, forms.Form):
    reason = forms.CharField(label="原因", widget=forms.Textarea(attrs={"rows": 3}), max_length=1000)

    def __init__(self, *args, required=True, label="原因", help_text="", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reason"].required = required
        self.fields["reason"].label = label
        self.fields["reason"].help_text = help_text
