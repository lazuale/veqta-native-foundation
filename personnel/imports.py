"""Полная кадровая выгрузка 1С. Сопоставление организаций задаёт администратор."""

import csv
from collections import Counter
from pathlib import Path
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from activity.models import Organization

from .models import Employee, PersonnelImport


def rows(directory, filename, required):
    with (Path(directory) / filename).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=";", strict=True)
        headers = reader.fieldnames or []
        if not set(required) <= set(headers) or len(headers) != len(set(headers)):
            raise ValidationError(
                f"{filename}: обязательные колонки отсутствуют или повторяются."
            )
        for number, row in enumerate(reader, 2):
            if None in row or any(row[key] is None for key in required):
                raise ValidationError(
                    f"{filename}: неверное число колонок в строке {number}."
                )
            values = {key: row[key].strip() for key in required}
            if any("\x00" in value for value in values.values()):
                raise ValidationError(
                    f"{filename}: недопустимый символ в строке {number}."
                )
            yield values


def guid(value):
    try:
        return UUID(value)
    except ValueError as exc:
        raise ValidationError("Некорректный GUID в кадровой выгрузке.") from exc


def remember(mapping, key, value):
    if key in mapping and mapping[key] != value:
        raise ValidationError("Кадровая выгрузка содержит конфликтующие записи.")
    mapping[key] = value


def parse(directory):
    positions, units, employees = {}, {}, {}
    for row in rows(directory, "Positions.csv", ("extId", "name")):
        remember(positions, guid(row["extId"]), row["name"])
    for row in rows(directory, "Units.csv", ("extId", "name", "orgExtId", "orgName")):
        remember(units, (row["orgExtId"].casefold(), guid(row["extId"])), row["name"])
    for row in rows(
        directory,
        "Employees.csv",
        (
            "extId",
            "tabNumber",
            "name",
            "positionExtId",
            "unitExtId",
            "orgExtId",
            "orgName",
        ),
    ):
        org = row["orgExtId"].casefold()
        number = row["tabNumber"]
        name = row["name"]
        if not org or not number or not name or len(number) > 64 or len(name) > 255:
            raise ValidationError("Некорректный обязательный кадровый реквизит.")
        try:
            position = (
                positions[guid(row["positionExtId"])] if row["positionExtId"] else ""
            )
            unit = units[(org, guid(row["unitExtId"]))] if row["unitExtId"] else ""
        except KeyError as exc:
            raise ValidationError(
                "Не найдена должность или подразделение сотрудника."
            ) from exc
        if len(position) > 255 or len(unit) > 255:
            raise ValidationError(
                "Слишком длинное название должности или подразделения."
            )
        key = (org, number)
        value = (guid(row["extId"]), name, position, unit)
        # Равные строки допустимы; пустые должность/подразделение можно дополнить.
        if key in employees:
            old = employees[key]
            if any(a and b and a != b for a, b in zip(old, value, strict=True)):
                raise ValidationError(
                    "Конфликт данных для одной пары организация/табельный."
                )
            value = tuple(a or b for a, b in zip(old, value, strict=True))
        employees[key] = value
    if not employees:
        raise ValidationError("Пустую кадровую выгрузку принимать нельзя.")
    return employees


@transaction.atomic
def accept(people, source_date, *, apply=False):
    """Проверка по текущему справочнику; по умолчанию ничего не записываем."""
    if not people:
        raise ValidationError("Пустую кадровую выгрузку принимать нельзя.")
    # Один импорт за раз: блокируем небольшой общий справочник организаций.
    organizations = {
        org.external_id: org
        for org in Organization.objects.select_for_update().order_by("pk")
        if org.external_id
    }
    missing = {org for org, _number in people} - organizations.keys()
    if missing:
        raise ValidationError(
            f"Не сопоставлено организаций 1С: {len(missing)}. Заполните идентификаторы через Admin."
        )
    previous = PersonnelImport.objects.first()
    if source_date > timezone.localdate() or (
        previous and source_date < previous.source_date
    ):
        raise ValidationError("Дата выгрузки недопустима.")
    existing = {
        (e.organization_id, e.personnel_number): e
        for e in Employee.objects.filter(
            organization_id__in={organizations[key].pk for key, _number in people}
        ).iterator(chunk_size=2000)
    }
    pending, updates = [], []
    for (org, number), (identifier, name, position, unit) in people.items():
        org_id = organizations[org].pk
        employee = existing.get((org_id, number))
        if employee and employee.employee_guid != identifier:
            raise ValidationError(
                "Табельный номер уже связан с другим GUID. Проверьте источник."
            )
        if employee:
            employee.full_name, employee.position_name, employee.department_name = (
                name,
                position,
                unit,
            )
            updates.append(employee)
        else:
            pending.append(
                Employee(
                    employee_guid=identifier,
                    personnel_number=number,
                    full_name=name,
                    organization_id=org_id,
                    position_name=position,
                    department_name=unit,
                )
            )
    frequency = Counter(number for _org, number in people)
    result = {
        "employees": len(people),
        "new": len(pending),
        "existing": len(updates),
        "numbers_in_multiple_organizations": sum(n > 1 for n in frequency.values()),
        "missing_from_previous": (
            Employee.objects.filter(last_seen_import=previous).count()
            - sum(e.last_seen_import_id == previous.pk for e in updates)
            if previous
            else 0
        ),
    }
    if apply:
        accepted = PersonnelImport.objects.create(
            source_date=source_date, employee_count=len(people)
        )
        for employee in pending + updates:
            employee.last_seen_import = accepted
        Employee.objects.bulk_create(pending, batch_size=500)
        Employee.objects.bulk_update(
            updates,
            ["full_name", "position_name", "department_name", "last_seen_import"],
            batch_size=500,
        )
    return result
