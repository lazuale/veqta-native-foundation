from django import forms
from django.db import connection
from django.http import QueryDict
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from activity.forms import CompletedWorkForm
from activity.models import Work, WorkDocument, WorkEntry
from activity.view_helpers import prepare_document_choices
from catalogs.models import (
    Department,
    Direction,
    DocumentKind,
    OperationKind,
    Organization,
)
from documents.models import Document
from documents.queries import document_choice_labels, documents_for_choice

from .test_workflows import REGULAR, actor, route


class DocumentPickerTests(TestCase):
    """Поиск в архиве не является командой прикрепления."""

    @classmethod
    def setUpTestData(cls):
        cls.user = actor("picker", *REGULAR)
        cls.direction = Direction.objects.create(code="picker", name="ПЛ")
        cls.kind = OperationKind.objects.create(
            direction=cls.direction, code="picker", name="Проверка"
        )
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
                    operation_kind=cls.kind,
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

    def test_picker_label_projection_keeps_names_without_lazy_queries(self):
        original = list(documents_for_choice()[:25])
        expected = [str(doc) for doc in original]
        with CaptureQueriesContext(connection) as queries:
            projected = list(document_choice_labels(documents_for_choice())[:25])
            actual = [str(doc) for doc in projected]
        self.assertEqual(actual, expected)
        self.assertEqual(len(queries), 3)
        self.assertIn("sha256", projected[0].get_deferred_fields())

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

    def test_complete_metadata_search_matches_every_page_without_duplicates(self):
        org = Organization.objects.create(name="Служба персонала")
        org_other = Organization.objects.create(name="Другая служба")
        site = Department.objects.create(name="Новая Тверь")
        site_other = Department.objects.create(name="Другой участок")
        for doc in self.docs[:40]:
            doc.organizations.add(org, org_other)
            doc.departments.add(site, site_other)
        self.docs[0].context_note = "Табель %_ и пояснение"
        self.docs[0].save(update_fields=["context_note"])
        self.docs[1].original_name = "уникальный-скан.pdf"
        self.docs[1].save(update_fields=["original_name"])
        url = route("attachment_create", self.work.pk, "basis")
        scenarios = {
            "": self.docs,
            "  picker  ": self.docs,
            "служба ПЕРСОНАЛА": self.docs[:40],
            "новая тверь": self.docs[:40],
            "Табель": self.docs[:1],
            "%_": self.docs[:1],
            "уникальный-СКАН": self.docs[1:2],
            "СЗ": self.docs,
            "ПЛ": self.docs,
            "picker-030": self.docs[30:31],
            "not-present": [],
        }
        for term, matching in scenarios.items():
            expected = sorted((doc.pk for doc in matching), reverse=True)
            found = []
            number = 1
            while True:
                with self.subTest(term=term, page=number):
                    response = self.client.get(
                        url, {"document_q": term, "document_page": number}
                    )
                    self.assertEqual(response.status_code, 200)
                    picker = response.context["form"].fields["document"].document_picker
                    page = picker["page"]
                    self.assertEqual(page.paginator.count, len(expected))
                    found.extend(doc.pk for doc in page.object_list)
                    if not page.has_next():
                        break
                    number += 1
            self.assertEqual(found, expected)
        self.assertFalse(WorkDocument.objects.exists())
        self.assertFalse(WorkEntry.objects.exists())

    def test_targeted_fragment_does_not_prepare_other_document_picker(self):
        form = CompletedWorkForm(user=self.user)
        data = QueryDict("basis_q=picker&result_documents_q=picker")
        with self.assertNumQueries(4):
            prepare_document_choices(form, data, picker_field="result_documents")
        result = form.fields["result_documents"].document_picker
        self.assertEqual(result["page"].paginator.count, 61)
        self.assertFalse(hasattr(form.fields["basis"], "document_picker"))

    def test_full_no_js_navigation_keeps_both_picker_queries_and_draft(self):
        selected = self.docs[-1].pk
        response = self.client.post(
            route("work_done"),
            {
                "_document_picker": "result_documents:2",
                "direction": self.direction.pk,
                "operation_kind": self.kind.pk,
                "priority": "normal",
                "basis": self.docs[0].pk,
                "basis_q": "picker-001",
                "result_documents": [selected],
                "result_documents_q": "picker",
                "result": "Черновик",
            },
        )
        self.assertEqual(response.status_code, 200)
        form = response.context["form"]
        basis = form.fields["basis"]
        result = form.fields["result_documents"]
        self.assertEqual(basis.document_picker["page"].paginator.count, 1)
        self.assertEqual(result.document_picker["page"].number, 2)
        self.assertEqual(result.document_picker["page"].paginator.count, 61)
        self.assertIn(self.docs[0].pk, dict(basis.widget.choices))
        self.assertIn(selected, dict(result.widget.choices))
        self.assertEqual(form["result"].value(), "Черновик")
        self.assertEqual(Work.objects.count(), 1)
        self.assertFalse(WorkEntry.objects.exists())
        self.assertFalse(WorkDocument.objects.exists())

    def test_invalid_no_js_picker_navigation_error_contract_ab(self):
        data = {
            "direction": self.direction.pk,
            "operation_kind": self.kind.pk,
            "priority": "invalid-priority",
            "basis": self.docs[0].pk,
            "basis_q": "picker-001",
            "result_documents": [self.docs[-1].pk],
            "result_documents_q": "picker",
            "result": "Черновик",
        }
        submit = self.client.post(route("work_done"), data)
        navigation = self.client.post(
            route("work_done"), {**data, "_document_picker": "result_documents:2"}
        )
        for response in (submit, navigation):
            self.assertEqual(response.status_code, 200)
            form = response.context["form"]
            self.assertIn("priority", form.errors)
            self.assertEqual(form["result"].value(), data["result"])
            self.assertIn(self.docs[0].pk, dict(form.fields["basis"].widget.choices))
            self.assertIn(
                self.docs[-1].pk, dict(form.fields["result_documents"].widget.choices)
            )
        self.assertEqual(
            navigation.context["form"]
            .fields["result_documents"]
            .document_picker["page"]
            .number,
            2,
        )
        self.assertContains(submit, 'id="id_priority_error"')
        self.assertNotContains(navigation, 'id="id_priority_error"')
        # Diagnostic only: a missing target is an audit finding, not an accepted
        # accessibility contract. Do not make the test require the defect.
        for label, response in (("submit", submit), ("navigation", navigation)):
            html = response.content.decode()
            reference = 'aria-describedby="id_priority_error"' in html
            target = 'id="id_priority_error"' in html
            print(f"R02-12 {label}: error_reference={reference}; error_target={target}")
        self.assertEqual(Work.objects.count(), 1)
        self.assertFalse(WorkEntry.objects.exists())
        self.assertFalse(WorkDocument.objects.exists())

    def test_picker_does_not_widen_its_allowed_queryset(self):
        data = QueryDict(mutable=True)
        allowed, forbidden = self.docs[0].pk, self.docs[-1].pk
        data["documents_q"] = "missing"
        data.setlist("documents", [str(allowed), str(forbidden), "bad"])
        form = forms.Form()
        form.fields["documents"] = forms.ModelMultipleChoiceField(
            queryset=documents_for_choice().filter(pk=allowed), required=False
        )
        prepare_document_choices(form, data, picker_field="documents")
        field = form.fields["documents"]
        self.assertEqual(set(dict(field.widget.choices)), {allowed})
        self.assertEqual(form.initial["documents"], [allowed])
        self.assertEqual(field.document_picker["selected"], 1)
        self.assertEqual(list(field.queryset.values_list("pk", flat=True)), [allowed])
        bound = forms.Form(data)
        bound.fields["documents"] = forms.ModelMultipleChoiceField(
            queryset=field.queryset, required=False
        )
        self.assertFalse(bound.is_valid())
        self.assertIn("documents", bound.errors)
