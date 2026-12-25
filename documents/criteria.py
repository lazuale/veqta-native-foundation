"""Typed writes owned exclusively by documents. Call inside the owner transaction."""

from django.db import transaction

from catalogs.card_criteria import leaf_code
from catalogs.card_payload import validate_payload
from catalogs.card_writes import create_addresses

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
    create_addresses(
        document,
        payload["employees"],
        DocumentEmployee,
        DocumentEmployeeSubject,
        "employee",
        subjects,
        document=True,
    )
    create_addresses(
        document,
        payload["equipment"],
        DocumentEquipment,
        DocumentEquipmentSubject,
        "equipment",
        subjects,
        document=True,
    )
