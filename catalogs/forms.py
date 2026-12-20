from django import forms
from django.db.models import Q

from shared.forms import StyledForm, date_widget

from .models import Direction, Organization, Site


def catalog_choices(form, field, model):
    """Активные значения справочника и уже выбранные значения существующего объекта."""
    if field not in form.fields:
        return
    current = []
    if form.instance.pk:
        value = getattr(form.instance, field)
        current = (
            list(value.values_list("pk", flat=True))
            if hasattr(value, "all")
            else [value.pk]
        )
    form.fields[field].queryset = model.objects.filter(
        Q(is_active=True) | Q(pk__in=current)
    ).order_by("name", "pk")


class FilterForm(StyledForm, forms.Form):
    """Общие GET-фильтры реестров; новые записи через эту форму не создаются."""

    q = forms.CharField(label="Поиск", required=False, max_length=200)
    direction = forms.ModelChoiceField(
        label="Направление", queryset=Direction.objects.order_by("name"), required=False
    )
    organization = forms.ModelChoiceField(
        label="Организация",
        queryset=Organization.objects.order_by("name"),
        required=False,
    )
    site = forms.ModelChoiceField(
        label="Участок", queryset=Site.objects.order_by("name"), required=False
    )
    period_start = forms.DateField(
        label="Период с", required=False, widget=date_widget()
    )
    period_end = forms.DateField(
        label="Период по", required=False, widget=date_widget()
    )

    def clean(self):
        data = super().clean()
        start, end = data.get("period_start"), data.get("period_end")
        if start and end and start > end:
            self.add_error(
                "period_end", "Окончание периода не может быть раньше начала."
            )
        return data
