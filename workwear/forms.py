import re

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from catalogs.models import Organization, WorkwearItem

from .models import WorkwearRequest
from .services import eligible


class IdListField(forms.CharField):
    """Одна обычная строка формы вместо тысячи отдельных POST-полей."""

    def clean(self, value):
        value = super().clean(value)
        if not value:
            return set()
        values = value.split(",")
        if any(not re.fullmatch(r"[1-9][0-9]{0,18}", part) for part in values):
            raise ValidationError("Некорректный выбор.")
        ids = {int(part) for part in values}
        if any(pk > 9223372036854775807 for pk in ids):
            raise ValidationError("Некорректный идентификатор.")
        return ids


class RequestForm(forms.ModelForm):
    class Meta:
        model = WorkwearRequest
        fields = ["organization"]
        widgets = {
            "organization": forms.Select(
                attrs={"class": "form-select", "data-searchable-select": ""}
            )
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["organization"].queryset = Organization.objects.filter(
            is_active=True
        ).order_by("name")


class SelectionForm(forms.Form):
    employee_ids = IdListField(
        required=False, max_length=200000, widget=forms.HiddenInput
    )
    paste = forms.CharField(
        label="Вставить ФИО или табельные номера",
        required=False,
        max_length=200000,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 4}),
    )
    group = forms.BooleanField(
        label="Добавить сотрудников по выбранным фильтрам",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    position = forms.ChoiceField(
        label="Должность",
        required=False,
        widget=forms.Select(
            attrs={"class": "form-select", "data-searchable-select": ""}
        ),
    )
    department = forms.ChoiceField(
        label="Подразделение",
        required=False,
        widget=forms.Select(
            attrs={"class": "form-select", "data-searchable-select": ""}
        ),
    )
    items = forms.ModelMultipleChoiceField(
        label="Позиции СИЗ",
        queryset=WorkwearItem.objects.none(),
        widget=forms.SelectMultiple(
            attrs={"class": "form-select", "data-searchable-select": ""}
        ),
    )

    def __init__(self, *args, req, **kwargs):
        super().__init__(*args, **kwargs)
        people = eligible(req)
        for name, field in (
            ("position", "position_name"),
            ("department", "department_name"),
        ):
            values = (
                people.exclude(**{field: ""})
                .order_by(field)
                .values_list(field, flat=True)
                .distinct()
            )
            self.fields[name].choices = [("", "Все")] + [
                (value, value) for value in values
            ]
        self.fields["items"].queryset = WorkwearItem.objects.filter(is_active=True)

    def clean(self):
        data = super().clean()
        if not (data.get("employee_ids") or data.get("paste") or data.get("group")):
            raise ValidationError(
                "Выберите сотрудников, вставьте список или включите групповой подбор."
            )
        return data


class AddForm(forms.Form):
    employee_ids = IdListField(
        required=False, max_length=200000, widget=forms.HiddenInput
    )
    resolved_ids = IdListField(
        required=False, max_length=200000, widget=forms.HiddenInput
    )
    items = forms.ModelMultipleChoiceField(
        queryset=WorkwearItem.objects.none(), widget=forms.MultipleHiddenInput
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["items"].queryset = WorkwearItem.objects.filter(is_active=True)


class RemoveForm(forms.Form):
    employee_ids = IdListField(
        required=False, max_length=200000, widget=forms.HiddenInput
    )
    all_employees = forms.BooleanField(
        label="Все сотрудники заявки",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    items = forms.ModelMultipleChoiceField(
        label="Убрать позиции",
        required=False,
        queryset=WorkwearItem.objects.all(),
        widget=forms.SelectMultiple(
            attrs={"class": "form-select", "data-searchable-select": ""}
        ),
    )
    all_items = forms.BooleanField(
        label="Убрать все позиции выбранных сотрудников",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def __init__(self, *args, req, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["items"].queryset = WorkwearItem.objects.filter(
            workwearline__request=req
        ).distinct()


class RegistrationForm(forms.Form):
    request_date = forms.DateField(
        label="Дата заявки",
        widget=forms.DateInput(
            attrs={"type": "date", "class": "form-control"}, format="%Y-%m-%d"
        ),
    )

    def clean_request_date(self):
        value = self.cleaned_data["request_date"]
        if value > timezone.localdate():
            raise ValidationError("Дата заявки не может быть в будущем.")
        return value


class RegistryFilter(forms.Form):
    organization = forms.ModelChoiceField(
        label="Организация",
        required=False,
        queryset=Organization.objects.all().order_by("name"),
        widget=forms.Select(
            attrs={"class": "form-select", "data-searchable-select": ""}
        ),
    )
    status = forms.ChoiceField(
        label="Состояние",
        required=False,
        choices=[
            ("", "Все"),
            ("draft", "Черновики"),
            ("registered", "Зарегистрированные"),
        ],
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    q = forms.CharField(
        label="Сотрудник или № заявки",
        required=False,
        max_length=200,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
