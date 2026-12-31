"""Контракты работ и архива: штатные тесты Django на синтетической БД PostgreSQL."""

import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.db.models import ForeignKey
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from activity.history import request_anchor
from activity.models import (
    Purpose,
    Request,
    RequestStatus,
    Work,
    WorkDocument,
    WorkEmployee,
    WorkEmployeeSubject,
    WorkEntry,
    WorkEquipment,
    WorkEquipmentSubject,
    WorkKind,
    WorkStatus,
    WorkSubject,
)
from catalogs.models import (
    CatalogImport,
    Department,
    Direction,
    DocumentKind,
    Employee,
    Equipment,
    OperationKind,
    Organization,
    Position,
    WorkwearItem,
)
from documents.models import (
    Document,
    DocumentEmployee,
    DocumentEmployeeSubject,
    DocumentEntry,
    DocumentEquipment,
    DocumentEquipmentSubject,
    DocumentSubject,
)
from workwear.models import WorkwearLine, WorkwearRequest

from .test_workflows import REGULAR, actor, anchor, fresh_edit_token, route


def department_models(**kwargs):
    return [
        model
        for label in ("catalogs", "documents", "activity", "workwear")
        for model in apps.get_app_config(label).get_models(**kwargs)
    ]


def emit(name, **values):
    print(
        "NF_GATE "
        + json.dumps({"check": name, **values}, ensure_ascii=False, default=str),
        flush=True,
    )


