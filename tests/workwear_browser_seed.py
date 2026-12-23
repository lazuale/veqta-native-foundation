"""Данные браузерной приёмки только в одноразовой БД CI."""

import json
import os
from pathlib import Path
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db.models import Q
from django.utils import timezone

from catalogs.models import (
    CatalogImport,
    Department,
    Employee,
    Organization,
    Position,
    WorkwearItem,
)
from workwear import services
from workwear.models import WorkwearRequest

user = get_user_model().objects.create_user(
    "nf-workwear-browser", password="NF-ci-workwear-only-2026!"
)
user.user_permissions.add(
    *Permission.objects.filter(
        Q(content_type__app_label="workwear")
        | Q(
            content_type__app_label="catalogs",
            content_type__model__in=["employee", "catalogimport", "workwearitem"],
        )
    )
)
organization = Organization.objects.create(
    name="Синтетическая организация СИЗ", external_id="workwear-ci"
)
position = Position.objects.create(name="Водитель")
group_root = Department.objects.create(name="Орёл — учебное управление")
department = Department.objects.create(name="Учебный участок", parent=group_root)
group_leaf = Department.objects.create(name="Учебный цех", parent=department)
other_department = Department.objects.create(name="Отдельная учебная служба")
mechanic = Position.objects.create(name="Слесарь-механик")
batch = CatalogImport.objects.create(
    source_date=timezone.localdate(), employee_count=503
)
for index, name in enumerate(
    ("Иванов Иван Иванович", "Петров Пётр Петрович", "Сидоров Сидор Сидорович"), 1
):
    Employee.objects.create(
        organization=organization,
        employee_guid=uuid4(),
        personnel_number=f"SYN00{index}",
        full_name=name,
        position=mechanic if index == 2 else position,
        department=(department, group_leaf, other_department)[index - 1],
        last_seen_import=batch,
    )
for code, name in (("TEST_HELMET", "Каска (тест)"), ("TEST_SUIT", "Костюм (тест)")):
    WorkwearItem.objects.create(code=code, name=name, interval_days=365)
previous = WorkwearRequest.objects.create(organization=organization, created_by=user)
services.add_lines(
    previous.pk,
    [Employee.objects.get(organization=organization, personnel_number="SYN001").pk],
    [WorkwearItem.objects.get(code="TEST_HELMET").pk],
)
services.register(previous.pk, user, timezone.localdate())
request = WorkwearRequest.objects.create(organization=organization, created_by=user)
mass_org = Organization.objects.create(
    name="Массовый подбор СИЗ (тест)", external_id="workwear-ci-mass"
)
Employee.objects.bulk_create(
    [
        Employee(
            organization=mass_org,
            employee_guid=uuid4(),
            personnel_number=f"BULK{index:04d}",
            full_name=f"Сотрудник {index:04d} (тест)",
            position=position,
            department=department,
            last_seen_import=batch,
        )
        for index in range(1, 501)
    ]
)
# Отдельная история с настоящей прокруткой на всех целевых разрешениях.
history_employee = Employee.objects.create(
    organization=mass_org,
    employee_guid=uuid4(),
    personnel_number="HISTORY",
    full_name="Синтетическая история запросов",
    position=position,
    last_seen_import=batch,
)
history_item = WorkwearItem.objects.get(code="TEST_HELMET")
for _ in range(16):
    history_request = WorkwearRequest.objects.create(
        organization=mass_org, created_by=user
    )
    services.add_lines(history_request.pk, [history_employee.pk], [history_item.pk])
    services.register(history_request.pk, user, timezone.localdate())

mass_requests = {
    count: WorkwearRequest.objects.create(organization=mass_org, created_by=user).pk
    for count in (50, 100, 500)
}
Path(os.environ["EVIDENCE"], "workwear-browser-fixture.json").write_text(
    json.dumps(
        {
            "request_id": request.pk,
            "mass_requests": mass_requests,
            "group_root": group_root.pk,
            "mechanic": mechanic.pk,
            "history_employee": history_employee.pk,
        }
    ),
    encoding="utf-8",
)

get_user_model().objects.create_superuser(
    "nf-catalog-browser", password="NF-ci-catalog-only-2026!"
)
