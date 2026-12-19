"""Disposable CI database only; invoked by Django shell after migration."""
import json
import os
from datetime import timedelta
from pathlib import Path
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.utils import timezone
from activity.models import Direction, Document, DocumentKind, OperationKind, Organization, Work

user = get_user_model().objects.create_user("nf-browser", password="NF-ci-browser-only-2026!")
user.user_permissions.add(*Permission.objects.filter(
    content_type__app_label="activity",
    codename__in=["view_work", "change_work", "add_work", "view_document", "add_document",
                  "change_document", "read_control"],
))
d = Direction.objects.create(code="ci-pl", name="Путевые листы")
op = OperationKind.objects.create(code="ci-fix", name="Исправление")
k = DocumentKind.objects.create(code="ci-sz", name="Служебная записка")
work = Work.objects.create(direction=d, operation_kind=op, creator=user, assignee=user, description="Синтетическая работа")
# Representative synthetic rows for desktop layout evidence only.
today = timezone.localdate()
for i, (direction, operation, organization, priority, delta) in enumerate([
    ("ГСМ", "Сверка", "Организация А", "critical", -2),
    ("Табель", "Исправление", "Организация Б", "high", 0),
    ("Питание", "Сверка", "Организация А", "normal", 1),
    ("Путевые листы", "Подготовка отчёта", "Организация В", "normal", 3),
    ("Эксплуатация техники", "Проверка", "Организация Б", "high", 5),
    ("Персонал", "Подготовка сведений", "Организация В", "normal", 7),
]):
    row = Work.objects.create(
        direction=Direction.objects.create(code=f"ui-dir-{i}", name=direction) if direction != d.name else d,
        operation_kind=OperationKind.objects.create(code=f"ui-op-{i}", name=operation) if operation not in (op.name,) and not OperationKind.objects.filter(name=operation).exists() else OperationKind.objects.get(name=operation),
        creator=user, assignee=user if i != 3 else None, priority=priority,
        due_date=today + timedelta(days=delta),
    )
    org, _ = Organization.objects.get_or_create(name=organization)
    row.organizations.add(org)
docs = Document.objects.bulk_create([
    Document(direction=d, document_kind=k, registrar=user, number=f"CI-{i:03}",
             original_name=f"original-{i:03}.pdf", file=f"synthetic/{i}", size_bytes=1, sha256="0"*64)
    for i in range(61)
])
Path(os.environ["EVIDENCE"], "browser-fixture.json").write_text(json.dumps(
    {"work": work.pk, "direction": d.pk, "kind": k.pk, "operation": op.pk, "old": docs[0].pk,
     "latest": docs[-1].pk}
))