class DepartmentContracts(TestCase):
    """Независимые матрицы прав и состояний, ограничения БД и предметные регрессии."""

    @classmethod
    def setUpTestData(cls):
        cls.a = actor("gate-owner", *REGULAR)
        cls.b = actor("gate-other", *REGULAR)
        cls.m = actor(
            "gate-manager", *REGULAR, "manage_work", "correct_archive", "read_control"
        )
        cls.direction = Direction.objects.create(code="dir", name="PL-gate")
        cls.op = OperationKind.objects.create(
            direction=cls.direction, code="op", name="Fix-gate"
        )
        cls.dk = DocumentKind.objects.create(code="type", name="Memo-gate")
        cls.org = Organization.objects.create(name="Org-gate")
        cls.site = Department.objects.create(name="Department-gate")
        Equipment.objects.create(
            name="Synthetic context", organization=cls.org, department=cls.site
        )
        cls.w = Work.objects.create(
            direction=cls.direction,
            operation_kind=cls.op,
            creator=cls.a,
            assignee=cls.a,
            description="needle-work",
            due_date=timezone.localdate(),
        )
        cls.w.organizations.add(cls.org)
        cls.w.departments.add(cls.site)
        cls.closed = Work.objects.create(
            direction=cls.direction,
            operation_kind=cls.op,
            creator=cls.a,
            assignee=cls.a,
            status=WorkStatus.COMPLETED,
        )
        cls.unassigned = Work.objects.create(
            direction=cls.direction, operation_kind=cls.op, creator=cls.a
        )
        cls.d = Document.objects.create(
            direction=cls.direction,
            operation_kind=cls.op,
            document_kind=cls.dk,
            registrar=cls.a,
            original_name="needle-secret.txt",
            file="originals/fixture",
            size_bytes=7,
            sha256=sha256(b"fixture").hexdigest(),
            number="D-001",
        )
        cls.d.organizations.add(cls.org)
        cls.d.departments.add(cls.site)
        cls.revision = Document.objects.create(
            direction=cls.direction,
            operation_kind=cls.op,
            document_kind=cls.dk,
            registrar=cls.a,
            original_name="v2.txt",
            file="originals/revision",
            size_bytes=2,
            sha256=sha256(b"v2").hexdigest(),
            supersedes=cls.d,
        )
        cls.r = Request.objects.create(
            work=cls.w,
            created_by=cls.a,
            recipient="Dept",
            subject="Need",
            due_date=timezone.localdate(),
        )
        cls.fulfilled = Request.objects.create(
            work=cls.w,
            created_by=cls.a,
            recipient="Dept",
            subject="Done",
            due_date=timezone.localdate(),
            status=RequestStatus.FULFILLED,
        )
        cls.fact = WorkEntry.objects.create(
            work=cls.w, actor=cls.a, kind=WorkKind.CREATED
        )
        cls.request_fact = WorkEntry.objects.create(
            work=cls.w, actor=cls.a, kind=WorkKind.REQUESTED, request=cls.r
        )
        cls.fulfilled_fact = WorkEntry.objects.create(
            work=cls.w, actor=cls.b, kind=WorkKind.FULFILLED, request=cls.fulfilled
        )
        cls.correction = WorkEntry.objects.create(
            work=cls.w,
            actor=cls.a,
            kind=WorkKind.CORRECTION,
            corrects=cls.fact,
            text="needle-history",
        )
        cls.fact.documents.add(cls.d)
        cls.link = WorkDocument.objects.create(
            work=cls.w, document=cls.d, purpose=Purpose.BASIS
        )
        DocumentEntry.objects.create(document=cls.d, actor=cls.a, kind="registered")

    def setUp(self):
        self.files = TemporaryDirectory()
        self.addCleanup(self.files.cleanup)
        override = override_settings(MEDIA_ROOT=self.files.name)
        override.enable()
        self.addCleanup(override.disable)
        Path(self.files.name, "originals").mkdir()
        Path(self.files.name, self.d.file.name).write_bytes(b"fixture")
        Path(self.files.name, self.revision.file.name).write_bytes(b"v2")
        self.client.force_login(self.a)

    def post(self, name, *args, status=302, **data):
        url = route(name, *args)
        if name in {"work_edit", "document_edit", "request_control"} and status in (
            200,
            302,
        ):
            data["edit_token"] = fresh_edit_token(self.client, url)
        response = self.client.post(url, data)
        self.assertEqual(
            response.status_code,
            status,
            (
                name,
                response.status_code,
                getattr(response, "context", None) and response.context.get("form"),
            ),
        )
        return response

    def snapshot(self):
        return {
            m._meta.db_table: list(m.objects.order_by("pk").values())
            for m in department_models(include_auto_created=True)
        }

    def data(self, **overrides):
        return {
            "direction": self.direction.pk,
            "operation_kind": self.op.pk,
            "priority": "normal",
            **overrides,
        }

    def test_route_authorization_and_http_methods(self):
        # Ожидаемые права задаются независимо от проверяемых функций access.py.
        rows = [
            ("home", (), "home", False),
            ("work_list", (), "rw", False),
            ("work_create", (), "aw", True),
            ("work_done", (), "aw", True),
            ("work_detail", (self.w.pk,), "rw", False),
            ("work_edit", (self.w.pk,), "mw", True),
            ("work_claim", (self.unassigned.pk,), "cw", True),
            ("work_assign", (self.w.pk,), "mw", True),
            ("work_note", (self.w.pk,), "cw", True),
            ("work_complete", (self.w.pk,), "mw", True),
            ("work_cancel", (self.w.pk,), "mw", True),
            ("work_reopen", (self.closed.pk,), "mw", True),
            ("work_attention", (self.w.pk,), "mw", True),
            ("request_create", (self.w.pk,), "cw", True),
            ("request_answer", (self.w.pk, self.r.pk), "cw", True),
            ("request_contact", (self.w.pk, self.r.pk), "cw", True),
            ("request_control", (self.w.pk, self.r.pk), "mw", True),
            ("request_cancel", (self.w.pk, self.r.pk), "mw", True),
            ("request_correct", (self.w.pk, self.fulfilled.pk), "mw", True),
            ("history_correct", (self.w.pk, self.fact.pk), "mw", True),
            ("attachment_create", (self.w.pk, "basis"), "attach", True),
            ("attachment_upload", (self.w.pk, "basis"), "upload", True),
            ("attachment_correct", (self.w.pk, self.link.pk), "fixlink", True),
            ("document_list", (), "rd", False),
            ("document_create", (), "ad", True),
            ("document_detail", (self.d.pk,), "rd", False),
            ("document_download", (self.d.pk,), "rd", False),
            ("document_preview", (self.d.pk,), "rd", False),
            ("document_edit", (self.d.pk,), "md", True),
            ("document_revision", (self.d.pk,), "rev", True),
            ("control", (), "control", False),
        ]
        from activity.urls import urlpatterns as work_patterns
        from config.document_urls import urlpatterns as document_patterns

        self.assertCountEqual(
            [r[0] for r in rows],
            [
                "home",
                *(p.name for p in work_patterns),
                *(p.name for p in document_patterns),
            ],
        )
        # Ответственный, коллега, руководитель с базовыми правами, отдельные профили полномочий.
        definitions = [
            ("no-rights", (), False, False),
            ("staff", (), True, False),
            ("work-view", ("view_work",), False, False),
            ("work-add", ("add_work",), False, False),
            ("work-change", ("change_work",), False, False),
            ("work-manage-alone", ("manage_work",), False, False),
            ("work-manage", ("change_work", "manage_work"), False, False),
            ("doc-view", ("view_document",), False, False),
            ("doc-add", ("add_document",), False, False),
            ("doc-change", ("change_document",), False, False),
            ("archive-alone", ("correct_archive",), False, False),
            ("archive-correct", ("change_document", "correct_archive"), False, False),
            ("control-alone", ("read_control",), False, False),
            ("controller", ("view_work", "read_control"), False, False),
            ("work-doc-view", ("change_work", "view_document"), False, False),
            ("inactive", REGULAR, False, True),
        ]
        profiles = [
            (None, set(), False, False, False, "anonymous"),
            (self.a, set(REGULAR), True, True, True, "owner"),
            (self.b, set(REGULAR), False, False, True, "colleague"),
            (
                self.m,
                set(REGULAR) | {"manage_work", "correct_archive", "read_control"},
                False,
                False,
                True,
                "manager",
            ),
        ]
        for name, perms, staff, inactive in definitions:
            u = actor("profile-" + name, *perms, is_staff=staff, is_active=not inactive)
            profiles.append((u, set(perms), False, False, not inactive, name))
        u = get_user_model().objects.create_superuser(
            "gate-super", password="synthetic"
        )
        profiles.append(
            (
                u,
                set(REGULAR) | {"manage_work", "correct_archive", "read_control"},
                False,
                False,
                True,
                "super",
            )
        )
        before = self.snapshot()
        get_count = post_count = 0
        for user, perms, owns, registered, logged, name in profiles:
            c = Client()
            if user:
                c.force_login(user)
            rw = bool({"view_work", "change_work"} & perms)
            rd = bool({"view_document", "change_document"} & perms)
            cw = "change_work" in perms
            mw = cw and (owns or "manage_work" in perms)
            ad = "add_document" in perms
            expected = {
                "rw": rw,
                "rd": rd,
                "aw": "add_work" in perms,
                "cw": cw,
                "mw": mw,
                "ad": ad,
                "md": "change_document" in perms
                and (registered or "correct_archive" in perms),
                "attach": cw and rd,
                "upload": cw and rd and ad,
                "fixlink": mw and rd,
                "rev": ad and rd,
                "control": rw and "read_control" in perms,
            }
            for action, args, permission, postable in rows:
                url = route(action, *args)
                if not logged:
                    want = 302
                elif action == "work_claim":
                    want = 405
                elif action == "home":
                    want = 302 if rw or rd or "add_work" in perms or ad else 200
                elif action == "document_preview":
                    # Текстовый оригинал намеренно не поддерживает встроенный просмотр.
                    want = 415 if rd else 403
                else:
                    want = 200 if expected[permission] else 403
                with self.subTest(profile=name, route=action, method="GET"):
                    response = c.get(url)
                    self.assertEqual(response.status_code, want)
                    if response.streaming:
                        self.assertEqual(
                            b"".join(response.streaming_content), b"fixture"
                        )
                get_count += 1
                # Здесь нет валидной записи разрешённых форм; её покрывают сценарии жизненного цикла.
                if not postable or (not logged or not expected[permission]):
                    want = 302 if not logged else (403 if postable else 405)
                    with self.subTest(profile=name, route=action, method="POST"):
                        self.assertEqual(c.post(url, {}).status_code, want)
                    post_count += 1
        self.assertEqual(before, self.snapshot())
        emit(
            "auth-http",
            routes=len(rows),
            profiles=len(profiles),
            get=get_count,
            post=post_count,
            changed=False,
        )
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.a)
        for action, args, _, postable in rows:
            if postable:
                with self.subTest(csrf=action):
                    self.assertEqual(
                        strict.post(route(action, *args), {}).status_code, 403
                    )
        self.assertEqual(before, self.snapshot())
        emit("csrf", denied=sum(r[3] for r in rows))

    def test_owner_assignment_and_stale_lifecycle(self):
        self.post(
            "work_assign", self.w.pk, status=200, anchor=anchor(self.w), assignee=""
        )
        self.post("work_assign", self.w.pk, status=409, anchor=-1, assignee=self.b.pk)
        count = self.w.entries.count()
        self.post("work_assign", self.w.pk, anchor=anchor(self.w), assignee=self.a.pk)
        self.assertEqual(count, self.w.entries.count())
        self.client.force_login(self.m)
        self.post("work_assign", self.w.pk, anchor=anchor(self.w), assignee="")
        self.w.refresh_from_db()
        self.assertIsNone(self.w.assignee_id)
        self.client.force_login(self.b)
        self.post("work_claim", self.w.pk, anchor=anchor(self.w))
        self.w.refresh_from_db()
        self.assertEqual(self.w.assignee_id, self.b.pk)
        self.post("work_claim", self.w.pk, status=409, anchor=anchor(self.w))
        self.post(
            "work_reopen",
            self.w.pk,
            status=409,
            anchor=anchor(self.w),
            text="already open",
        )
        self.post(
            "work_assign", self.closed.pk, status=403, anchor=0, assignee=self.b.pk
        )
        self.post("work_attention", self.closed.pk, status=403, next_check_at="")
        self.client.force_login(self.m)
        self.post(
            "work_assign", self.closed.pk, status=409, anchor=0, assignee=self.b.pk
        )
        self.post("work_attention", self.closed.pk, status=409, next_check_at="")
        self.post("work_cancel", self.closed.pk, status=409, anchor=0, text="closed")
        self.post("work_complete", self.closed.pk, status=409, anchor=0, text="closed")
        self.post("work_claim", self.closed.pk, status=409, anchor=0)
        self.post("work_reopen", self.closed.pk, status=409, anchor=-1, text="stale")

    def test_creation_edit_and_catalog_fields(self):
        self.client.force_login(self.m)
        self.post("work_create", **self.data(assignee=self.b.pk, basis=self.d.pk))
        new = Work.objects.latest("pk")
        self.assertEqual(new.assignee_id, self.b.pk)
        self.assertEqual(new.attachments.get().document_id, self.d.pk)
        self.client.force_login(self.a)
        self.post("work_create", status=200, **self.data(assignee=self.b.pk))
        self.post(
            "work_done",
            **self.data(result_documents=[self.d.pk], basis=self.revision.pk),
        )
        done = Work.objects.latest("pk")
        self.assertEqual(done.status, WorkStatus.COMPLETED)
        self.assertEqual(
            list(done.entries.filter(kind=WorkKind.COMPLETED).get().documents.all()),
            [self.d],
        )
        self.post(
            "work_edit",
            self.w.pk,
            **self.data(
                description="changed",
                organizations=[self.org.pk],
                departments=[self.site.pk],
            ),
        )
        self.assertEqual(self.w.entries.filter(kind=WorkKind.EDITED).count(), 1)
        self.post(
            "work_edit",
            self.w.pk,
            **self.data(
                description="changed",
                organizations=[self.org.pk],
                departments=[self.site.pk],
            ),
        )
        self.assertEqual(self.w.entries.filter(kind=WorkKind.EDITED).count(), 1)
        self.direction.is_active = False
        self.direction.save()
        self.post(
            "work_edit", self.w.pk, **self.data(description="deactivated retained")
        )
        self.post("work_create", status=200, **self.data())
        self.post(
            "work_edit",
            done.pk,
            status=200,
            **self.data(description="closed no reason"),
        )

    def test_request_and_work_attention(self):
        t = timezone.localdate()
        moment = timezone.localtime().replace(second=0, microsecond=0)
        first = moment.strftime("%Y-%m-%dT%H:%M")
        second = (moment + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
        self.post("work_attention", self.w.pk, next_check_at=first)
        self.post("work_attention", self.w.pk, status=200, next_check_at=second)
        self.post("work_attention", self.w.pk, next_check_at=second, text="move")
        self.post("work_attention", self.w.pk, next_check_at="", text="stop")
        self.w.refresh_from_db()
        self.assertIsNone(self.w.next_check_at)
        self.assertEqual(self.w.entries.filter(kind=WorkKind.CONTROL).count(), 3)
        data = {
            "recipient": "recipient",
            "subject": "new",
            "due_date": str(t),
            "next_check_at": first,
        }
        self.post("request_create", self.w.pk, **data)
        item = self.w.requests.latest("pk")
        self.assertIsNotNone(item.next_check_at)
        self.client.force_login(self.b)
        self.post("request_create", self.w.pk, **data)
        self.assertIsNone(self.w.requests.latest("pk").next_check_at)
        self.client.force_login(self.a)
        self.post("request_create", self.closed.pk, status=409, **data)
        self.post(
            "request_control",
            self.w.pk,
            item.pk,
            status=200,
            due_date=str(t + timedelta(days=1)),
            next_check_at=second,
        )
        self.post(
            "request_control",
            self.w.pk,
            item.pk,
            due_date=str(t + timedelta(days=1)),
            next_check_at=second,
            text="changed",
        )
        item.refresh_from_db()
        self.assertEqual(item.due_date, t + timedelta(days=1))
        self.assertEqual(item.entries.filter(kind=WorkKind.CONTROL).count(), 1)
        self.post(
            "request_cancel", self.w.pk, item.pk, status=409, anchor=-1, text="stale"
        )
        self.post(
            "request_cancel",
            self.w.pk,
            item.pk,
            anchor=request_anchor(item),
            text="irrelevant",
        )
        item.refresh_from_db()
        self.assertEqual(item.status, RequestStatus.CANCELLED)
        self.assertIsNone(item.next_check_at)
        self.post(
            "request_cancel",
            self.w.pk,
            item.pk,
            status=409,
            anchor=request_anchor(item),
            text="again",
        )
        self.post("request_control", self.w.pk, item.pk, status=409, due_date=str(t))
        self.post(
            "request_correct",
            self.w.pk,
            item.pk,
            status=409,
            anchor=request_anchor(item),
            text="not fulfilled",
        )
        self.post(
            "request_correct",
            self.w.pk,
            self.fulfilled.pk,
            status=409,
            anchor=-1,
            text="stale",
        )

    def test_late_answers_and_corrections_no_rewrite(self):
        self.post(
            "request_answer",
            self.w.pk,
            self.r.pk,
            status=409,
            anchor=-1,
            assessment="fulfilled",
            text="stale",
        )
        self.post(
            "request_answer",
            self.w.pk,
            self.r.pk,
            anchor=request_anchor(self.r),
            assessment="fulfilled",
            documents=[self.d.pk],
        )
        self.post(
            "work_complete",
            self.w.pk,
            anchor=anchor(self.w),
            text="first result",
            documents=[self.d.pk],
        )
        self.w.refresh_from_db()
        completion = self.w.entries.filter(kind=WorkKind.COMPLETED).get()
        links = list(self.w.attachments.values_list("pk", "document_id", "purpose"))
        self.post(
            "request_answer",
            self.w.pk,
            self.r.pk,
            anchor=request_anchor(self.r),
            documents=[self.revision.pk],
        )
        late = self.w.entries.filter(kind=WorkKind.LATE).get()
        self.assertEqual(list(late.documents.all()), [self.revision])
        self.assertEqual(
            list(self.w.attachments.values_list("pk", "document_id", "purpose")), links
        )
        self.post(
            "request_contact",
            self.w.pk,
            self.r.pk,
            text="late contact",
            documents=[self.revision.pk],
        )
        self.assertEqual(
            list(self.w.attachments.values_list("pk", "document_id", "purpose")), links
        )
        self.post("history_correct", self.w.pk, completion.pk, text="clarification")
        self.assertEqual(
            self.w.entries.filter(kind=WorkKind.CORRECTION, corrects=completion)
            .get()
            .text,
            "clarification",
        )
        self.post("attachment_correct", self.w.pk, self.link.pk, text="wrong basis")
        self.assertFalse(WorkDocument.objects.filter(pk=self.link.pk).exists())
        self.assertTrue(self.fact.documents.filter(pk=self.d.pk).exists())
        self.assertTrue(completion.documents.filter(pk=self.d.pk).exists())
        self.post("attachment_create", self.w.pk, "material", document=self.revision.pk)
        self.assertFalse(self.w.attachments.filter(document=self.revision).exists())
        self.post("work_reopen", self.w.pk, anchor=anchor(self.w), text="new facts")
        self.post(
            "work_complete",
            self.w.pk,
            anchor=anchor(self.w),
            text="second result",
            documents=[self.revision.pk],
        )
        self.assertEqual(self.w.entries.filter(kind=WorkKind.COMPLETED).count(), 2)
        completion.refresh_from_db()
        self.assertEqual(completion.text, "first result")
        self.assertEqual(list(completion.documents.all()), [self.d])

    def test_parent_scope_and_bad_purpose(self):
        before = self.snapshot()
        for action in (
            "request_answer",
            "request_contact",
            "request_control",
            "request_cancel",
            "request_correct",
        ):
            self.post(action, self.closed.pk, self.r.pk, status=404)
        self.post(
            "history_correct", self.closed.pk, self.fact.pk, status=404, text="wrong"
        )
        self.post(
            "attachment_correct", self.closed.pk, self.link.pk, status=404, text="wrong"
        )
        self.post(
            "attachment_create", self.w.pk, "result", status=404, document=self.d.pk
        )
        self.post("attachment_upload", self.w.pk, "bad", status=404)
        self.assertEqual(
            self.client.get(route("attachment_create", self.w.pk, "bad")).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(route("document_download", 99999)).status_code, 404
        )
        self.assertEqual(before, self.snapshot())
        emit("parent-scope", wrong_parent=7, bad_purpose=3, missing=1)

    def test_document_storage_failure_and_attach(self):
        self.post(
            "attachment_upload",
            self.w.pk,
            "material",
            direction=self.direction.pk,
            document_kind=self.dk.pk,
            file=SimpleUploadedFile("new.txt", b"good"),
        )
        d = Document.objects.latest("pk")
        self.assertEqual(d.sha256, sha256(b"good").hexdigest())
        self.assertTrue(
            self.w.attachments.filter(document=d, purpose=Purpose.MATERIAL).exists()
        )
        self.post(
            "document_edit",
            d.pk,
            direction=self.direction.pk,
            document_kind=self.dk.pk,
            operation_kind=self.op.pk,
            organizations=[self.org.pk],
            departments=[self.site.pk],
            reason="same",
        )
        self.assertEqual(d.entries.count(), 1)
        with patch(
            "activity.document_views.record",
            side_effect=IntegrityError("synthetic attach failure"),
        ):
            r = self.post(
                "attachment_upload",
                self.w.pk,
                "basis",
                direction=self.direction.pk,
                document_kind=self.dk.pk,
                file=SimpleUploadedFile("kept.txt", b"preserve"),
            )
            self.assertIn("/documents/", r.url)
        kept = Document.objects.latest("pk")
        self.assertFalse(self.w.attachments.filter(document=kept).exists())
        self.assertEqual(kept.file.storage.open(kept.file.name).read(), b"preserve")
        # Искажаем прочитанные байты: запись регистрации в БД не должна появиться.
        from django.core.files.base import ContentFile
        from django.core.files.storage import FileSystemStorage

        old = Document.objects.count()
        with patch.object(FileSystemStorage, "_open", return_value=ContentFile(b"bad")):
            r = self.post(
                "document_create",
                status=200,
                direction=self.direction.pk,
                document_kind=self.dk.pk,
                operation_kind=self.op.pk,
                file=SimpleUploadedFile("corrupt.txt", b"good"),
            )
            self.assertContains(r, "Регистрация не подтверждена")
        self.assertEqual(Document.objects.count(), old)
        self.post(
            "document_create",
            status=200,
            direction=self.direction.pk,
            document_kind=self.dk.pk,
            operation_kind=self.op.pk,
            file=SimpleUploadedFile("empty.txt", b""),
        )

    def test_failed_archive_registration_stays_on_attachment_form(self):
        before = Document.objects.count()
        with patch(
            "documents.originals.prepare_original", side_effect=OSError("synthetic")
        ):
            response = self.client.post(
                route("attachment_upload", self.w.pk, "basis"),
                {
                    "direction": self.direction.pk,
                    "operation_kind": self.op.pk,
                    "document_kind": self.dk.pk,
                    "file": SimpleUploadedFile("unavailable.txt", b"archive"),
                },
            )
        self.assertContains(response, "Регистрация не подтверждена")
        self.assertEqual(Document.objects.count(), before)
        self.assertFalse(self.w.entries.filter(kind=WorkKind.ATTACHED).exists())

    def test_failed_context_attach_preserves_archive_and_redirects_htmx(self):
        with patch(
            "activity.document_views.record", side_effect=IntegrityError("synthetic")
        ):
            response = self.client.post(
                route("attachment_upload", self.w.pk, "basis"),
                {
                    "direction": self.direction.pk,
                    "operation_kind": self.op.pk,
                    "document_kind": self.dk.pk,
                    "file": SimpleUploadedFile("kept.txt", b"archive"),
                },
                headers={"HX-Request": "true", "HX-Target": "div#action-panel-content"},
            )
        self.assertEqual(response.status_code, 200)
        doc = Document.objects.latest("pk")
        self.assertIn(route("document_detail", doc.pk), response["HX-Redirect"])
        self.assertFalse(self.w.attachments.filter(document=doc).exists())
        with doc.file.open("rb") as stream:
            self.assertEqual(stream.read(), b"archive")

    def test_occurrence_and_document_only_form_validation(self):
        t = timezone.localdate()
        now = timezone.localtime()
        before = self.snapshot()
        for values in (
            {"occurred_on": str(t + timedelta(days=1))},
            {"occurred_at": (now + timedelta(days=1)).isoformat()},
            {"occurred_on": str(t), "occurred_at": now.isoformat()},
        ):
            self.post(
                "work_note", self.w.pk, status=200, text="future or both", **values
            )
        self.post(
            "request_answer",
            self.w.pk,
            self.r.pk,
            status=200,
            anchor=request_anchor(self.r),
            assessment="partial",
        )
        self.post("work_complete", self.w.pk, status=200, anchor=anchor(self.w))
        self.assertEqual(before, self.snapshot())
        self.post(
            "work_note",
            self.w.pk,
            text="known instant",
            occurred_at=(now - timedelta(minutes=1)).isoformat(),
        )
        self.assertIsNotNone(
            self.w.entries.filter(kind=WorkKind.NOTE).latest("pk").occurred_at
        )
        self.client.force_login(actor("gate-add-only", "add_work"))
        self.post("work_done", **self.data(result="done", result_documents=[self.d.pk]))
        w = Work.objects.latest("pk")
        self.assertFalse(w.attachments.exists())
        self.assertEqual(w.status, WorkStatus.COMPLETED)

    def test_search_and_control_all_filters(self):
        data = {
            "scope": "all",
            "status": "all",
            "direction": self.direction.pk,
            "operation_kind": self.op.pk,
            "assignee": self.a.pk,
            "priority": "normal",
            "organization": self.org.pk,
            "department": self.site.pk,
        }
        for query in ("needle-work", "needle-history", "needle-secret"):
            r = self.client.get(route("work_list"), {**data, "q": query})
            self.assertEqual(r.context["page"].paginator.count, 1)
        for focus, want in (
            ("unassigned", 1),
            ("overdue", 0),
            ("today", 1),
            ("waiting", 1),
            ("attention", 0),
            ("no_due", 1),
        ):
            r = self.client.get(route("work_list"), {"scope": "all", "focus": focus})
            self.assertEqual(r.context["page"].paginator.count, want, focus)
        self.assertEqual(
            self.client.get(route("work_list"), {"scope": "invalid"})
            .context["page"]
            .paginator.count,
            0,
        )
        self.assertEqual(
            self.client.get(
                route("document_list"),
                {
                    "direction": self.direction.pk,
                    "operation_kind": self.op.pk,
                    "document_kind": self.dk.pk,
                    "organization": self.org.pk,
                    "department": self.site.pk,
                    "number": "D-001",
                    "q": "needle-secret",
                },
            )
            .context["page"]
            .paginator.count,
            1,
        )
        self.assertEqual(
            self.client.get(route("document_list"), {"direction": "invalid"})
            .context["page"]
            .paginator.count,
            0,
        )
        r = self.client.get(
            route("work_detail", self.w.pk), {"return": "https://evil.example/"}
        )
        self.assertEqual(r.context["back"], route("work_list"))
        self.client.force_login(self.m)
        for focus, count in (
            ("pending", 1),
            ("overdue", 0),
            ("today", 1),
            ("attention", 0),
        ):
            r = self.client.get(
                route("control"),
                {
                    "requests": focus,
                    "direction": self.direction.pk,
                    "organization": self.org.pk,
                    "assignee": self.a.pk,
                },
            )
            self.assertEqual(r.context["page"].paginator.count, count)
        self.assertEqual(
            self.client.get(route("control"), {"requests": "invalid"}).status_code, 404
        )
        self.assertEqual(
            self.client.get(route("control"), {"direction": "invalid"})
            .context["page"]
            .paginator.count,
            0,
        )

    def test_control_count_links_preserve_filter_intersection(self):
        self.client.force_login(self.m)
        filters = (
            {},
            {"assignee": self.a.pk},
            {"direction": self.direction.pk},
            {"organization": self.org.pk},
            {
                "assignee": self.a.pk,
                "direction": self.direction.pk,
                "organization": self.org.pk,
            },
        )
        for params in filters:
            response = self.client.get(route("control"), params)
            for label, count, query in response.context["counts"]:
                with self.subTest(params=params, label=label):
                    target = self.client.get(route("work_list") + query)
                    self.assertEqual(target.context["page"].paginator.count, count)
            for label, count, query, _ in response.context["scopes"]:
                with self.subTest(params=params, request_scope=label):
                    target = self.client.get(route("control") + query)
                    self.assertEqual(target.context["page"].paginator.count, count)
        invalid = self.client.get(route("control"), {"assignee": "invalid"})
        self.assertNotContains(invalid, route("work_list") + "?scope=all")
        self.assertNotContains(invalid, "?requests=pending")

    def workwear_fixture(self):
        batch = CatalogImport.objects.create(
            source_date=timezone.localdate(), employee_count=1
        )
        employee = Employee.objects.create(
            employee_guid=uuid4(),
            personnel_number="gate-001",
            full_name="Синтетический сотрудник",
            organization=self.org,
            last_seen_import=batch,
        )
        item = WorkwearItem.objects.create(
            code="gate-item", name="Каска", interval_days=365
        )
        request = WorkwearRequest.objects.create(
            organization=self.org,
            created_by=self.a,
            registered_by=self.a,
            registered_at=timezone.now(),
            request_date=timezone.localdate(),
        )
        line = WorkwearLine.objects.create(
            request=request, employee=employee, item=item
        )
        return batch, employee, item, request, line

    def card_constraint_fixture(self, employee, *, affiliation=False):
        equipment = Equipment.objects.get(
            organization=self.org, name="Synthetic context"
        )
        groups = (
            (
                self.w,
                "work",
                WorkSubject,
                WorkEmployee,
                WorkEmployeeSubject,
                WorkEquipment,
                WorkEquipmentSubject,
            ),
            (
                self.d,
                "document",
                DocumentSubject,
                DocumentEmployee,
                DocumentEmployeeSubject,
                DocumentEquipment,
                DocumentEquipmentSubject,
            ),
        )
        fixtures = []
        for (
            owner,
            prefix,
            subject_model,
            emp_model,
            emp_map,
            eq_model,
            eq_map,
        ) in groups:
            subject = subject_model.objects.create(**{prefix: owner}, code="ts_hours")
            fixtures.append((prefix + "_subject", subject, "subject"))
            for target, value, link_model, mapping_model in (
                ("employee", employee, emp_model, emp_map),
                ("equipment", equipment, eq_model, eq_map),
            ):
                link = link_model.objects.create(**{prefix: owner, target: value})
                if affiliation:
                    link.organization_at = self.org
                    link.department_at = self.site
                    link.affiliation_on = timezone.localdate()
                    link.save()
                mapping = mapping_model.objects.create(link=link, subject=subject)
                fixtures.extend(
                    (
                        (prefix + "_" + target, link, "address"),
                        (prefix + "_" + target + "_subject", mapping, "mapping"),
                    )
                )
        return fixtures

    def test_all_named_db_constraints(self):
        t = timezone.localdate()
        now = timezone.now()
        batch, employee, item, request, _line = self.workwear_fixture()
        cases = [
            (
                "personnel_import_nonempty",
                CatalogImport,
                batch.pk,
                {"employee_count": 0},
            ),
            ("personnel_employee_required", Employee, employee.pk, {"full_name": ""}),
            ("workwear_interval_positive", WorkwearItem, item.pk, {"interval_days": 0}),
            (
                "workwear_registration_complete",
                WorkwearRequest,
                request.pk,
                {"registered_by_id": None},
            ),
            (
                "equipment_active_assignment",
                Equipment,
                Equipment.objects.get(organization=self.org).pk,
                {"department_id": None},
            ),
            ("work_period_pair", Work, self.w.pk, {"period_start": t}),
            ("work_status_choice", Work, self.w.pk, {"status": "invalid"}),
            ("work_priority_choice", Work, self.w.pk, {"priority": "bad"}),
            ("work_closed_no_attention", Work, self.closed.pk, {"next_check_at": now}),
            ("document_period_pair", Document, self.d.pk, {"period_end": t}),
            (
                "document_context_origin_choice",
                Document,
                self.d.pk,
                {"context_origin": "invalid"},
            ),
            (
                "document_not_own_predecessor",
                Document,
                self.d.pk,
                {"supersedes_id": self.d.pk},
            ),
            (
                "request_occurrence_choice",
                Request,
                self.r.pk,
                {"sent_on": t, "sent_at": now},
            ),
            ("request_status_choice", Request, self.r.pk, {"status": "invalid"}),
            (
                "request_closed_no_attention",
                Request,
                self.fulfilled.pk,
                {"next_check_at": now},
            ),
            (
                "work_document_purpose_choice",
                WorkDocument,
                self.link.pk,
                {"purpose": "bad"},
            ),
            (
                "work_entry_occurrence_choice",
                WorkEntry,
                self.fact.pk,
                {"occurred_on": t, "occurred_at": now},
            ),
            ("work_entry_kind_choice", WorkEntry, self.fact.pk, {"kind": "invalid"}),
            (
                "document_entry_kind_choice",
                DocumentEntry,
                self.d.entries.get().pk,
                {"kind": "invalid"},
            ),
        ]
        cases.extend(
            [
                ("work_systems_choice", Work, self.w.pk, {"systems": "invalid"}),
                (
                    "work_discrepancies_choice",
                    Work,
                    self.w.pk,
                    {"discrepancies": ["invalid"]},
                ),
                ("work_action_choice", Work, self.w.pk, {"action": "invalid"}),
                (
                    "document_systems_choice",
                    Document,
                    self.d.pk,
                    {"systems": "invalid", "systems_origin": "context"},
                ),
                (
                    "document_discrepancies_choice",
                    Document,
                    self.d.pk,
                    {"discrepancies": ["invalid"], "discrepancies_origin": "context"},
                ),
                (
                    "document_systems_origin_choice",
                    Document,
                    self.d.pk,
                    {"systems": "one_c", "systems_origin": "invalid"},
                ),
                (
                    "document_discrepancies_origin_choice",
                    Document,
                    self.d.pk,
                    {
                        "discrepancies": ["missing_record"],
                        "discrepancies_origin": "invalid",
                    },
                ),
                (
                    "document_systems_origin_pair",
                    Document,
                    self.d.pk,
                    {"systems": "one_c"},
                ),
                (
                    "document_discrepancies_origin_pair",
                    Document,
                    self.d.pk,
                    {"discrepancies": ["missing_record"]},
                ),
            ]
        )
        card_unique = set()
        for prefix, obj, kind in self.card_constraint_fixture(employee):
            model = type(obj)
            data = {
                field.attname: getattr(obj, field.attname)
                for field in model._meta.local_fields
                if not field.primary_key
            }
            with self.subTest(constraint=prefix + "_unique"):
                with self.assertRaises(IntegrityError) as cm, transaction.atomic():
                    model.objects.create(**data)
                self.assertEqual(
                    cm.exception.__cause__.diag.constraint_name, prefix + "_unique"
                )
                card_unique.add(prefix + "_unique")
            if kind == "subject":
                cases.append((prefix + "_code", model, obj.pk, {"code": "invalid"}))
            else:
                cases.append((prefix + "_period", model, obj.pk, {"period_start": t}))
            if kind == "address":
                cases.append(
                    (
                        prefix + "_affiliation",
                        model,
                        obj.pk,
                        {"organization_at_id": self.org.pk},
                    )
                )
            if prefix.startswith("document_"):
                cases.append((prefix + "_origin", model, obj.pk, {"origin": "invalid"}))
        for name, model, pk, values in cases:
            with self.subTest(constraint=name):
                with self.assertRaises(IntegrityError) as cm, transaction.atomic():
                    model.objects.filter(pk=pk).update(**values)
                self.assertEqual(cm.exception.__cause__.diag.constraint_name, name)
        with self.assertRaises(IntegrityError) as cm, transaction.atomic():
            WorkDocument.objects.create(
                work=self.w, document=self.d, purpose=Purpose.BASIS
            )
        self.assertEqual(
            cm.exception.__cause__.diag.constraint_name, "work_document_purpose_unique"
        )
        with self.assertRaises(IntegrityError) as cm, transaction.atomic():
            Employee.objects.create(
                employee_guid=uuid4(),
                personnel_number=employee.personnel_number,
                full_name="Дубликат",
                organization=self.org,
                last_seen_import=batch,
            )
        self.assertEqual(
            cm.exception.__cause__.diag.constraint_name, "personnel_org_number_unique"
        )
        with self.assertRaises(IntegrityError) as cm, transaction.atomic():
            WorkwearLine.objects.create(request=request, employee=employee, item=item)
        self.assertEqual(
            cm.exception.__cause__.diag.constraint_name, "workwear_unique_line"
        )
        expected = {c.name for m in department_models() for c in m._meta.constraints}
        self.assertEqual(
            expected,
            {row[0] for row in cases}
            | card_unique
            | {
                "work_document_purpose_unique",
                "personnel_org_number_unique",
                "workwear_unique_line",
            },
        )
        emit("named-constraints", count=len(expected), names=sorted(expected))

    def test_each_physical_fk_and_m2m_uniqueness(self):
        batch, employee, item, _request, _line = self.workwear_fixture()
        self.org.external_id = "gate-organization"
        self.org.save(update_fields=["external_id"])
        position = Position.objects.create(
            name="Должность", external_id=uuid4(), last_seen_import=batch
        )
        department = Department.objects.create(
            name="Участок", external_id=uuid4(), last_seen_import=batch
        )
        employee.position = position
        employee.department = department
        employee.save(update_fields=["position", "department"])
        Equipment.objects.create(
            name="Техника",
            external_id=uuid4(),
            organization=self.org,
            department=department,
            last_seen_import=batch,
        )
        self.card_constraint_fixture(employee, affiliation=True)
        models = list(department_models(include_auto_created=True))
        tables = {m._meta.db_table for m in models}
        self.assertEqual(len(tables), 33)
        expected = {
            (m._meta.db_table, f.column, f.remote_field.model._meta.db_table)
            for m in models
            for f in m._meta.local_fields
            if isinstance(f, ForeignKey)
        }
        with connection.cursor() as cur:
            cur.execute(
                """SELECT c.conname, c.conrelid::regclass::text, a.attname, c.confrelid::regclass::text
                FROM pg_constraint c JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=c.conkey[1]
                WHERE c.contype='f' AND c.conrelid::regclass::text=ANY(%s) ORDER BY 2,3""",
                [sorted(tables)],
            )
            rows = cur.fetchall()
        self.assertEqual({tuple(row[1:]) for row in rows}, expected)
        self.assertEqual(len(rows), 74)
        from psycopg import sql

        for constraint, table, column, target in rows:
            with self.subTest(fk=constraint):
                with (
                    self.assertRaises(IntegrityError) as cm,
                    transaction.atomic(),
                    connection.cursor() as cur,
                ):
                    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
                    cur.execute(
                        sql.SQL(
                            "UPDATE {} SET {}=%s WHERE id=(SELECT min(id) FROM {})"
                        ).format(
                            sql.Identifier(table),
                            sql.Identifier(column),
                            sql.Identifier(table),
                        ),
                        [-123456],
                    )
                self.assertEqual(
                    cm.exception.__cause__.diag.constraint_name, constraint
                )
        uniques = 0
        for m in models:
            if m._meta.auto_created:
                row = m.objects.first()
                self.assertIsNotNone(row)
                data = {
                    f.attname: getattr(row, f.attname)
                    for f in m._meta.local_fields
                    if not f.primary_key
                }
                with self.assertRaises(IntegrityError), transaction.atomic():
                    m.objects.create(**data)
                uniques += 1
        for model, field, obj in (
            (Direction, "code", self.direction),
            (OperationKind, "code", self.op),
            (DocumentKind, "code", self.dk),
            (Document, "file", self.d),
            (Organization, "external_id", self.org),
            (WorkwearItem, "code", item),
        ):
            data = {
                f.attname: getattr(obj, f.attname)
                for f in model._meta.local_fields
                if not f.primary_key
            }
            data[field] = (
                getattr(obj, field).name if field == "file" else getattr(obj, field)
            )
            with self.assertRaises(IntegrityError), transaction.atomic():
                model.objects.create(**data)
            uniques += 1
        emit("physical-fk", count=len(rows), rows=rows, unique=uniques)
        for obj in (
            self.direction,
            self.op,
            self.dk,
            self.a,
            self.w,
            self.d,
            self.r,
            self.fact,
            batch,
            employee,
            item,
            self.org,
        ):
            with (
                self.subTest(protect=type(obj).__name__),
                self.assertRaises(ProtectedError),
                transaction.atomic(),
            ):
                obj.delete()

    def test_approved_contact_original_only(self):
        # Обращение допускает текст, оригинал или оба значения.
        response = self.client.post(
            route("request_contact", self.w.pk, self.r.pk), {"documents": [self.d.pk]}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            list(self.r.entries.filter(kind=WorkKind.CONTACT).get().documents.all()),
            [self.d],
        )

    def test_contact_validation_and_original_permissions(self):
        # Некорректное обращение и действие не создают факт или связь.
        before = self.snapshot()
        self.post("request_contact", self.w.pk, self.r.pk, status=200)
        self.post("request_contact", self.w.pk, self.r.pk, status=200, text="   ")
        self.post(
            "request_contact", self.w.pk, self.r.pk, status=200, documents=[999999]
        )
        self.post("work_note", self.w.pk, status=200, documents=[self.d.pk])
        self.assertEqual(self.snapshot(), before)
        limited = actor("gate-contact-no-doc", "view_work", "change_work")
        self.client.force_login(limited)
        self.post(
            "request_contact", self.w.pk, self.r.pk, status=200, documents=[self.d.pk]
        )
        self.assertEqual(self.snapshot(), before)
        self.post(
            "request_contact",
            self.w.pk,
            self.r.pk,
            text="contact without archive access",
        )
        entry = self.r.entries.filter(kind=WorkKind.CONTACT).get()
        self.assertFalse(entry.documents.exists())
        self.client.force_login(self.a)
        self.post(
            "request_contact",
            self.w.pk,
            self.r.pk,
            text="with evidence",
            documents=[self.d.pk],
        )
        entry = self.r.entries.filter(kind=WorkKind.CONTACT).latest("pk")
        self.assertEqual(list(entry.documents.all()), [self.d])
        self.assertTrue(
            self.w.attachments.filter(
                document=self.d, purpose=Purpose.MATERIAL
            ).exists()
        )
        # Обращение по закрытому запросу сохраняет доказательство в истории без новой связи.
        self.post(
            "request_contact",
            self.w.pk,
            self.fulfilled.pk,
            documents=[self.revision.pk],
        )
        self.assertEqual(
            list(
                self.fulfilled.entries.filter(kind=WorkKind.CONTACT)
                .get()
                .documents.all()
            ),
            [self.revision],
        )
        self.assertFalse(self.w.attachments.filter(document=self.revision).exists())
        due = self.r.due_date
        self.r.refresh_from_db()
        self.assertEqual(self.r.status, RequestStatus.PENDING)
        self.assertEqual(self.r.due_date, due)

    def test_control_instants_preserve_actual_changes_and_local_display(self):
        # Локальная полночь пересекает границу суток UTC: проверяем хранение и отображение.
        first = timezone.localtime().replace(hour=0, minute=15, second=0, microsecond=0)
        second = first + timedelta(hours=1)
        for action, args, entries, extra in (
            ("work_attention", (self.w.pk,), self.w.entries, {}),
            (
                "request_control",
                (self.w.pk, self.r.pk),
                self.r.entries,
                {"due_date": str(self.r.due_date)},
            ),
        ):
            with self.subTest(action=action):
                count = entries.filter(kind=WorkKind.CONTROL).count()
                self.post(
                    action,
                    *args,
                    next_check_at=first.strftime("%Y-%m-%dT%H:%M"),
                    **extra,
                )
                self.post(
                    action,
                    *args,
                    next_check_at=first.strftime("%Y-%m-%dT%H:%M"),
                    **extra,
                )
                self.post(
                    action,
                    *args,
                    next_check_at=second.strftime("%Y-%m-%dT%H:%M"),
                    text="real change",
                    **extra,
                )
                self.post(
                    action,
                    *args,
                    next_check_at=second.strftime("%Y-%m-%dT%H:%M"),
                    **extra,
                )
                self.assertEqual(
                    entries.filter(kind=WorkKind.CONTROL).count(), count + 2
                )
                change = (
                    entries.filter(kind=WorkKind.CONTROL)
                    .latest("pk")
                    .changes["next_check_at"]
                )
                self.assertEqual(
                    change,
                    {
                        "before": first.astimezone(UTC).isoformat(),
                        "after": second.astimezone(UTC).isoformat(),
                    },
                )
                self.assertEqual(datetime.fromisoformat(change["after"]), second)
        response = self.client.get(route("work_detail", self.w.pk))
        self.assertContains(response, second.strftime("%d.%m.%Y %H:%M"))

    def test_same_instant_work_control_has_no_spurious_history(self):
        moment = timezone.localtime().replace(second=0, microsecond=0)
        data = {"next_check_at": moment.strftime("%Y-%m-%dT%H:%M")}
        self.post("work_attention", self.w.pk, **data)
        count = self.w.entries.filter(kind=WorkKind.CONTROL).count()
        self.post("work_attention", self.w.pk, **data)
        facts = list(
            self.w.entries.filter(kind=WorkKind.CONTROL).values_list(
                "changes", flat=True
            )
        )
        emit("same-work-control", initial_count=count, changes=facts)
        self.assertEqual(len(facts), count)

    def test_same_instant_request_control_has_no_spurious_history(self):
        moment = timezone.localtime().replace(second=0, microsecond=0)
        data = {
            "due_date": str(self.r.due_date),
            "next_check_at": moment.strftime("%Y-%m-%dT%H:%M"),
        }
        self.post("request_control", self.w.pk, self.r.pk, **data)
        count = self.r.entries.filter(kind=WorkKind.CONTROL).count()
        self.post("request_control", self.w.pk, self.r.pk, **data)
        facts = list(
            self.r.entries.filter(kind=WorkKind.CONTROL).values_list(
                "changes", flat=True
            )
        )
        emit("same-request-control", initial_count=count, changes=facts)
        self.assertEqual(len(facts), count)

    def test_request_state_matrix(self):
        # Для каждой достижимой пары состояний проверяем 6 действий через POST.
        # 3 × 3 без ожидающего запроса в двух закрытых состояниях = 7 пар; проверки разделены savepoint.
        matrix = []
        for ws in WorkStatus.values:
            for rs in RequestStatus.values:
                if ws != WorkStatus.OPEN and rs == RequestStatus.PENDING:
                    continue
                for action in (
                    "request_answer",
                    "request_contact",
                    "request_control",
                    "request_cancel",
                    "request_correct",
                    "request_create",
                ):
                    with (
                        self.subTest(work=ws, request=rs, action=action),
                        transaction.atomic(),
                    ):
                        w = Work.objects.create(
                            direction=self.direction,
                            operation_kind=self.op,
                            creator=self.a,
                            assignee=self.a,
                            status=ws,
                        )
                        req = Request.objects.create(
                            work=w,
                            created_by=self.a,
                            recipient="Dept",
                            subject="Test",
                            due_date=timezone.localdate(),
                            status=rs,
                        )
                        fact = WorkEntry.objects.create(
                            work=w,
                            actor=self.a,
                            request=req,
                            kind=WorkKind.FULFILLED
                            if rs == RequestStatus.FULFILLED
                            else WorkKind.REQUESTED,
                        )
                        pending = ws == WorkStatus.OPEN and rs == RequestStatus.PENDING
                        before = self.snapshot()
                        expected = 302
                        if action == "request_answer":
                            data = {"text": "answer", "anchor": request_anchor(req)}
                            if pending:
                                data["assessment"] = "fulfilled"
                        elif action == "request_contact":
                            data = {"text": "contact"}
                        elif action == "request_control":
                            data = {
                                "due_date": str(req.due_date + timedelta(days=1)),
                                "text": "move",
                            }
                            expected = 302 if pending else 409
                        elif action == "request_cancel":
                            data = {"text": "cancel", "anchor": request_anchor(req)}
                            expected = 302 if pending else 409
                        elif action == "request_correct":
                            data = {"text": "correct", "anchor": fact.pk}
                            expected = (
                                302
                                if ws == WorkStatus.OPEN
                                and rs == RequestStatus.FULFILLED
                                else 409
                            )
                        else:
                            data = {
                                "recipient": "Other",
                                "subject": "New",
                                "due_date": str(timezone.localdate()),
                            }
                            expected = 302 if ws == WorkStatus.OPEN else 409
                        args = (w.pk,) if action == "request_create" else (w.pk, req.pk)
                        url = route(action, *args)
                        if action == "request_control" and expected == 302:
                            data["edit_token"] = fresh_edit_token(self.client, url)
                        r = self.client.post(url, data)
                        self.assertEqual(r.status_code, expected)
                        w.refresh_from_db()
                        req.refresh_from_db()
                        self.assertEqual(w.status, ws)
                        if expected == 409:
                            self.assertEqual(self.snapshot(), before)
                        else:
                            expected_state = rs
                            if action == "request_answer" and pending:
                                expected_state = RequestStatus.FULFILLED
                            if action == "request_cancel":
                                expected_state = RequestStatus.CANCELLED
                            if action == "request_correct":
                                expected_state = RequestStatus.PENDING
                            self.assertEqual(req.status, expected_state)
                            if action == "request_answer":
                                self.assertEqual(
                                    req.entries.latest("pk").kind,
                                    WorkKind.FULFILLED if pending else WorkKind.LATE,
                                )
                        matrix.append([ws, rs, action, expected])
                        transaction.set_rollback(True)
        emit("request-state-matrix", count=len(matrix), cases=matrix)

    def test_work_state_matrix(self):
        rows = []
        for ws in WorkStatus.values:
            for action in (
                "work_assign",
                "work_note",
                "work_complete",
                "work_cancel",
                "work_reopen",
                "work_attention",
                "work_claim",
                "work_edit",
            ):
                with self.subTest(work=ws, action=action), transaction.atomic():
                    w = Work.objects.create(
                        direction=self.direction,
                        operation_kind=self.op,
                        creator=self.a,
                        assignee=None if action == "work_claim" else self.a,
                        status=ws,
                    )
                    data = {"anchor": anchor(w), "text": "reason"}
                    if action == "work_assign":
                        data["assignee"] = self.b.pk
                    if action == "work_attention":
                        data["next_check_at"] = timezone.localtime().strftime(
                            "%Y-%m-%dT%H:%M"
                        )
                    if action == "work_edit":
                        data = self.data(description="edit", reason="reason")
                    expected = (
                        302
                        if action in ("work_note", "work_edit")
                        or (action == "work_reopen" and ws != WorkStatus.OPEN)
                        or (action != "work_reopen" and ws == WorkStatus.OPEN)
                        else 409
                    )
                    before = self.snapshot()
                    url = route(action, w.pk)
                    if action == "work_edit":
                        data["edit_token"] = fresh_edit_token(self.client, url)
                    self.assertEqual(
                        self.client.post(url, data).status_code,
                        expected,
                    )
                    w.refresh_from_db()
                    if expected == 409:
                        self.assertEqual(self.snapshot(), before)
                    else:
                        want = {
                            "work_complete": WorkStatus.COMPLETED,
                            "work_cancel": WorkStatus.CANCELLED,
                            "work_reopen": WorkStatus.OPEN,
                        }.get(action, ws)
                        self.assertEqual(w.status, want)
                    rows.append([ws, action, expected])
                    transaction.set_rollback(True)
        emit("work-state-matrix", count=len(rows), cases=rows)

    def test_remaining_history_format_and_period_filter_paths(self):
        t = timezone.localdate()
        start = t - timedelta(days=7)
        self.w.period_start = start
        self.w.period_end = t
        self.w.save(update_fields=["period_start", "period_end"])
        self.d.period_start = start
        self.d.period_end = t
        self.d.document_date = t
        self.d.save(update_fields=["period_start", "period_end", "document_date"])
        extra = Organization.objects.create(name="ZZ-gate")
        self.w.organizations.add(extra)
        self.assertIn("+1", str(self.w))
        self.assertIn(start.strftime("%d.%m.%Y"), str(self.w))
        self.assertIn(t.strftime("%d.%m.%Y"), str(self.d))
        for url in (route("work_list"), route("document_list")):
            r = self.client.get(
                url, {"scope": "all", "period_start": str(start), "period_end": str(t)}
            )
            self.assertEqual(r.context["page"].paginator.count, 1)
            r = self.client.get(
                url, {"scope": "all", "period_start": str(t + timedelta(days=1))}
            )
            self.assertEqual(r.context["page"].paginator.count, 0)
        moment = timezone.localtime().replace(second=0, microsecond=0)
        changes = {
            "direction": {"before": 999999, "after": self.direction.pk},
            "organizations": {"before": [], "after": [self.org.pk, extra.pk]},
            "assignee": {"before": None, "after": self.a.pk},
            "description": {"before": "", "after": "history-text"},
            "priority": {"before": "normal", "after": "high"},
            "purpose": {"before": None, "after": "basis"},
            "next_check_at": {"before": None, "after": moment.isoformat()},
            "due_date": {"before": None, "after": t.isoformat()},
        }
        WorkEntry.objects.create(
            work=self.w, actor=self.a, kind=WorkKind.EDITED, changes=changes
        )
        # Второй факт с тем же справочником проверяет кеш одного запроса.
        WorkEntry.objects.create(
            work=self.w,
            actor=self.a,
            kind=WorkKind.EDITED,
            changes={
                "direction": {"before": self.direction.pk, "after": self.direction.pk}
            },
            text="repeat catalog reference",
        )
        r = self.client.get(route("work_detail", self.w.pk))
        self.assertContains(r, "Недоступное значение")
        self.assertContains(r, "history-text")
        self.assertContains(r, "ZZ-gate")
        self.assertContains(r, moment.strftime("%d.%m.%Y %H:%M"))
        self.assertContains(r, "Высокий")
        self.assertContains(r, "Основание")
        self.client.force_login(actor("gate-history-reader", "view_work"))
        r = self.client.get(route("work_detail", self.w.pk))
        self.assertNotContains(r, "Назначение:")
        self.assertContains(r, "history-text")

    def test_native_admin_full_catalog_and_user_group_boundaries(self):
        from django.contrib.auth.models import Group

        user = get_user_model().objects.create_superuser(
            "gate-admin", password="synthetic"
        )
        group = Group.objects.create(name="gate-group")
        staff = actor("gate-admin-staff", is_staff=True)
        staff.user_permissions.add(
            *Permission.objects.filter(
                codename__in=[
                    "view_user",
                    "add_user",
                    "change_user",
                    "delete_user",
                    "view_group",
                    "add_group",
                    "change_group",
                    "delete_group",
                ]
            )
        )
        # Сотрудник staff с правами моделей не администрирует пользователей и группы по принятой политике.
        for model, pk in (("accounts_user", self.a.pk), ("auth_group", group.pk)):
            for action, args in (("add", []), ("change", [pk]), ("delete", [pk])):
                self.client.force_login(staff)
                url = reverse("admin:" + model + "_" + action, args=args)
                self.assertEqual(self.client.post(url, {}).status_code, 403)
                self.client.force_login(user)
                want = 403 if model == "accounts_user" and action == "delete" else 200
                self.assertEqual(self.client.get(url).status_code, want)
        for model, obj in (
            ("catalogs_direction", self.direction),
            ("catalogs_operationkind", self.op),
            ("catalogs_documentkind", self.dk),
            ("catalogs_organization", self.org),
            ("catalogs_department", self.site),
        ):
            for act, args in (("changelist", []), ("add", []), ("change", [obj.pk])):
                self.assertEqual(
                    self.client.get(
                        reverse(f"admin:{model}_{act}", args=args)
                    ).status_code,
                    403
                    if act == "add"
                    and model
                    in {
                        "catalogs_direction",
                        "catalogs_operationkind",
                        "catalogs_documentkind",
                    }
                    else 200,
                )
            self.assertEqual(
                self.client.get(
                    reverse(f"admin:{model}_delete", args=[obj.pk])
                ).status_code,
                403,
            )
        emit("native-admin", catalogs=5, account_group_actions=12)

    def test_defensive_and_true_no_change_paths(self):
        before = self.snapshot()
        self.post("work_cancel", self.w.pk, status=409, anchor=-1, text="stale")
        self.assertEqual(before, self.snapshot())
        self.post("work_attention", self.w.pk, next_check_at="")
        self.post(
            "request_control",
            self.w.pk,
            self.r.pk,
            due_date=str(self.r.due_date),
            next_check_at="",
        )
        self.assertEqual(before, self.snapshot())
        # Привилегированная SQL-запись может создать намеренно несогласованную строку.
        # Штатные представления её не создают; исправление должно быть отклонено.
        bad = Request.objects.create(
            work=self.w,
            created_by=self.a,
            recipient="dept",
            subject="bad synthetic",
            due_date=timezone.localdate(),
            status=RequestStatus.FULFILLED,
        )
        self.post(
            "request_correct",
            self.w.pk,
            bad.pk,
            status=409,
            anchor=0,
            text="no prior fact",
        )
        self.assertEqual(bad.status, RequestStatus.FULFILLED)


class ConfigurationAndNativePrimitives(TestCase):
    """Границы конфигурации и нативных средств Django."""

    def test_isolated_settings_guard_paths_and_wsgi(self):
        import os
        import runpy

        from django.core.exceptions import ImproperlyConfigured

        from config import settings as cfg

        env = {
            "VEQTA_NF_ENV": "isolated",
            "DJANGO_SECRET_KEY": "synthetic-only-" + ("x" * 60),
            "VEQTA_NF_MODE": "migration",
            "DB_HOST": "127.0.0.1",
            "DB_PORT": "55440",
            "DB_NAME": "veqta_dev",
            "DB_USER": "veqta_dev_migrator",
            "DB_PASSWORD": "synthetic",
        }
        # run_path проверяет конфигурацию без подключений и изменения глобальных настроек Django.
        cases = [
            ("VEQTA_NF_ENV", ""),
            ("VEQTA_NF_ENV", "production"),
            ("DJANGO_SECRET_KEY", "short"),
            ("DJANGO_SECRET_KEY", "django-insecure-" + ("x" * 60)),
            ("VEQTA_NF_MODE", "other"),
            ("DB_HOST", "10.0.2.7"),
            ("DB_NAME", "veqta_prod"),
            ("DB_USER", "postgres"),
            ("DB_PORT", "abc"),
            ("DB_PORT", "1"),
            ("DB_PORT", "99999"),
            ("DB_PORT", "5432"),
            ("DB_PORT", "55439"),
            ("DB_PASSWORD", ""),
        ]
        for key, val in cases:
            with (
                self.subTest(
                    setting=key, value=val if "SECRET" not in key else "<synthetic>"
                ),
                patch.dict(os.environ, {**env, key: val}, clear=False),
                self.assertRaises(ImproperlyConfigured),
            ):
                runpy.run_path(cfg.__file__)
        with patch.dict(os.environ, env, clear=False):
            self.assertEqual(
                runpy.run_path(cfg.__file__)["DATABASES"]["default"]["USER"],
                "veqta_dev_migrator",
            )
        with patch.dict(
            os.environ,
            {**env, "VEQTA_NF_MODE": "runtime", "DB_USER": "veqta_dev_runtime"},
            clear=False,
        ):
            self.assertEqual(
                runpy.run_path(cfg.__file__)["DATABASES"]["default"]["USER"],
                "veqta_dev_runtime",
            )
        # Проверка отклонения пути хранилища за пределами проекта.
        # Для покрытия исполняем исходный файл с адресной подменой Path.resolve.
        original = Path.resolve
        with TemporaryDirectory() as td:
            outside = Path(td)

            def resolve(path, *args, **kwargs):
                return (
                    outside
                    if path.name == "originals" and path.parent.name == "private"
                    else original(path, *args, **kwargs)
                )

            with (
                patch.dict(os.environ, env, clear=False),
                patch.object(Path, "resolve", resolve),
                self.assertRaises(ImproperlyConfigured),
            ):
                runpy.run_path(cfg.__file__)
        from config.wsgi import application

        self.assertTrue(callable(application))
        emit("configuration-guards", negative=len(cases) + 1, positive=2, wsgi=True)
