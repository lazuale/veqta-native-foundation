"""Правила ввода для форм работ и документов, без записи в БД."""

import json

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.urls import reverse

from .card_criteria import (
    ACTIONS,
    SUBJECT_CHOICES,
    SUBJECTS,
    Action,
    Discrepancy,
    Origin,
    System,
    leaf_code,
)
from .card_labels import address_label
from .card_payload import validate_payload
from .card_snapshot import normalize_payload, snapshot
from .models import Department, Employee, Equipment, Organization

ADDRESS_FORBIDDEN_LEAVES = ("admission_suspension", "incidents")

CARD_GROUPS = (
    ("document", ("file", "document_kind", "document_date")),
    (
        "classification",
        (
            "direction",
            "operation_kind",
            "card_action",
            "card_subjects",
            "card_confirm_subjects",
            "card_systems",
            "card_confirm_systems",
            "card_discrepancies",
            "card_confirm_discrepancies",
            "card_effective_on",
        ),
    ),
    ("scope", ("organizations", "departments")),
    ("period", ("period_start", "period_end")),
)
CARD_FIELDS = {
    "card_subjects",
    "card_action",
    "card_systems",
    "card_discrepancies",
    "card_effective_on",
    "card_employees",
    "card_equipment",
    "card_present",
    "card_confirm_subjects",
    "card_confirm_systems",
    "card_confirm_discrepancies",
}


def configure_card(form, user, *, document=False, previous_context=None):
    instance = form.instance
    old = (
        snapshot(instance, document=document)
        if instance.pk
        else (previous_context or {})
    )
    form.card_before = old
    field_map = {code: [value for value, _ in rows] for code, rows in SUBJECTS.items()}
    form.fields["card_subjects"] = forms.MultipleChoiceField(
        label="Предмет",
        choices=SUBJECT_CHOICES,
        required=False,
        widget=forms.SelectMultiple(
            attrs={
                "class": "form-select",
                "data-card-policy": json.dumps(field_map),
                "data-searchable-select": "always",
            }
        ),
    )
    form.initial["card_subjects"] = [row["code"] for row in old.get("subjects", [])]
    if document:
        _configure_confirmation_fields(form, old)
    else:
        _configure_work_fields(form, old)
    form.fields["card_systems"] = forms.ChoiceField(
        label="Система",
        choices=[("", "—"), *System.choices],
        required=False,
        widget=forms.Select(
            attrs={
                "class": "form-select",
                "data-card-leaf": "timesheet_operations",
                "data-searchable-select": "always",
            }
        ),
    )
    form.initial["card_systems"] = old.get("systems")
    form.fields["card_discrepancies"] = forms.MultipleChoiceField(
        label="Характер расхождения",
        choices=Discrepancy.choices,
        required=False,
        widget=forms.SelectMultiple(
            attrs={
                "class": "form-select",
                "data-card-leaf": "passages_shipments",
                "data-searchable-select": "always",
            }
        ),
    )
    form.initial["card_discrepancies"] = old.get("discrepancies", [])
    _configure_address_fields(form, user, old, document=document)
    # Браузер получает подписи существующих вариантов только при наличии прав.
    form.fields["card_present"] = forms.BooleanField(
        required=False, widget=forms.HiddenInput
    )
    form.initial["card_present"] = True
    form.card_document = document
    form.card_user = user
    form.card_groups = CARD_GROUPS
    form.card_grouped_names = {name for _, names in CARD_GROUPS for name in names}
    form.order_fields([name for _, names in CARD_GROUPS for name in names])


def _configure_confirmation_fields(form, old):
    inherited = {
        row["code"]
        for row in old.get("subjects", [])
        if row["origin"] == Origin.CONTEXT
    }
    if inherited:
        form.fields["card_confirm_subjects"] = forms.MultipleChoiceField(
            label="Подтвердить предметы по содержанию документа",
            required=False,
            choices=[
                (code, label) for code, label in SUBJECT_CHOICES if code in inherited
            ],
            widget=forms.CheckboxSelectMultiple,
        )
    for key, label in (
        ("systems", "Подтверждаю систему"),
        ("discrepancies", "Подтверждаю расхождения"),
    ):
        if old.get(key + "_origin") == Origin.CONTEXT:
            form.fields["card_confirm_" + key] = forms.BooleanField(
                label=label,
                required=False,
                widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
            )


