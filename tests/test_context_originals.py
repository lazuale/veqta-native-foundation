"""Регистрация оригиналов в рабочих формах и защищённый просмотр."""

from base64 import b64decode
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from activity.models import (
    Purpose,
    Request,
    RequestStatus,
    Work,
    WorkEntry,
    WorkKind,
    WorkStatus,
)
from catalogs.models import (
    Department,
    Direction,
    DocumentKind,
    Equipment,
    OperationKind,
    Organization,
)
from documents.models import Document, DocumentEntry
from tests.test_workflows import REGULAR, actor, anchor, route

PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jf2kAAAAASUVORK5CYII="
)


class ContextOriginals(TestCase):
    """Регистрация в контексте работы, отказ публикации и проверка выдачи."""

    @classmethod
    def setUpTestData(cls):
        cls.user = actor("context-user", *REGULAR)
        cls.reader = actor(
            "context-reader", "view_work", "change_work", "view_document"
        )
        cls.blind = actor("context-blind", "view_work", "change_work", "add_document")
        cls.direction = Direction.objects.create(code="pl", name="ПЛ")
        cls.operation = OperationKind.objects.create(
            direction=cls.direction, code="fix", name="Исправление"
        )
        cls.kind = DocumentKind.objects.create(code="sz", name="СЗ")
        cls.org = Organization.objects.create(name="АВМ")
        cls.site = Department.objects.create(name="Аббакумово")
        Equipment.objects.create(
            name="Synthetic", organization=cls.org, department=cls.site
        )

    def setUp(self):
        files = TemporaryDirectory()
        self.addCleanup(files.cleanup)
        setting = override_settings(MEDIA_ROOT=files.name)
        setting.enable()
        self.addCleanup(setting.disable)
        self.client.force_login(self.user)

    def upload(self, slot="documents", number="001", name="original.png", content=PNG):
        return {
            f"new_{slot}-file": SimpleUploadedFile(name, content),
            f"new_{slot}-document_kind": self.kind.pk,
            f"new_{slot}-context_note": number,
        }

    def work_data(self):
        return {
            "direction": self.direction.pk,
            "operation_kind": self.operation.pk,
            "organizations": [self.org.pk],
            "departments": [self.site.pk],
            "period_start": "2026-12-01",
            "period_end": "2026-12-31",
            "priority": "normal",
            "assignee": self.user.pk,
        }

    def work(self):
        self.assertEqual(
            self.client.post(route("work_create"), self.work_data()).status_code, 302
        )
        return Work.objects.latest("pk")

    def request(self, work):
        return Request.objects.create(
            work=work,
            created_by=self.user,
            recipient="Отдел",
            subject="Ответ",
            due_date=timezone.localdate(),
        )

    def assert_original(self, work, kind, number, purpose=None):
        doc = Document.objects.get(context_note=number)
        self.assertEqual(doc.direction, self.direction)
        self.assertEqual(list(doc.organizations.all()), [self.org])
        self.assertEqual(list(doc.departments.all()), [self.site])
        self.assertEqual(doc.period_start, work.period_start)
        self.assertEqual(doc.period_end, work.period_end)
        self.assertEqual(doc.registrar, self.user)
        self.assertEqual(doc.sha256, sha256(PNG).hexdigest())
        with doc.file.open("rb") as file:
            self.assertEqual(file.read(), PNG)
        self.assertEqual(DocumentEntry.objects.filter(document=doc).count(), 1)
        self.assertTrue(work.entries.filter(kind=kind, documents=doc).exists())
        if purpose:
            self.assertTrue(
                work.attachments.filter(document=doc, purpose=purpose).exists()
            )
        else:
            self.assertFalse(work.attachments.filter(document=doc).exists())
        return doc

    def test_create_with_original_basis(self):
        response = self.client.post(
            route("work_create"), {**self.work_data(), **self.upload("basis")}
        )
        self.assertEqual(response.status_code, 302)
        self.assert_original(
            Work.objects.get(), WorkKind.ATTACHED, "001", Purpose.BASIS
        )

    def test_completed_work_with_basis_and_result_original(self):
        response = self.client.post(
            route("work_done"),
            {
                **self.work_data(),
                **self.upload("basis", "basis"),
                **self.upload("result_documents", "result"),
            },
        )
        self.assertEqual(response.status_code, 302)
        work = Work.objects.get()
        self.assertEqual(work.status, WorkStatus.COMPLETED)
        self.assert_original(work, WorkKind.ATTACHED, "basis", Purpose.BASIS)
        self.assert_original(work, WorkKind.COMPLETED, "result", Purpose.RESULT)

    def test_note_and_complete_with_originals(self):
        work = self.work()
        self.assertEqual(
            self.client.post(
                route("work_note", work.pk), {"text": "Исправлено", **self.upload()}
            ).status_code,
            302,
        )
        self.assert_original(work, WorkKind.NOTE, "001", Purpose.MATERIAL)
        self.assertEqual(
            self.client.post(
                route("work_complete", work.pk),
                {"anchor": anchor(work), **self.upload(number="002")},
            ).status_code,
            302,
        )
        self.assert_original(work, WorkKind.COMPLETED, "002", Purpose.RESULT)
        work.refresh_from_db()
        self.assertEqual(work.status, WorkStatus.COMPLETED)

    def test_contact_partial_fulfilled_and_late(self):
        work = self.work()
        item = self.request(work)
        self.assertEqual(
            self.client.post(
                route("request_contact", work.pk, item.pk),
                self.upload(number="contact"),
            ).status_code,
            302,
        )
        self.assert_original(work, WorkKind.CONTACT, "contact", Purpose.MATERIAL)
        for assessment, kind in (
            ("partial", WorkKind.PARTIAL),
            ("fulfilled", WorkKind.FULFILLED),
        ):
            self.assertEqual(
                self.client.post(
                    route("request_answer", work.pk, item.pk),
                    {
                        "anchor": 0,
                        "assessment": assessment,
                        **self.upload(number=assessment),
                    },
                ).status_code,
                302,
            )
            self.assert_original(work, kind, assessment, Purpose.MATERIAL)
            item.refresh_from_db()
            self.assertEqual(
                item.status,
                RequestStatus.PENDING
                if assessment == "partial"
                else RequestStatus.FULFILLED,
            )
        fact = work.entries.get(kind=WorkKind.FULFILLED)
        self.assertEqual(
            self.client.post(
                route("request_answer", work.pk, item.pk),
                {"anchor": fact.pk, **self.upload(number="late")},
            ).status_code,
            302,
        )
        self.assert_original(work, WorkKind.LATE, "late")

    def test_permissions_for_direct_upload_and_preview(self):
        work = self.work()
        self.client.post(route("work_note", work.pk), {"text": "ok", **self.upload()})
        doc = Document.objects.get()
        for user in (self.reader, self.blind):
            self.client.force_login(user)
            self.assertNotContains(
                self.client.get(route("work_note", work.pk)), "Загрузить файл"
            )
            self.assertEqual(
                self.client.post(
                    route("work_note", work.pk),
                    {"text": "forbidden", **self.upload(number="no")},
                ).status_code,
                403,
            )
        self.assertEqual(
            self.client.get(route("document_preview", doc.pk)).status_code, 403
        )
        self.client.force_login(self.reader)
        self.assertEqual(
            self.client.get(route("document_preview", doc.pk)).status_code, 200
        )
        self.assertEqual(Document.objects.count(), 1)
        self.client.logout()
        self.assertEqual(
            self.client.get(route("document_preview", doc.pk)).status_code, 302
        )

    def test_validation_and_conflict_do_not_register(self):
        work = self.work()
        target = route("work_complete", work.pk)
        self.assertEqual(
            self.client.post(target, {"anchor": -1, **self.upload()}).status_code, 409
        )
        self.request(work)
        self.assertEqual(
            self.client.post(
                target, {"anchor": anchor(work), **self.upload()}
            ).status_code,
            200,
        )
        note = route("work_note", work.pk)
        self.assertEqual(
            self.client.post(
                note, {"text": "ok", **self.upload(), "new_documents-document_kind": ""}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                note, {"text": "ok", **self.upload(content=b"")}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                note, {"text": "ok", **self.upload(), "_document_picker": "documents:1"}
            ).status_code,
            200,
        )
        self.assertFalse(Document.objects.exists())

    def test_storage_error_rolls_back_fact_and_registration(self):
        work = self.work()
        with (
            self.assertLogs("documents.originals", level="ERROR") as logged,
            patch(
                "activity.originals.prepare_original",
                side_effect=OSError("synthetic-sensitive-filename"),
            ),
        ):
            response = self.client.post(
                route("work_complete", work.pk),
                {"anchor": anchor(work), **self.upload()},
            )
        self.assertContains(response, "Регистрация не подтверждена")
        self.assertIn("OSError", logged.output[0])
        self.assertNotIn("synthetic-sensitive-filename", logged.output[0])
        work.refresh_from_db()
        self.assertEqual(work.status, WorkStatus.OPEN)
        self.assertFalse(Document.objects.exists())
        self.assertFalse(
            WorkEntry.objects.filter(work=work, kind=WorkKind.COMPLETED).exists()
        )

    def test_database_failure_after_file_write_rolls_back_registration(self):
        work = self.work()
        # Реальная запись файла, затем ошибка записи факта регистрации.
        with patch(
            "documents.history.DocumentEntry.objects.create",
            side_effect=IntegrityError("synthetic"),
        ):
            response = self.client.post(
                route("work_complete", work.pk),
                {"anchor": anchor(work), **self.upload()},
            )
        self.assertContains(response, "Регистрация не подтверждена")
        work.refresh_from_db()
        self.assertEqual(work.status, WorkStatus.OPEN)
        self.assertFalse(Document.objects.exists())
        self.assertFalse(work.attachments.exists())
        self.assertFalse(work.entries.filter(kind=WorkKind.COMPLETED).exists())
        from django.conf import settings

        files = [p for p in Path(settings.MEDIA_ROOT).rglob("*") if p.is_file()]
        # Файловая система и SQL не образуют одну транзакцию.
        # При неопределённом исходе не удаляем файл вслепую; он требует сверки.
        self.assertEqual([p.read_bytes() for p in files], [PNG])

    def test_database_error_aborts_each_contextual_publication(self):
        work = self.work()
        item = self.request(work)
        before = work.entries.count()
        for name, args, data in (
            ("work_create", (), {**self.work_data(), **self.upload("basis")}),
            ("work_note", (work.pk,), {"text": "note", **self.upload()}),
            (
                "request_answer",
                (work.pk, item.pk),
                {"anchor": 0, "assessment": "fulfilled", **self.upload()},
            ),
            ("request_contact", (work.pk, item.pk), self.upload()),
        ):
            with (
                self.subTest(name=name),
                patch(
                    "documents.history.DocumentEntry.objects.create",
                    side_effect=IntegrityError("synthetic"),
                ),
            ):
                response = self.client.post(route(name, *args), data)
                self.assertContains(response, "Регистрация не подтверждена")
                self.assertFalse(Document.objects.exists())
                self.assertEqual(Work.objects.count(), 1)
                self.assertEqual(work.entries.count(), before)
                self.assertFalse(work.attachments.exists())
                item.refresh_from_db()
                self.assertEqual(item.status, RequestStatus.PENDING)

    def test_second_publication_failure_rolls_back_both_documents(self):
        from django.conf import settings

        from documents.originals import record_registration

        def register(document):
            if document.context_note == "result":
                with connection.cursor() as cursor:
                    cursor.execute("SELECT 1 / 0")
            return record_registration(document)

        with patch("documents.originals.record_registration", side_effect=register):
            response = self.client.post(
                route("work_done"),
                {
                    **self.work_data(),
                    **self.upload("basis", "basis"),
                    **self.upload("result_documents", "result"),
                },
            )
        self.assertContains(response, "Регистрация не подтверждена")
        self.assertFalse(Work.objects.exists())
        self.assertFalse(Document.objects.exists())
        self.assertFalse(DocumentEntry.objects.exists())
        self.assertFalse(WorkEntry.objects.exists())
        self.assertEqual(
            sum(p.is_file() for p in Path(settings.MEDIA_ROOT).rglob("*")),
            2,
        )

    def test_read_error_in_protected_preview_closes_stream(self):
        from unittest.mock import Mock

        work = self.work()
        self.assertEqual(
            self.client.post(
                route("work_note", work.pk),
                {
                    "text": "ok",
                    **self.upload(),
                },
            ).status_code,
            302,
        )
        doc = Document.objects.get()
        stream = Mock()
        stream.read.side_effect = OSError("synthetic-sensitive")
        with (
            patch("django.db.models.fields.files.FieldFile.open", return_value=stream),
            self.assertLogs("documents.originals", level="ERROR") as logged,
        ):
            response = self.client.get(route("document_preview", doc.pk))
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("synthetic-sensitive", logged.output[0])
        stream.close.assert_called_once()

    def test_failed_cleanup_reports_unpublished_file_without_database_record(self):
        from django.conf import settings

        from activity.originals import prepare_original

        def prepare(form, user):
            if form.cleaned_data["context_note"] == "failed":
                raise OSError("synthetic")
            return prepare_original(form, user)

        with (
            patch("activity.originals.prepare_original", side_effect=prepare),
            patch(
                "django.db.models.fields.files.FieldFile.delete",
                side_effect=OSError("synthetic"),
            ),
            self.assertLogs("documents.originals", level="ERROR") as logged,
        ):
            response = self.client.post(
                route("work_done"),
                {
                    **self.work_data(),
                    **self.upload("basis", "prepared"),
                    **self.upload("result_documents", "failed"),
                },
            )
        self.assertContains(response, "Регистрация не подтверждена")
        self.assertFalse(Document.objects.exists())
        self.assertFalse(Work.objects.exists())
        self.assertEqual(len(logged.output), 2)
        self.assertEqual(
            sum(p.is_file() for p in Path(settings.MEDIA_ROOT).rglob("*")), 1
        )

    def test_completed_card_queries_are_bounded_by_result_count(self):
        work = self.work()
        work.status = WorkStatus.COMPLETED
        work.save(update_fields=["status"])
        result = WorkEntry.objects.create(
            work=work, actor=self.user, kind=WorkKind.COMPLETED
        )
        documents = Document.objects.bulk_create(
            [
                Document(
                    direction=self.direction,
                    operation_kind=self.operation,
                    document_kind=self.kind,
                    registrar=self.user,
                    number=f"scale-{i}",
                    original_name="synthetic.png",
                    file=f"synthetic/{i}.png",
                    size_bytes=len(PNG),
                    sha256=sha256(PNG).hexdigest(),
                )
                for i in range(100)
            ]
        )
        for doc in documents:
            doc.organizations.add(self.org)
            doc.departments.add(self.site)
        queries = []
        sizes = []
        for count in (1, 25, 100):
            result.documents.set(documents[:count])
            with CaptureQueriesContext(connection) as captured:
                response = self.client.get(route("work_detail", work.pk))
                self.assertContains(response, f"scale-{min(count, 20) - 1}")
                self.assertEqual(
                    len(response.context["result_documents"]), min(count, 20)
                )
            queries.append(len(captured))
            sizes.append(len(response.content))
            if count > 20:
                self.assertNotContains(response, f"scale-{count - 1}")
            seen = []
            for number in range(1, (count + 19) // 20 + 1):
                page = self.client.get(
                    route("work_detail", work.pk), {"result_docs_page": number}
                )
                seen.extend(doc.pk for doc in page.context["result_documents"])
                self.assertContains(page, f"scale-{min(number * 20, count) - 1}")
            self.assertEqual(seen, [doc.pk for doc in documents[:count]])
        print(
            f"MEASURE completed_card result_counts=[1,25,100] queries={queries} html_bytes={sizes}"
        )
        self.assertLessEqual(max(queries) - min(queries), 1)

    def test_basis_selection_and_upload_not_silently_discarded(self):
        work = self.work()
        self.client.post(route("work_note", work.pk), {"text": "ok", **self.upload()})
        doc = Document.objects.get()
        response = self.client.post(
            route("work_create"),
            {**self.work_data(), "basis": doc.pk, **self.upload("basis", "duplicate")},
        )
        self.assertContains(response, "не оба варианта")
        self.assertEqual(Work.objects.count(), 1)
        self.assertEqual(Document.objects.count(), 1)

    def test_preview_image_pdf_mime_and_invalid_signatures(self):
        work = self.work()
        for number, name, content, media in (
            ("image", "photo.png", PNG, "image/png"),
            (
                "pdf",
                "letter.pdf",
                (Path(__file__).parent / "fixtures/context-original.pdf").read_bytes(),
                "application/pdf",
            ),
            (
                "jpg",
                "photo.jpg",
                (Path(__file__).parent / "fixtures/context-original.jpg").read_bytes(),
                "image/jpeg",
            ),
            (
                "gif",
                "photo.gif",
                (Path(__file__).parent / "fixtures/context-original.gif").read_bytes(),
                "image/gif",
            ),
            (
                "webp",
                "photo.webp",
                (Path(__file__).parent / "fixtures/context-original.webp").read_bytes(),
                "image/webp",
            ),
            ("html", "page.html", b"<html>not allowed</html>", None),
            ("svg", "image.svg", b"<svg></svg>", None),
            ("fake", "fake.png", b"<html>fake</html>", None),
        ):
            self.assertEqual(
                self.client.post(
                    route("work_note", work.pk),
                    {
                        "text": "ok",
                        **self.upload(number=number, name=name, content=content),
                    },
                ).status_code,
                302,
            )
            doc = Document.objects.get(context_note=number)
            response = self.client.get(route("document_preview", doc.pk))
            if media:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Type"], media)
                self.assertTrue(response["Content-Disposition"].startswith("inline"))
                self.assertEqual(response["Cache-Control"], "private, no-store")
                self.assertEqual(response["X-Content-Type-Options"], "nosniff")
                self.assertEqual(b"".join(response.streaming_content), content)
            else:
                self.assertEqual(response.status_code, 415)
            download = self.client.get(route("document_download", doc.pk))
            self.assertEqual(b"".join(download.streaming_content), content)
        doc = Document.objects.get(context_note="image")
        doc.file.storage.delete(doc.file.name)
        self.assertEqual(
            self.client.get(route("document_preview", doc.pk)).status_code, 503
        )
        self.assertEqual(
            self.client.get(route("document_preview", 999999)).status_code, 404
        )

    def test_prepare_failure_uses_same_contract_for_each_context(self):
        work = self.work()
        item = self.request(work)
        for name, args, data in (
            ("work_create", (), {**self.work_data(), **self.upload("basis")}),
            ("work_note", (work.pk,), {"text": "note", **self.upload()}),
            ("request_contact", (work.pk, item.pk), self.upload()),
            (
                "request_answer",
                (work.pk, item.pk),
                {"anchor": 0, "assessment": "fulfilled", **self.upload()},
            ),
        ):
            with (
                self.subTest(name=name),
                patch(
                    "activity.originals.prepare_original",
                    side_effect=OSError("synthetic"),
                ),
            ):
                self.assertContains(
                    self.client.post(route(name, *args), data),
                    "Регистрация не подтверждена",
                )
        self.assertFalse(Document.objects.exists())
        self.assertEqual(Work.objects.count(), 1)
        item.refresh_from_db()
        self.assertEqual(item.status, RequestStatus.PENDING)

    def test_second_preparation_failure_discards_unpublished_first_file(self):
        from django.conf import settings

        from activity.originals import prepare_original

        def prepare(form, user):
            if form.cleaned_data["context_note"] == "failed":
                raise OSError("synthetic")
            return prepare_original(form, user)

        with patch("activity.originals.prepare_original", side_effect=prepare):
            response = self.client.post(
                route("work_done"),
                {
                    **self.work_data(),
                    **self.upload("basis", "prepared"),
                    **self.upload("result_documents", "failed"),
                },
            )
        self.assertContains(response, "Регистрация не подтверждена")
        self.assertFalse(Work.objects.exists())
        self.assertFalse(Document.objects.exists())
        self.assertFalse(any(p.is_file() for p in Path(settings.MEDIA_ROOT).rglob("*")))

    @override_settings(MAX_ORIGINAL_BYTES=8)
    def test_native_upload_limit_both_paths(self):
        work = self.work()
        direct = {
            "direction": self.direction.pk,
            "operation_kind": self.operation.pk,
            "document_kind": self.kind.pk,
        }
        for size in (0, 9):
            with self.subTest(size=size):
                self.assertEqual(
                    self.client.post(
                        route("document_create"),
                        {
                            **direct,
                            "file": SimpleUploadedFile("file.bin", b"x" * size),
                        },
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.post(
                        route("work_note", work.pk),
                        {
                            "text": "ok",
                            **self.upload(content=b"x" * size),
                        },
                    ).status_code,
                    200,
                )
        self.assertFalse(Document.objects.exists())
        self.assertEqual(
            self.client.post(
                route("document_create"),
                {
                    **direct,
                    "file": SimpleUploadedFile("file.bin", b"x" * 8),
                },
            ).status_code,
            302,
        )
        self.assertEqual(
            self.client.post(
                route("work_note", work.pk),
                {
                    "text": "ok",
                    **self.upload(content=b"x" * 8),
                },
            ).status_code,
            302,
        )
        self.assertEqual(
            list(Document.objects.values_list("size_bytes", flat=True)), [8, 8]
        )


class OriginalLockScope(TransactionTestCase):
    """Подготовка файла до блокировки и повторная проверка перед записью."""

    def setUp(self):
        self.user = actor("scope-user", *REGULAR)
        self.direction = Direction.objects.create(code="scope", name="Scope")
        self.operation = OperationKind.objects.create(
            direction=self.direction, code="scope", name="Scope"
        )
        self.kind = DocumentKind.objects.create(code="scope", name="Scope")
        self.work = Work.objects.create(
            direction=self.direction,
            operation_kind=self.operation,
            creator=self.user,
            assignee=self.user,
        )
        self.files = TemporaryDirectory()
        self.addCleanup(self.files.cleanup)
        setting = override_settings(MEDIA_ROOT=self.files.name)
        setting.enable()
        self.addCleanup(setting.disable)
        self.client.force_login(self.user)

    def complete(self):
        return self.client.post(
            route("work_complete", self.work.pk),
            {
                "anchor": anchor(self.work),
                "new_documents-file": SimpleUploadedFile("file.png", PNG),
                "new_documents-document_kind": self.kind.pk,
            },
        )

    def test_file_io_outside_atomic_and_pending_rechecked(self):
        from activity.originals import prepare_original, register_original

        def prepare(*args, **kwargs):
            self.assertFalse(connection.in_atomic_block)
            return prepare_original(*args, **kwargs)

        def register(*args, **kwargs):
            self.assertTrue(connection.in_atomic_block)
            return register_original(*args, **kwargs)

        def prepare_with_pending(*args, **kwargs):
            doc = prepare(*args, **kwargs)
            Request.objects.create(
                work=self.work,
                created_by=self.user,
                recipient="Отдел",
                subject="Race",
                due_date=timezone.localdate(),
            )
            return doc

        with patch(
            "activity.originals.prepare_original", side_effect=prepare_with_pending
        ):
            response = self.complete()
        self.assertContains(response, "Есть запросы, ожидающие ответа")
        self.assertFalse(Document.objects.exists())
        self.assertFalse(any(p.is_file() for p in Path(self.files.name).rglob("*")))
        self.work.refresh_from_db()
        self.assertEqual(self.work.status, WorkStatus.OPEN)
        self.work.requests.update(status=RequestStatus.FULFILLED)
        with (
            patch("activity.originals.prepare_original", side_effect=prepare),
            patch("activity.originals.register_original", side_effect=register),
        ):
            self.assertEqual(self.complete().status_code, 302)
        self.assertEqual(Document.objects.count(), 1)
        self.work.refresh_from_db()
        self.assertEqual(self.work.status, WorkStatus.COMPLETED)

    def test_cancellation_between_preparation_and_publication(self):
        from activity.originals import prepare_original

        def prepare_then_cancel(*args, **kwargs):
            doc = prepare_original(*args, **kwargs)
            response = self.client.post(
                route("work_cancel", self.work.pk),
                {
                    "anchor": anchor(self.work),
                    "text": "Отмена до публикации",
                },
            )
            self.assertEqual(response.status_code, 302)
            return doc

        with patch(
            "activity.originals.prepare_original", side_effect=prepare_then_cancel
        ):
            self.assertEqual(self.complete().status_code, 409)
        self.work.refresh_from_db()
        self.assertEqual(self.work.status, WorkStatus.CANCELLED)
        self.assertFalse(Document.objects.exists())
        self.assertFalse(self.work.entries.filter(kind=WorkKind.COMPLETED).exists())
        self.assertFalse(any(p.is_file() for p in Path(self.files.name).rglob("*")))
