"""Read-only, permission-scoped presentation of recorded work and document history."""

from datetime import datetime

from django.contrib.auth import get_user_model
from django.utils import timezone

from catalogs.card_criteria import SUBJECT_CHOICES, Action, Discrepancy, Origin, System
from catalogs.models import (
    Department,
    Direction,
    DocumentKind,
    Employee,
    Equipment,
    OperationKind,
    Organization,
)

from .models import Priority, Purpose

FIELD_LABELS = {
    "description": "Пояснение",
    "context_note": "Пояснение",
    "priority": "Приоритет",
    "due_date": "Срок",
    "next_check_at": "Следующий контроль",
    "period_start": "Период с",
    "period_end": "Период по",
    "number": "Номер",
    "context_origin": "Контекст регистрации",
    "document_date": "Дата документа",
    "purpose": "Назначение",
}
SUBJECT_NAMES = dict(SUBJECT_CHOICES)
AFFILIATION_MODELS = {
    "organization_at_id": Organization,
    "department_at_id": Department,
}
UNAVAILABLE = "Недоступное значение"


def _reference_fields():
    user_model = get_user_model()
    return {
        "direction": (Direction, "name", "Направление"),
        "operation_kind": (OperationKind, "name", "Вид операции"),
        "document_kind": (DocumentKind, "name", "Вид документа"),
        "organizations": (Organization, "name", "Организации"),
        "departments": (Department, "name", "Подразделения"),
        "assignee": (user_model, "username", "Ответственный"),
        "assignee_at": (user_model, "username", "Ответственный при завершении"),
    }


def _reference_ids(value):
    if value is None or value == "" or value == []:
        return []
    return value if isinstance(value, list) else [value]


def _reference_names(entries, references):
    wanted = {}
    for entry in entries:
        for field, pair in entry.changes.items():
            if field not in references:
                continue
            model, attr, _ = references[field]
            ids = wanted.setdefault((model, attr), set())
            for value in (pair["before"], pair["after"]):
                ids.update(_reference_ids(value))
    return {
        model: dict(model.objects.filter(pk__in=ids).values_list("pk", attr))
        for (model, attr), ids in wanted.items()
        if ids
    }


def _scalar_text(field, value, references, names):
    if value is None or value == "" or value == []:
        return "—"
    if field in references:
        model, _, _ = references[field]
        return ", ".join(
            names.get(model, {}).get(pk, UNAVAILABLE) for pk in _reference_ids(value)
        )
    if field == "context_origin":
        return {"standalone": "Самостоятельный", "inherited": "Из работы"}.get(
            value, str(value)
        )
    if field == "priority":
        return Priority(value).label
    if field == "purpose":
        return Purpose(value).label
    if field == "next_check_at":
        return timezone.localtime(datetime.fromisoformat(value)).strftime(
            "%d.%m.%Y %H:%M"
        )
    return str(value)


def _permitted_addresses(user):
    return {
        key: model
        for key, model in (("employees", Employee), ("equipment", Equipment))
        if user is not None and user.has_perm("catalogs.view_" + model._meta.model_name)
    }


def _address_names(entries, permitted):
    models = {**permitted, **AFFILIATION_MODELS}
    wanted = {key: set() for key in models}
    for entry in entries:
        for snap in entry.changes.get("card_context_v2", {}).values():
            if not snap:
                continue
            for collection in permitted:
                for row in snap.get(collection, []):
                    if row.get("object_id"):
                        wanted[collection].add(row["object_id"])
                    for key in AFFILIATION_MODELS:
                        if row.get(key):
                            wanted[key].add(row[key])
    return {
        key: {obj.pk: str(obj) for obj in model.objects.filter(pk__in=wanted[key])}
        if wanted[key]
        else {}
        for key, model in models.items()
    }


def _origin_text(row):
    return " (контекст)" if row.get("origin") == Origin.CONTEXT else ""


def _period_text(row):
    if not row.get("period_start"):
        return ""
    return f" [{row['period_start']}–{row['period_end']}]"


def _subject_text(item):
    return (
        SUBJECT_NAMES.get(item["code"], item["code"])
        + _origin_text(item)
        + _period_text(item)
    )


def _address_text(row, collection, names):
    text = names[collection].get(row["object_id"], UNAVAILABLE) + _origin_text(row)
    for key in AFFILIATION_MODELS:
        if row.get(key):
            text += " · " + names[key].get(row[key], UNAVAILABLE)
    if row.get("affiliation_on"):
        text += " · " + row["affiliation_on"]
    text += _period_text(row)
    return text + "".join(
        " · " + _subject_text(item) for item in row.get("subjects", [])
    )


def _context_text(snap, permitted, names):
    if not snap:
        return "—"
    parts = []
    for key, choices in (("action", Action.choices), ("systems", System.choices)):
        if snap.get(key):
            parts.append(dict(choices).get(snap[key], snap[key]))
    parts.extend(
        dict(Discrepancy.choices).get(code, code)
        for code in snap.get("discrepancies", [])
    )
    if snap.get("personnel_effective_on"):
        parts.append("Дата кадрового действия: " + snap["personnel_effective_on"])
    parts.extend(_subject_text(item) for item in snap.get("subjects", []))
    for collection in permitted:
        parts.extend(
            _address_text(row, collection, names) for row in snap.get(collection, [])
        )
    return "; ".join(parts) or "—"


def change_lines(entries, *, show_docs=True, user=None):
    """Resolve labels in batches, then format each visible recorded change."""
    entries = list(entries)
    references = _reference_fields()
    names = _reference_names(entries, references)
    permitted = _permitted_addresses(user)
    address_names = _address_names(entries, permitted)
    for entry in entries:
        entry.change_lines = []
        for field, pair in entry.changes.items():
            if field == "card_context_v2":
                before, after = (
                    _context_text(pair[key], permitted, address_names)
                    for key in ("before", "after")
                )
                if before != after:
                    entry.change_lines.append(
                        f"Предметный контекст: {before} → {after}"
                    )
                continue
            if field == "purpose" and not show_docs:
                continue
            label = (
                references[field][2]
                if field in references
                else FIELD_LABELS.get(field, field)
            )
            before = _scalar_text(field, pair["before"], references, names)
            after = _scalar_text(field, pair["after"], references, names)
            entry.change_lines.append(f"{label}: {before} → {after}")
