from django import forms


class StyledFormMixin:
    """幫 widget 加上 DaisyUI 樣式與無障礙屬性，表單不用各自寫 class。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            w = field.widget
            if isinstance(w, forms.CheckboxSelectMultiple | forms.RadioSelect):
                w.attrs.setdefault("class", "checkbox checkbox-sm")
            elif isinstance(w, forms.CheckboxInput):
                w.attrs.setdefault("class", "checkbox")
            elif isinstance(w, forms.Select):
                w.attrs.setdefault("class", "select w-full")
            elif isinstance(w, forms.Textarea):
                w.attrs.setdefault("class", "textarea w-full")
            else:
                w.attrs.setdefault("class", "input w-full")
            if field.help_text:
                w.attrs.setdefault("aria-describedby", f"id_{name}_help")
            if self.is_bound and name in self.errors:
                w.attrs["aria-invalid"] = "true"
