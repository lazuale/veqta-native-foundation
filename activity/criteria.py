"""Запись типизированных связей работ; вызывать внутри транзакции работы."""

from django.db import transaction

from catalogs.card_payload import validate_payload
from catalogs.card_writes import create_addresses

from .models import (
    Work,
    WorkEmployee,
    WorkEmployeeSubject,
    WorkEquipment,
    WorkEquipmentSubject,
    WorkSubject,
)


@transaction.atomic
def replace_criteria(work, payload, *, required=False):
    """Заменяет текущие типизированные связи под блокировкой работы; историю пишет вызывающий код."""
    locked = Work.objects.select_for_update().get(pk=work.pk)
    validate_payload(
        payload,
        (locked.operation_kind or locked.direction).code,
        document=False,
        required=required,
    )
    for field in ("action", "systems", "discrepancies", "personnel_effective_on"):
        setattr(work, field, payload.get(field))
    work.save(
        update_fields=("action", "systems", "discrepancies", "personnel_effective_on")
    )
    # Связи ограничены предметами именно этой работы.
    work.employee_links.all().delete()
    work.equipment_links.all().delete()
    work.subjects.all().delete()
    subjects = {
        subject.code: subject
        for subject in WorkSubject.objects.bulk_create(
            [WorkSubject(work=work, **row) for row in payload["subjects"]]
        )
    }
    create_addresses(
        work,
        payload["employees"],
        WorkEmployee,
        WorkEmployeeSubject,
        "employee",
        subjects,
    )
    create_addresses(
        work,
        payload["equipment"],
        WorkEquipment,
        WorkEquipmentSubject,
        "equipment",
        subjects,
    )
