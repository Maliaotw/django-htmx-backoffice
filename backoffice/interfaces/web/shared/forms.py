from typing import cast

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

    def full_clean(self):
        # 驗證完才標 aria-invalid；不能在 __init__ 裡讀 self.errors，否則子類別之後才設定的
        # choices／queryset 還沒生效就先驗證了（錯誤會被快取）
        super().full_clean()
        for name in self._errors or {}:
            if name in self.fields:
                attrs = self.fields[name].widget.attrs
                attrs["aria-invalid"] = "true"
                # 錯誤訊息的 id 跟 cotton/field.html 一致，聚焦時螢幕閱讀器會連說明和錯誤一起念
                error_id = f"{cast(forms.BaseForm, self)[name].auto_id}_error"
                described = attrs.get("aria-describedby", "").split()
                if error_id not in described:
                    attrs["aria-describedby"] = " ".join([*described, error_id])
