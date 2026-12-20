from django.test import TestCase

from activity.models import Work, WorkDocument, WorkEntry
from catalogs.models import Direction, DocumentKind, OperationKind
from documents.models import Document

from .test_workflows import REGULAR, actor, route


class DocumentPickerTests(TestCase):
    """Поиск в архиве не является командой прикрепления."""

    @classmethod
    def setUpTestData(cls):
        cls.user = actor("picker", *REGULAR)
        cls.direction = Direction.objects.create(code="picker", name="ПЛ")
        cls.kind = OperationKind.objects.create(code="picker", name="Проверка")
        cls.doc_kind = DocumentKind.objects.create(code="picker", name="СЗ")
        cls.work = Work.objects.create(
            direction=cls.direction,
            operation_kind=cls.kind,
            creator=cls.user,
            assignee=cls.user,
        )
        cls.docs = Document.objects.bulk_create(
            [
                Document(
                    direction=cls.direction,
                    document_kind=cls.doc_kind,
                    registrar=cls.user,
                    number=f"picker-{i:03}",
                    original_name=f"original-{i:03}.pdf",
                    file=f"synthetic/{i}",
                    size_bytes=1,
                    sha256="0" * 64,
                )
                for i in range(61)
            ]
        )

    def setUp(self):
        self.client.force_login(self.user)

    def test_search_and_page_are_not_attachment_commands(self):
        url = route("attachment_create", self.work.pk, "basis")
        first = self.client.get(url)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(
            len(first.context["form"].fields["document"].widget.choices), 26
        )
        old = self.docs[0].pk
        r = self.client.post(url, {"document": old, "_document_picker": "document:2"})
        self.assertEqual(r.status_code, 200)
        field = r.context["form"].fields["document"]
        self.assertEqual(field.document_picker["page"].number, 2)
        self.assertIn(old, dict(field.widget.choices))
        self.assertFalse(WorkDocument.objects.exists())
        self.assertFalse(WorkEntry.objects.exists())
        r = self.client.post(
            url, {"document_q": "picker-000", "_document_picker": "document:1"}
        )
        self.assertEqual(
            r.context["form"]
            .fields["document"]
            .document_picker["page"]
            .paginator.count,
            1,
        )
        self.assertEqual(self.client.post(url, {"document": old}).status_code, 302)
        self.assertEqual(WorkDocument.objects.get().document_id, old)

    def test_multiple_selections_and_text_survive_navigation(self):
        url = route("work_note", self.work.pk)
        selected = [self.docs[0].pk, self.docs[-1].pk]
        r = self.client.post(
            url,
            {
                "text": "Содержание",
                "documents": selected,
                "documents_q": "picker-030",
                "_document_picker": "documents:1",
            },
        )
        self.assertEqual(r.status_code, 200)
        f = r.context["form"]
        self.assertEqual(f["text"].value(), "Содержание")
        self.assertTrue(
            set(selected).issubset(dict(f.fields["documents"].widget.choices))
        )
        self.assertEqual(f.fields["documents"].document_picker["selected"], 2)
        self.assertFalse(WorkEntry.objects.exists())
        self.assertEqual(
            self.client.post(
                url, {"text": "Содержание", "documents": selected}
            ).status_code,
            302,
        )
        self.assertEqual(
            set(WorkEntry.objects.get().documents.values_list("pk", flat=True)),
            set(selected),
        )

    def test_native_validation_rejects_unknown_document(self):
        url = route("attachment_create", self.work.pk, "basis")
        r = self.client.post(url, {"document": self.docs[-1].pk + 1000})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context["form"].errors["document"])
        self.assertFalse(WorkDocument.objects.exists())

    def test_navigation_requires_native_permissions(self):
        restricted = actor("picker-no-archive", "view_work", "change_work")
        self.client.force_login(restricted)
        url = route("attachment_create", self.work.pk, "basis")
        self.assertEqual(
            self.client.post(
                url, {"_document_picker": "document:1", "document_q": "picker"}
            ).status_code,
            403,
        )

    def test_hx_get_picker_is_read_only_and_preserves_selected_ids(self):
        url = route("work_note", self.work.pk)
        selected = self.docs[-1].pk
        r = self.client.get(
            url,
            {
                "_picker": "documents",
                "documents_q": "picker-000",
                "documents": [selected],
            },
            headers={"HX-Request": "true", "HX-Target": "div#id_documents_choices"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertTemplateUsed(r, "activity/picker_choices.html")
        self.assertNotContains(r, 'name="csrfmiddlewaretoken"')
        self.assertIn(
            str(selected), [str(value) for value in r.context["field"].value()]
        )
        self.assertFalse(WorkEntry.objects.exists())

    def test_context_action_preserves_native_validation_and_success(self):
        url = route("work_note", self.work.pk)
        headers = {"HX-Request": "true", "HX-Target": "div#action-panel-content"}
        r = self.client.get(url, headers=headers)
        self.assertTemplateUsed(r, "components/action_fragment.html")
        self.assertFalse(WorkEntry.objects.exists())
        r = self.client.post(url, {"text": ""}, headers=headers)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context["form"].errors)
        self.assertFalse(WorkEntry.objects.exists())
        r = self.client.post(url, {"text": "Контекстное действие"}, headers=headers)
        self.assertContains(r, "data-action-saved")
        self.assertEqual(WorkEntry.objects.count(), 1)
        card = self.client.get(
            route("work_detail", self.work.pk),
            headers={"HX-Request": "true", "HX-Target": "article#work-card"},
        )
        self.assertTemplateUsed(card, "activity/work_card.html")
        self.assertContains(card, "Контекстное действие")

    def test_invalid_fragment_contracts_are_read_only(self):
        url = route("work_note", self.work.pk)
        for query, target in (
            ({"_preview": "1"}, "div#name-preview"),
            ({"_picker": "absent"}, "div#id_absent_choices"),
            ({"_picker": "documents"}, "div#id_text_choices"),
            ({"_picker": "text"}, "div#id_text_choices"),
        ):
            with self.subTest(query=query, target=target):
                response = self.client.get(
                    url, query, headers={"HX-Request": "true", "HX-Target": target}
                )
                self.assertEqual(response.status_code, 404)
        self.assertFalse(WorkEntry.objects.exists())

    def test_add_only_htmx_save_redirects_without_disclosing_card(self):
        creator = actor("picker-add-only", "add_work")
        self.client.force_login(creator)
        response = self.client.post(
            route("work_create"),
            {
                "direction": self.direction.pk,
                "operation_kind": self.kind.pk,
                "priority": "normal",
            },
            headers={"HX-Request": "true", "HX-Target": "div#action-panel-content"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["HX-Redirect"], route("home"))
        work = Work.objects.get(creator=creator)
        self.assertEqual(
            self.client.get(route("work_detail", work.pk)).status_code, 403
        )

    def test_name_preview_rejects_incomplete_period(self):
        response = self.client.get(
            route("work_create"),
            {
                "_preview": "1",
                "direction": self.direction.pk,
                "operation_kind": self.kind.pk,
                "period_start": "2026-12-01",
            },
            headers={"HX-Request": "true", "HX-Target": "div#name-preview"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["preview"], "")
        self.assertEqual(Work.objects.count(), 1)
