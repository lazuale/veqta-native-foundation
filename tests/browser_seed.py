"""Только одноразовая БД CI; запуск через Django shell после миграций."""

import json
import os
from datetime import timedelta
from hashlib import sha256
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.utils import timezone

from activity.models import Request, Work, WorkDocument, WorkEntry, WorkKind, WorkStatus
from catalogs.models import (
    Department,
    Direction,
    DocumentKind,
    Employee,
    Equipment,
    OperationKind,
    Organization,
)
from documents.models import Document

user = get_user_model().objects.create_user(
    "nf-browser",
    password="NF-ci-browser-only-2026!",
    first_name="Иван",
    last_name="Орлов",
)
# Отдельный staff-профиль для проверки админки без superuser-обхода.
staff_admin = get_user_model().objects.create_user(
    "nf-staff-admin",
    password="NF-ci-staff-admin-only-2026!",
    is_staff=True,
)
staff_admin.user_permissions.add(
    *Permission.objects.filter(
        content_type__app_label__in=["activity", "catalogs", "documents", "workwear"],
        codename__startswith="view_",
    )
)
user.user_permissions.add(
    *Permission.objects.filter(
        content_type__app_label__in=["activity", "catalogs", "documents"],
        codename__in=[
            "view_work",
            "change_work",
            "add_work",
            "view_document",
            "add_document",
            "change_document",
            "read_control",
            "view_employee",
            "view_equipment",
        ],
    )
)
d = Direction.objects.create(code="ci-pl", name="Путевые листы")
op = OperationKind.objects.create(direction=d, code="ci-fix", name="Исправление")
k = DocumentKind.objects.create(code="ci-sz", name="Служебная записка")
work = Work.objects.create(
    direction=d,
    operation_kind=op,
    creator=user,
    assignee=user,
    description="Синтетическая работа",
)
# Синтетические строки для проверки настольных экранов.
today = timezone.localdate()
for i, (direction, operation, organization, priority, delta) in enumerate(
    [
        ("ГСМ", "Сверка", "Организация А", "critical", -2),
        ("Табель", "Коррекция табеля", "Организация Б", "high", 0),
        ("Питание", "Сверка", "Организация А", "normal", 1),
        ("Путевые листы", "Подготовка отчёта", "Организация В", "normal", 3),
        ("Эксплуатация техники", "Проверка", "Организация Б", "high", 5),
        ("Персонал", "Подготовка сведений", "Организация В", "normal", 7),
    ]
):
    direction_obj, _ = Direction.objects.get_or_create(
        name=direction, defaults={"code": f"ui-dir-{i}"}
    )
    operation_obj, _ = OperationKind.objects.get_or_create(
        name=operation, direction=direction_obj, defaults={"code": f"ui-op-{i}"}
    )
    row = Work.objects.create(
        direction=direction_obj,
        operation_kind=operation_obj,
        creator=user,
        assignee=user if i != 3 else None,
        priority=priority,
        due_date=today + timedelta(days=delta),
    )
    org, _ = Organization.objects.get_or_create(name=organization)
    row.organizations.add(org)
work.organizations.add(Organization.objects.get(name="Организация А"))
for name, organization in (
    ("Участок 1", "Организация А"),
    ("Участок 2", "Организация Б"),
    ("Участок 3", "Организация В"),
):
    department = Department.objects.create(name=name)
    Equipment.objects.create(
        name="Synthetic",
        organization=Organization.objects.get(name=organization),
        department=department,
    )
    if name == "Участок 1":
        work.departments.add(department)
work.description = "Проверить путевые листы за отчётный период, уточнить сведения и подготовить исправления."
work.due_date = today + timedelta(days=2)
work.save(update_fields=["description", "due_date"])
request = Request.objects.create(
    work=work,
    created_by=user,
    recipient="Бухгалтерия",
    subject="Подтверждение исправлений в 1С",
    sent_on=today - timedelta(days=1),
    due_date=today,
)
WorkEntry.objects.create(
    work=work, actor=user, kind="created", text="Работа принята в обработку."
)
WorkEntry.objects.create(
    work=work,
    actor=user,
    kind="requested",
    request=request,
    text="Направлен запрос на уточнение сведений.",
)
# Завершённые синтетические работы для динамики; не меняют открытый реестр.
for days_ago in (12, 9, 9, 6, 4, 4, 2, 1):
    finished = Work.objects.create(
        direction=d,
        operation_kind=op,
        creator=user,
        assignee=user,
        status=WorkStatus.COMPLETED,
    )
    recorded = timezone.now() - timedelta(days=days_ago)
    Work.objects.filter(pk=finished.pk).update(created_at=recorded)
    event = WorkEntry.objects.create(work=finished, actor=user, kind=WorkKind.COMPLETED)
    WorkEntry.objects.filter(pk=event.pk).update(
        recorded_at=recorded + timedelta(days=1)
    )
# Длинный синтетический справочник для проверки поиска Tom Select.
for i, label in enumerate(
    [
        "Согласование",
        "Регистрация",
        "Анализ",
        "Актирование",
        "Корректировка",
        "Контроль",
        "Обработка",
        "Верификация",
    ]
):
    OperationKind.objects.create(direction=d, code=f"ui04-long-{i}", name=label)
OperationKind.objects.create(direction=d, code="a08-may", name="Май — контроль")
OperationKind.objects.create(direction=d, code="a08-mai", name="Маи — контроль")
fixture_pdf = Path("tests/fixtures/context-original.pdf").read_bytes()
docs = Document.objects.bulk_create(
    [
        Document(
            direction=d,
            operation_kind=op,
            document_kind=k,
            registrar=user,
            number=f"CI-{i:03}",
            original_name=f"original-{i:03}.pdf",
            file=f"synthetic/{i}.pdf",
            size_bytes=len(fixture_pdf),
            sha256=sha256(fixture_pdf).hexdigest(),
        )
        for i in range(61)
    ]
)
for doc in docs:
    file = Path(settings.MEDIA_ROOT, doc.file.name)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(fixture_pdf)
WorkDocument.objects.create(work=work, document=docs[1], purpose="material")
p2_employee = Employee.objects.create(
    full_name="П2 Синтетический",
    personnel_number="P2-001",
    organization=Organization.objects.first(),
)
p2_employee_second = Employee.objects.create(
    full_name="П2 Синтетический второй",
    personnel_number="P2-002",
    organization=Organization.objects.first(),
)
p2_equipment = Equipment.objects.filter(name="Synthetic").order_by("pk").first()
p2_operation = OperationKind.objects.get(code="timesheet_operations")
Path(os.environ["EVIDENCE"], "browser-fixture.json").write_text(
    json.dumps(
        {
            "work": work.pk,
            "direction": d.pk,
            "direct_direction": Direction.objects.get(code="incidents").pk,
            "kind": k.pk,
            "operation": op.pk,
            "old": docs[0].pk,
            "latest": docs[-1].pk,
            "p2_employee": p2_employee.pk,
            "p2_employee_second": p2_employee_second.pk,
            "p2_equipment": p2_equipment.pk,
            "p2_direction": p2_operation.direction_id,
            "p2_operation": p2_operation.pk,
        }
    )
)
