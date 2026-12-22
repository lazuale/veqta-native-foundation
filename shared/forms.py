import json

from django import forms
from django.utils.crypto import constant_time_compare, salted_hmac

from .changes import canonical_value


def initial_values(form, names):
    """Снимок именно исходных значений, показанных при редактировании."""
    return {name: canonical_value(form.initial[name]) for name in names}


def bind_edit_token(form, obj, values, *, state=None):
    """Подписывает снимок именно показанных реквизитов; POST сверяется под блокировкой."""
    payload = json.dumps(
        {
            "model": obj._meta.label_lower,
            "pk": obj.pk,
            "state": state,
            "values": values,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    token = salted_hmac("veqta.edit-form.v1", payload, algorithm="sha256").hexdigest()
    form.fields["edit_token"] = forms.CharField(widget=forms.HiddenInput)
    form.initial["edit_token"] = token
    return not form.is_bound or constant_time_compare(
        form.data.get("edit_token", ""), token
    )


class BootstrapBoundField(forms.BoundField):
    def build_widget_attrs(self, attrs, widget=None):
        widget = widget or self.field.widget
        attrs = super().build_widget_attrs(attrs, widget)
        if attrs.get("aria-invalid") == "true":
            classes = attrs.get("class", widget.attrs.get("class", ""))
            attrs["class"] = f"{classes} is-invalid".strip()
        return attrs


class StyledForm:
    """Только оформление обычных полей Django средствами Bootstrap."""

    bound_field_class = BootstrapBoundField

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if field.widget.is_hidden:
                continue
            if isinstance(
                field.widget, (forms.CheckboxInput, forms.CheckboxSelectMultiple)
            ):
                field.widget.attrs.setdefault("class", "form-check-input")
            elif isinstance(field.widget, forms.Select):
                field.widget.attrs.setdefault("class", "form-select")
                if isinstance(field, forms.ModelChoiceField):
                    field.widget.attrs["data-searchable-select"] = "true"
            else:
                field.widget.attrs.setdefault("class", "form-control")
            if isinstance(field.widget, forms.Textarea):
                field.widget.attrs["rows"] = 3


def date_widget():
    return forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "lang": "ru-RU"})


def datetime_widget():
    return forms.DateTimeInput(
        format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local", "lang": "ru-RU"}
    )
