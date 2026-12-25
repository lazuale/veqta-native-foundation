"""Typed writes owned exclusively by activity. Call inside the owner transaction."""

from django.db import transaction

from catalogs.card_criteria import leaf_code
from catalogs.card_payload import validate_payload
from catalogs.card_snapshot import ADDRESS_FIELDS, PERIOD_FIELDS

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
    """Replace current typed associations under the owner lock; history belongs to caller."""
    locked = Work.objects.select_for_update().get(pk=work.pk)
    validate_payload(
        payload,
        leaf_code(locked.direction, locked.operation_kind),
        document=False,
        required=required,
    )
    for field in ("action", "systems", "discrepancies", "personnel_effective_on"):
        setattr(work, field, payload.get(field))
    work.save(
        update_fields=("action", "systems", "discrepancies", "personnel_effective_on")
    )
    # Restrict mappings to subjects from precisely this owner.
    work.employee_links.all().delete()
    work.equipment_links.all().delete()
    work.subjects.all().delete()
    subjects = {
        subject.code: subject
        for subject in WorkSubject.objects.bulk_create(
            [WorkSubject(work=work, **row) for row in payload["subjects"]]
        )
    }
    _addresses(
        work,
        payload["employees"],
        WorkEmployee,
        WorkEmployeeSubject,
        "employee",
        subjects,
    )
    _addresses(
        work,
        payload["equipment"],
        WorkEquipment,
        WorkEquipmentSubject,
        "equipment",
        subjects,
    )


def _addresses(work, rows, link_model, mapping_model, target, subjects):
    links = []
    for row in rows:
        attrs = {key: row.get(key) for key in ADDRESS_FIELDS}
        links.append(
            link_model(work=work, **{target + "_id": row["object_id"]}, **attrs)
        )
    link_model.objects.bulk_create(links)
    mappings = []
    for row, link in zip(rows, links, strict=True):
        for item in row["subjects"]:
            values = {key: item.get(key) for key in PERIOD_FIELDS}
            mappings.append(
                mapping_model(link=link, subject=subjects[item["code"]], **values)
            )
    mapping_model.objects.bulk_create(mappings)
