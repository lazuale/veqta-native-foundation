import re

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from catalogs.forms import catalog_choices
from catalogs.models import Department, Organization, WorkwearItem
from catalogs.scope import used_tree_ids
from shared.forms import StyledForm, date_widget

from .models import WorkwearLine, WorkwearRequest
from .queries import eligible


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


class RequestForm(StyledForm, forms.ModelForm):
    class Meta:
        model = WorkwearRequest
        fields = ["organization"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        catalog_choices(self, "organization", Organization)


class SelectionForm(StyledForm, forms.Form):
    employee_ids = IdListField(
        required=False, max_length=200000, widget=forms.HiddenInput
    )
    excluded_ids = IdListField(
        required=False, max_length=200000, widget=forms.HiddenInput
    )
    resolved_ids = IdListField(
        required=False, max_length=200000, widget=forms.HiddenInput
    )
    paste = forms.CharField(
        label="Вставить ФИО или табельные номера",
        required=False,
        max_length=200000,
        widget=forms.Textarea,
    )
    group = forms.BooleanField(
        label="Добавить сотрудников по выбранным фильтрам",
        required=False,
    )
    position = forms.ChoiceField(
        label="Должность",
        required=False,
        widget=forms.Select(attrs={"data-searchable-select": "always"}),
    )
    department = forms.ChoiceField(
        label="Подразделение",
        required=False,
        widget=forms.Select(attrs={"data-searchable-select": "always"}),
    )
    items = forms.ModelMultipleChoiceField(
        label="Позиции СИЗ",
        required=False,
        queryset=WorkwearItem.objects.none(),
    )

    def __init__(self, *args, req, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["paste"].widget.attrs["rows"] = 4
        people = eligible(req)
        positions = (
            people.exclude(position_id=None)
            .order_by("position__name", "position_id")
            .values_list("position_id", "position__name")
            .distinct()
        )
        direct = (
            people.exclude(department_id=None)
            .order_by()
            .values_list("department_id", flat=True)
            .distinct()
        )
        departments = (
            Department.objects.filter(pk__in=used_tree_ids(direct))
            .order_by("name", "pk")
            .values_list("pk", "name")
        )
        self.fields["position"].choices = [("", "Все")] + [
            (str(pk), label) for pk, label in positions
        ]
        self.fields["department"].choices = [("", "Все")] + [
            (str(pk), label) for pk, label in departments
        ]
        self.fields["items"].queryset = WorkwearItem.objects.filter(is_active=True)

    def clean(self):
        data = super().clean()
        if not (data.get("employee_ids") or data.get("paste") or data.get("group")):
            raise ValidationError(
                "Выберите сотрудников, вставьте список или включите групповой подбор."
            )
        return data


class AddForm(StyledForm, forms.Form):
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


class RemoveForm(StyledForm, forms.Form):
    employee_ids = IdListField(
        required=False, max_length=200000, widget=forms.HiddenInput
    )
    all_employees = forms.BooleanField(
        label="Все сотрудники заявки",
        required=False,
    )
    items = forms.ModelMultipleChoiceField(
        label="Убрать позиции",
        required=False,
        queryset=WorkwearItem.objects.all(),
    )
    all_items = forms.BooleanField(
        label="Убрать все позиции выбранных сотрудников",
        required=False,
    )

    def __init__(self, *args, req, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["items"].queryset = WorkwearItem.objects.filter(
            workwearline__request=req
        ).distinct()


class RegistrationForm(StyledForm, forms.Form):
    request_date = forms.DateField(
        label="Дата заявки",
        widget=date_widget(),
    )

    def clean_request_date(self):
        value = self.cleaned_data["request_date"]
        if value > timezone.localdate():
            raise ValidationError("Дата заявки не может быть в будущем.")
        return value


class RegistryFilter(StyledForm, forms.Form):
    organization = forms.ModelChoiceField(
        label="Организация",
        required=False,
        queryset=Organization.objects.all().order_by("name"),
        empty_label="Все организации",
    )
    status = forms.ChoiceField(
        label="Состояние",
        required=False,
        choices=[
            ("", "Все состояния"),
            ("draft", "Черновики"),
            ("registered", "Зарегистрированные"),
        ],
    )
    q = forms.CharField(
        label="Сотрудник, табельный номер или № заявки",
        required=False,
        max_length=200,
        widget=forms.TextInput(
            attrs={
                "type": "search",
                "placeholder": "Сотрудник, табельный номер или № заявки",
                "class": "form-control border-start-0",
            }
        ),
    )


class CorrectionForm(forms.ModelForm):
    class Meta:
        model = WorkwearRequest
        fields = ("request_date",)

    def clean_request_date(self):
        value = self.cleaned_data["request_date"]
        if not value or value > timezone.localdate():
            raise forms.ValidationError(
                "Укажите фактическую дату заявки не позже сегодняшней."
            )
        return value


class LineCorrectionForm(forms.ModelForm):
    """Факт из истории исправляется независимо от текущей кадровой выгрузки."""

    class Meta:
        model = WorkwearLine
        fields = ("request", "employee", "item")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "request" in self.fields:
            self.fields["request"].queryset = WorkwearRequest.objects.filter(
                registered_at__isnull=False
            )

    def clean(self):
        data = super().clean()
        req = self.instance.request if self.instance.pk else data.get("request")
        employee, item = data.get("employee"), data.get("item")
        if not req or not employee or not item:
            return data
        if employee.organization_id != req.organization_id:
            self.add_error(
                "employee", "Сотрудник должен принадлежать организации заявки."
            )
        # На форме коррекции заявка readonly: штатная проверка UNIQUE исключает это поле.
        if (
            WorkwearLine.objects.filter(request=req, employee=employee, item=item)
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            raise ValidationError("Эта позиция для сотрудника уже есть в заявке.")
        return data
