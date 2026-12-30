"""Запись типизированных связей документов; вызывать внутри транзакции документа."""

from django.db import transaction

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
    """Заменяет текущие типизированные связи под блокировкой документа; историю пишет вызывающий код."""
    locked = Document.objects.select_for_update().get(pk=document.pk)
    validate_payload(
        payload,
        (locked.operation_kind or locked.direction).code,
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
    # Связи ограничены предметами именно этого документа.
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
