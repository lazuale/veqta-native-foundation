"""Штатные тесты Django для рабочих сценариев на одноразовом CI."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from activity.models import (
    Request,
    RequestStatus,
    Work,
    WorkDocument,
    WorkKind,
    WorkStatus,
)
from catalogs.models import (
    Direction,
    DocumentKind,
    Employee,
    OperationKind,
    Organization,
)
from documents.models import Document


def actor(username, *codenames, **kwargs):
    user = get_user_model().objects.create_user(username, **kwargs)
    user.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label__in=["activity", "catalogs", "documents"],
            codename__in=codenames,
        )
    )
    return user


REGULAR = (
    "view_work",
    "add_work",
    "change_work",
    "view_document",
    "add_document",
    "change_document",
)


def route(name, *args):
    return reverse(
        "home"
        if name == "home"
        else ("documents:" if name.startswith("document_") else "activity:") + name,
        args=args,
    )


def fresh_edit_token(client, url):
    """Штатная последовательность: GET формы перед POST реквизитов."""
    response = client.get(url)
    assert response.status_code == 200
    return response.context["form"]["edit_token"].value()


def anchor(work):
    return (
        work.entries.filter(
            kind__in=[
                WorkKind.CREATED,
                WorkKind.ASSIGNED,
                WorkKind.COMPLETED,
                WorkKind.CANCELLED,
                WorkKind.REOPENED,
            ]
        )
        .order_by("-pk")
        .values_list("pk", flat=True)
        .first()
        or 0
    )


class Workflows(TestCase):
    """Повседневные сценарии отдела через штатный Django Client."""

    @classmethod
    def setUpTestData(cls):
        cls.direction = Direction.objects.create(code="pl", name="ПЛ")
        cls.kind = OperationKind.objects.create(
            direction=cls.direction, code="fix", name="Исправление"
        )
        cls.doc_kind = DocumentKind.objects.create(code="sz", name="Служебная записка")
        cls.org = Organization.objects.create(name="АЛМАЗ")
        Employee.objects.create(
            full_name="Synthetic organization",
            personnel_number="synthetic",
            organization=cls.org,
        )
        cls.a = actor("analyst-a", *REGULAR)
        cls.b = actor("analyst-b", *REGULAR)
        cls.manager = actor("lead", *REGULAR, "manage_work")
        cls.controller = actor("controller", "view_work", "read_control")
        cls.corrector = actor("archivist", "change_document", "correct_archive")
        cls.reader = actor("reader", "view_work")
        cls.staff = actor("staff", is_staff=True)
        cls.inactive = actor("inactive", *REGULAR, is_active=False)
        cls.cataloger = actor(
            "cataloger",
            "view_direction",
            "add_direction",
            "change_direction",
            is_staff=True,
        )
        cls.superuser = get_user_model().objects.create_superuser(
            "admin", password="synthetic-not-real"
        )

    def setUp(self):
        self.files = TemporaryDirectory()
        self.addCleanup(self.files.cleanup)
        settings_override = override_settings(MEDIA_ROOT=self.files.name)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        self.client.force_login(self.a)

    def make_work(self, assignee=None, **extra):
        return Work.objects.create(
            direction=self.direction,
            operation_kind=self.kind,
            creator=self.a,
            assignee=assignee,
            **extra,
        )

    def work_data(self):
        return {
            "direction": self.direction.pk,
            "operation_kind": self.kind.pk,
            "assignee": self.a.pk,
            "priority": "normal",
        }

    def upload(self, name="basis.pdf", content=b"synthetic"):
        response = self.client.post(
            route("document_create"),
            {
                "direction": self.direction.pk,
                "operation_kind": self.kind.pk,
                "document_kind": self.doc_kind.pk,
                "number": "00123",
                "file": SimpleUploadedFile(name, content),
            },
        )
        self.assertEqual(response.status_code, 302)
        return Document.objects.latest("pk")

    def make_request(self, work):
        return Request.objects.create(
            work=work,
            created_by=self.a,
            recipient="Отдел",
            subject="Основание",
            due_date=timezone.localdate(),
        )

    def test_one_work_not_fifty_rows_and_autoname(self):
        response = self.client.post(
            route("work_create"),
            {
                **self.work_data(),
                "organizations": [self.org.pk],
                "period_start": "2026-12-01",
                "period_end": "2026-12-31",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Work.objects.count(), 1)
        work = Work.objects.get()
        self.assertEqual(work.display_name, "Исправление ПЛ — АЛМАЗ — 12.2026")
        self.assertEqual(work.assignee, self.a)
        self.assertEqual(work.entries.get().kind, WorkKind.CREATED)
        self.assertFalse(work.due_date)
        self.assertEqual(
            self.client.post(route("work_create"), self.work_data()).status_code, 302
        )

    def test_partial_period_and_empty_result_rejected(self):
        self.assertEqual(
            self.client.post(
                route("work_create"),
                {
                    **self.work_data(),
                    "period_start": "2026-12-01",
                },
            ).status_code,
            200,
        )
        self.assertFalse(Work.objects.exists())
        self.assertEqual(
            self.client.post(route("work_done"), self.work_data()).status_code, 200
        )
        self.assertFalse(Work.objects.exists())

    def test_direct_result_without_fake_opening(self):
        response = self.client.post(
            route("work_done"), {**self.work_data(), "result": "Исправлено"}
        )
        self.assertEqual(response.status_code, 302)
        work = Work.objects.get()
        self.assertEqual(work.status, WorkStatus.COMPLETED)
        self.assertEqual(
            list(work.entries.values_list("kind", flat=True)), [WorkKind.COMPLETED]
        )

    def test_transfer_owner_and_night_reply(self):
        work = self.make_work(self.a)
        self.assertEqual(
            self.client.post(
                route("work_assign", work.pk),
                {
                    "assignee": self.b.pk,
                    "text": "Продолжить сверку",
                    "anchor": anchor(work),
                },
            ).status_code,
            302,
        )
        item = self.make_request(work)
        work.refresh_from_db()
        self.assertEqual(work.assignee, self.b)
        self.assertEqual(work.entries.get(kind=WorkKind.ASSIGNED).actor, self.a)
        self.assertEqual(
            self.client.post(
                route("request_answer", work.pk, item.pk),
                {
                    "assessment": "fulfilled",
                    "text": "Ответ получен",
                    "anchor": 0,
                },
            ).status_code,
            302,
        )
        item.refresh_from_db()
        self.assertEqual(item.status, RequestStatus.FULFILLED)
        self.assertEqual(
            self.client.post(
                route("work_complete", work.pk),
                {"text": "Итог", "anchor": anchor(work)},
            ).status_code,
            403,
        )

    def test_two_requests_partial_and_close(self):
        work = self.make_work(self.a)
        first, second = self.make_request(work), self.make_request(work)
        self.assertEqual(
            self.client.post(
                route("request_answer", work.pk, first.pk),
                {
                    "assessment": "partial",
                    "text": "Частично",
                    "anchor": 0,
                },
            ).status_code,
            302,
        )
        self.assertEqual(
            self.client.post(
                route("work_complete", work.pk),
                {
                    "text": "Готово",
                    "anchor": anchor(work),
                },
            ).status_code,
            200,
        )
        work.refresh_from_db()
        self.assertEqual(work.status, WorkStatus.OPEN)
        for item in (first, second):
            self.assertEqual(
                self.client.post(
                    route("request_answer", work.pk, item.pk),
                    {
                        "assessment": "fulfilled",
                        "text": "Получено",
                        "anchor": 0,
                    },
                ).status_code,
                302,
            )
        self.assertEqual(
            self.client.post(
                route("work_complete", work.pk),
                {
                    "text": "Итог",
                    "anchor": anchor(work),
                },
            ).status_code,
            302,
        )
        work.refresh_from_db()
        self.assertEqual(work.status, WorkStatus.COMPLETED)

    def test_cancel_reopen_old_completion_rejected(self):
        work = self.make_work(self.a)
        item = self.make_request(work)
        stale = anchor(work)
        self.assertEqual(
            self.client.post(
                route("work_cancel", work.pk), {"text": "Неактуально", "anchor": stale}
            ).status_code,
            302,
        )
        item.refresh_from_db()
        self.assertEqual(item.status, RequestStatus.CANCELLED)
        self.assertEqual(
            self.client.post(
                route("work_reopen", work.pk),
                {"text": "Снова требуется", "anchor": anchor(work)},
            ).status_code,
            302,
        )
        self.assertEqual(
            self.client.post(
                route("work_complete", work.pk),
                {"text": "Старый итог", "anchor": stale},
            ).status_code,
            409,
        )
        item.refresh_from_db()
        self.assertEqual(item.status, RequestStatus.CANCELLED)

    def test_request_correction_and_independent_deadline(self):
        work = self.make_work(self.a)
        item = self.make_request(work)
        self.client.post(
            route("request_contact", work.pk, item.pk), {"text": "Обратились повторно"}
        )
        item.refresh_from_db()
        self.assertEqual(item.due_date, timezone.localdate())
        self.client.post(
            route("request_answer", work.pk, item.pk),
            {"assessment": "fulfilled", "text": "Ответ", "anchor": 0},
        )
        fact = item.entries.get(kind=WorkKind.FULFILLED)
        self.assertEqual(
            self.client.post(
                route("request_correct", work.pk, item.pk),
                {"text": "Не хватает основания", "anchor": fact.pk},
            ).status_code,
            302,
        )
        item.refresh_from_db()
        self.assertEqual(item.status, RequestStatus.PENDING)
        self.assertEqual(
            item.entries.get(kind=WorkKind.REQUEST_REOPENED).corrects, fact
        )

    def test_archive_reuse_revision_and_stable_original(self):
        doc = self.upload()
        self.assertFalse(doc.works.exists())
        self.assertEqual(doc.number, "")
        first, second = self.make_work(self.a), self.make_work(self.a)
        for work, purpose in ((first, "basis"), (first, "basis"), (second, "material")):
            self.assertEqual(
                self.client.post(
                    route("attachment_create", work.pk, purpose), {"document": doc.pk}
                ).status_code,
                302,
            )
        self.assertEqual(WorkDocument.objects.count(), 2)
        self.assertEqual(Document.objects.count(), 1)
        self.assertEqual(
            self.client.post(
                route("work_complete", first.pk),
                {"documents": [doc.pk], "anchor": anchor(first)},
            ).status_code,
            302,
        )
        completion = first.entries.get(kind=WorkKind.COMPLETED)
        locator = doc.file.name
        self.assertEqual(
            self.client.post(
                route("document_revision", doc.pk),
                {
                    "direction": self.direction.pk,
                    "operation_kind": self.kind.pk,
                    "document_kind": self.doc_kind.pk,
                    "file": SimpleUploadedFile("v2.pdf", b"v2"),
                },
            ).status_code,
            302,
        )
        self.assertEqual(Document.objects.latest("pk").supersedes, doc)
        self.assertEqual(list(completion.documents.all()), [doc])
        doc.refresh_from_db()
        self.assertEqual(doc.file.name, locator)
        with doc.file.open("rb") as stored:
            self.assertEqual(stored.read(), b"synthetic")
        response = self.client.get(route("document_download", doc.pk))
        self.assertEqual(b"".join(response.streaming_content), b"synthetic")

    def test_private_original_and_correction_scope(self):
        doc = self.upload("secret-original.pdf")
        work = self.make_work(self.a)
        self.client.post(
            route("attachment_create", work.pk, "basis"), {"document": doc.pk}
        )
        self.client.force_login(self.reader)
        self.assertNotContains(
            self.client.get(route("work_detail", work.pk)), "secret-original.pdf"
        )
        self.assertEqual(
            self.client.get(route("document_download", doc.pk)).status_code, 403
        )
        self.assertEqual(
            self.client.get(route("document_detail", doc.pk)).status_code, 403
        )
        self.client.force_login(self.b)
        self.assertEqual(
            self.client.get(route("document_edit", doc.pk)).status_code, 403
        )
        self.client.force_login(self.corrector)
        self.assertEqual(
            self.client.post(
                route("document_edit", doc.pk),
                {
                    "direction": self.direction.pk,
                    "operation_kind": self.kind.pk,
                    "document_kind": self.doc_kind.pk,
                    "edit_token": fresh_edit_token(
                        self.client, route("document_edit", doc.pk)
                    ),
                    "number": "002",
                    "context_note": "Уточнение",
                    "reason": "Уточнён номер",
                    "file": SimpleUploadedFile("overwrite.pdf", b"bad"),
                },
            ).status_code,
            302,
        )
        doc.refresh_from_db()
        self.assertEqual(doc.number, "")
        self.assertEqual(doc.context_note, "Уточнение")
        self.assertEqual(doc.original_name, "secret-original.pdf")

    def test_archive_correction_history_failure_rolls_back_metadata(self):
        doc = self.upload("correction.pdf")
        number = doc.number
        locator = doc.file.name
        entry_count = doc.entries.count()
        self.client.force_login(self.corrector)
        with (
            patch(
                "documents.history.DocumentEntry.objects.create",
                side_effect=IntegrityError("synthetic failed history"),
            ),
            self.assertRaises(IntegrityError),
        ):
            self.client.post(
                route("document_edit", doc.pk),
                {
                    "direction": self.direction.pk,
                    "operation_kind": self.kind.pk,
                    "document_kind": self.doc_kind.pk,
                    "edit_token": fresh_edit_token(
                        self.client, route("document_edit", doc.pk)
                    ),
                    "number": "003",
                    "context_note": "Попытка исправления",
                    "reason": "Уточнён номер",
                },
            )
        doc.refresh_from_db()
        self.assertEqual(doc.number, number)
        self.assertEqual(doc.file.name, locator)
        self.assertEqual(doc.entries.count(), entry_count)

    def test_native_permission_boundaries(self):
        work = self.make_work(self.a)
        for user in (self.staff, self.inactive):
            self.client.force_login(user)
            self.assertIn(
                self.client.get(route("work_detail", work.pk)).status_code, [302, 403]
            )
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(route("control")).status_code, 403)
        self.client.force_login(self.b)
        self.assertEqual(self.client.get(route("work_edit", work.pk)).status_code, 403)
        self.cataloger.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="auth",
                codename__in=["add_group", "change_group"],
            )
        )
        self.client.force_login(self.cataloger)
        self.assertEqual(
            self.client.get(reverse("admin:auth_group_add")).status_code, 403
        )
        self.assertEqual(
            self.client.get(
                reverse("admin:catalogs_direction_delete", args=[self.direction.pk])
            ).status_code,
            403,
        )
        self.client.force_login(self.superuser)
        self.make_request(work)
        self.assertEqual(
            self.client.post(
                route("work_complete", work.pk),
                {"text": "Не допускается", "anchor": anchor(work)},
            ).status_code,
            200,
        )

    def test_csrf_and_wrong_request_parent(self):
        work, other = self.make_work(self.a), self.make_work(self.a)
        item = self.make_request(other)
        self.assertEqual(
            self.client.post(
                route("request_answer", work.pk, item.pk),
                {"assessment": "fulfilled", "text": "Ошибка", "anchor": 0},
            ).status_code,
            404,
        )
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.a)
        self.assertEqual(
            strict.post(route("work_create"), self.work_data()).status_code, 403
        )

    def test_search_and_control_grain(self):
        work = self.make_work(self.a)
        work.organizations.add(self.org)
        self.make_request(work)
        self.make_request(work)
        self.client.force_login(self.controller)
        response = self.client.get(route("control"), {"organization": self.org.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["counts"][0][1], 1)
        self.assertEqual(response.context["scopes"][0][1], 2)
        self.assertEqual(response.context["counts"][1][1], 0)
        self.assertEqual(response.context["counts"][2][1], 1)
        self.assertEqual(response.context["request_total"], 2)
        response = self.client.get(route("work_list"), {"scope": "all", "q": "АЛМАЗ"})
        self.assertEqual(response.context["page"].paginator.count, 1)

    def test_current_catalog_name_not_snapshot(self):
        work = self.make_work(self.a)
        self.direction.name = "Путевые листы"
        self.direction.is_active = False
        self.direction.save()
        work.refresh_from_db()
        self.assertIn("Путевые листы", work.display_name)
        self.assertEqual(
            self.client.post(route("work_create"), self.work_data()).status_code, 200
        )
        self.assertEqual(Work.objects.count(), 1)

    def test_unknown_storage_result_does_not_register(self):
        with patch(
            "django.core.files.storage.FileSystemStorage._save",
            side_effect=OSError("synthetic refusal"),
        ):
            response = self.client.post(
                route("document_create"),
                {
                    "direction": self.direction.pk,
                    "operation_kind": self.kind.pk,
                    "document_kind": self.doc_kind.pk,
                    "file": SimpleUploadedFile("refused.pdf", b"synthetic"),
                },
            )
        self.assertContains(response, "Регистрация не подтверждена")
        self.assertFalse(Document.objects.exists())

    def test_stale_reassignment_after_return_to_same_owner(self):
        work = self.make_work(self.a)
        old_anchor = anchor(work)
        self.client.post(
            route("work_assign", work.pk), {"assignee": self.b.pk, "anchor": old_anchor}
        )
        self.client.force_login(self.b)
        self.client.post(
            route("work_assign", work.pk),
            {"assignee": self.a.pk, "anchor": anchor(work)},
        )
        self.client.force_login(self.a)
        response = self.client.post(
            route("work_assign", work.pk), {"assignee": self.b.pk, "anchor": old_anchor}
        )
        self.assertEqual(response.status_code, 409)
        work.refresh_from_db()
        self.assertEqual(work.assignee, self.a)

    def test_get_has_no_business_effect_and_htmx_is_same_query(self):
        work = self.make_work(self.a)
        self.assertEqual(self.client.get(route("work_claim", work.pk)).status_code, 405)
        response = self.client.get(route("work_list"), {"scope": "all"})
        fragment = self.client.get(
            route("work_list"), {"scope": "all"}, headers={"HX-Request": "true"}
        )
        self.assertEqual(
            response.context["page"].paginator.count,
            fragment.context["page"].paginator.count,
        )
        self.assertContains(fragment, 'id="work-results"')
        self.assertNotContains(fragment, "<!doctype html>")

    def test_read_only_work_form_does_not_create_savepoint(self):
        work = self.make_work(assignee=self.a)
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(
                self.client.get(route("work_edit", work.pk)).status_code, 200
            )
        self.assertFalse(
            any("SAVEPOINT" in query["sql"] for query in queries.captured_queries)
        )

    def test_work_history_failure_rolls_back_state(self):
        work = self.make_work(self.a)
        with (
            patch(
                "activity.services.record",
                side_effect=IntegrityError("synthetic failed history"),
            ),
            self.assertRaises(IntegrityError),
        ):
            self.client.post(
                route("work_complete", work.pk), {"text": "Итог", "anchor": 0}
            )
        work.refresh_from_db()
        self.assertEqual(work.status, WorkStatus.OPEN)
        self.assertFalse(work.entries.exists())

    def test_archive_discards_file_if_verification_fails_before_sql(self):
        storage = Document._meta.get_field("file").storage
        for failure in (OSError("synthetic read failure"), None):
            with (
                self.subTest(failure=failure),
                patch.object(
                    storage,
                    "open",
                    side_effect=failure,
                    return_value=BytesIO(b"modified!"),
                ),
            ):
                response = self.client.post(
                    route("document_create"),
                    {
                        "direction": self.direction.pk,
                        "operation_kind": self.kind.pk,
                        "document_kind": self.doc_kind.pk,
                        "file": SimpleUploadedFile("unverified.pdf", b"synthetic"),
                    },
                )
                self.assertContains(response, "Регистрация не подтверждена")
                self.assertFalse(Document.objects.exists())
                self.assertFalse(
                    any(path.is_file() for path in Path(self.files.name).rglob("*"))
                )

    def test_archive_db_failure_is_not_reported_as_success(self):
        with patch(
            "documents.history.DocumentEntry.objects.create",
            side_effect=IntegrityError("synthetic failed history"),
        ):
            response = self.client.post(
                route("document_create"),
                {
                    "direction": self.direction.pk,
                    "operation_kind": self.kind.pk,
                    "document_kind": self.doc_kind.pk,
                    "file": SimpleUploadedFile("possibly-orphan.pdf", b"synthetic"),
                },
            )
        self.assertContains(response, "Регистрация не подтверждена")
        self.assertFalse(Document.objects.exists())
        self.assertEqual(
            [
                path.read_bytes()
                for path in Path(self.files.name).rglob("*")
                if path.is_file()
            ],
            [b"synthetic"],
        )
