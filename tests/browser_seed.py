"""Disposable CI database only; invoked by Django shell after migration."""
import json
import os
from pathlib import Path
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from activity.models import Direction, Document, DocumentKind, OperationKind, Work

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
docs = Document.objects.bulk_create([
    Document(direction=d, document_kind=k, registrar=user, number=f"CI-{i:03}",
             original_name=f"original-{i:03}.pdf", file=f"synthetic/{i}", size_bytes=1, sha256="0"*64)
    for i in range(61)
])
Path(os.environ["EVIDENCE"], "browser-fixture.json").write_text(json.dumps(
    {"work": work.pk, "direction": d.pk, "kind": k.pk, "operation": op.pk, "old": docs[0].pk,
     "latest": docs[-1].pk}
))