def _configure_work_fields(form, old):
    form.fields["card_action"] = forms.ChoiceField(
        label="Действие",
        choices=[("", "—"), *Action.choices],
        required=False,
        widget=forms.Select(
            attrs={
                "class": "form-select",
                "data-card-policy": json.dumps(ACTIONS),
                "data-searchable-select": "always",
            }
        ),
    )
    form.initial["card_action"] = old.get("action")
    form.fields["card_effective_on"] = forms.DateField(
        label="Дата кадрового действия",
        required=False,
        widget=forms.DateInput(
            attrs={
                "type": "date",
                "class": "form-control",
                "data-card-leaf": "personnel_operations",
            }
        ),
    )
    form.initial["card_effective_on"] = old.get("personnel_effective_on")


def _configure_address_fields(form, user, old, *, document):
    for collection, model, label in (
        ("employees", Employee, "Сотрудники"),
        ("equipment", Equipment, "Техника"),
    ):
        if user is None or not user.has_perm("catalogs.view_" + model._meta.model_name):
            continue
        field = forms.JSONField(
            label=label,
            required=False,
            widget=forms.HiddenInput(
                attrs={
                    "data-card-address": collection,
                    "data-card-search-url": reverse(
                        "card_address_options", args=[collection]
                    ),
                    "data-card-forbidden": json.dumps(ADDRESS_FORBIDDEN_LEAVES),
                    "data-card-document": "1" if document else "0",
                }
            ),
        )
        form.fields["card_" + collection] = field
        form.initial["card_" + collection] = old.get(collection, [])
        retained = {row["object_id"] for row in old.get(collection, [])}
        submitted = submitted_address_ids(form, field, "card_" + collection)
        labels = {
            obj.pk: address_label(obj)
            for obj in model.objects.filter(
                Q(pk__in=retained) | Q(pk__in=submitted, is_active=True)
            ).select_related("organization")
        }
        field.widget.attrs["data-card-labels"] = json.dumps(labels, ensure_ascii=False)


def submitted_address_ids(form, field, name):
    """Возвращает только подписи; не заменяет проверку отправленных данных."""
    if not form.is_bound:
        return set()
    try:
        rows = field.to_python(form.data.get(form.add_prefix(name)))
    except ValidationError:
        return set()
    if not isinstance(rows, list) or len(rows) > 1000:
        return set()
    return {
        row["object_id"]
        for row in rows
        if isinstance(row, dict)
        and type(row.get("object_id")) is int
        and 0 < row["object_id"] <= 2**63 - 1
    }


def _clean_address_rows(form, collection, old, data):
    key = "card_" + collection
    if key not in form.fields:
        if form.add_prefix(key) in form.data:
            raise ValidationError("Нет доступа к объектам учёта.")
        return old.get(collection, [])
    # Отправка формы P1 должна сохранять существующие данные, а не очищать их молча.
    if form.add_prefix(key) not in form.data:
        return old.get(collection, [])
    rows = data.get(key) or []
    if not isinstance(rows, list) or len(rows) > 1000:
        raise ValidationError("Некорректный список объектов.")
    allowed = {
        "object_id",
        "organization_at_id",
        "department_at_id",
        "affiliation_on",
        "period_start",
        "period_end",
        "origin",
        "subjects",
    }
    old_ids = {row["object_id"] for row in old.get(collection, [])}
    model = Employee if collection == "employees" else Equipment
    new_ids = set()
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) - allowed
            or type(row.get("object_id")) is not int
            or not isinstance(row.get("subjects"), list)
        ):
            raise ValidationError("Некорректные реквизиты объекта.")
        if row["object_id"] not in old_ids:
            new_ids.add(row["object_id"])
        if form.card_document:
            row["origin"] = row.get("origin", Origin.CONFIRMED)
        for item in row["subjects"]:
            if (
                not isinstance(item, dict)
                or set(item) - {"code", "period_start", "period_end", "origin"}
                or not isinstance(item.get("code"), str)
            ):
                raise ValidationError("Некорректный предмет объекта.")
            if form.card_document:
                item["origin"] = item.get("origin", Origin.CONFIRMED)
    if model.objects.filter(pk__in=new_ids, is_active=True).count() != len(new_ids):
        raise ValidationError("Недоступный объект учёта.")
    return rows


def _subject_values(codes, old, confirmed, *, document):
    selected = {code if isinstance(code, str) else code["code"] for code in codes}
    if confirmed - selected:
        raise ValidationError(
            "Подтверждаемые предметы должны быть выбраны в документе."
        )
    if codes and isinstance(codes[0], dict):
        return [
            {**row, "origin": Origin.CONFIRMED} if row["code"] in confirmed else row
            for row in codes
        ]
    old_origins = {row["code"]: row.get("origin") for row in old.get("subjects", [])}
    subjects = []
    for code in codes:
        row = {"code": code}
        if document:
            row["origin"] = (
                Origin.CONFIRMED
                if code in confirmed
                else old_origins.get(code, Origin.CONFIRMED)
            )
        subjects.append(row)
    return subjects


