"""Проверка данных карточки по общему справочнику, без записи."""

from datetime import date

from django.core.exceptions import ValidationError
from django.utils import timezone

from .card_criteria import Origin, validate_criteria
from .models import Department, Employee, Equipment, Organization


def validate_period(row):
    raw_start, raw_end = row.get("period_start"), row.get("period_end")
    start = date.fromisoformat(raw_start) if raw_start else None
    end = date.fromisoformat(raw_end) if raw_end else None
    if (start is None) != (end is None) or (start and start > end):
        raise ValidationError("Укажите корректный период.")


def _validate_document_origins(payload, origins):
    if any(value not in Origin.values for value in origins.values()):
        raise ValidationError("Недопустимое происхождение предмета.")
    for key in ("systems", "discrepancies"):
        value, origin = payload.get(key), payload.get(key + "_origin")
        if bool(value) != bool(origin) or (origin and origin not in Origin.values):
            raise ValidationError("Укажите происхождение признака.")


def _affiliation_ids(payload):
    """Однократно загружает исторические ссылки на справочник для всей карточки."""
    rows = [
        row for collection in ("employees", "equipment") for row in payload[collection]
    ]
    affiliations = {}
    for field, catalog in (
        ("organization_at_id", Organization),
        ("department_at_id", Department),
    ):
        ids = {row[field] for row in rows if row.get(field)}
        affiliations[field] = set(
            catalog.objects.filter(pk__in=ids).values_list("pk", flat=True)
        )
    return affiliations


def _validate_affiliation(row, affiliations, today):
    affiliation = row.get("affiliation_on")
    if affiliation and date.fromisoformat(affiliation) > today:
        raise ValidationError("Дата принадлежности не может быть в будущем.")
    for field, valid_ids in affiliations.items():
        if row.get(field) and (not affiliation or row[field] not in valid_ids):
            raise ValidationError("Некорректный снимок принадлежности.")


def _validate_mapping_origin(item, row, subject_origins):
    if item.get("origin") not in Origin.values or (
        item["origin"] == Origin.CONFIRMED
        and (
            row["origin"] != Origin.CONFIRMED
            or subject_origins[item["code"]] != Origin.CONFIRMED
        )
    ):
        raise ValidationError("Нельзя подтвердить связь из общего контекста.")


def _validate_mappings(row, subject_origins, *, document):
    mappings = row["subjects"]
    mapped = [item["code"] for item in mappings]
    if set(mapped) - subject_origins.keys() or len(mapped) != len(set(mapped)):
        raise ValidationError("Предмет связи не выбран в этой карточке.")
    for item in mappings:
        validate_period(item)
        if document:
            _validate_mapping_origin(item, row, subject_origins)


def _validate_addresses(rows, model, affiliations, today, subject_origins, *, document):
    ids = [row["object_id"] for row in rows]
    if len(set(ids)) != len(ids) or model.objects.filter(pk__in=ids).count() != len(
        ids
    ):
        raise ValidationError("Некорректный объект учёта.")
    for row in rows:
        validate_period(row)
        if document and row.get("origin") not in Origin.values:
            raise ValidationError("Недопустимое происхождение связи.")
        _validate_affiliation(row, affiliations, today)
        _validate_mappings(row, subject_origins, document=document)


def validate_payload(payload, leaf, *, document=False, required=False):
    """Проверяет допустимые значения и явные адресные связи перед записью карточки."""
    subject_rows = payload["subjects"]
    codes = [row["code"] for row in subject_rows]
    validate_criteria(
        leaf,
        codes,
        action=payload.get("action"),
        systems=payload.get("systems"),
        discrepancies=payload.get("discrepancies", []),
        personnel_effective_on=payload.get("personnel_effective_on"),
        work=not document,
        required=required,
    )
    origins = {row["code"]: row.get("origin") for row in subject_rows}
    if document:
        _validate_document_origins(payload, origins)
    affiliations = _affiliation_ids(payload)
    today = timezone.localdate()
    for collection, model in (("employees", Employee), ("equipment", Equipment)):
        _validate_addresses(
            payload[collection], model, affiliations, today, origins, document=document
        )
