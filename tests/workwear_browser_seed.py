from django.db.models import Q

"""Данные браузерной приёмки только в одноразовой БД CI."""

import json
import os
from pathlib import Path
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.utils import timezone

from catalogs.models import Employee, Organization, PersonnelImport, WorkwearItem
from workwear.models import WorkwearRequest

user = get_user_model().objects.create_user(
    "nf-workwear-browser", password="NF-ci-workwear-only-2026!"
)
user.user_permissions.add(
    *Permission.objects.filter(
        Q(content_type__app_label="workwear")
        | Q(
            content_type__app_label="catalogs",
            content_type__model__in=["employee", "personnelimport", "workwearitem"],
        )
    )
)
organization = Organization.objects.create(
    name="Синтетическая организация СИЗ", external_id="workwear-ci"
)
batch = PersonnelImport.objects.create(
    source_date=timezone.localdate(), employee_count=3
)
for index, name in enumerate(
    ("Иванов Иван Иванович", "Петров Пётр Петрович", "Сидоров Сидор Сидорович"), 1
):
    Employee.objects.create(
        organization=organization,
        employee_guid=uuid4(),
        personnel_number=f"SYN00{index}",
        full_name=name,
        position_name="Водитель",
        department_name="Учебный участок",
        last_seen_import=batch,
    )
for code, name in (("TEST_HELMET", "Каска (тест)"), ("TEST_SUIT", "Костюм (тест)")):
    WorkwearItem.objects.create(code=code, name=name, interval_days=365)
request = WorkwearRequest.objects.create(organization=organization, created_by=user)
Path(os.environ["EVIDENCE"], "workwear-browser-fixture.json").write_text(
    json.dumps({"request_id": request.pk}), encoding="utf-8"
)
