"""Typed writes owned exclusively by documents. Call inside the owner transaction."""

from django.db import transaction

from catalogs.card_criteria import leaf_code
from catalogs.card_payload import validate_payload
from catalogs.card_snapshot import ADDRESS_FIELDS, PERIOD_FIELDS

from .models import (
    Document,
    DocumentEmployee,
    DocumentEmployeeSubject,
    DocumentEquipment,
    DocumentEquipmentSubject,
    DocumentSubject,
)


@transaction.atomic
def replace_criteria(document, payload, *, required=False):
    """Replace current typed associations under the owner lock; history belongs to caller."""
    locked = Document.objects.select_for_update().get(pk=document.pk)
    validate_payload(
        payload,
        leaf_code(locked.direction, locked.operation_kind),
        document=True,
        required=required,
    )
    for field in ("systems", "discrepancies", "systems_origin", "discrepancies_origin"):
        setattr(document, field, payload.get(field))
    document.save(
        update_fields=(
            "systems",
            "discrepancies",
            "systems_origin",
            "discrepancies_origin",
        )
    )
    # Restrict mappings to subjects from precisely this owner.
    document.employee_links.all().delete()
    document.equipment_links.all().delete()
    document.subjects.all().delete()
    subjects = {
        subject.code: subject
        for subject in DocumentSubject.objects.bulk_create(
            [DocumentSubject(document=document, **row) for row in payload["subjects"]]
        )
    }
    _addresses(
        document,
        payload["employees"],
        DocumentEmployee,
        DocumentEmployeeSubject,
        "employee",
        subjects,
    )
    _addresses(
        document,
        payload["equipment"],
        DocumentEquipment,
        DocumentEquipmentSubject,
        "equipment",
        subjects,
    )


def _addresses(document, rows, link_model, mapping_model, target, subjects):
    links = []
    for row in rows:
        attrs = {key: row.get(key) for key in ADDRESS_FIELDS}
        attrs["origin"] = row["origin"]
        links.append(
            link_model(document=document, **{target + "_id": row["object_id"]}, **attrs)
        )
    link_model.objects.bulk_create(links)
    mappings = []
    for row, link in zip(rows, links, strict=True):
        for item in row["subjects"]:
            values = {key: item.get(key) for key in PERIOD_FIELDS}
            values["origin"] = item["origin"]
            mappings.append(
                mapping_model(link=link, subject=subjects[item["code"]], **values)
            )
    mapping_model.objects.bulk_create(mappings)
