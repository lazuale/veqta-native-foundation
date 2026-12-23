"""Предметные регрессии и измерение ограниченных списков на синтетических данных."""

import json
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from django.contrib.auth.models import Group, Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from activity.forms import ControlFilter, WorkFilter
from activity.models import Work, WorkDocument, WorkStatus
from catalogs.models import Direction, DocumentKind, OperationKind
from documents.models import Document

from .test_workflows import REGULAR, actor, anchor, fresh_edit_token, route


class AccessAndIntegrityTests(TestCase):
    """Регрессии прав, архива, карточек и ограниченных выборок."""

    @classmethod
    def setUpTestData(cls):
        cls.direction = Direction.objects.create(code="pl", name="Путевые листы")
        cls.kind = OperationKind.objects.create(code="fix", name="Исправление")
        cls.doc_kind = DocumentKind.objects.create(code="sz", name="СЗ")
        cls.a = actor("review-a", *REGULAR)
        cls.b = actor("review-b", *REGULAR)
        cls.w = Work.objects.create(
            direction=cls.direction,
            operation_kind=cls.kind,
            creator=cls.a,
            assignee=cls.a,
        )
        cls.group_user = actor("review-group")
        group = Group.objects.create(name="review group")
        group.permissions.add(
            *Permission.objects.filter(
                content_type__app_label="activity",
                codename__in=["view_work", "change_work"],
            )
        )
        cls.group_user.groups.add(group)
        cls.group = group
        cls.cat = actor(
            "review-catalog",
            "view_direction",
            "add_direction",
            "change_direction",
            is_staff=True,
        )

    def setUp(self):
        self.files = TemporaryDirectory()
        self.addCleanup(self.files.cleanup)
        o = override_settings(MEDIA_ROOT=self.files.name)
        o.enable()
        self.addCleanup(o.disable)
        self.client.force_login(self.a)

    def upload(self):
        response = self.client.post(
            route("document_create"),
            {
                "direction": self.direction.pk,
                "document_kind": self.doc_kind.pk,
                "number": "00050",
                "file": SimpleUploadedFile("review-secret.pdf", b"synthetic only"),
            },
        )
        self.assertEqual(response.status_code, 302)
        return Document.objects.get(number="00050")

    def data(self):
        return {
            "direction": self.direction.pk,
            "operation_kind": self.kind.pk,
            "priority": "normal",
            "assignee": self.a.pk,
        }

    def test_employee_filters_use_current_native_queryset(self):
        employee = actor("review-new-employee", *REGULAR)
        for filter_class in (WorkFilter, ControlFilter):
            with self.subTest(filter_class=filter_class.__name__):
                form = filter_class({"assignee": employee.pk})
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.cleaned_data["assignee"], employee)
                self.assertIn(employee, form.fields["assignee"].queryset)

    def test_work_card_groups_attachment_purposes_and_respects_archive_access(self):
        url = route("work_detail", self.w.pk)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["attachments"], [])

        document = self.upload()
        for purpose in ("basis", "material"):
            response = self.client.post(
                route("attachment_create", self.w.pk, purpose),
                {"document": document.pk},
            )
            self.assertEqual(response.status_code, 302)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        rows = response.context["attachments"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["document"], document)
        self.assertEqual(
            {link.purpose for link in rows[0]["links"]}, {"basis", "material"}
        )

        reader = actor("review-work-only", "view_work")
        self.client.force_login(reader)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["attachments"], [])

    def test_group_native_grant_revoke_next_request(self):
        self.client.force_login(self.group_user)
        self.assertEqual(
            self.client.get(route("work_detail", self.w.pk)).status_code, 200
        )
        self.assertEqual(
            self.client.get(route("work_edit", self.w.pk)).status_code, 403
        )
        self.group.permissions.remove(*self.group.permissions.all())
        self.assertEqual(
            self.client.get(route("work_detail", self.w.pk)).status_code, 403
        )

    def test_admin_catalog_lifecycle_and_stable_code(self):
        self.client.force_login(self.cat)
        r = self.client.post(
            reverse("admin:catalogs_direction_add"),
            {
                "code": "review",
                "name": "Категория проверки",
                "is_active": "on",
                "_save": "1",
            },
        )
        self.assertEqual(r.status_code, 302)
        obj = Direction.objects.get(name="Категория проверки")
        original_code = obj.code
        self.assertNotEqual(original_code, "review")
        self.assertEqual(
            self.client.post(
                reverse("admin:catalogs_direction_change", args=[obj.pk]),
                {"code": "forged", "name": "Новое название", "_save": "1"},
            ).status_code,
            302,
        )
        obj.refresh_from_db()
        self.assertEqual(obj.code, original_code)
        self.assertFalse(obj.is_active)
        self.client.force_login(self.a)
        self.assertEqual(
            self.client.post(
                route("work_create"), {**self.data(), "direction": obj.pk}
            ).status_code,
            200,
        )
        self.client.force_login(self.cat)
        self.assertEqual(
            self.client.post(
                reverse("admin:catalogs_direction_change", args=[obj.pk]),
                {"name": "Новое название", "is_active": "on", "_save": "1"},
            ).status_code,
            302,
        )
        self.client.force_login(self.a)
        self.assertEqual(
            self.client.post(
                route("work_create"), {**self.data(), "direction": obj.pk}
            ).status_code,
            302,
        )

    def test_unauthorized_archive_search_and_post(self):
        d = self.upload()
        self.assertEqual(
            self.client.post(
                route("attachment_create", self.w.pk, "basis"), {"document": d.pk}
            ).status_code,
            302,
        )
        staff = actor("review-work-only", "view_work", "change_work")
        self.client.force_login(staff)
        r = self.client.get(
            route("work_list"), {"scope": "all", "q": "review-secret.pdf"}
        )
        self.assertEqual(r.context["page"].paginator.count, 0)
        self.assertNotContains(
            self.client.get(route("work_detail", self.w.pk)), "review-secret.pdf"
        )
        self.assertEqual(
            self.client.post(
                route("attachment_create", self.w.pk, "material"), {"document": d.pk}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(route("document_download", d.pk)).status_code, 403
        )
        self.assertEqual(
            WorkDocument.objects.filter(work=self.w, document=d).count(), 1
        )

    def test_original_missing_does_not_report_success(self):
        d = self.upload()
        d.file.storage.delete(d.file.name)  # Только временное тестовое хранилище.
        self.assertEqual(
            self.client.get(route("document_download", d.pk)).status_code, 503
        )
        self.assertTrue(Document.objects.filter(pk=d.pk).exists())

    def test_database_constraints_not_only_html(self):
        for values in ({"status": "invalid"}, {"period_start": timezone.localdate()}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                Work.objects.create(
                    direction=self.direction,
                    operation_kind=self.kind,
                    creator=self.a,
                    **values,
                )
        d = self.upload()
        WorkDocument.objects.create(work=self.w, document=d, purpose="basis")
        with self.assertRaises(IntegrityError), transaction.atomic():
            WorkDocument.objects.create(work=self.w, document=d, purpose="basis")

    def test_closed_work_is_not_reopened_by_metadata_post(self):
        self.assertEqual(
            self.client.post(
                route("work_complete", self.w.pk),
                {"text": "Результат", "anchor": anchor(self.w)},
            ).status_code,
            302,
        )
        r = self.client.post(
            route("work_edit", self.w.pk),
            {
                **self.data(),
                "edit_token": fresh_edit_token(
                    self.client, route("work_edit", self.w.pk)
                ),
                "description": "Уточнение",
                "reason": "Ошибка описания",
                "status": "open",
                "priority": "critical",
                "assignee": self.b.pk,
            },
        )
        self.assertEqual(r.status_code, 302)
        self.w.refresh_from_db()
        self.assertEqual(self.w.status, WorkStatus.COMPLETED)
        self.assertEqual(self.w.priority, "normal")
        self.assertEqual(self.w.assignee_id, self.a.pk)

    def test_csrf_and_ordinary_post_redirect(self):
        from django.test import Client

        c = Client(enforce_csrf_checks=True)
        c.force_login(self.a)
        form = c.get(route("work_create"))
        self.assertEqual(form.status_code, 200)
        token = c.cookies["veqta_dev_csrf"].value
        r = c.post(
            route("work_create"),
            {**self.data(), "csrfmiddlewaretoken": token},
            follow=True,
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.redirect_chain), 1)
        self.assertEqual(Work.objects.count(), 2)

    def test_pagination_and_document_choices_scaling(self):
        # Только синтетические реквизиты; эти строки не проверяют хранилище файлов.
        previous = 0
        for size in (100, 1000, 5000):
            Document.objects.bulk_create(
                [
                    Document(
                        direction=self.direction,
                        document_kind=self.doc_kind,
                        registrar=self.a,
                        number=f"review-{i:05}",
                        original_name=f"review-{i:05}.pdf",
                        file=f"synthetic/{i:05}",
                        size_bytes=1,
                        sha256="0" * 64,
                    )
                    for i in range(previous, size)
                ],
                batch_size=500,
            )
            Work.objects.bulk_create(
                [
                    Work(
                        direction=self.direction,
                        operation_kind=self.kind,
                        creator=self.a,
                        assignee=self.a,
                        description=f"review-{i:05}",
                    )
                    for i in range(previous, size)
                ],
                batch_size=500,
            )
            previous = size
            targets = [
                ("document_list", route("document_list"), {}, size),
                ("work_list", route("work_list"), {"scope": "all"}, size + 1),
                (
                    "archive_selector",
                    route("attachment_create", self.w.pk, "basis"),
                    {},
                    None,
                ),
            ]
            for name, url, params, expected in targets:
                times = []
                counts = []
                payloads = []
                for repeat in range(5):
                    with CaptureQueriesContext(connection) as queries:
                        t = perf_counter_ns()
                        response = self.client.get(url, params)
                        elapsed = (perf_counter_ns() - t) / 1e6
                    self.assertEqual(response.status_code, 200)
                    if expected is not None:
                        self.assertEqual(
                            response.context["page"].paginator.count, expected
                        )
                        self.assertLessEqual(len(response.context["page"]), 25)
                    else:
                        self.assertLessEqual(
                            len(
                                response.context["form"]
                                .fields["document"]
                                .widget.choices
                            ),
                            26,
                        )
                        self.assertLess(len(response.content), 16000)
                    times.append(elapsed)
                    counts.append(len(queries))
                    payloads.append(len(response.content))
                print(
                    "NF_MEASURE "
                    + json.dumps(
                        {
                            "rows": size,
                            "path": name,
                            "median_ms": round(median(times), 2),
                            "queries": int(median(counts)),
                            "bytes": int(median(payloads)),
                            "samples": 5,
                        }
                    ),
                    flush=True,
                )