def _set_document_origins(payload, old, data):
    for key in ("systems", "discrepancies"):
        origin = None
        if payload[key]:
            if payload[key] != old.get(key) or data.get("card_confirm_" + key):
                origin = Origin.CONFIRMED
            else:
                origin = old.get(key + "_origin")
        payload[key + "_origin"] = origin


def card_values(form, data):
    old = form.card_before
    document = form.card_document

    def scalar(key, default=None):
        return (
            data.get("card_" + key)
            if form.add_prefix("card_" + key) in form.data
            or (data.get("card_present") and key in ("subjects", "discrepancies"))
            else old.get(key, default)
        )

    subjects = _subject_values(
        scalar("subjects", []) or [],
        old,
        set(data.get("card_confirm_subjects") or []),
        document=document,
    )
    payload = {
        "subjects": subjects,
        "systems": scalar("systems") or None,
        "discrepancies": scalar("discrepancies", []) or [],
    }
    if document:
        _set_document_origins(payload, old, data)
    else:
        payload["action"] = scalar("action") or None
        date = (
            scalar("effective_on")
            if form.add_prefix("card_effective_on") in form.data
            else old.get("personnel_effective_on")
        )
        payload["personnel_effective_on"] = (
            date.isoformat() if hasattr(date, "isoformat") else date
        )
    return payload


def clean_card(form, data, *, completed=False):
    if not hasattr(form, "card_before") or not data.get("direction"):
        return
    old = form.card_before
    leaf = leaf_code(data["direction"], data.get("operation_kind"))
    document = form.card_document

    payload = card_values(form, data)
    try:
        for collection in ("employees", "equipment"):
            payload[collection] = _clean_address_rows(form, collection, old, data)
        # P3 не предназначен для адресного учёта чувствительных данных о допусках и происшествиях.
        if leaf in ADDRESS_FORBIDDEN_LEAVES and (
            payload["employees"] or payload["equipment"]
        ):
            raise ValidationError(
                "Адресный учёт происшествий и отстранений требует отдельного допуска P3."
            )
        payload = normalize_payload(payload)
        changed = payload != old
        retained = (
            bool(form.instance.pk)
            and form.instance.direction_id == data["direction"].pk
            and form.instance.operation_kind_id
            == getattr(data.get("operation_kind"), "pk", None)
        )
        for collection in ("employees", "equipment"):
            if (
                old.get(collection)
                and "card_" + collection not in form.fields
                and (not retained or payload["subjects"] != old.get("subjects"))
            ):
                raise ValidationError(
                    "Изменение адресного контекста требует доступа к объектам."
                )
        required = not document and (not retained or changed)
        validate_payload(payload, leaf, document=document, required=required)
        if required:
            validate_work_requirements(form, data, leaf, payload, completed)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise ValidationError("Некорректные реквизиты карточки.") from None
    form.card_payload = payload


def validate_work_requirements(form, data, leaf, payload, completed):
    if (
        leaf in ("personnel_operations", "employee_requests")
        and not payload["employees"]
        and not data.get("description")
    ):
        raise ValidationError(
            "Укажите сотрудника либо поясните, почему адресный объект неизвестен."
        )
    if (
        leaf == "timesheet_operations"
        and payload.get("action") in (Action.PROCESS_BASIS, Action.CORRECT)
        and not payload["employees"]
        and not data.get("description")
    ):
        raise ValidationError("Укажите сотрудника либо поясните общий характер работы.")
    if leaf in ("analytics", "organization") and not data.get("description"):
        raise ValidationError("Укажите суть работы.")
    if (
        not completed
        and leaf in ("routes_norms", "employee_requests")
        and "due_date" in form.fields
        and not data.get("due_date")
    ):
        raise ValidationError("Укажите срок контролируемой работы.")
    if payload.get("action") == Action.CLOSE_PERIOD and not (
        data.get("period_start") and data.get("period_end")
    ):
        raise ValidationError("Укажите период закрытия табеля.")


