import json

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q

from shared.forms import StyledForm, date_widget

from .classification import validate_category
from .models import Department, Direction, OperationKind, Organization
from .scope import (
    actual_pairs,
    current_organizations,
    department_organizations,
    used_tree_ids,
)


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
            if value is not None
            else []
        )
    active = Q(is_active=True)
    if model is Organization:
        active &= Q(pk__in=current_organizations().values("pk"))
    form.fields[field].queryset = model.objects.filter(
        active | Q(pk__in=current)
    ).order_by("name", "pk")


def classification_choices(form, *, filtering=False):
    if "operation_kind" not in form.fields:
        return
    if not filtering:
        catalog_choices(form, "direction", Direction)
        catalog_choices(form, "operation_kind", OperationKind)
    operation = form.fields["operation_kind"]
    operation.required = False
    direction = form.fields["direction"]
    # Варианты обычного select и сведения о родителях берутся из одной выборки.
    # ModelChoiceField сохраняет свою выборку для проверки отправленных ID.
    operation_rows = list(operation.queryset)
    direction_rows = list(direction.queryset)
    for field, rows in ((operation, operation_rows), (direction, direction_rows)):
        field.choices = [
            *([("", field.empty_label)] if field.empty_label is not None else []),
            *(
                (field.prepare_value(row), field.label_from_instance(row))
                for row in rows
            ),
        ]
    operations = [(row.pk, row.code, row.direction_id) for row in operation_rows]
    directions = [(row.pk, row.code, row.allows_direct) for row in direction_rows]
    if not filtering:
        operation.widget.attrs["data-card-codes"] = json.dumps(
            {pk: code for pk, code, _ in operations}
        )
        form.fields["direction"].widget.attrs["data-card-codes"] = json.dumps(
            {pk: code for pk, code, _ in directions}
        )
    operation.widget.attrs["data-classification-parents"] = json.dumps(
        {pk: parent for pk, _, parent in operations}
    )
    form.fields["direction"].widget.attrs["data-direct-directions"] = json.dumps(
        [pk for pk, _, direct in directions if direct]
    )


def validate_classification(form, data):
    if "direction" in data and "operation_kind" in data:
        try:
            retained = (
                bool(form.instance.pk)
                and data["direction"].pk == form.instance.direction_id
                and getattr(data["operation_kind"], "pk", None)
                == form.instance.operation_kind_id
            )
            validate_category(
                data["direction"], data["operation_kind"], retained=retained
            )
        except ValidationError as error:
            form.add_error("operation_kind", error)


def context_choices(form):
    """Текущий состав для новых связей; сохранённый/унаследованный контекст доступен."""
    if "departments" not in form.fields:
        return
    retained = {
        getattr(value, "pk", value) for value in (form.initial.get("departments") or [])
    }
    organizations = {}
    current_orgs = set()
    for org, dept in actual_pairs():
        if org is not None:
            current_orgs.add(org)
        if dept is not None:
            organizations.setdefault(dept, set()).add(org)
    retained_orgs = {
        getattr(value, "pk", value)
        for value in (form.initial.get("organizations") or [])
    }
    form.fields["organizations"].queryset = Organization.objects.filter(
        Q(is_active=True, pk__in=current_orgs) | Q(pk__in=retained_orgs)
    ).order_by("name", "pk")
    form.department_organizations = organizations
    form.retained_departments = retained
    field = form.fields["departments"]
    field.queryset = Department.objects.filter(
        Q(is_active=True, pk__in=organizations) | Q(pk__in=retained)
    ).order_by("name", "pk")
    field.widget.attrs["data-context-organizations"] = json.dumps(
        {
            dept: [org for org in orgs if org is not None]
            for dept, orgs in organizations.items()
        }
    )
    field.widget.attrs["data-context-retained"] = json.dumps(sorted(retained))


def validate_context(form, data):
    if "departments" not in data or "organizations" not in data:
        return
    selected = {org.pk for org in data["organizations"]}
    if selected and any(
        dept.pk not in form.retained_departments
        and not selected.intersection(form.department_organizations.get(dept.pk, ()))
        for dept in data["departments"]
    ):
        raise ValidationError("Подразделение не используется выбранными организациями.")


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
    department = forms.ModelChoiceField(
        label="Подразделение",
        queryset=Department.objects.order_by("name"),
        required=False,
    )
    department_exact = forms.BooleanField(
        label="Только выбранное подразделение", required=False
    )
    period_start = forms.DateField(
        label="Период с", required=False, widget=date_widget()
    )
    period_end = forms.DateField(
        label="Период по", required=False, widget=date_widget()
    )

    context_model = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        classification_choices(self, filtering=True)
        if self.context_model is None:
            return
        direct = set(department_organizations())
        direct.update(
            self.context_model.departments.through.objects.order_by()
            .values_list("department_id", flat=True)
            .distinct()
        )
        field = self.fields["department"]
        self.department_filter_ids = used_tree_ids(direct)
        field.queryset = Department.objects.filter(
            pk__in=self.department_filter_ids
        ).order_by("name", "pk")

    def clean(self):
        data = super().clean()
        direction, operation = data.get("direction"), data.get("operation_kind")
        if (
            direction
            and operation
            and (direction.allows_direct or operation.direction_id != direction.pk)
        ):
            self.add_error("operation_kind", "Вид операции не относится к направлению.")
        start, end = data.get("period_start"), data.get("period_end")
        if start and end and start > end:
            self.add_error(
                "period_end", "Окончание периода не может быть раньше начала."
            )
        return data


def clean_name_fields(data, form, extra):
    names = (
        "direction",
        "organizations",
        "departments",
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
    validate_context(form, cleaned)
    if "operation_kind" in cleaned:
        validate_category(cleaned["direction"], cleaned["operation_kind"])
    start, end = cleaned["period_start"], cleaned["period_end"]
    if bool(start) != bool(end) or (start and start > end):
        raise ValidationError("Неполный период")
    return cleaned
