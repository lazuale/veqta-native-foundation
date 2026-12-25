from datetime import date

from django import forms
from django.core.exceptions import ValidationError
from django.test import TestCase

from activity.forms import NoteForm, WorkForm
from activity.models import Work, WorkDocument, WorkEntry
from catalogs.models import (
    Direction,
    DocumentKind,
    Employee,
    OperationKind,
    Organization,
)
from documents.models import Document

from .test_workflows import REGULAR, actor, route


class FormAndNavigationTests(TestCase):
    """Согласованность имён, сортировки и возврата в реестр."""

    @classmethod
    def setUpTestData(cls):
        cls.user = actor("form-user", *REGULAR)
        cls.direction = Direction.objects.create(code="pl", name="Путевые листы")
        cls.operation = OperationKind.objects.create(
            direction=cls.direction, code="fix", name="Исправление"
        )
        cls.kind = DocumentKind.objects.create(code="sz", name="Служебная записка")
        cls.organization = Organization.objects.create(name="АВМ")
        Employee.objects.create(
            full_name="Synthetic organization",
            personnel_number="synthetic",
            organization=cls.organization,
        )
        cls.work = Work.objects.create(
            direction=cls.direction,
            operation_kind=cls.operation,
            creator=cls.user,
            assignee=cls.user,
            due_date=date(2026, 12, 31),
        )
        cls.doc = Document.objects.create(
            direction=cls.direction,
            operation_kind=cls.operation,
            document_kind=cls.kind,
            registrar=cls.user,
            original_name="original.pdf",
            file="synthetic/original",
            size_bytes=1,
            sha256="0" * 64,
            document_date=date(2026, 12, 18),
        )
        WorkDocument.objects.create(work=cls.work, document=cls.doc, purpose="basis")

    def setUp(self):
        self.client.force_login(self.user)
        self.headers = {"HX-Request": "true", "HX-Target": "div#name-preview"}

    def test_preview_equal_to_saved_name_and_read_only(self):
        data = {
            "direction": self.direction.pk,
            "operation_kind": self.operation.pk,
            "organizations": [self.organization.pk],
            "period_start": "2026-12-01",
            "period_end": "2026-12-31",
            "priority": "normal",
            "assignee": self.user.pk,
        }
        response = self.client.get(
            route("work_create"), {"_preview": "1", **data}, headers=self.headers
        )
        self.assertContains(response, "Исправление Путевые листы — АВМ — 12.2026")
        self.assertEqual(Work.objects.count(), 1)
        self.assertEqual(WorkEntry.objects.count(), 0)
        self.assertEqual(self.client.post(route("work_create"), data).status_code, 302)
        self.assertContains(response, Work.objects.latest("pk").display_name)

    def test_document_preview_reuses_name_and_rejects_bad_catalog(self):
        data = {
            "_preview": "1",
            "direction": self.direction.pk,
            "operation_kind": self.operation.pk,
            "document_kind": self.kind.pk,
            "document_date": "2026-12-18",
            "preview_original": "original.pdf",
        }
        response = self.client.get(route("document_create"), data, headers=self.headers)
        self.assertContains(response, self.doc.display_name)
        self.assertEqual(Document.objects.count(), 1)
        data["document_kind"] = self.kind.pk + 1000
        self.assertContains(
            self.client.get(route("document_create"), data, headers=self.headers),
            "Выберите реквизиты",
        )
        self.client.force_login(actor("no-add-ui", "view_work", "view_document"))
        self.assertEqual(
            self.client.get(
                route("document_create"), data, headers=self.headers
            ).status_code,
            403,
        )

    def test_context_original_name_preview_and_archive_picker_rejection(self):
        data = {
            "_preview": "1",
            "direction": self.direction.pk,
            "operation_kind": self.operation.pk,
            "document_kind": self.kind.pk,
            "document_date": "2026-12-18",
            "preview_original": "original.pdf",
        }
        response = self.client.get(
            route("attachment_upload", self.work.pk, "basis"),
            data,
            headers=self.headers,
        )
        self.assertContains(response, self.doc.display_name)
        self.assertEqual(Document.objects.count(), 1)
        self.assertEqual(
            self.client.get(
                route("document_create"),
                {"_picker": "document"},
                headers={"HX-Request": "true", "HX-Target": "div#id_document_choices"},
            ).status_code,
            404,
        )

    def test_sort_whitelist_and_stable_order(self):
        newer = Work.objects.create(
            direction=self.direction,
            operation_kind=self.operation,
            creator=self.user,
            due_date=date(2026, 12, 1),
        )
        r = self.client.get(route("work_list"), {"scope": "all", "sort": "due"})
        self.assertEqual([x.pk for x in r.context["page"]], [newer.pk, self.work.pk])
        r = self.client.get(route("work_list"), {"scope": "all", "sort": "old"})
        self.assertEqual([x.pk for x in r.context["page"]], [self.work.pk, newer.pk])
        self.assertTrue(
            self.client.get(route("work_list"), {"sort": "-secret"})
            .context["form"]
            .errors
        )
        missing = Document.objects.create(
            direction=self.direction,
            operation_kind=self.operation,
            document_kind=self.kind,
            registrar=self.user,
            original_name="other.pdf",
            file="synthetic/other",
            size_bytes=1,
            sha256="0" * 64,
        )
        r = self.client.get(route("document_list"), {"sort": "date_desc"})
        self.assertEqual([x.pk for x in r.context["page"]], [self.doc.pk, missing.pk])

    def test_cross_registry_return_and_permission_boundary(self):
        origin = route("work_list") + "?scope=all&sort=old&q=ПЛ"
        r = self.client.get(route("document_detail", self.doc.pk), {"return": origin})
        self.assertEqual(r.context["back"], origin)
        origin = route("document_list") + "?sort=old&page=2"
        r = self.client.get(route("work_detail", self.work.pk), {"return": origin})
        self.assertEqual(r.context["back"], origin)
        r = self.client.get(
            route("work_detail", self.work.pk), {"return": "//evil.test"}
        )
        self.assertEqual(r.context["back"], route("work_list"))
        self.client.force_login(actor("ui-work-only", "view_work"))
        r = self.client.get(route("work_detail", self.work.pk), {"return": origin})
        self.assertEqual(r.context["back"], route("work_list"))

    def test_native_select_multiple_and_archive_widget(self):
        field = WorkForm(user=self.user).fields["organizations"]
        self.assertIsInstance(field.widget, forms.SelectMultiple)
        self.assertIn("data-searchable-select", field.widget.attrs)
        self.assertEqual(list(field.clean([self.organization.pk])), [self.organization])
        inactive = Organization.objects.create(name="Архивная", is_active=False)
        with self.assertRaises(ValidationError):
            field.clean([inactive.pk])
        with self.assertRaises(ValidationError):
            field.clean([inactive.pk + 10000])
        self.work.organizations.add(inactive)
        edit = WorkForm(user=self.user, instance=self.work).fields["organizations"]
        self.assertEqual(list(edit.clean([inactive.pk])), [inactive])
        archive = NoteForm(user=self.user).fields["documents"]
        self.assertIsInstance(archive.widget, forms.CheckboxSelectMultiple)
        self.assertNotIn("data-searchable-select", archive.widget.attrs)