def configure_card_filters(form, user, *, document=False):
    form.card_active_filter = any(
        form.data.get(key)
        for key in (
            "subject_code",
            "systems",
            "discrepancy",
            "action",
            "employee_id",
            "equipment_id",
            "address_organization",
            "address_department",
            "address_mode",
        )
    )
    form.fields["subject_code"] = forms.ChoiceField(
        label="Предмет (контекст)" if document else "Предмет",
        choices=[("", "Все"), *SUBJECT_CHOICES],
        required=False,
        widget=forms.Select(
            attrs={"class": "form-select", "data-searchable-select": "always"}
        ),
    )
    form.fields["systems"] = forms.ChoiceField(
        label="Система",
        choices=[("", "Все"), *System.choices],
        required=False,
        widget=forms.Select(
            attrs={"class": "form-select", "data-searchable-select": "always"}
        ),
    )
    if not document:
        form.fields["action"] = forms.ChoiceField(
            label="Действие",
            choices=[("", "Все"), *Action.choices],
            required=False,
            widget=forms.Select(
                attrs={"class": "form-select", "data-searchable-select": "always"}
            ),
        )
    form.fields["discrepancy"] = forms.ChoiceField(
        label="Расхождение",
        choices=[("", "Все"), *Discrepancy.choices],
        required=False,
        widget=forms.Select(
            attrs={"class": "form-select", "data-searchable-select": "always"}
        ),
    )
    for key, model, label, collection in (
        ("employee_id", Employee, "Сотрудник", "employees"),
        ("equipment_id", Equipment, "Техника", "equipment"),
    ):
        if user and user.has_perm("catalogs.view_" + model._meta.model_name):
            form.fields[key] = forms.IntegerField(
                label=label,
                required=False,
                min_value=1,
                max_value=2**63 - 1,
                widget=forms.NumberInput(
                    attrs={
                        "class": "form-control",
                        "data-card-filter": collection,
                        "data-card-search-url": reverse(
                            "card_address_options", args=[collection]
                        ),
                    }
                ),
            )
            try:
                selected = int(form.data.get(key) or 0)
            except (TypeError, ValueError):
                selected = 0
            if 0 < selected <= 2**63 - 1:
                obj = (
                    model.objects.select_related("organization")
                    .filter(pk=selected)
                    .first()
                )
                if obj:
                    form.fields[key].widget.attrs["data-card-selected-label"] = (
                        address_label(obj)
                    )
        elif form.is_bound and form.data.get(key):
            form.fields[key] = forms.IntegerField(required=False, disabled=True)
            form.initial[key] = None
            # Отклоняем значение при проверке формы, не расширяя выборку молча.
            form.card_forbidden_filter = True
    configure_affiliation_filters(form)


def configure_affiliation_filters(form):
    if not {"employee_id", "equipment_id"}.intersection(form.fields):
        return
    form.fields["address_mode"] = forms.ChoiceField(
        label="Тип адресного поиска",
        choices=[
            ("", "Точное совпадение"),
            ("related", "Связанный контекст"),
            ("historical", "История изменений"),
        ],
        required=False,
        widget=forms.Select(
            attrs={"class": "form-select", "data-searchable-select": "always"}
        ),
    )
    for name, model, label in (
        ("address_organization", Organization, "Организация объекта на дату"),
        ("address_department", Department, "Подразделение объекта на дату"),
    ):
        form.fields[name] = forms.ModelChoiceField(
            label=label,
            queryset=model.objects.order_by("name", "pk"),
            required=False,
            empty_label="Все",
            widget=forms.Select(
                attrs={
                    "class": "form-select",
                    "data-card-affiliation-filter": "1",
                    "data-searchable-select": "always",
                }
            ),
        )
        # Оба фильтра строятся по одной выборке справочника. ModelChoiceField
        # проверяет значения по исходной выборке с отдельной областью исторических данных.
        base_name = name.removeprefix("address_")
        choices = list(model.objects.order_by("name", "pk").values_list("pk", "name"))
        form.fields[name].choices = [("", "Все"), *choices]
        if base_name in form.fields:
            allowed = (
                getattr(form, "department_filter_ids", None)
                if base_name == "department"
                else None
            )
            base = form.fields[base_name]
            base.choices = [
                ("", base.empty_label),
                *(
                    (pk, label)
                    for pk, label in choices
                    if allowed is None or pk in allowed
                ),
            ]


def validate_affiliation_filters(form, data):
    requested = any(
        form.data.get(key)
        for key in ("address_organization", "address_department", "address_mode")
    )
    if requested and not (data.get("employee_id") or data.get("equipment_id")):
        raise ValidationError("Для исторической принадлежности укажите объект учёта.")
