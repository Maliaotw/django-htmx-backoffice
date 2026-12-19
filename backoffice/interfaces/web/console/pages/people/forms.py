from django import forms

from backoffice.foundation.accounts.models import Department, Role, User
from backoffice.interfaces.web.shared.forms import StyledFormMixin


class StaffForm(StyledFormMixin, forms.Form):
    name = forms.CharField(label="姓名", max_length=100)
    email = forms.EmailField(label="Email")
    department = forms.ModelChoiceField(
        label="部門", queryset=Department.objects.all(), required=False, empty_label="（未指定）"
    )
    roles = forms.ModelMultipleChoiceField(
        label="角色",
        queryset=Role.objects.filter(identity="console"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args, instance: User | None = None, **kwargs):
        self.instance = instance
        if instance is not None and "initial" not in kwargs:
            kwargs["initial"] = {
                "name": instance.name,
                "email": instance.email,
                "department": instance.department_id,
                "roles": list(instance.roles.values_list("pk", flat=True)),
            }
        super().__init__(*args, **kwargs)

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        qs = User.objects.filter(email=email)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("這個 Email 已經有人使用")
        return email
