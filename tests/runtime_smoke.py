"""HTTP-проверка сохранения данных под runtime-ролью CI без DDL."""

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from activity.history import request_anchor
from activity.models import RequestStatus, Work, WorkStatus
from catalogs.models import Direction, DocumentKind, OperationKind
from documents.models import Document
from tests.test_workflows import REGULAR, actor, anchor, route

user = actor("runtime-smoke", *REGULAR, "read_control")
reader = actor("runtime-smoke-reader", "view_work")
direction = Direction.objects.get(code="ci-pl")
operation = OperationKind.objects.get(code="ci-fix")
kind = DocumentKind.objects.get(code="ci-sz")
client = Client()
client.force_login(user)
checks = []


def post(name, *args, status=302, **data):
    response = client.post(route(name, *args), data)
    assert response.status_code == status, (name, response.status_code, status)
    checks.append((name, status))


def original(number):
    return {
        "new_documents-file": SimpleUploadedFile("runtime.txt", b"runtime smoke"),
        "new_documents-document_kind": kind.pk,
        "new_documents-context_note": number,
    }


post(
    "work_create",
    direction=direction.pk,
    operation_kind=operation.pk,
    assignee=user.pk,
    priority="normal",
)
work = Work.objects.get(creator=user)
post("work_note", work.pk, text="Runtime note", **original("runtime-note"))
post(
    "request_create",
    work.pk,
    recipient="Runtime",
    subject="Proof",
    due_date=str(timezone.localdate()),
)
item = work.requests.get()
post("request_contact", work.pk, item.pk, text="Runtime contact")
post(
    "request_answer",
    work.pk,
    item.pk,
    anchor=request_anchor(item),
    assessment="fulfilled",
    **original("runtime-answer"),
)
item.refresh_from_db()
assert item.status == RequestStatus.FULFILLED
post("work_complete", work.pk, anchor=anchor(work), **original("runtime-result"))
work.refresh_from_db()
assert work.status == WorkStatus.COMPLETED
post("work_reopen", work.pk, anchor=anchor(work), text="Runtime reopen")
work.refresh_from_db()
assert work.status == WorkStatus.OPEN
post(
    "document_create",
    direction=direction.pk,
    document_kind=kind.pk,
    operation_kind=operation.pk,
    context_note="runtime-independent",
    file=SimpleUploadedFile("runtime.txt", b"runtime independent"),
)
doc = Document.objects.get(context_note="runtime-independent")
post("attachment_create", work.pk, "basis", document=doc.pk)
assert work.attachments.filter(document=doc).exists()
assert Document.objects.filter(registrar=user).count() == 4
response = client.get(route("document_download", doc.pk))
assert (
    response.status_code == 200
    and b"".join(response.streaming_content) == b"runtime independent"
)
response.close()
checks.append(("document_download", 200))
assert client.get(route("control")).status_code == 200
checks.append(("control", 200))
client.force_login(reader)
post("work_note", work.pk, status=403, text="Forbidden")
assert client.get(route("document_download", doc.pk)).status_code == 403
checks.append(("document_download", 403))
assert not work.entries.filter(text="Forbidden").exists()
print(f"PASS: {len(checks)} runtime HTTP checks; {checks}")
