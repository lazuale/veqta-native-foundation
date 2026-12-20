from datetime import UTC, datetime

from django import forms
from django.core.exceptions import ValidationError


class StyledForm:
    """Только оформление обычных полей Django средствами Bootstrap."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field.widget, forms.HiddenInput):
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


def clean_name_fields(data, form, extra):
    names = (
        "direction",
        "organizations",
        "sites",
        "period_start",
        "period_end",
        *extra,
    )
    cleaned = {}
    for name in names:
        field = form.fields[name]
        value = (
            data.getlist(name)
            if isinstance(field, forms.ModelMultipleChoiceField)
            else data.get(name)
        )
        cleaned[name] = field.clean(value)
    start, end = cleaned["period_start"], cleaned["period_end"]
    if bool(start) != bool(end) or (start and start > end):
        raise ValidationError("Неполный период")
    return cleaned


def current_values(obj, names):
    """Снимок реквизитов для журнала изменений: ID, даты и моменты в UTC."""
    values = {}
    for name in names:
        value = getattr(obj, name)
        if hasattr(value, "all"):
            values[name] = sorted(value.values_list("pk", flat=True))
        elif hasattr(value, "pk"):
            values[name] = value.pk
        elif isinstance(value, datetime):
            values[name] = value.astimezone(UTC).isoformat()
        elif hasattr(value, "isoformat"):
            values[name] = value.isoformat()
        else:
            values[name] = value
    return values


def changed_values(before, after):
    """В историю попадают только изменившиеся поля в формате before/after."""
    return {
        name: {"before": before[name], "after": value}
        for name, value in after.items()
        if before[name] != value
    }
