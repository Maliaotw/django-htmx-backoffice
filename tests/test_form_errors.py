"""表單錯誤的無障礙：錯誤欄位標 aria-invalid，aria-describedby 連到說明和錯誤訊息。"""

from django import forms

from backoffice.interfaces.web.shared.forms import StyledFormMixin


class SampleForm(StyledFormMixin, forms.Form):
    name = forms.CharField(label="名稱", help_text="店內看得到的名稱")
    qty = forms.IntegerField(label="數量", min_value=1)


def test_invalid_field_points_to_its_error_message():
    form = SampleForm(data={"name": "", "qty": "0"})
    assert not form.is_valid()
    name = str(form["name"])
    assert 'aria-invalid="true"' in name
    assert 'aria-describedby="id_name_help id_name_error"' in name
    qty = str(form["qty"])
    assert 'aria-describedby="id_qty_error"' in qty


def test_valid_form_has_no_error_attributes():
    form = SampleForm(data={"name": "晴木", "qty": "2"})
    assert form.is_valid()
    assert "aria-invalid" not in str(form["name"]) and "_error" not in str(form["qty"])


def test_validating_twice_does_not_repeat_the_error_id():
    form = SampleForm(data={"name": "", "qty": "0"})
    form.full_clean()
    form.full_clean()
    assert str(form["name"]).count("id_name_error") == 1
